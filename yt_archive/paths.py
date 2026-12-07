"""Archive layout. One directory per video (YouTube id, or x-<tweet id>); originals stay untouched."""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import tempfile
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
# Search anywhere in pasted text. Covers watch/shorts/embed/live/v, youtu.be,
# music./m./www., youtube-nocookie, extra query junk (&t= &list= &si=).
_ID = r"([A-Za-z0-9_-]{11})"
URL_ID_RES = [
    re.compile(rf"youtu\.be/{_ID}"),
    re.compile(rf"youtube(?:-nocookie)?\.com/watch\?(?:[^#]*&)?v={_ID}"),
    re.compile(rf"youtube(?:-nocookie)?\.com/(?:shorts|embed|live|v)/(?!videoseries\b){_ID}"),
    VIDEO_ID_RE,
]
# A tweet's video is archived as "x-<tweet id>" (docs/download.md, "X tweets"). Ten digits or
# more, so an archive id is never 11 characters and never taken for a YouTube id.
TWEET_ID_RE = re.compile(r"^x-\d{10,19}$")
TWEET_URL_RE = re.compile(
    r"(?:^|[/.])(?:x|twitter)\.com/(?:(?:i/web|[A-Za-z0-9_]+)/status|statuses)/(\d{10,19})(?!\d)",
    re.IGNORECASE,
)

VIDEO_EXTS = (".mkv", ".mp4", ".webm", ".mov")
# yt-dlp's single-format pieces ("<title>-<id>.f399.mp4") before it merges them.
FORMAT_PART_RE = re.compile(r"\.f\d+(-\d+)?\.[A-Za-z0-9]+$")
THUMB_EXTS = (".webp", ".jpg", ".jpeg", ".png")

# What a video still needs before it matches the current pipeline, in the order a job does it.
NEEDS = {
    "shots": "no framesheet",
    "reshoot": "old shot detection",
    "resplit": "framesheet to split",
    "preview": "no list thumbnail",
    "audio": "no MP3 audio",
}

# Shots and framesheets are made on demand rather than during default downloads (docs/framesheets.md).
SHOTS_ON_DEMAND = True


def skips_default_shots(duration=None) -> bool:
    """Whether default downloads skip shot/framesheet generation (all videos: made on demand)."""
    return SHOTS_ON_DEMAND


def default_data_dir(settings_path: Path | None = None) -> Path:
    env = os.environ.get("YT_ARCHIVE_DATA")
    if env:
        return Path(env).expanduser()
    from .settings import load_settings

    configured = load_settings(settings_path)["data_dir"]
    if configured:
        return Path(configured).expanduser()
    return Path(__file__).resolve().parent.parent / "data"


def state_dir_for(data_dir: Path, settings_path: Path | None = None) -> Path:
    """Local state directory (SQLite catalog, bookmarklet key, update stamp).

    Uses settings.json `state_dir` when `data_dir` matches the configured archive
    root so WAL-mode SQLite stays on local storage while media lives elsewhere.
    Explicit alternate roots (e.g. tests or `--data`) keep state inside themselves.
    """
    from .settings import load_settings

    configured = load_settings(settings_path)["state_dir"]
    if configured and Path(data_dir).resolve() == default_data_dir(settings_path).resolve():
        return Path(configured).expanduser()
    return Path(data_dir)


def parse_video_id(url_or_id: str) -> str:
    text = (url_or_id or "").strip()
    if not text:
        raise ValueError("empty url")
    for pat in URL_ID_RES:
        match = pat.search(text)
        if match:
            return match.group(1) if match.lastindex else match.group(0)
    tweet = TWEET_URL_RE.search(text)
    if tweet:
        return "x-" + tweet.group(1)
    if TWEET_ID_RE.fullmatch(text):
        return text
    raise ValueError(f"Not a YouTube or X (tweet) url, or an archive id: {url_or_id!r}")


def is_tweet(video_id: str) -> bool:
    return bool(TWEET_ID_RE.fullmatch(video_id))


def site_name(video_id: str) -> str:
    return "X" if is_tweet(video_id) else "YouTube"


def watch_url(video_id: str) -> str:
    if is_tweet(video_id):
        return f"https://x.com/i/status/{video_id.removeprefix('x-')}"
    return f"https://www.youtube.com/watch?v={video_id}"


def video_dir(data_dir: Path, video_id: str) -> Path:
    return data_dir / video_id


def folder_disk_bytes(data_dir: Path, video_id: str) -> int:
    """Disk space the video's folder takes (allocated blocks, as du counts), every file in it."""
    total = 0
    for root, _, files in os.walk(video_dir(data_dir, video_id)):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_blocks * 512
            except OSError:
                pass
    return total


