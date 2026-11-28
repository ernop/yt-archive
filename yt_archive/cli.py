"""CLI: get / shots / audio / transcribe / serve / list."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

from . import db
from .audio import dump_soundtrack
from .backfill import (
    BackfillManager,
    SOURCE_KIND_LIKED,
    SOURCE_KIND_LIST,
    import_video_ids,
    refresh_liked_live,
    sync_liked_from_kept,
)
from .download import download
from .english import build_english, export_english_mkv
from .framesheet import make_shots
from .lyrics import place_pending_lyrics
from .paths import (
    default_data_dir,
    find_video_file,
    load_archive_info,
    parse_video_id,
    skips_default_shots,
)
from .settings import load_settings
from .transcribe import ENGINES, MODELS, transcribe_soundtrack
from .web import serve


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="yt-archive", description="Local YouTube archive + shot images")
    parser.add_argument("--data", type=Path, default=default_data_dir(), help="archive root (default: ./data)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    get_p = sub.add_parser("get", help="download a video and dump its MP3 soundtrack (shots on demand)")
    get_p.add_argument("target", help="YouTube or X (tweet) URL, or archive id")
    get_p.add_argument("--sim", type=float, default=0.85, help="CLIP last-kept change threshold (default 0.85)")
    get_p.add_argument("--shots", action="store_true", help="also extract shot images and framesheet")
    get_p.add_argument("--skip-shots", action="store_true", help="skip shot extraction (default)")

    shots_p = sub.add_parser("shots", help="extract shot images from an already-downloaded video")
    shots_p.add_argument("target", help="YouTube or X (tweet) URL, or archive id")
    shots_p.add_argument("--sim", type=float, default=0.85, help="CLIP last-kept change threshold (default 0.85)")
    shots_p.add_argument(
        "--detail",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="also split on small changes (a 3x3 crop grid; ~10x slower). Remembered per video; "
        "--no-detail turns it off. Default: keep the video's previous choice",
    )
    shots_p.add_argument(
        "--all-sheet",
        action="store_true",
        help="also write shots_all_labeled.png (every detection, numbered + timestamp)",
    )

    audio_p = sub.add_parser("audio", help="create MP3 audio from an already-downloaded video")
    audio_p.add_argument("target", help="YouTube or X (tweet) URL, or archive id")

    transcribe_p = sub.add_parser(
        "transcribe", help="explicitly run local speech transcription on an existing MP3"
    )
    transcribe_p.add_argument("target", help="YouTube or X (tweet) URL, or archive id")
    transcribe_p.add_argument(
        "--speakers",
        action="store_true",
        help="identify speakers and overlapping speech (Nemotron-3 + Multitalker Parakeet Ultra)",
    )
    transcribe_p.add_argument(
        "--engine",
        choices=ENGINES,
        default=None,
        help="transcription engine: whisper (default) or multitalker",
    )
    transcribe_p.add_argument("--model", choices=MODELS, default="large-v3")
    transcribe_p.add_argument("--language", default="", help="ISO code; blank auto-detects")
    transcribe_p.add_argument("--beam-size", type=int, default=5)

    english_p = sub.add_parser(
        "english", help="build English subtitles, transcript, and optional voiceover dub"
    )
    english_p.add_argument("target", help="YouTube or X (tweet) URL, or archive id")
    english_p.add_argument("--no-dub", action="store_true", help="skip Kokoro English voiceover dub")
    english_p.add_argument("--language", default="", help="source ISO language code; blank auto-detects")
    english_p.add_argument("--mkv", action="store_true", help="also export bilingual MKV for VLC")

    sub.add_parser("list", help="list archived videos")
    sub.add_parser("reindex", help="rebuild the sqlite catalog from data/")

    bf_p = sub.add_parser("backfill", help="manage Liked videos and gentle background backfill")
    bf_sub = bf_p.add_subparsers(dest="bf_cmd", required=True)
    bf_status = bf_sub.add_parser("status", help="show backfill sources, progress, and pacing")
    bf_status.add_argument("--json", action="store_true", dest="as_json")

    bf_sync = bf_sub.add_parser(
        "sync-liked",
        help="sync Liked videos (list=LL) into backfill from kept cache or live with --refresh",
    )
    bf_sync.add_argument("--refresh", action="store_true", help="fetch a fresh list=LL via Firefox cookies")
    bf_sync.add_argument("--priority", type=int, default=None, help="source priority (lower runs first)")
    bf_sync.add_argument(
        "--auto-refresh",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="refresh this channel automatically every refresh_hours",
    )

    bf_import = bf_sub.add_parser(
        "import",
        help="import video IDs from a Takeout CSV, JSON list, or text file into a backfill source",
    )
    bf_import.add_argument("file", type=Path, help="CSV (Video ID column), JSON, or one ID/URL per line")
    bf_import.add_argument("--source-id", required=True, help="unique source id (e.g. liked:UC...)")
    bf_import.add_argument("--label", required=True, help="display label")
    bf_import.add_argument("--channel-id", default="", help="YouTube channel ID")
    bf_import.add_argument("--channel", default="", help="YouTube channel name")
    bf_import.add_argument("--priority", type=int, default=2, help="source priority (lower runs first)")
    bf_import.add_argument(
        "--order",
        choices=("oldest_first", "newest_first"),
        default="oldest_first",
        help="backfill download order (default: oldest_first)",
    )
    bf_import.add_argument(
        "--file-oldest-first",
        action="store_true",
        help="set if the input file lists oldest videos first instead of newest first",
    )
    bf_import.add_argument(
        "--kind",
        choices=(SOURCE_KIND_LIKED, SOURCE_KIND_LIST),
        default=SOURCE_KIND_LIKED,
    )

    bf_pause = bf_sub.add_parser("pause", help="pause backfill (all sources or one --source)")
    bf_pause.add_argument("--source", default=None)
    bf_resume = bf_sub.add_parser("resume", help="resume backfill (all sources or one --source)")
    bf_resume.add_argument("--source", default=None)

    bf_unavail = bf_sub.add_parser("unavailable", help="list permanently unavailable videos")
    bf_unavail.add_argument("--limit", type=int, default=100)

    serve_p = sub.add_parser("serve", help="run the ytarchive web UI")
    serve_p.add_argument("--port", type=int, default=8765)
    serve_p.add_argument("--host", default="127.0.0.1")

    args = parser.parse_args(argv)
    data_dir: Path = args.data.expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True)

    if args.cmd == "get":
        return _get(data_dir, args.target, args.sim, args.skip_shots, with_shots=args.shots)
    if args.cmd == "shots":
        return _shots(data_dir, args.target, args.sim, args.all_sheet, args.detail)
    if args.cmd == "audio":
        return _audio(data_dir, args.target)
    if args.cmd == "transcribe":
        engine = "multitalker" if args.speakers else (args.engine or "whisper")
        cfg = (
            {"engine": "multitalker", "language": args.language}
            if engine == "multitalker"
            else {
                "engine": "whisper",
                "model": args.model,
                "language": args.language,
                "beam_size": args.beam_size,
                "vad_filter": True,
            }
        )
        return _transcribe(data_dir, args.target, cfg)
    if args.cmd == "english":
        return _english(
            data_dir,
            args.target,
            include_dub=not args.no_dub,
            source_language=args.language,
            make_mkv=args.mkv,
        )
    if args.cmd == "list":
        from .db import list_videos

        for it in list_videos(data_dir):
            print(f"{it['video_id']}\t{it.get('title') or ''}")
        return 0
    if args.cmd == "reindex":
        from .db import db_path, rebuild

        n = rebuild(data_dir)
        print(f"indexed {n} videos → {db_path(data_dir)}")
        return 0
    if args.cmd == "backfill":
        return _backfill(data_dir, args)
    if args.cmd == "serve":
        serve(data_dir, host=args.host, port=args.port)
        return 0
    return 2


def _get(
    data_dir: Path, target: str, sim: float, skip_shots: bool = False, *, with_shots: bool = False
) -> int:
    settings = load_settings()
    video_id = parse_video_id(target)
    db.note_first_add(data_dir, video_id, "cli")
    video = download(
        video_id, data_dir, live_clip_max_seconds=settings["live_clip_max_seconds"]
    )
    print(f"video: {video} ({video.stat().st_size / 1e6:.1f} MB)")
    run_shots = with_shots and not skip_shots
    if not run_shots and not skip_shots and not skips_default_shots(load_archive_info(data_dir, video_id).get("duration")):
        run_shots = True
    if run_shots:
        summary = make_shots(video, data_dir, video_id, sim_threshold=sim, layout="squash")
        print(json.dumps({k: summary[k] for k in ("video_id", "shots_detected", "shots_kept")}, indent=2))
    elif not skip_shots:
        print(f"shots: skipped (made on demand; run `./yt shots {video_id}` to make them)")
    mp3 = dump_soundtrack(video, data_dir, video_id)
    if mp3:
        print(f"MP3 audio: {mp3} ({mp3.stat().st_size / 1e6:.1f} MB)")
    if place_pending_lyrics(data_dir, video_id):
        print("lyrics: saved beside the MP3 audio")
    print(f"browse: /v/{video_id}")
    return 0


def _shots(
    data_dir: Path, target: str, sim: float, all_sheet: bool = False, detail: bool | None = None
) -> int:
    video_id = parse_video_id(target)
    video = find_video_file(data_dir, video_id)
    if not video:
        raise SystemExit(f"no downloaded video for {video_id} in {data_dir}")
    summary = make_shots(
        video, data_dir, video_id, sim_threshold=sim, layout="squash",
        write_all_sheet=all_sheet, detail=detail,
    )
    keys = ["video_id", "shots_detected", "shots_kept", "compare", "sample", "detail"]
    print(json.dumps({k: summary[k] for k in keys if k in summary}, indent=2))
    return 0


def _audio(data_dir: Path, target: str) -> int:
    video_id = parse_video_id(target)
    video = find_video_file(data_dir, video_id)
    if not video:
        raise SystemExit(f"no downloaded video for {video_id} in {data_dir}")
    mp3 = dump_soundtrack(video, data_dir, video_id)
    if not mp3:
        print("no audio stream")
        return 0
    print(f"MP3 audio: {mp3} ({mp3.stat().st_size / 1e6:.1f} MB)")
    return 0


def _transcribe(data_dir: Path, target: str, config: dict) -> int:
    video_id = parse_video_id(target)
    artifact = transcribe_soundtrack(data_dir, video_id, config)
    speakers = sorted({s.get("speaker") for s in artifact["segments"] if s.get("speaker")})
    extra = f", speakers={len(speakers)}" if speakers else ""
    lang = f", language={artifact['language']}" if artifact.get("language") else ""
    print(
        f"transcript: {len(artifact['segments'])} spoken segments"
        f"{extra}{lang}, model={artifact['model']}"
    )
    return 0


def _english(
    data_dir: Path,
    target: str,
    *,
    include_dub: bool = True,
    source_language: str = "",
    make_mkv: bool = False,
) -> int:
    video_id = parse_video_id(target)
    artifact = build_english(
        data_dir,
        video_id,
        {"include_dub": include_dub, "source_language": source_language},
    )
    print(
        f"english: {len(artifact['segments'])} segments, "
        f"model={artifact.get('provider')}/{artifact.get('model')}"
    )
    if make_mkv:
        mkv = export_english_mkv(data_dir, video_id)
        print(f"mkv: {mkv} ({mkv.stat().st_size / 1e6:.1f} MB)")
    return 0


def _read_import_items(path: Path) -> list[dict]:
    if not path.is_file():
        raise SystemExit(f"file not found: {path}")
    suffix = path.suffix.lower()
    text = path.read_text(encoding="utf-8")
    items: list[dict] = []
    if suffix == ".csv":
        for row in csv.DictReader(text.splitlines()):
            raw_id = (
                row.get("Video ID")
                or row.get("video_id")
                or row.get("Video Id")
                or row.get("url")
                or ""
            ).strip()
            if not raw_id:
                continue
            try:
                vid = parse_video_id(raw_id)
            except ValueError:
                continue
            items.append(
                {
                    "video_id": vid,
                    "title": (row.get("Title") or row.get("title") or "").strip(),
                    "channel": (row.get("Channel") or row.get("channel") or "").strip(),
                }
            )
        return items
    if suffix == ".json":
        raw = json.loads(text)
        rows = raw.get("items") if isinstance(raw, dict) else raw
        if not isinstance(rows, list):
            raise SystemExit("JSON import must be a list or an object with an 'items' list")
        for row in rows:
            if isinstance(row, str):
                try:
                    items.append({"video_id": parse_video_id(row)})
                except ValueError:
                    continue
            elif isinstance(row, dict):
                raw_id = str(row.get("video_id") or row.get("id") or row.get("url") or "").strip()
                if not raw_id:
                    continue
                try:
                    vid = parse_video_id(raw_id)
                except ValueError:
                    continue
                items.append(
                    {
                        "video_id": vid,
                        "title": str(row.get("title") or ""),
                        "channel": str(row.get("channel") or ""),
                        "duration": row.get("duration"),
                        "unavailable": str(row.get("unavailable") or ""),
                    }
                )
        return items
    for line in text.splitlines():
        token = line.strip()
        if not token or token.startswith("#"):
            continue
        try:
            items.append({"video_id": parse_video_id(token)})
        except ValueError:
            continue
    return items


def _backfill(data_dir: Path, args) -> int:
    settings = load_settings()
    if args.bf_cmd == "status":
        status = BackfillManager(data_dir, None, settings["backfill"]).status()
        if args.as_json:
            print(json.dumps(status, indent=2))
            return 0
        print(
            f"state: {status['state']} — {status['detail']}\n"
            f"disk: {status['disk_free_bytes'] / 1e9:.1f} GB free "
            f"(floor {status['min_free_bytes'] / 1e9:.0f} GB)\n"
            f"rate: {status['backfill_last_hour']}/{status['max_per_hour']}/hr · "
            f"YouTube downloads {status['download_budget_used']}/{status['download_budget_limit']}/hr · "
            f"unavailable recorded: {status['unavailable_total']}"
        )
        for s in status["sources"]:
            flag = "enabled" if s["enabled"] else "paused"
            nxt = s["next_video"]
            nxt_txt = f" next={nxt['video_id']} ({nxt['title'][:50]})" if nxt else ""
            err_txt = f" ERROR={s['last_error']}" if s["last_error"] else ""
            print(
                f"  [{s['priority']}] {s['id']} ({s['label']}, {flag}, {s['order_mode']}): "
                f"total={s['total']} saved={s['saved']} remaining={s['remaining']} "
                f"unavailable={s['unavailable']} queued={s['queued']} failed={s['failed']}"
                f"{nxt_txt}{err_txt}"
            )
        return 0
    if args.bf_cmd == "sync-liked":
        if args.refresh:
            result = refresh_liked_live(
                data_dir, priority=args.priority, auto_refresh=args.auto_refresh
            )
        else:
            result = sync_liked_from_kept(
                data_dir, priority=args.priority, auto_refresh=args.auto_refresh
            )
        print(json.dumps(result, indent=2))
        return 0
    if args.bf_cmd == "import":
        items = _read_import_items(args.file)
        result = import_video_ids(
            data_dir,
            source_id=args.source_id,
            label=args.label,
            items=items,
            channel_id=args.channel_id,
            channel=args.channel,
            priority=args.priority,
            order_mode=args.order,
            auto_refresh=False,
            newest_first=not args.file_oldest_first,
            kind=args.kind,
        )
        print(json.dumps(result, indent=2))
        return 0
    if args.bf_cmd in ("pause", "resume"):
        enabled = args.bf_cmd == "resume"
        changed = db.set_backfill_source_enabled(data_dir, args.source, enabled)
        print(f"{'resumed' if enabled else 'paused'} {changed} source(s)")
        return 0
    if args.bf_cmd == "unavailable":
        rows = db.list_unavailable(data_dir, limit=args.limit)
        for row in rows:
            print(f"{row['video_id']}\t{row['reason']}\t{row['source']}\t{row['title']}")
        print(f"total shown: {len(rows)} (all: {db.count_unavailable(data_dir)})")
        return 0
    return 2
