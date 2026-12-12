# Download (yt-dlp)

Parent: [AGENTS.md](../AGENTS.md). Settled 2026-08. Do not reinvent.

Code: `yt_archive/download.py`.

Tweets on X take the same recipe except where
[X tweets](#x-tweets-settled-2026-10-25) says otherwise.

## Flags (locked)

- **Highest resolution, any codec:**
  `-f bv+ba/b/bv -S res,fps,hdr,vcodec:av01:vp9.2:vp9:h264`
  (best video-only + best audio-only, merged without re-encode, falling back
  to combined `b` for live/progressive-only streams or `bv` for silent videos).
  Preferring `bv+ba` over `bv*+ba` avoids YouTube's progressive format `18`
  when resolution ties at 240p–360p (format `18` can be truncated server-side
  or carry a non-default auto-dub audio track while DASH `bv+ba` delivers the
  full video with the original default-language audio). Do not prefer mp4 —
  that can pick 1080p AVC over 4K VP9/AV1.
- **Firefox cookies required** (as of 2026-08-14). Anonymous downloads via
  the android_vr client get HTTP 403 after ~10 MB (URL invalidated
  server-side; `--http-chunk-size` does not help). web/ios/tv refuse
  without a PO token. Authenticated requests have no cutoff. One exception:
  if yt-dlp reports that the cookie-backed YouTube player offered only DRM
  streams (either `ERROR: ... This video is DRM protected`, or
  `WARNING: This video is drm protected and only images are available for
  download` followed by `Requested format is not available`), retry once
  without cookies. YouTube can offer an ordinary downloadable video and audio
  pair to its anonymous client for the same title. A warning that only *some*
  formats are DRM-protected does not trigger the retry. If the cookieless
  retry also fails, the surfaced error keeps the DRM cause alongside the
  cookieless error. Both attempts count against the download budget.
- **JS runtime required** or yt-dlp reports "This video is not available".
  Deno is yt-dlp's default (sandboxed). Node also works.
- `--restrict-filenames` — ASCII names without spaces or shell characters.
  It still keeps `%`, `+`, `=`, `@` and `~` from titles
  (`Someone_-_90%_-_...-<id>.mp4`), so every link to a file is built by
  `paths.media_url`, which percent-encodes the name (2026-10-31): a bare `%`
  in a link makes the Caddy `*.localhost` proxy answer 400 Bad Request, and the
  player then says it cannot play the file. YouTube ids (`[A-Za-z0-9_-]`,
  case-sensitive) pass through unchanged.
- Output: `data/<id>/%(title)s-%(id)s.%(ext)s` so one video is one folder.

Use the official standalone `yt-dlp` on `PATH` (`~/.local/bin/yt-dlp`,
self-updates with `yt-dlp -U`). Distro packages lag.

## Progress and config (settled 2026-10-14)

- `--ignore-config` — a user-level yt-dlp config cannot change the locked
  recipe above.
- `--progress --newline --progress-delta 1 --progress-template
  "download:ytarchive-progress …"` — one machine-readable line per second
  (status, bytes done, total or estimate, speed, ETA, vcodec).
  `download.parse_progress()` turns it into the queue panel's fraction and
  message (`downloading video · 58.0 MB of 129.9 MB · 4.2 MB/s · 0:20 left`).
  Those lines are not written to the job log; everything else yt-dlp prints is.
- `archive.json` also keeps the downloaded format's `width`, `height`, `fps`,
  `vcodec`, `acodec` for the video page.
- yt-dlp's unmerged single-format files (`<title>-<id>.f399.mp4`) are never
  taken for the finished video, so a job that stopped mid-merge downloads again.
- **Transient network, DNS, and CDN drops (2026-11-27, expanded 2026-12-11):**
  - `--retry-sleep http:exp=1:16 --retry-sleep fragment:exp=1:16` backs off
    yt-dlp's internal HTTP/fragment retries (1, 2, 4, 8, 16 s …) instead of
    exhausting all 10 retries in milliseconds during a brief router or CDN blip.
  - `_run_yt_dlp` reads raw bytes (no universal-newline splitting on `\r`) and
    collapses embedded `\r` so yt-dlp's `ERROR: \r[download] Got error: ...`
    stays on one line for error detection and logs.
  - When yt-dlp still fails with a local name-resolution or routing error
    (`Failed to resolve`, `Temporary failure in name resolution`, `Name or
    service not known`, `Network is unreachable`, `No route to host`),
    `start_download` waits up to 2 minutes (`NETWORK_RECOVERY_WAIT_SECONDS`,
    polling DNS every 5 seconds) for the target host (`www.youtube.com` or
    `x.com`) to resolve again before retrying once. This holds the single
    download worker during a brief router or DNS blip so it does not burn
    through every queued video in a few seconds each.
  - When yt-dlp fails with a mid-download CDN/HTTP transport error (`Connection
    refused`, `Connection reset by peer`, `RemoteDisconnected`, read/connect
    timeouts, `IncompleteRead` / `N bytes read, M more expected`, TLS EOF,
    `HTTP Error 5xx`, or `Unable to download video data`), `start_download`
    pauses briefly (`TRANSPORT_RETRY_DELAY_SECONDS`, or waits for DNS if the
    host is unreachable) and retries once so yt-dlp obtains a fresh signed
    stream URL and resumes any existing `.part` file. Both attempts count
    against the download budget.

## Hourly budget (settled 2026-10-20)

Each download that runs yt-dlp first takes one unit of the 150-an-hour
download budget (half of YouTube's guest limit, see
[browsing.md](browsing.md#youtube-request-budget)); with none left it waits and
the queue row says until when. A video already on disk costs nothing. Listing
creators and playlists has its own budget and sends the cookies only for the
user's own Watch later, Liked videos, and private playlists
([browsing.md](browsing.md#listing-is-read-only-the-account-only-for-the-users-own-lists)).

## Live streams (settled 2026-11-20)

An active live stream (`live_status == "is_live"`, no fixed duration) would
otherwise record forever and hold the one-at-a-time download lane behind it.
yt-dlp reports `before_dl:ytarchive-live %(live_status)s %(is_live)s` before
writing media, so each stream kind takes its own branch without an extra
metadata request:

- **Active live stream (`is_live`)**: records from when the job starts (never
  `--live-from-start`) off the main download lane, so queued normal videos keep
  running while the clip records. The normal hourly YouTube download budget is
  still charged once when yt-dlp starts.
- **Stopping a live recording**: ends cleanly by sending `SIGINT` to yt-dlp
  (never kill ffmpeg directly — yt-dlp stops ffmpeg, finishes the container,
  renames `.part`, and exits 0):
  - **Stop signal** (`POST /api/played-stop {"video_id": "<id>"}`): sent by a
    local player watcher when the user stops hearing the stream (immediately on
    tab close or switch, or after a pause timeout on the watcher side). If the
    stop arrives while the live stream is still queued, the job ends without
    recording; normal videos ignore it.
  - **Cap**: if no stop signal arrives (watcher not running, pasted URL,
    bookmarklet), recording stops after `live_clip_max_seconds` from the
    gitignored `settings.json` (template: `settings.example.json`, default
    `3600` seconds / 60 minutes). Malformed settings fail fast at startup.
  - **Stream ended**: if the broadcast finishes on its own first, the recording
    ends normally.
- **Normal post-processing**: once recording ends, `archive.json` records
  `live_clip` (`started_at`, `ended_at`, `stopped_by`: `"stop signal"`,
  `"cap"`, or `"stream ended"`) and probes duration with `ffprobe` when
  `info.json` had `duration: null`. The job re-enters the queue with
  `download="done"` so framesheet shots (for clips up to 30 minutes) and MP3
  audio still run one at a time on the main worker. The video page shows the
  recorded time range and stop reason in its facts bar; everywhere else it is
  an ordinary archived video.
- **Upcoming streams (`is_upcoming`)**: fail immediately with a message
  containing `"stream has not started"` instead of waiting.
- **Finished streams (`was_live`, `post_live`)**: have a fixed duration and
  take the normal download path unchanged.

## Keeping yt-dlp current (settled 2026-11-10)

YouTube changes often and an old yt-dlp stops downloading (an outdated copy
also prints "To suppress this warning, add --no-update" on every run). The
service runs `yt-dlp -U` itself, at most once a week in the background
(`download.keep_yt_dlp_current`, checked hourly by a thread of its own):

- `data/yt-dlp-update.txt` records when it last asked and yt-dlp's answer;
  it is written before asking, so restarts and failures never ask twice in
  the cooldown window. When downloads are healthy, that is one question to
  GitHub's release list a week, plus the download when there is a new release.
- **Reactive update on YouTube player breakage (2026-11-24):** if a YouTube
  download fails with a JS challenge warning (`n challenge solving failed` or
  `Signature solving failed`) or an extractor `ERROR:` asking to check
  `yt-dlp -U` (excluding DRM and upcoming-stream errors),
  `download.update_yt_dlp_after_failure` runs `yt-dlp -U` on demand when
  `data/yt-dlp-update.txt` is at least 6 hours old (`YT_DLP_FAILURE_UPDATE_HOURS`).
  Only if `yt-dlp` actually upgrades (`Updated yt-dlp to …` with exit 0) does
  the download retry once (both attempts count against the download budget).
  When a challenge-solving warning precedes a failure, `_yt_dlp_failure`
  puts the JS challenge failure at the front of the queue error so a broken
  player solver is not masked as `Requested format is not available`.
- It never replaces yt-dlp under a running yt-dlp (a download, live clip, or
  creator listing): the zipapp reads its own modules from its file as it runs.
  A scheduled update that falls during one waits for the next hour, a reactive
  one skips updating without writing the stamp, and no yt-dlp starts while it
  updates (`yt_dlp_bin` waits).
- Only the standalone zipapp can update itself; a copy installed with pip
  answers that pip must update it, and that answer is what the file records.

## X tweets (settled 2026-10-25)

A video in a tweet goes through the same pipeline as a YouTube video (download,
shots, MP3, transcript on request). Paste the tweet's link (`x.com` or
`twitter.com`, any `/status/<id>` form) into the home page, click the
bookmarklet on the tweet, or run `./yt get <tweet link>`.

- **Archive id `x-<tweet id>`**, folder `data/x-<tweet id>/`. Tweet ids of 10
  to 19 digits are accepted (every tweet that can carry a video has 18 or
  more), so an archive id is never 11 characters and never taken for a YouTube
  id. Some YouTube ids start with `x-` too; they stay YouTube ids.
- **No account, unless X hides the tweet** (the login retry approved by the
  user 2026-11-06). Every tweet is first read without the user's X login: no
  cookies (`SITE_ARGS` in `download.py`), since cookies make a download a
  request made as the user. X hides some tweets from readers without an
  account (adult content, protected accounts), and yt-dlp then fails one of two
  ways: with a login hint ("NSFW tweet requires authentication … account
  credentials"), or, when X sends a bare `{"__typename":"TweetTombstone"}` with
  no reason in place of the tweet (both its API and its embed endpoint
  `cdn.syndication.twimg.com` did, 2026-11-06), with "No video could be found in
  this tweet", the same words as for a tweet without a video. Either failure
  asks X once more with the user's X login from Firefox
  (`--cookies-from-browser firefox`, the login the user browses x.com with), on
  its own budget (below); the job log says so. A tweet that really has no video
  therefore costs one request as the user too. If the signed-in try fails the
  same way, the job says X refused the tweet, or sent no video, even with the
  login, and to check that Firefox is signed in to x.com. A tweet found hidden
  this way, and one an X profile listing found marked sensitive
  ([browsing.md](browsing.md#x-profiles-settled-2026-11-06)), is noted in
  `x_hidden_tweets`; its downloads from then on go straight to the login,
  skipping the try X would refuse. Besides these downloads, only listing an X
  profile carries the login (approved by the user 2026-11-06); widening that
  needs the user's explicit approval.
- **Only X's extractors** (`--use-extractors twitter.*`). For a tweet with no
  video of its own, yt-dlp follows the tweet's first link; restricted, the job
  fails with "This tweet has no video of its own; it links to <url>" instead of
  fetching from YouTube or another site outside that site's budget.
- **First video only** (`--playlist-items 1`, `--no-write-playlist-metafiles`),
  so one folder holds one video. A tweet with several videos keeps its first. A
  quoted tweet's video counts when the tweet has none of its own.
- **Same format recipe.** X offers HLS video-only streams with separate audio,
  and progressive MP4s labelled `http-256`, `http-832`, `http-2176`. The labels
  are tiers, not bitrates: on 2026-10-25 a 716×538 `http-2176` MP4 was
  6,359,453 bytes and the merged `hls-628` + 128k audio 6,356,661 bytes, the
  same encode. The locked `-f` / `-S` pick the HLS pair at the top resolution.
- **File name** `<title>-<media id>.mp4`, the title being `<display name> -
  <tweet text>` as yt-dlp shortens it (ending in `...`): yt-dlp's `id` for a
  tweet's video is the media id; the tweet id is its `display_id`. Non-ASCII
  text drops out under `--restrict-filenames` and ASCII pieces such as `90%`
  stay, so a Chinese tweet can become `Someone_-_90%_-_...-<media id>.mp4`.
- **Metadata.** `archive.json` takes the title (`<display name> - <tweet
  text>`), `channel` (the display name), duration, upload date, size, and codec
  from the info JSON, and `url` is the tweet. `channel_id` stays empty: creator
  pages link a channel id to YouTube, and an X user id is not one, so the
  creator link groups tweets by display name. The video page links to the tweet
  on X.
- **Budget: 60 tweet downloads an hour** (`x-download` in `yt_archive/budget.py`),
  counted like the YouTube budgets
  ([browsing.md](browsing.md#youtube-request-budget)). X publishes no limit for
  reading without an account; each tweet costs yt-dlp two X API requests (a
  guest token, then the tweet), and the video itself comes from X's CDN. A tweet
  already on disk costs nothing.
- **Budget: 30 signed-in tweet downloads an hour** (`x-account`), for every
  try with the user's X login: one X API request made as the user (no guest
  token), far below what the account sends while the user scrolls X.
  The queue row waits with "this hour's X account budget of 30 downloads is
  used up".