def condensed_dir(data_dir: Path, video_id: str) -> Path:
    return video_dir(data_dir, video_id) / "_condensed"


def shots_dir(data_dir: Path, video_id: str) -> Path:
    return condensed_dir(data_dir, video_id) / "shots"


def framesheet_paths(data_dir: Path, video_id: str) -> list[Path]:
    """Existing sheets, in order. Single framesheet.png, or the
    framesheet-N.png parts written when >MAX_SHEET_TILES shots split."""
    cond = condensed_dir(data_dir, video_id)
    sheets = []
    single = cond / "framesheet.png"
    if single.is_file():
        sheets.append((0, single))
    for p in cond.glob("framesheet-*.png"):
        num = p.stem.removeprefix("framesheet-")
        if num.isdigit():
            sheets.append((int(num), p))
    return [p for _, p in sorted(sheets)]


def all_labeled_path(data_dir: Path, video_id: str) -> Path:
    return condensed_dir(data_dir, video_id) / "shots_all_labeled.png"


def soundtrack_path(data_dir: Path, video_id: str) -> Path:
    return condensed_dir(data_dir, video_id) / "soundtrack.mp3"


def lyrics_path(data_dir: Path, video_id: str) -> Path:
    """Beside soundtrack.mp3 under the same name, where music players look for an LRC."""
    return condensed_dir(data_dir, video_id) / "soundtrack.lrc"


def preview_path(data_dir: Path, video_id: str) -> Path:
    """Small JPEG of the first framesheet, for list rows."""
    return condensed_dir(data_dir, video_id) / "preview.jpg"


def youtube_thumb_path(data_dir: Path, video_id: str) -> Path | None:
    """The thumbnail yt-dlp saved beside the original (--write-thumbnail)."""
    folder = video_dir(data_dir, video_id)
    if not folder.is_dir():
        return None
    for p in sorted(folder.iterdir()):
        if p.is_file() and p.suffix.lower() in THUMB_EXTS:
            return p
    return None


def preview_is_fresh(data_dir: Path, video_id: str) -> bool:
    preview = preview_path(data_dir, video_id)
    sheets = framesheet_paths(data_dir, video_id)
    if not preview.is_file() or not sheets:
        return False
    return preview.stat().st_mtime_ns >= sheets[0].stat().st_mtime_ns


def card_thumb_path(data_dir: Path, video_id: str) -> Path | None:
    """Never a full framesheet: those run to hundreds of MB."""
    if preview_is_fresh(data_dir, video_id):
        return preview_path(data_dir, video_id)
    return youtube_thumb_path(data_dir, video_id)


def shots_are_current(shots: dict) -> bool:
    """shots.json written by the settled 2 fps CLIP last-kept method (docs/framesheets.md)."""
    return shots.get("compare") == "last-kept" and shots.get("sample") == "change"


