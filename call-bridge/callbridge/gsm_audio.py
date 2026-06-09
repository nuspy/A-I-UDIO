"""Conversione audio per il modem GSM a file (SIM800C): PCM <-> AMR-NB.

Il SIM800C registra/riproduce audio in **AMR-NB** (8 kHz). La pipeline interna
usa PCM float32 mono (STT a 16 kHz, TTS a 24 kHz). Qui facciamo da ponte via
ffmpeg (encoder/decoder `libopencore_amrnb`):
  - TTS  : PCM f32 (qualsiasi sr) -> AMR-NB 8k  (da caricare nel modulo, CMEDPLAY)
  - CREC : AMR-NB (dal modulo)    -> PCM f32 16k (da dare allo STT Handy)
"""
from __future__ import annotations

import logging
import subprocess

import numpy as np

log = logging.getLogger("callbridge.gsm.audio")

FFMPEG = "ffmpeg"


def pcm_to_amr(samples: np.ndarray, sample_rate: int, bitrate: str = "12.2k") -> bytes:
    """Codifica PCM float32 mono in un file AMR-NB (8 kHz) in memoria."""
    raw = np.ascontiguousarray(samples, dtype="<f4").tobytes()
    cmd = [
        FFMPEG, "-hide_banner", "-loglevel", "error",
        "-f", "f32le", "-ar", str(sample_rate), "-ac", "1", "-i", "-",
        "-c:a", "libopencore_amrnb", "-ar", "8000", "-ac", "1", "-b:a", bitrate,
        "-f", "amr", "-",
    ]
    p = subprocess.run(cmd, input=raw, capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(f"ffmpeg pcm->amr fallito: {p.stderr.decode('utf-8', 'replace')}")
    return p.stdout


def amr_to_pcm(amr: bytes, out_rate: int = 16000) -> np.ndarray:
    """Decodifica un file AMR-NB in PCM float32 mono a `out_rate` (default 16k STT)."""
    cmd = [
        FFMPEG, "-hide_banner", "-loglevel", "error",
        "-f", "amr", "-i", "-",
        "-f", "f32le", "-ar", str(out_rate), "-ac", "1", "-",
    ]
    p = subprocess.run(cmd, input=amr, capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(f"ffmpeg amr->pcm fallito: {p.stderr.decode('utf-8', 'replace')}")
    return np.frombuffer(p.stdout, dtype="<f4").copy()


def ffmpeg_available() -> bool:
    try:
        subprocess.run([FFMPEG, "-version"], capture_output=True, check=True)
        return True
    except Exception:  # noqa: BLE001
        return False
