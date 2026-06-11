"""Worker dell'avatar video (runtime MuseTalk) — processo dedicato.

Gira nel venv `musetalk-venv` con CWD = cartella del repo MuseTalk (importa i
suoi moduli e trova i pesi in ./models). L'orchestratore (callbridge) lo
avvia via `callbridge/avatar_client.py` e gli parla a righe JSON su stdin:

  {"cmd": "persona", "dir": "<path persona>", "clip": "<path clip opzionale>"}
      carica la persona: sceglie un clip (a caso se non indicato), fa la
      PREPARAZIONE MuseTalk (landmark/latenti/maschere — cache su disco, la
      prima volta richiede qualche minuto) e parte il loop di idle.
  {"cmd": "speak", "wav": "<path wav>"}
      sintetizza il labiale sul loop per l'audio dato e lo riproduce
      (video sul sink + audio sul device configurato), poi torna in idle.
  {"cmd": "quit"}

Eventi su stdout (righe JSON): {"event": "ready"|"persona_ready"|"speaking"|
"idle"|"error", ...}.

Sink video: webcam virtuale OBS via pyvirtualcam se disponibile (selezionabile
come camera in Meet/Teams/Zoom), altrimenti finestra di anteprima OpenCV.
Audio: device `AVATAR_AUDIO_DEVICE` (indice sounddevice; per parlare DENTRO la
call usare un cavo virtuale impostato come microfono dell'app di chiamata).

v1: i frame del parlato vengono generati TUTTI prima della riproduzione
(sulla RTX 5090 la generazione e' piu' veloce del realtime: il ritardo e' di
1-3 s per risposta) — garantisce il sync audio/video; lo streaming frame-by-
frame e' un'ottimizzazione successiva.
"""
from __future__ import annotations

import copy
import glob
import json
import os
import pickle
import queue
import random
import shutil
import sys
import threading
import time

import cv2
import numpy as np
import torch

# torch >= 2.6 ha weights_only=True di default in torch.load: i checkpoint di
# MuseTalk (unet/dwpose/bisenet) sono in formati legacy e verrebbero rifiutati.
# Sono pesi locali scaricati dai repo ufficiali (fidati): ripristiniamo il
# comportamento pre-2.6 SOLO in questo worker.
_torch_load = torch.load


def _load_trusted(*args, **kwargs):
    kwargs.setdefault("weights_only", False)
    return _torch_load(*args, **kwargs)


torch.load = _load_trusted

FPS = 25
EXTRA_MARGIN = 10
PARSING_MODE = "jaw"
BATCH_SIZE = 12

MUSETALK_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(MUSETALK_DIR, "MuseTalk"))
os.chdir(os.path.join(MUSETALK_DIR, "MuseTalk"))

from musetalk.utils.audio_processor import AudioProcessor          # noqa: E402
from musetalk.utils.blending import (                              # noqa: E402
    get_image_blending, get_image_prepare_material)
from musetalk.utils.face_parsing import FaceParsing                # noqa: E402
from musetalk.utils.utils import datagen, load_all_model           # noqa: E402


def log(*a) -> None:
    print("[avatar_worker]", *a, file=sys.stderr, flush=True)


def emit(event: str, **kw) -> None:
    print(json.dumps({"event": event, **kw}), flush=True)


# ---------------------------------------------------------------------------
#  Sink video: pyvirtualcam (OBS) -> fallback finestra di anteprima
# ---------------------------------------------------------------------------
class VideoSink:
    def __init__(self, width: int, height: int) -> None:
        self.width, self.height = width, height
        self._cam = None
        try:
            import pyvirtualcam
            self._cam = pyvirtualcam.Camera(width=width, height=height,
                                            fps=FPS, print_fps=False)
            log(f"webcam virtuale attiva: {self._cam.device}")
        except Exception as e:  # noqa: BLE001 - driver OBS assente
            log(f"webcam virtuale non disponibile ({e}): uso la finestra di anteprima")

    def send(self, frame_bgr: np.ndarray) -> None:
        if self._cam is not None:
            self._cam.send(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB))
        else:
            cv2.imshow("Avatar (anteprima)", frame_bgr)
            cv2.waitKey(1)

    def close(self) -> None:
        if self._cam is not None:
            self._cam.close()
        else:
            cv2.destroyAllWindows()


