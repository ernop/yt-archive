# yt-archive — Agent Entry Point

Start here.

## What this is

Local YouTube archive: download a video, build a squash contact sheet of its
distinct shots, browse and play the result. Videos in tweets on X go through
the same pipeline ([docs/download.md](docs/download.md#x-tweets-settled-2026-10-25)).
Public GitHub intro: [README.md](README.md).

Sibling of [matthoom](https://github.com/ernop/matthoom). Matthoom owns watch
history and `to_archive` marks. This process owns the files and the ML venv
(torch / OpenCLIP stay out of Django).

## Direction (2026-11-10)

The archive is broadening: everything the user watches or listens to is to be
archived automatically, with exclusions added later. Other sessions are
building that intake; do not start it here until the user settles it with
them.

Considered on 2026-11-10 and not being built now:

- A music shelf (ID3 tags and cover art on the MP3s, a Listen page that plays
  one after another): deferred until the user decides it is worth having.
- Following creators so their new videos download by themselves: no automatic
  downloads yet.
- Finding a moment by describing it (CLIP vectors of every shot, transcripts
  of every spoken video): not now.
- Lighter video pages (shot images loaded as you scroll): not now.

## Docs

| Doc | What it is |
|-----|------------|
| [README.md](README.md) | Public GitHub intro: what yt-archive does, feature by feature ([its rules](#readme-settled-2026-11-15)) |
| [docs/setup.md](docs/setup.md) | New-machine install, `.venv`, the media player copy, live service |
| [docs/download.md](docs/download.md) | yt-dlp flags, cookies, JS runtime, live streams (`is_live` off-lane clip with `/api/played-stop` + cap, `is_upcoming` refused), its weekly self-update; X tweets (`x-<tweet id>`, no account unless X hides the tweet, own budgets) — settled, do not reinvent |
| [docs/framesheets.md](docs/framesheets.md) | Shot pipeline, thresholds, made on demand by default, rejected approaches |
| [docs/browsing.md](docs/browsing.md) | Download queue panel, archive status and update, Liked videos backfill, single-line list rows, order and sort, creator pages, the picker for YouTube creators and playlists (and which lists use your account) and X profiles (with your X login, via gallery-dl), the hourly YouTube and X request budgets, text contrast, the video page and player |
| [docs/bookmarklet.md](docs/bookmarklet.md) | The **+ ytarchive** bookmarklet: queue the YouTube page or tweet you're on, its key, why a pop-up |
| [docs/transcription.md](docs/transcription.md) | Explicit local Whisper jobs, the GPU gate they hold, timed transcript UI, captions, speakers |
| [docs/english.md](docs/english.md) | On-demand English translation, dual-language captions, multi-speaker Kokoro dubbing, bilingual MKV export |

Every durable note in this repo is in that list or linked from one of those
files. Do not leave decisions only in chat.

## README (settled 2026-11-15)

README.md tells a reader what yt-archive does. The owner's rules for it:

- Say what it does, feature by feature, in short plain sentences.
- Only what the code does; check each line against the code. No use cases
  the writer thought up.
- No self-praise and no words that grade it ("well", "brilliantly", "fast",
  "easy").
- No setup, commands, file layout or internals. Those live in this file and
  `docs/`; one line at the end of the README links to them.
- A change that adds, changes or removes something the user can do updates
  the README in the same commit.

## How you use it

The main path is the live service, not the CLI.

`yt-archive.service` (user unit) owns `127.0.0.1:8765`. Open
`http://127.0.0.1:8765/` — or `http://ytarchive.localhost` on boxes with
the Caddy `*.localhost` proxy. Paste one video URL or a pile of them; each
becomes a queued job. Creator homepages, handles, playlist links, and X
profile links open the `/browse` picker: sections, playlists, filters,
one-by-one review, and bulk get (see
[docs/browsing.md](docs/browsing.md#browse-youtube)). Everything this repo
asks of YouTube or X stays inside the hourly budgets in
`yt_archive/budget.py`; YouTube listings send cookies only for the user's own
Watch later, Liked videos, and private playlists, and X profiles are always
listed with the user's X login.
The **+ ytarchive** bookmarklet on that page queues the YouTube page you are
on in one click ([docs/bookmarklet.md](docs/bookmarklet.md)).
Jobs run one at a time: download, then MP3 audio (with shots made on demand),
shown live in the page's **download queue** panel. A background backfill feeder
keeps configured Liked videos lists refreshed and queues them oldest-first when
the download queue is idle, with a disk-space floor and permanent-unavailable
handling. The same page lists and searches the archive, and offers **Update N
videos** when older videos lack current work (see
[docs/browsing.md](docs/browsing.md)); each item has a player, MP3 audio,
on-demand framesheet, and optional user-triggered transcript.

```sh
systemctl --user status yt-archive.service
systemctl --user restart yt-archive.service
```

Do not start a second `./yt serve` while that unit is up. If the unit is
not installed, stop and ask. Install notes: [docs/setup.md](docs/setup.md).

Matthoom can also enqueue work:

```sh
uv run python manage.py archive_youtube <id>
uv run python manage.py archive_youtube --pending
```

## CLI

`./yt` is the only command-line entry point. It runs `-m yt_archive` with
this repo's `.venv` (see [docs/setup.md](docs/setup.md)). Do not invent a
second launcher. Use it for one-off get/shots/audio/reindex, or to run the
server when the unit is not in play.

```sh
./yt get <url-or-id>           # download + MP3 audio (shots on demand)
./yt get <url-or-id> --shots   # also build shots and framesheet
./yt shots <id>
./yt shots <id> --detail       # also split on small changes (docs/framesheets.md)
./yt audio <id>                # create MP3 audio (video already on disk)
./yt transcribe <id>           # explicit local Whisper run
./yt transcribe <id> --speakers # multi-speaker + overlap recovery (Nemotron-3 + Parakeet Ultra)
./yt english <id>              # translate + captions + Kokoro dub (--no-dub, --language, --mkv)
./yt backfill status           # show Liked videos backfill progress and pacing
./yt backfill sync-liked [--refresh] # seed/refresh Liked videos (list=LL) into backfill
./yt backfill import <file> --source-id <id> --label <label> # import CSV/JSON/text list
./yt backfill pause | resume | unavailable
./yt list
./yt reindex                   # rebuild sqlite catalog from data/
./yt serve [--host 127.0.0.1] [--port 8765]
```

## Layout

```
data/<id>/
  <title>-<id>.mkv          # original, sacred — never overwrite or transcode
  *.info.json  *.webp  archive.json
  _condensed/
    framesheet.png          # or framesheet-1.png, framesheet-2.png … (docs/framesheets.md)
    preview.jpg             # sheet 1 at 480 px wide, for the archive list
    soundtrack.mp3
    soundtrack.lrc          # lyrics a local client sent (docs/browsing.md, "Lyrics")
    grab-<title>-<time>.png # a frame saved from the player (S)
    transcript.json
    transcript.vtt
    transcript.en.json      # optional English translation (docs/english.md)
    transcript.en.vtt       # English captions
    subtitles.en.ass        # styled English subtitles covering lower-third burned-in text
    subtitles.en.srt        # plain English subtitles (+ subtitles.orig.srt)
    dub.en.m4a              # optional multi-speaker Kokoro voiceover dub
    english.mkv             # optional lossless bilingual MKV built on demand
    shots.json
    shots/0000.png …
```

Code, in `yt_archive/`:

```
cli.py                 ./yt commands
web/                   the service: server.py (routes, JSON API, media), home.py, video.py,
                       creator.py (creator pages, /browse picker), add.py (bookmarklet pop-up),
                       html.py (page frame, list rows, formatters)
static/                stylesheets and page scripts (app.css, home.js, video-page.js, …),
                       the media player copy; a page's values reach its scripts as #page-data JSON
jobs.py                download queue: download, on-demand shots, MP3 audio, lyrics, priority + gone handling
backfill.py            auto-refreshing Liked videos backfill and idle-only queue feeder
work.py                derived work queue (transcribe + english); transcribe.py runs Whisper and multitalker.py (gpu_gate.py: the GPU gate)
multitalker.py         multi-speaker diarization + overlap-preserving ASR (Nemotron-3 + Parakeet Ultra ONNX)
english.py             English translation, captions, Kokoro v1.0 dubbing, and MKV export; llm.py plain-HTTPS LLM client
download.py            yt-dlp, permanent-unavailable classification, and its weekly self-update
framesheet.py          shots and framesheets; audio.py the MP3; lyrics.py
creators.py            YouTube listings for the picker; x_profiles.py X profiles
db/                    SQLite catalog, used as one module (db.list_videos): core.py (schema,
                       connections), videos.py, transcripts.py, adds.py, jobs.py, work.py,
                       listings.py, backfill.py
paths.py               layout, ids, file names
settings.py            gitignored settings.json loader (settings.example.json; data_dir, state_dir, live_clip_max_seconds, backfill, english)
budget.py              hourly request budgets; locks.py per-video locks
```

Files are the source of truth. `data/ytarchive.sqlite` is a catalog so
list/search does not re-read every `archive.json`. `./yt reindex` rebuilds it.

`data/bookmarklet.key` is the bookmarklet's secret (see
[docs/bookmarklet.md](docs/bookmarklet.md)); it is not rebuildable from the
archive, only replaceable.

`data/yt-dlp-update.txt` records when the service last ran `yt-dlp -U` and
its answer, gating the weekly check and the 6-hour check on YouTube player
challenge failures
([docs/download.md](docs/download.md#keeping-yt-dlp-current-settled-2026-11-10)).

`settings.json` (`data_dir`, `state_dir`) or `YT_ARCHIVE_DATA` overrides the
archive paths; defaults are `./data` for both. When `state_dir` is set,
`ytarchive.sqlite`, `bookmarklet.key`, and `yt-dlp-update.txt` stay in
`state_dir` (e.g. local disk for WAL-mode SQLite) while video folders live in
`data_dir`. If a configured `data_dir` does not exist on startup, `serve` fails
visibly rather than creating an empty directory.

## Finishing a change: commit, push, restart (settled 2026-11-09)

This archive is local: one user, one machine, a service on `127.0.0.1`. A
finished change is therefore shipped without asking; the user should not have
to say "commit and push". When the work is done and verified:

1. Run the tests: `.venv/bin/python -m unittest discover -s tests`.
2. Commit only this task's changes, one commit per coherent change, and push.
   Uncommitted work from another chat that is finished (tested, documented,
   in use) gets its own commits too; work that looks half-done is left alone
   and mentioned in the report.
3. If the change touches what the service runs (`yt_archive/`), restart
   `yt-archive.service`. A restart re-queues the running job, which then
   redoes its current step, and starts a running transcript over; queued jobs
   survive. So first wait until nothing is running:
   `sqlite3 -readonly -cmd ".timeout 5000" data/ytarchive.sqlite "SELECT (SELECT count(*) FROM jobs WHERE status='running') + (SELECT count(*) FROM work_jobs WHERE status='running')"`
   prints `0`. Make the restart depend on that output (`[ "$(…)" = 0 ] &&
   systemctl …`): anything else, an error included, means wait. A busy
   queue locks the file for moments, hence the timeout. If the running job
   will take long, report the restart as pending instead of waiting. Then
   `systemctl --user restart yt-archive.service`, and check that a page showing
   the change answers (the service takes up to half a minute to come up).
   Docs-only and test-only changes need no restart. If the unit is not
   installed, stop and ask; do not guess another host or start a second copy
   on a new port.
4. Report in a line or two, for example: "Done: committed, pushed, and
   restarted. The MP3 download is now named `Artist_-_Title-<id>.mp3`. Try it
   on any video page, e.g. http://127.0.0.1:8765/v/<id>." Link the page where
   the change shows.

Before pushing, check that nothing committed names private repos, private
paths, other machines' layout, or what the user archives (test fixtures use
made-up names): this repo is public.

Stop and ask instead of shipping when:

- tests fail, or the change could not be verified;
- the work is exploratory or half-done, or the user said to hold it;
- it deletes or rewrites archive data, changes the `data/` layout, or changes
  the settled download or shot recipes;
- it sends a new kind of request to YouTube or X, or sends the user's login or
  anything about the user anywhere new.

Session commands still work on request: **pstatus** reports unpublished work
and changes nothing; **ppush** commits and pushes finished work without a
restart; **pdeploy** is ppush plus step 3.

## Rules

- Originals stay untouched. Derived work goes in `_condensed/`.
- Filenames this repo writes: `[A-Za-z0-9._-]` only (`paths.restrict_filename`).
  yt-dlp uses `--restrict-filenames`, which also keeps `%`, `+`, `=`, `@`, `~`,
  so every `/media/` link comes from `paths.media_url`, which percent-encodes
  it ([docs/download.md](docs/download.md#flags-locked)). YouTube ids
  (`[A-Za-z0-9_-]`, case-sensitive) pass through unchanged; a tweet's video is
  `x-<tweet id>` (never 11 characters, so never a YouTube id).
- X is read without the user's X account, with two exceptions the user
  approved: a tweet X hides from readers without an account is downloaded with
  the user's X login from Firefox, on the `x-account` budget
  ([docs/download.md](docs/download.md#x-tweets-settled-2026-10-25)), and an X
  profile the user browses is listed with it through gallery-dl, on the
  `x-listing` budget ([docs/browsing.md](docs/browsing.md#x-profiles-settled-2026-11-06)).
  Never send that login with any other X request without the user's explicit
  approval.
- Anything on the GPU holds matthoom's GPU gate first, with a measured claim
  ([docs/transcription.md](docs/transcription.md#the-gpu-gate),
  [docs/english.md](docs/english.md#measurements-2026-11-25)). Transcription
  (Whisper and multi-speaker ONNX) and English builds (Whisper, optional
  pyannote diarization, Kokoro v1.0 ONNX dubbing, or local Ollama) are the GPU
  work today; shots run CLIP on the processor.
- Shot and download recipes are settled. Read [docs/download.md](docs/download.md)
  and [docs/framesheets.md](docs/framesheets.md) before changing either.
  Do not reintroduce the rejected approaches.
- This repo is **public**. Do not name private repos, private paths, or
  other machines' internal layout in any committed file.
