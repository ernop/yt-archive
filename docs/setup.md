# Setup

Parent: [AGENTS.md](../AGENTS.md).

## Tools on PATH

- `yt-dlp` — official standalone binary (`yt-dlp -U` to self-update). Distro
  copies are usually stale.
- `ffmpeg` — shot keyframes and `_condensed/soundtrack.mp3` (libmp3lame, VBR `-q:a 0`)
- A JS runtime yt-dlp can use (Deno is the default; Node also works)
- `gallery-dl` — lists X profiles for the picker
  ([browsing.md](browsing.md#x-profiles-settled-2026-11-06)), as its own `uv`
  tool: `uv tool install gallery-dl`, and `uv tool upgrade gallery-dl` when X
  changes and listing breaks.
- Firefox — cookie source for YouTube downloads, and the X login for X
  profiles and tweets X hides from signed-out readers

## Python venv (this repo)

`./yt` runs `.venv/bin/python` in this directory and nothing else. If that
file is missing, it exits and names this page.

Build or repair this repo's standalone `.venv` from the pinned manifest
(`requirements.txt`, requires `uv` on `PATH`):

```sh
cd <this-repo>
scripts/setup-venv.sh          # GPU machine (CUDA 12 wheels + onnxruntime-gpu==1.24.4)
scripts/setup-venv.sh --cpu-only
```

`scripts/setup-venv.sh` installs CPU-only PyTorch first (`torch==2.13.0+cpu`,
`torchvision==0.28.0+cpu`), then `requirements.txt`, then removes the CPU
`onnxruntime` package that `faster-whisper` and `kokoro-onnx` pull transitively
so `onnxruntime-gpu==1.24.4` stays active, and verifies imports and
`CUDAExecutionProvider` at the end.

CPU torch is the intended install: 2 fps CLIP sampling is the slow step
and is already fast enough for typical clips (a 5–6 min video is a few
hundred samples). CUDA torch is the upgrade if hour-long videos become
routine.

`faster-whisper` uses CTranslate2 independently of the CPU-only PyTorch used
by framesheets, and multi-speaker transcription and Kokoro v1.0 voiceover
dubbing share ONNX Runtime (`onnxruntime-gpu==1.24.4`, pinned to match the
CUDA 12 NVIDIA wheels shared with `faster-whisper`; newer `onnxruntime-gpu`
builds expect CUDA 13). The NVIDIA wheels make CUDA 12 math libraries
available without a machine-wide toolkit install. Whisper selects CUDA float16
when the local GPU is available and falls back to CPU int8; multi-speaker mode
runs Nemotron-3-Diarization and Multitalker Parakeet Ultra on CUDA (or CPU on
machines without a GPU). Models download to the Hugging Face cache on the
first explicit transcription; transcription is never automatic. See
[transcription.md](transcription.md).

`.venv/` is gitignored and owned by this repo (do not symlink it into another
project's venv, or package pins such as `onnxruntime-gpu==1.24.4` will collide).

For optional English voiceover dubbing ([english.md](english.md)), place
`kokoro-v1.0.onnx` and `voices-v1.0.bin` in `~/.cache/kokoro-onnx/` (or set
`english.kokoro_model_dir` in gitignored `settings.json`), and configure the
translation provider in `settings.json` based on `settings.example.json`.

## Media player

Video pages play the video and MP3 audio in the shared media player library,
which lives in its own repo. This repo keeps a copy of it in
`yt_archive/static/media-player/`, served at `/static/media-player/`; nothing
is loaded from another checkout (owner, 2026-10-11: no dependency on a
checkout sitting next to this one; until then the service served
`../media-player`). Never edit the copy. To take a library change, run the
library's `copy-into.sh yt_archive/static/media-player` from this repo, which
also rewrites `media-player.sha256`, then the tests: `tests/test_player.py`
fails on a copy that differs from those checksums and checks the page wiring.

## Storage paths

By default media and local state live together under `./data`. To keep media
files on external or network storage while keeping the WAL-mode SQLite catalog
(`ytarchive.sqlite`), `bookmarklet.key`, and `yt-dlp-update.txt` on local disk,
set `data_dir` and `state_dir` in gitignored `settings.json` (see
`settings.example.json`). If `data_dir` is configured and missing at startup,
`./yt serve` exits with an error instead of creating an empty directory.

## Live service

`./yt serve` binds `127.0.0.1:8765`. On this fleet the user unit
`yt-archive.service` is the sole owner of that port; dashboard Start/Stop
go through `systemctl --user`. ExecStart is this repo's
`.venv/bin/python -m yt_archive serve --host 127.0.0.1 --port 8765`.