# ---------------------------------------------------------------------------
#  Materiale per-clip (preparazione MuseTalk, con cache su disco)
# ---------------------------------------------------------------------------
class ClipMaterial:
    """Frame del loop + coordinate + latenti VAE + maschere di blending."""

    def __init__(self, frames, coords, latents, masks, mask_boxes) -> None:
        self.frames = frames
        self.coords = coords
        self.latents = latents
        self.masks = masks
        self.mask_boxes = mask_boxes

    def __len__(self) -> int:
        return len(self.frames)


class Engine:
    def __init__(self) -> None:
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        log(f"carico i modelli MuseTalk su {self.device}...")
        self.vae, self.unet, self.pe = load_all_model(
            unet_model_path="./models/musetalkV15/unet.pth",
            vae_type="sd-vae",
            unet_config="./models/musetalkV15/musetalk.json",
            device=self.device,
        )
        self.pe = self.pe.half().to(self.device)
        self.vae.vae = self.vae.vae.half().to(self.device)
        self.unet.model = self.unet.model.half().to(self.device)
        self.timesteps = torch.tensor([0], device=self.device)
        self.weight_dtype = self.unet.model.dtype

        from transformers import WhisperModel
        self.audio_processor = AudioProcessor(feature_extractor_path="./models/whisper")
        self.whisper = (WhisperModel.from_pretrained("./models/whisper")
                        .to(device=self.device, dtype=self.weight_dtype).eval())
        self.whisper.requires_grad_(False)
        self.fp = FaceParsing(left_cheek_width=90, right_cheek_width=90)
        log("modelli pronti")

    # --- preparazione di un clip (una tantum, cache su disco) -------------
    def prepare_clip(self, clip_path: str, cache_dir: str) -> ClipMaterial:
        latents_p = os.path.join(cache_dir, "latents.pt")
        coords_p = os.path.join(cache_dir, "coords.pkl")
        masks_p = os.path.join(cache_dir, "mask_boxes.pkl")
        frames_d = os.path.join(cache_dir, "frames")
        masks_d = os.path.join(cache_dir, "masks")

        if os.path.isfile(latents_p):
            log(f"cache trovata: {cache_dir}")
            frames = self._read_dir(frames_d)
            masks = self._read_dir(masks_d)
            with open(coords_p, "rb") as f:
                coords = pickle.load(f)
            with open(masks_p, "rb") as f:
                mask_boxes = pickle.load(f)
            latents = torch.load(latents_p)
            return ClipMaterial(frames, coords, latents, masks, mask_boxes)

        # Il modulo carica DWPose all'import: lo si paga solo se serve preparare.
        from musetalk.utils.preprocessing import get_landmark_and_bbox
        log(f"preparazione clip {clip_path} (prima volta: alcuni minuti)...")
        shutil.rmtree(cache_dir, ignore_errors=True)
        os.makedirs(frames_d, exist_ok=True)
        os.makedirs(masks_d, exist_ok=True)

        tmp_frames = os.path.join(cache_dir, "src_frames")
        os.makedirs(tmp_frames, exist_ok=True)
        cap = cv2.VideoCapture(clip_path)
        n = 0
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            cv2.imwrite(f"{tmp_frames}/{n:08d}.png", frame)
            n += 1
        cap.release()
        if n == 0:
            raise RuntimeError(f"clip illeggibile: {clip_path}")

        img_list = sorted(glob.glob(os.path.join(tmp_frames, "*.png")))
        coord_list, frame_list = get_landmark_and_bbox(img_list, 0)

        latents_list = []
        placeholder = (0.0, 0.0, 0.0, 0.0)
        for i, (bbox, frame) in enumerate(zip(coord_list, frame_list)):
            if bbox == placeholder:
                continue
            x1, y1, x2, y2 = bbox
            y2 = min(y2 + EXTRA_MARGIN, frame.shape[0])
            coord_list[i] = [x1, y1, x2, y2]
            crop = cv2.resize(frame[y1:y2, x1:x2], (256, 256),
                              interpolation=cv2.INTER_LANCZOS4)
            latents_list.append(self.vae.get_latents_for_unet(crop))

        # Ciclo avanti+indietro (loop senza scatto al riavvolgimento).
        frames = frame_list + frame_list[::-1]
        coords = coord_list + coord_list[::-1]
        latents = latents_list + latents_list[::-1]

        masks, mask_boxes = [], []
        for i, frame in enumerate(frames):
            cv2.imwrite(f"{frames_d}/{i:08d}.png", frame)
            mask, crop_box = get_image_prepare_material(
                frame, coords[i], fp=self.fp, mode=PARSING_MODE)
            cv2.imwrite(f"{masks_d}/{i:08d}.png", mask)
            masks.append(mask)
            mask_boxes.append(crop_box)

        with open(coords_p, "wb") as f:
            pickle.dump(coords, f)
        with open(masks_p, "wb") as f:
            pickle.dump(mask_boxes, f)
        torch.save(latents, latents_p)
        shutil.rmtree(tmp_frames, ignore_errors=True)
        log(f"preparazione completata: {len(frames)} frame nel ciclo")
        return ClipMaterial(frames, coords, latents, masks, mask_boxes)

    @staticmethod
    def _read_dir(d: str) -> list:
        files = sorted(glob.glob(os.path.join(d, "*.png")),
                       key=lambda x: int(os.path.splitext(os.path.basename(x))[0]))
        return [cv2.imread(f) for f in files]

    # --- sintesi del parlato (wav -> frame con labiale) --------------------
    @torch.no_grad()
    def lipsync_frames(self, mat: ClipMaterial, wav_path: str,
                       start_idx: int) -> list[np.ndarray]:
        feats, librosa_len = self.audio_processor.get_audio_feature(
            wav_path, weight_dtype=self.weight_dtype)
        chunks = self.audio_processor.get_whisper_chunk(
            feats, self.device, self.weight_dtype, self.whisper, librosa_len,
            fps=FPS, audio_padding_length_left=2, audio_padding_length_right=2)

        # I latenti partono dal punto corrente del loop (continuita' visiva).
        cyc = len(mat)
        lat_cycle = [mat.latents[(start_idx + i) % cyc] for i in range(len(chunks))]
        out: list[np.ndarray] = []
        gen = datagen(chunks, lat_cycle, BATCH_SIZE)
        for whisper_batch, latent_batch in gen:
            audio_feat = self.pe(whisper_batch.to(self.device))
            latent_batch = latent_batch.to(device=self.device,
                                           dtype=self.unet.model.dtype)
            pred = self.unet.model(latent_batch, self.timesteps,
                                   encoder_hidden_states=audio_feat).sample
            pred = pred.to(device=self.device, dtype=self.vae.vae.dtype)
            recon = self.vae.decode_latents(pred)
            for j, res in enumerate(recon):
                idx = (start_idx + len(out)) % cyc
                bbox = mat.coords[idx]
                ori = copy.deepcopy(mat.frames[idx])
                x1, y1, x2, y2 = bbox
                try:
                    res = cv2.resize(res.astype(np.uint8), (x2 - x1, y2 - y1))
                except Exception:  # noqa: BLE001 - bbox degenere
                    out.append(ori)
                    continue
                out.append(get_image_blending(ori, res, bbox, mat.masks[idx],
                                              mat.mask_boxes[idx]))
        return out