def read_shots_json(data_dir: Path, video_id: str) -> dict:
    path = shots_json_path(data_dir, video_id)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def archive_needs(data_dir: Path, video_id: str, archive: dict | None = None) -> list[str]:
    """Keys of NEEDS that a plain job for this video would do. Empty when up to date."""
    if find_video_file(data_dir, video_id) is None:
        return []
    from .framesheet import _sheet_chunk_sizes

    if archive is None:
        try:
            archive = json.loads(archive_json_path(data_dir, video_id).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            archive = {}

    needs = []
    sheets = framesheet_paths(data_dir, video_id)
    shots = read_shots_json(data_dir, video_id)
    if not sheets or not shots:
        if not skips_default_shots(archive.get("duration")):
            needs.append("shots")
    elif not shots_are_current(shots):
        needs.append("reshoot")
    elif len(sheets) != len(_sheet_chunk_sizes(int(shots.get("shots_kept") or 0))) or not all(
        png_is_complete(sheet) for sheet in sheets
    ):
        needs.append("resplit")
    elif not preview_is_fresh(data_dir, video_id):
        needs.append("preview")
    if not soundtrack_path(data_dir, video_id).is_file() and archive.get("audio_stream") is not False:
        needs.append("audio")
    return needs


def transcript_json_path(data_dir: Path, video_id: str) -> Path:
    return condensed_dir(data_dir, video_id) / "transcript.json"


def transcript_vtt_path(data_dir: Path, video_id: str) -> Path:
    return condensed_dir(data_dir, video_id) / "transcript.vtt"


def transcript_is_complete(data_dir: Path, video_id: str) -> bool:
    json_path = transcript_json_path(data_dir, video_id)
    vtt_path = transcript_vtt_path(data_dir, video_id)
    if not json_path.is_file() or not vtt_path.is_file():
        return False
    try:
        artifact = json.loads(json_path.read_text(encoding="utf-8"))
        expected = artifact.get("vtt_sha256") or ""
        actual = hashlib.sha256(vtt_path.read_bytes()).hexdigest()
        return bool(expected) and actual == expected
    except (OSError, json.JSONDecodeError):
        return False


def english_transcript_json_path(data_dir: Path, video_id: str) -> Path:
    return condensed_dir(data_dir, video_id) / "transcript.en.json"


def english_transcript_vtt_path(data_dir: Path, video_id: str) -> Path:
    return condensed_dir(data_dir, video_id) / "transcript.en.vtt"


def english_ass_path(data_dir: Path, video_id: str) -> Path:
    return condensed_dir(data_dir, video_id) / "subtitles.en.ass"


def english_srt_path(data_dir: Path, video_id: str) -> Path:
    return condensed_dir(data_dir, video_id) / "subtitles.en.srt"


def orig_srt_path(data_dir: Path, video_id: str) -> Path:
    return condensed_dir(data_dir, video_id) / "subtitles.orig.srt"


def english_dub_path(data_dir: Path, video_id: str) -> Path:
    return condensed_dir(data_dir, video_id) / "dub.en.m4a"


def english_mkv_path(data_dir: Path, video_id: str) -> Path:
    return condensed_dir(data_dir, video_id) / "english.mkv"


def english_is_complete(data_dir: Path, video_id: str) -> bool:
    json_path = english_transcript_json_path(data_dir, video_id)
    vtt_path = english_transcript_vtt_path(data_dir, video_id)
    if not json_path.is_file() or not vtt_path.is_file():
        return False
    try:
        artifact = json.loads(json_path.read_text(encoding="utf-8"))
        expected = artifact.get("vtt_sha256") or ""
        actual = hashlib.sha256(vtt_path.read_bytes()).hexdigest()
        return bool(expected) and actual == expected
    except (OSError, json.JSONDecodeError):
        return False


def english_has_dub(data_dir: Path, video_id: str) -> bool:
    dub = english_dub_path(data_dir, video_id)
    try:
        return dub.is_file() and dub.stat().st_size > 0
    except OSError:
        return False


def english_mkv_filename(video_id: str, title: str = "", channel: str = "") -> str:
    stem = mp3_filename(video_id, title, channel).removesuffix(".mp3")
    return f"{stem}-en.mkv"


def restrict_filename(text: str, *, fallback: str = "untitled", max_len: int = 80) -> str:
    """Keep a title fragment in [A-Za-z0-9._-]; stricter than --restrict-filenames."""
    text = unicodedata.normalize("NFKD", text or "")
    text = text.encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^A-Za-z0-9._-]+", "_", text)
    text = re.sub(r"_+", "_", text).strip("._")
    if not text:
        text = fallback
    if len(text) > max_len:
        text = text[:max_len].rstrip("._-") or fallback
    return text


PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def png_is_complete(path: Path) -> bool:
    """A PNG file ends with its IEND chunk; one cut short by a stopped write does not."""
    try:
        with path.open("rb") as handle:
            head = handle.read(8)
            handle.seek(-12, os.SEEK_END)
            tail = handle.read(12)
    except OSError:
        return False
    return head == PNG_MAGIC and tail[4:8] == b"IEND"


def is_complete_png(raw: bytes) -> bool:
    return len(raw) >= 20 and raw.startswith(PNG_MAGIC) and raw[-8:-4] == b"IEND"


def grab_filename(t: float, title: str = "") -> str:
    ms = max(0, int(round(float(t) * 1000)))
    hours, rem = divmod(ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1000)
    # No extra dots: `39.953s.png` makes `.953s` look like the extension.
    stamp = f"{hours:02d}h{minutes:02d}m{seconds:02d}s{millis:03d}"
    label = restrict_filename(title).replace(".", "_")
    return f"grab-{label}-{stamp}.png"


def mp3_filename(video_id: str, title: str = "", channel: str = "") -> str:
    """What "download MP3 audio" saves as: <artist>_-_<title>-<id>.mp3. The channel is the
    artist unless the title already names one ("Artist - Song", or a tweet's "Name - text")."""
    title = (title or "").strip()
    artist = re.sub(r"\s+-\s+Topic$", "", (channel or "").strip())
    if " - " in title or artist.casefold() in title.casefold():
        artist = ""
    parts = [restrict_filename(text, fallback="", max_len=120).strip("._-") for text in (artist, title)]
    label = "_-_".join(p for p in parts if p)[:120].rstrip("._-")
    return f"{label}-{video_id}.mp3" if label else f"{video_id}.mp3"


