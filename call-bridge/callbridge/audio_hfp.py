"""I/O audio sull'endpoint Bluetooth HFP del telefono (host Windows).

- downlink (input): la voce dell'interlocutore -> verso lo STT
- uplink (output): la voce sintetizzata dal TTS -> verso la chiamata

Il link SCO si attiva quando si aprono gli stream: e' normale che il device
sia silenzioso finche' non c'e' una chiamata attiva instradata al PC.
"""

from __future__ import annotations

import logging

import numpy as np
import sounddevice as sd
import soxr

log = logging.getLogger("callbridge.audio")

# Pattern specifici del telefono target: hanno priorita' nell'autodetect.
PHONE_NAME_HINTS = ("s25", "andrea", "ultra")
# Pattern HFP generici (fallback se il telefono target non e' identificato).
HFP_NAME_HINTS = ("hands-free", "headset", "hands free")
# L'A2DP non porta il microfono: inutilizzabile per le chiamate.
EXCLUDE_HINTS = ("a2dp", "stereo")


def _matches(name: str, hints: tuple[str, ...]) -> bool:
    low = name.lower()
    if any(x in low for x in EXCLUDE_HINTS):
        return False
    return any(x in low for x in hints)


def find_hfp_devices() -> tuple[int, int]:
    """Ritorna (input_idx, output_idx) dell'endpoint HFP del telefono.

    Solleva RuntimeError se non trova una coppia valida.
    """
    devices = sd.query_devices()

    def scan(hints: tuple[str, ...]) -> tuple[int | None, int | None]:
        in_i = out_i = None
        for idx, dev in enumerate(devices):
            if not _matches(dev["name"], hints):
                continue
            if in_i is None and dev["max_input_channels"] > 0:
                in_i = idx
            if out_i is None and dev["max_output_channels"] > 0:
                out_i = idx
        return in_i, out_i

    in_idx, out_idx = scan(PHONE_NAME_HINTS)
    if in_idx is None or out_idx is None:
        fb_in, fb_out = scan(HFP_NAME_HINTS)
        in_idx = in_idx if in_idx is not None else fb_in
        out_idx = out_idx if out_idx is not None else fb_out
        if in_idx is not None and out_idx is not None:
            log.warning("Telefono target non identificato: uso un endpoint HFP generico")

    if in_idx is None or out_idx is None:
        raise RuntimeError(
            "Endpoint HFP non trovato. Verifica che il telefono sia connesso via "
            "Bluetooth e imposta hfp_input_device / hfp_output_device nel config."
        )
    log.info(
        "HFP downlink=[%d] %s | uplink=[%d] %s",
        in_idx, sd.query_devices(in_idx)["name"],
        out_idx, sd.query_devices(out_idx)["name"],
    )
    return in_idx, out_idx


def negotiate_sample_rate(in_idx: int, out_idx: int, preferred: int) -> int:
    """Verifica che il sample rate sia supportato, altrimenti ripiega a 8 kHz."""
    try:
        sd.check_input_settings(device=in_idx, samplerate=preferred, channels=1)
        sd.check_output_settings(device=out_idx, samplerate=preferred, channels=1)
        return preferred
    except Exception:
        log.warning("%d Hz non supportato su HFP, uso 8000 Hz (narrowband)", preferred)
        return 8000


def resample(samples: np.ndarray, from_rate: int, to_rate: int) -> np.ndarray:
    """Ricampiona audio mono float32 da `from_rate` a `to_rate` (soxr, alta qualita')."""
    if from_rate == to_rate:
        return samples
    return soxr.resample(samples, from_rate, to_rate).astype(np.float32)


class HfpAudioIO:
    """Apre gli stream HFP e fornisce read (downlink) / write (uplink) a blocchi.

    Uso:
        with HfpAudioIO(in_idx, out_idx, rate, block_ms) as io:
            chunk = io.read()          # np.ndarray float32 mono
            io.write(tts_chunk)        # np.ndarray float32 mono
    """

    def __init__(self, in_idx: int, out_idx: int, sample_rate: int, block_ms: int) -> None:
        self.in_idx = in_idx
        self.out_idx = out_idx
        self.sample_rate = sample_rate
        self.block_frames = int(sample_rate * block_ms / 1000)
        self._istream: sd.InputStream | None = None
        self._ostream: sd.OutputStream | None = None

    def __enter__(self) -> "HfpAudioIO":
        self._istream = sd.InputStream(
            device=self.in_idx, samplerate=self.sample_rate,
            channels=1, dtype="float32", blocksize=self.block_frames,
        )
        self._ostream = sd.OutputStream(
            device=self.out_idx, samplerate=self.sample_rate,
            channels=1, dtype="float32", blocksize=self.block_frames,
        )
        self._istream.start()
        self._ostream.start()
        log.info("Stream HFP aperti (rate=%d, block=%d frame)", self.sample_rate, self.block_frames)
        return self

    def __exit__(self, *exc) -> None:
        for stream in (self._istream, self._ostream):
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:  # noqa: BLE001 - cleanup best-effort
                    pass
        self._istream = self._ostream = None
        log.info("Stream HFP chiusi")

    def read(self) -> np.ndarray:
        """Legge un blocco di downlink. Ritorna float32 mono (block_frames,)."""
        assert self._istream is not None, "stream non aperto"
        data, _overflowed = self._istream.read(self.block_frames)
        return data[:, 0]

    def write(self, samples: np.ndarray) -> None:
        """Scrive un blocco di uplink. `samples`: float32 mono."""
        assert self._ostream is not None, "stream non aperto"
        self._ostream.write(samples.reshape(-1, 1).astype(np.float32))