# ---------------------------------------------------------------------------
#  Loop principale: idle + speak, comandi da stdin
# ---------------------------------------------------------------------------
def play_wav_async(wav_path: str) -> threading.Thread:
    import soundfile as sf
    import sounddevice as sd
    data, sr = sf.read(wav_path, dtype="float32")
    dev = os.environ.get("AVATAR_AUDIO_DEVICE")
    dev = int(dev) if dev not in (None, "",) else None

    def _run() -> None:
        try:
            sd.play(data, sr, device=dev)
            sd.wait()
        except Exception as e:  # noqa: BLE001
            log(f"riproduzione audio fallita: {e}")
    t = threading.Thread(target=_run, daemon=True)
    return t


def main() -> int:
    engine = Engine()
    emit("ready")

    mat: ClipMaterial | None = None
    sink: VideoSink | None = None
    idx = 0
    speak_q: "queue.Queue[str]" = queue.Queue()
    stop = threading.Event()

    def reader() -> None:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                cmd = json.loads(line)
            except json.JSONDecodeError:
                emit("error", message="JSON non valido")
                continue
            speak_q.put(json.dumps(cmd))
            if cmd.get("cmd") == "quit":
                break
        stop.set()

    threading.Thread(target=reader, daemon=True).start()

    frame_period = 1.0 / FPS
    next_t = time.monotonic()
    while not stop.is_set():
        # comandi pendenti
        try:
            raw = speak_q.get_nowait()
            cmd = json.loads(raw)
            what = cmd.get("cmd")
            if what == "quit":
                break
            if what == "persona":
                pdir = cmd["dir"]
                clip = cmd.get("clip")
                if not clip:
                    man = json.load(open(os.path.join(pdir, "manifest.json"),
                                         encoding="utf-8"))
                    clips = [os.path.join(pdir, c) for c in man.get("clips", [])]
                    if not clips:
                        emit("error", message=f"nessun clip in {pdir}")
                        continue
                    clip = random.choice(clips)
                cache = os.path.join(
                    MUSETALK_DIR, "cache",
                    f"{os.path.basename(pdir)}__{os.path.splitext(os.path.basename(clip))[0]}")
                os.makedirs(cache, exist_ok=True)
                try:
                    mat = engine.prepare_clip(clip, cache)
                except Exception as e:  # noqa: BLE001
                    emit("error", message=f"preparazione fallita: {e}")
                    mat = None
                    continue
                h, w = mat.frames[0].shape[:2]
                if sink is not None:
                    sink.close()
                sink = VideoSink(w, h)
                idx = 0
                emit("persona_ready", clip=os.path.basename(clip),
                     frames=len(mat))
            elif what == "speak":
                if mat is None or sink is None:
                    emit("error", message="nessuna persona caricata")
                    continue
                wav = cmd["wav"]
                emit("speaking", wav=os.path.basename(wav))
                try:
                    frames = engine.lipsync_frames(mat, wav, idx)
                except Exception as e:  # noqa: BLE001
                    emit("error", message=f"lipsync fallito: {e}")
                    continue
                audio_t = play_wav_async(wav)
                audio_t.start()
                t0 = time.monotonic()
                for k, f in enumerate(frames):
                    if stop.is_set():
                        break
                    sink.send(f)
                    idx = (idx + 1) % len(mat)
                    target = t0 + (k + 1) * frame_period
                    delay = target - time.monotonic()
                    if delay > 0:
                        time.sleep(delay)
                audio_t.join(timeout=5)
                next_t = time.monotonic()
                emit("idle")
        except queue.Empty:
            pass

        # idle: cicla i frame del template
        if mat is not None and sink is not None:
            sink.send(mat.frames[idx])
            idx = (idx + 1) % len(mat)
        next_t += frame_period
        delay = next_t - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        else:
            next_t = time.monotonic()

    if sink is not None:
        sink.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