def unique_grab_path(folder: Path, t: float, title: str = "") -> Path:
    dest = folder / grab_filename(t, title)
    if not dest.exists():
        return dest
    stem = dest.stem
    n = 2
    while True:
        cand = folder / f"{stem}-{n}.png"
        if not cand.exists():
            return cand
        n += 1


def write_grab_png(folder: Path, t: float, title: str, raw: bytes) -> Path:
    """Write a complete PNG under an exclusive name. Temp + link, never a half file."""
    if not is_complete_png(raw):
        raise ValueError("not a complete png")
    folder.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".grab-", suffix=".part", dir=folder)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        stem = grab_filename(t, title).removesuffix(".png")
        n = 1
        while True:
            dest = folder / f"{stem}.png" if n == 1 else folder / f"{stem}-{n}.png"
            try:
                os.link(tmp, dest)
            except FileExistsError:
                n += 1
                continue
            return dest
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass


def bookmarklet_key(data_dir: Path) -> str:
    """The secret the bookmarklet carries (docs/bookmarklet.md). Created once, mode 0600."""
    state_dir = state_dir_for(data_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_dir / "bookmarklet.key"
    if not path.is_file():
        fd, tmp = tempfile.mkstemp(prefix=".bookmarklet-", suffix=".part", dir=state_dir)
        try:
            with os.fdopen(fd, "w", encoding="ascii") as fh:
                fh.write(secrets.token_urlsafe(24) + "\n")
            try:
                os.link(tmp, path)
            except FileExistsError:
                pass
        finally:
            os.unlink(tmp)
    return path.read_text(encoding="ascii").strip()


def file_cache_key(path: Path) -> str:
    """URL cache key: changes iff the file's bytes could have changed."""
    st = path.stat()
    return f"{st.st_mtime_ns:x}-{st.st_size:x}"


def media_url(data_dir: Path, path: Path) -> str:
    """Durable media URL. Same key ⇒ same bytes (see Cache-Control immutable).
    Percent-encoded: yt-dlp's file names can hold % + = @ ~ (docs/download.md)."""
    rel = path.resolve().relative_to(Path(data_dir).resolve()).as_posix()
    return f"/media/{quote(rel)}?v={file_cache_key(path)}"


def shots_json_path(data_dir: Path, video_id: str) -> Path:
    return condensed_dir(data_dir, video_id) / "shots.json"


def archive_json_path(data_dir: Path, video_id: str) -> Path:
    return video_dir(data_dir, video_id) / "archive.json"


def find_video_file(data_dir: Path, video_id: str) -> Path | None:
    folder = video_dir(data_dir, video_id)
    if not folder.is_dir():
        return None
    matches = [
        p for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() in VIDEO_EXTS and not FORMAT_PART_RE.search(p.name)
    ]
    if not matches:
        return None
    matches.sort(key=lambda p: p.stat().st_size, reverse=True)
    return matches[0]


def list_archived_ids(data_dir: Path) -> list[str]:
    if not data_dir.is_dir():
        return []
    return sorted(
        p.name for p in data_dir.iterdir()
        if p.is_dir() and (VIDEO_ID_RE.fullmatch(p.name) or TWEET_ID_RE.fullmatch(p.name))
    )


def load_archive_info(data_dir: Path, video_id: str) -> dict:
    path = archive_json_path(data_dir, video_id)
    info = {"video_id": video_id}
    if path.exists():
        info.update(json.loads(path.read_text(encoding="utf-8")))
    archive = dict(info)
    folder = video_dir(data_dir, video_id)
    stamp = None
    if info.get("downloaded_at"):
        stamp = info["downloaded_at"]
    elif path.exists():
        stamp = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()
    elif folder.exists():
        stamp = datetime.fromtimestamp(folder.stat().st_mtime, timezone.utc).isoformat()
    info["downloaded_at"] = stamp or ""
    info["has_video"] = find_video_file(data_dir, video_id) is not None
    info["has_framesheet"] = bool(framesheet_paths(data_dir, video_id))
    info["has_soundtrack"] = soundtrack_path(data_dir, video_id).is_file()
    info["has_transcript"] = transcript_is_complete(data_dir, video_id)
    info["has_english"] = english_is_complete(data_dir, video_id)
    info["has_english_dub"] = english_has_dub(data_dir, video_id)
    info["shot_files"] = sorted(p.name for p in shots_dir(data_dir, video_id).glob("*.png"))
    info["needs"] = archive_needs(data_dir, video_id, archive)
    return info


def list_items(
    data_dir: Path, query: str = "", sort: str = "recent"
) -> list[dict]:
    from .db import list_videos

    return list_videos(data_dir, query, sort)
