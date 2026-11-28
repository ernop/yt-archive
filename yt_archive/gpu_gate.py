"""The GPU gate: every program on this computer holds the GPU through the
standalone gpu-gate (`mybrowser/utilities/gpu-gate/gpu.py`) before it loads
anything there, so none runs out of GPU memory beside another
(docs/transcription.md#the-gpu-gate)."""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

# Whisper large-v3 in float16 had at most 4.4 GB on the GPU on 6 minutes of speech and 5.3 GB
# on 78, read every 5 s by `gpu run` (2026-11-10): longer audio reaches a little higher. The
# other models are smaller.
WHISPER_GB = 7.0
# The same runs: 13.7 and 11.4 times as fast as the audio plays (the second beside a busy
# processor), after a 4 to 5 s load.
WHISPER_SPEED = 10

# Nemotron-3-Diarization (~0.8 GB) followed sequentially by Multitalker Parakeet Ultra
# (encoder on CUDA, decoder_joint on CPU): measured 3.3 GB on 2 minutes and 4.3 GB on
# 115 minutes of dense two-speaker audio (2026-11-25, 26.6x RT end-to-end).
MULTITALKER_GB = 5.5
MULTITALKER_SPEED = 20

# pyannote/speaker-diarization-community-1 peaked at 2.3 GB on 63 minutes of speech
# (2026-11-24) and 12.3 GB on 2 hours in matthoom's measurements; 13 GB covers long videos.
DIARIZE_GB = 13.0

# Kokoro v1.0 ONNX on CUDA peaked at 1.3 GB on 50 segments via `gpu run` (2026-11-25,
# 11.8x realtime); 2.5 GB keeps 1.2 GB margin.
KOKORO_GB = 2.5

# Ollama fits as many layers as free memory allows, so it holds the GPU alone.
OLLAMA_LEAST_GB = 12.0

# A transcript or English build clicked for on the video page is waited on; CLI runs are backfill.
CLICKED = {"who": "ytarchive transcripts", "lane": "now"}
BY_HAND = {"who": "ytarchive transcribe, run by hand", "lane": "backfill"}
ENGLISH_CLICKED = {"who": "ytarchive english", "lane": "now"}
ENGLISH_BY_HAND = {"who": "ytarchive english, run by hand", "lane": "backfill"}


def gate_path() -> Path:
    configured = os.environ.get("YT_ARCHIVE_GPU_GATE")
    if configured:
        return Path(configured).expanduser()
    return Path(__file__).resolve().parents[2] / "mybrowser" / "utilities" / "gpu-gate" / "gpu.py"


def load():
    """The gate's module, or None on a computer without it."""
    path = gate_path()
    if not path.is_file():
        return None
    loaded = sys.modules.get("gpu")
    if loaded is not None and getattr(loaded, "__file__", "") == str(path):
        return loaded
    spec = importlib.util.spec_from_file_location("gpu", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["gpu"] = module  # its dataclasses look the module up while it loads
    spec.loader.exec_module(module)
    return module


def whisper_minutes(seconds: float) -> float:
    """How long a Whisper hold says it lasts, for audio of this many seconds."""
    return round(5 + float(seconds or 0) / 60 / WHISPER_SPEED, 1)


def multitalker_minutes(seconds: float) -> float:
    """How long a multi-speaker ONNX hold says it lasts, for audio of this many seconds."""
    return round(3 + float(seconds or 0) / 60 / MULTITALKER_SPEED, 1)
