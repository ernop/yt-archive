#!/usr/bin/env python3
"""Export a multi-speaker archived video as a standalone static YouTube-backed overlap viewer.

Zero video re-hosting: embeds the original YouTube video via youtube-nocookie.com
using postMessage (no external script tags; compatible with strict `script-src 'self'` CSPs).

Usage:
    .venv/bin/python scripts/export_overlap_page.py <video_id> <out_dir> [--back-url https://example.com/] [--back-label "site"]
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from yt_archive.paths import (
    default_data_dir,
    load_archive_info,
    parse_video_id,
    transcript_json_path,
    video_dir,
)


def _read_chapters(data_dir: Path, video_id: str) -> list[dict]:
    folder = video_dir(data_dir, video_id)
    for info_file in sorted(folder.glob("*.info.json")):
        try:
            raw = json.loads(info_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        chapters = raw.get("chapters") or []
        if isinstance(chapters, list) and chapters:
            return [
                {
                    "s": round(float(c.get("start_time") or 0), 2),
                    "e": round(float(c.get("end_time") or 0), 2),
                    "t": str(c.get("title") or "").strip(),
                }
                for c in chapters
                if c.get("title")
            ]
    return []


def _check_embeddable(data_dir: Path, video_id: str, *, allow_unembeddable: bool = False) -> None:
    if allow_unembeddable:
        return
    folder = video_dir(data_dir, video_id)
    for info_file in sorted(folder.glob("*.info.json")):
        try:
            raw = json.loads(info_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if raw.get("playable_in_embed") is False:
            raise ValueError(
                f"YouTube video {video_id!r} has embedding disabled (playable_in_embed=false in "
                f"{info_file.name}); a YouTube iframe page cannot play it. Pick an embeddable video "
                "or pass --allow-unembeddable explicitly."
            )


def _compact_transcript(data_dir: Path, video_id: str) -> dict:
    tpath = transcript_json_path(data_dir, video_id)
    if not tpath.is_file():
        raise FileNotFoundError(f"missing transcript: {tpath}")
    doc = json.loads(tpath.read_text(encoding="utf-8"))
    info = load_archive_info(data_dir, video_id)
    speakers: list[str] = []
    spk_idx: dict[str, int] = {}
    segments = []
    for i, seg in enumerate(doc.get("segments") or []):
        spk = str(seg.get("speaker") or "").strip()
        if spk not in spk_idx:
            spk_idx[spk] = len(speakers)
            speakers.append(spk)
        words = []
        for w in seg.get("words") or []:
            txt = str(w.get("word") or "").strip()
            if not txt:
                continue
            ws = round(float(w.get("start") if w.get("start") is not None else seg.get("start") or 0), 2)
            we = round(float(w.get("end") if w.get("end") is not None else ws), 2)
            words.append([ws, we, txt])
        segments.append(
            {
                "i": int(seg.get("index", i)),
                "s": round(float(seg.get("start") or 0), 2),
                "e": round(float(seg.get("end") or 0), 2),
                "k": spk_idx[spk],
                "t": str(seg.get("text") or "").strip(),
                "w": words,
            }
        )
    compact = {
        "v": 1,
        "video_id": video_id,
        "title": info.get("title") or video_id,
        "channel": info.get("channel") or "",
        "upload_date": info.get("upload_date") or "",
        "duration": round(float(doc.get("duration") or info.get("duration") or 0), 2),
        "engine": str(doc.get("engine") or ""),
        "chapters": _read_chapters(data_dir, video_id),
        "speakers": speakers,
        "segments": segments,
    }
    if doc.get("language"):
        compact["language"] = str(doc["language"])
    return compact


APP_CSS = r"""* { box-sizing: border-box; }
:root {
  --bg: #07080a;
  --panel: #0e1014;
  --border: #262b33;
  --fg: #ffffff;
  --accent: #7cc4ff;
  --gold: #ffd240;
  --red: #ff4747;
  --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
html, body {
  margin: 0; padding: 0; background: var(--bg); color: var(--fg);
  font: 15px/1.45 system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
}
body.is-dragging-layout { user-select: none; }
body.is-dragging-layout #yt-frame { pointer-events: none !important; }
a { color: #7cc4ff; text-decoration: none; }
a:hover { text-decoration: underline; }
button, select, input {
  font: inherit; color: #fff; background: #14171d; border: 1px solid #383f4b;
  border-radius: 5px; padding: .26rem .52rem; cursor: pointer;
}
button:hover, select:hover { background: #1e232c; border-color: #637083; }
button:disabled { opacity: .45; border-color: #252a32; background: #101216; cursor: not-allowed; }
button[aria-pressed="true"] { border-color: #68c77b; background: #142618; }
input[type="search"], input[type="text"] { cursor: text; }
input[type="range"] { padding: 0; accent-color: #7cc4ff; cursor: pointer; }
input::placeholder { color: #94a3b8; opacity: 1; }
[hidden] { display: none !important; }
[lang="ja"], [lang="ja"] * {
  font-family: -apple-system, BlinkMacSystemFont, "Hiragino Sans", "Hiragino Kaku Gothic ProN",
    "Yu Gothic UI", "Yu Gothic", Meiryo, "Noto Sans CJK JP", "Noto Sans JP", sans-serif;
}
ruby { ruby-position: over; }
rt { font-size: .56em; font-weight: 600; color: #dbeafe; user-select: none; }
html.no-furigana rt { display: none; }

header.top {
  padding: .34rem .85rem .28rem; border-bottom: 1px solid #1d2129; background: #0a0b0e;
}
.top-row {
  display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between;
  gap: .3rem .9rem;
}
header.top h1 { margin: 0; font-size: 1.04rem; line-height: 1.25; font-weight: 700; }
.top-nav { display: flex; flex-wrap: wrap; align-items: center; gap: .38rem .72rem; font-size: .82rem; }
.top-nav .sep { opacity: .45; }
.top-nav button { font-size: .78rem; padding: .14rem .44rem; }
.speed-ctrl {
  display: inline-flex; align-items: center; border: 1px solid #383f4b;
  border-radius: 5px; overflow: hidden; background: #12161e;
}
.speed-ctrl button {
  border: 0; border-radius: 0; background: transparent; padding: .14rem .4rem;
  font: 700 .76rem/1.25 var(--mono); font-variant-numeric: tabular-nums;
  color: #e2e8f0;
}
.speed-ctrl button:hover { background: #1e2532; color: #fff; }
.speed-ctrl .speed-val {
  min-width: 3.1rem; text-align: center;
  border-left: 1px solid #2b323d; border-right: 1px solid #2b323d;
  color: #fff;
}
.speed-ctrl .speed-val.is-custom { background: #142618; color: #7ee787; }
.density-hint {
  margin-left: .45rem; padding: .08rem .4rem; font-size: .72rem; font-weight: 700;
  color: #fde68a; background: #261d06; border: 1px solid rgba(255, 210, 64, 0.55);
  border-radius: 4px;
}
.density-hint:hover { background: #3b2c09; border-color: #ffd240; color: #fff; }
.chapters { display: flex; flex-wrap: wrap; align-items: center; gap: .24rem; margin-top: .25rem; }
.chapters button { font-size: .74rem; padding: .1rem .38rem; background: #111419; border-color: #2d333e; }

main { padding: .4rem .85rem 1.2rem; width: 100%; max-width: none; margin: 0 auto; }
main.split-view { display: block; }

/* Monitor Stage: strictly aspect-contained video + optional below/top dock + floating speaker layer */
.player-wrap {
  position: relative; display: flex; flex-direction: column;
  background: #000; border: 1px solid var(--border);
  border-radius: 7px; overflow: hidden;
  width: 100%;
}
.player-wrap:fullscreen,
.player-wrap:-webkit-full-screen {
  width: 100vw !important; height: 100vh !important;
  max-width: none !important; max-height: none !important;
  border: 0; border-radius: 0; background: #000;
}
.stage-video-area {
  position: relative; flex: 1 1 0; min-height: 0; min-width: 0;
  width: 100%; display: flex;
  align-items: center; justify-content: center;
  background: #000; overflow: hidden; order: 2;
}
.video-box {
  position: relative; background: #000; flex: 0 0 auto;
  width: 100%; height: 100%; max-width: 100%; max-height: 100%;
}
.video-box iframe { position: absolute; inset: 0; width: 100%; height: 100%; border: 0; }

/* Draggable splitter between video and docked scrollers inside Fullscreen */
.stage-splitter {
  flex: 0 0 8px; height: 8px; background: #141923;
  border-top: 1px solid #2b3444; border-bottom: 1px solid #2b3444;
  cursor: ns-resize; position: relative; z-index: 15; order: 3; touch-action: none;
}
.stage-splitter::after {
  content: ""; position: absolute; left: 50%; top: 50%; transform: translate(-50%, -50%);
  width: 48px; height: 3px; border-radius: 99px; background: #5b6980;
}
.stage-splitter:hover, .stage-splitter.is-active { background: #1f2b3d; }
.stage-splitter:hover::after, .stage-splitter.is-active::after { background: #7cc4ff; }

.stage-dock {
  flex: 0 0 auto; max-height: 62vh; overflow-y: auto;
  background: #07090d; z-index: 14; order: 4;
}
.player-wrap.dock-top .stage-dock { order: 0; }
.player-wrap.dock-top .stage-splitter { order: 1; }
.player-wrap.dock-top .stage-video-area { order: 2; }
.player-wrap.dock-left, .player-wrap.dock-right { flex-direction: row; }
.player-wrap.dock-left .stage-dock,
.player-wrap.dock-right .stage-dock {
  width: 38vw; max-width: 58vw; max-height: none; height: 100%;
}
.player-wrap.dock-left .stage-dock { order: 0; }
.player-wrap.dock-left .stage-splitter { order: 1; }
.player-wrap.dock-right .stage-splitter { order: 3; }
.player-wrap.dock-right .stage-dock { order: 4; }
.player-wrap.dock-left .stage-splitter,
.player-wrap.dock-right .stage-splitter {
  flex: 0 0 8px; width: 8px; height: auto; cursor: ew-resize;
  border-top: 0; border-bottom: 0;
  border-left: 1px solid #2b3444; border-right: 1px solid #2b3444;
}
.player-wrap.dock-left .stage-splitter::after,
.player-wrap.dock-right .stage-splitter::after { width: 3px; height: 48px; }
.stage-dock .speaker-lanes { border: 0; border-radius: 0; box-shadow: none; }

/* Windowed Theater stage height resizer along bottom edge of player-wrap */
.stage-win-resize {
  position: absolute; left: 0; right: 0; bottom: 0; height: 7px; z-index: 28;
  cursor: ns-resize; touch-action: none; background: transparent;
}
.stage-win-resize::after {
  content: ""; position: absolute; left: 50%; bottom: 2px; transform: translateX(-50%);
  width: 44px; height: 3px; border-radius: 99px; background: rgba(124, 196, 255, 0.45);
  opacity: 0; transition: opacity .15s;
}
.player-wrap:fullscreen .stage-win-resize,
.player-wrap:-webkit-full-screen .stage-win-resize { display: none; }
html.handles-show .stage-win-resize::after,
.stage-win-resize:hover::after { opacity: 1; }
html.handles-hidden .stage-win-resize { pointer-events: none; display: none; }

/* Minimal floating corner HUD in Fullscreen when dock is hidden */
.fs-corner-hud {
  position: absolute; top: 8px; right: 10px; z-index: 40;
  display: flex; align-items: center; gap: .3rem;
  padding: .22rem .36rem; border-radius: 6px;
  background: rgba(10, 13, 19, 0.84); border: 1px solid rgba(124, 196, 255, 0.42);
  backdrop-filter: blur(5px); opacity: .28; transition: opacity .18s;
}
.fs-corner-hud:hover, html.handles-show .fs-corner-hud { opacity: 1; }
.fs-corner-hud button { font-size: .74rem; padding: .14rem .42rem; }

/* Independent floating per-speaker scroller layer (covers entire stage incl. ultrawide & bottom matte) */
.stage-float-layer {
  position: absolute; inset: 0; pointer-events: none; z-index: 24; overflow: hidden;
}
.spk-float-card {
  --fc-scale: 1;
  --fc-alpha: 0.90;
  position: absolute; pointer-events: auto;
  display: flex; flex-direction: column;
  background: rgba(7, 9, 13, var(--fc-alpha));
  border: 1px solid rgba(255, 255, 255, 0.24);
  border-top: 2px solid var(--spk-color, #7cc4ff);
  border-radius: 7px; backdrop-filter: blur(5px);
  box-shadow: 0 8px 26px rgba(0, 0, 0, 0.56);
  user-select: none; overflow: visible;
  min-width: 170px;
}
.spk-float-card.is-moving {
  box-shadow: 0 12px 34px rgba(0, 0, 0, 0.78), 0 0 0 1.5px var(--spk-color, #7cc4ff);
  z-index: 32;
}
.fc-bar {
  display: flex; align-items: center; gap: .3rem;
  padding: .16rem .34rem; min-height: 22px;
  background: rgba(14, 18, 26, 0.94);
  border-bottom: 1px solid rgba(255, 255, 255, 0.14);
  border-radius: 5px 5px 0 0; cursor: move; touch-action: none;
  font-size: calc(.75rem * var(--fc-scale));
}
.fc-bar-name {
  font-weight: 800; color: var(--spk-color, #fff);
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.fc-bar-grip { color: #94a3b8; font-weight: 700; flex: 0 0 auto; letter-spacing: -.5px; }
.fc-bar-btns { display: inline-flex; align-items: center; gap: .2rem; margin-left: auto; flex: 0 0 auto; }
.fc-bar-btn {
  padding: .04rem .3rem; font-size: .7rem; line-height: 1.25;
  border-radius: 3px; border: 1px solid rgba(255, 255, 255, 0.22);
  background: rgba(20, 26, 36, 0.92); color: #e2e8f0;
}
.fc-bar-btn:hover { border-color: #7cc4ff; color: #fff; background: #223047; }

/* Handles visibility modes (Show / Hover / Locked-Hidden) */
html.handles-hover .spk-float-card .fc-bar {
  position: absolute; left: 0; right: 0; bottom: 100%; margin-bottom: 2px;
  border-radius: 5px; border: 1px solid rgba(255, 255, 255, 0.24);
  opacity: 0; pointer-events: none; transition: opacity .15s;
}
html.handles-hover .spk-float-card:hover .fc-bar,
html.handles-hover .spk-float-card.is-moving .fc-bar,
html.handles-hover .spk-float-card:focus-within .fc-bar {
  opacity: 1; pointer-events: auto;
}
html.handles-hidden .spk-float-card .fc-bar,
html.handles-hidden .fc-rz,
html.handles-hidden .spk-deck-resizer,
html.handles-hidden .lbl-grip,
html.handles-hidden .lbl-cfg-btn,
html.handles-hidden .stage-splitter {
  display: none !important;
}
html.handles-hidden .lane-label,
html.handles-hidden .fc-label { cursor: pointer; }
html.handles-hover .spk-deck-resizer { opacity: .12; transition: opacity .15s; }
html.handles-hover .spk-deck:hover .spk-deck-resizer,
html.handles-hover .spk-deck-resizer:hover { opacity: 1; }
html.handles-hover .lbl-cfg-btn { opacity: .28; transition: opacity .15s; }
html.handles-hover .lane-label:hover .lbl-cfg-btn,
html.handles-hover .fc-label:hover .lbl-cfg-btn,
html.handles-show .lbl-cfg-btn { opacity: 1; }

.fc-stage { display: flex; flex-direction: column; overflow: hidden; border-radius: 0 0 6px 6px; }
html.handles-hover .fc-stage, html.handles-hidden .fc-stage { border-radius: 5px; }
.fc-rows { display: flex; flex-direction: column; order: 2; }
.fc-ruler-row {
  display: grid; grid-template-columns: var(--fc-gutter, 8.8rem) minmax(0, 1fr);
  height: calc(1.3rem * var(--fc-scale)); background: rgba(12, 15, 21, 0.94);
  border-top: 1px solid rgba(255, 255, 255, 0.14); order: 3;
}
.fc-stage.timer-top .fc-ruler-row {
  order: 1; border-top: 0; border-bottom: 1px solid rgba(255, 255, 255, 0.14);
}
.fc-stage.timer-hidden .fc-ruler-row { display: none; }
.fc-stage.no-gutter .fc-ruler-row,
.fc-stage.no-gutter .fc-row { grid-template-columns: minmax(0, 1fr); }
.fc-stage.no-gutter .fc-gutter,
.fc-stage.no-gutter .fc-label { display: none; }
.fc-gutter {
  display: flex; align-items: center; justify-content: center;
  padding: 0 .3rem; border-right: 1px solid rgba(255, 255, 255, 0.12);
  font: 700 calc(.68rem * var(--fc-scale))/1 var(--mono); color: #9ec5fe;
  font-variant-numeric: tabular-nums; cursor: pointer;
}
.fc-ruler { position: relative; overflow: hidden; cursor: pointer; }
.fc-row {
  display: grid; grid-template-columns: var(--fc-gutter, 8.8rem) minmax(0, 1fr);
  height: calc(var(--row-base-rem, 2.55rem) * var(--fc-scale));
  border-bottom: 1px solid rgba(255, 255, 255, 0.09);
}
.fc-row:last-child { border-bottom: 0; }
.fc-label {
  display: flex; align-items: center; gap: .34rem; padding: 0 .38rem 0 .32rem;
  border-right: 1px solid rgba(255, 255, 255, 0.12);
  font-size: calc(.84rem * var(--fc-scale)); font-weight: 800;
  color: var(--spk-color, #fff); background: rgba(10, 13, 18, 0.88);
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.fc-label.sub-lbl {
  font-size: calc(.76rem * var(--fc-scale)); font-weight: 700;
  box-shadow: inset 3px 0 var(--spk-color, #fff);
}
.fc-track { position: relative; overflow: hidden; cursor: pointer; }
.spk-float-card .ruler-tick {
  font-size: calc(.68rem * var(--fc-scale)); line-height: calc(1.3rem * var(--fc-scale));
}
.spk-float-card .lane-block {
  top: 2px; bottom: 2px;
  font-size: calc(.84rem * var(--fc-scale) * var(--dense-scale, 1));
  line-height: calc(var(--row-base-rem, 2.55rem) * var(--fc-scale) - 6px);
}
.spk-float-card .lane-block.has-tone-blk {
  line-height: calc(1.48rem * var(--fc-scale));
}
.spk-float-card .lane-block.has-tone-blk .lane-words {
  height: 52%; line-height: calc(1.48rem * var(--fc-scale));
}
.spk-float-card .lane-block.lb-ww { font-size: calc(.74rem * var(--fc-scale) * var(--dense-scale, 1)); }
.spk-float-card .lane-block.lb-en,
.spk-float-card .lane-block.lb-std,
.spk-float-card .lane-block.lb-custom-text { font-size: calc(.78rem * var(--fc-scale)); }
.spk-float-card .spk-avatar {
  width: calc(19px * var(--fc-scale)); height: calc(19px * var(--fc-scale));
  min-width: 13px; min-height: 13px; border-width: 1.5px;
}

/* Edge & corner resize handles on each floating speaker card */
.fc-rz { position: absolute; z-index: 30; touch-action: none; }
.fc-rz-w { top: 4px; bottom: 4px; left: -4px; width: 8px; cursor: ew-resize; }
.fc-rz-e { top: 4px; bottom: 4px; right: -4px; width: 8px; cursor: ew-resize; }
.fc-rz-s { left: 8px; right: 14px; bottom: -4px; height: 8px; cursor: ns-resize; }
.fc-rz-se {
  right: -3px; bottom: -3px; width: 14px; height: 14px; cursor: nwse-resize;
  border-right: 2.5px solid var(--spk-color, #7cc4ff);
  border-bottom: 2.5px solid var(--spk-color, #7cc4ff);
  border-radius: 0 0 4px 0; opacity: .75;
}
html.handles-hover .fc-rz-se { opacity: 0; transition: opacity .15s; }
html.handles-hover .spk-float-card:hover .fc-rz-se,
html.handles-hover .spk-float-card.is-moving .fc-rz-se { opacity: .9; }

/* Primary docked speech-overlap swimlane visualization */
.viz-stage { margin: .55rem 0 .7rem; }
.speaker-lanes {
  border: 1px solid var(--border); border-radius: 7px;
  background: #08090c; overflow: hidden;
  box-shadow: 0 6px 24px rgba(0, 0, 0, 0.4);
}
.lanes-stage {
  --lane-gutter: clamp(13.5rem, 15vw, 18rem);
  position: relative; user-select: none; display: flex; flex-direction: column;
}
.lanes-body { order: 2; display: flex; flex-direction: column; }
.lanes-ruler-row {
  display: grid; grid-template-columns: var(--lane-gutter) minmax(0, 1fr);
  border-top: 1px solid #222730; background: #0d1015; height: 1.56rem; order: 3;
}
.lanes-stage.timer-top .lanes-ruler-row {
  order: 1; border-top: 0; border-bottom: 1px solid #222730;
}
.lanes-stage.timer-hidden .lanes-ruler-row { display: none; }
.lanes-gutter {
  display: flex; align-items: center; justify-content: space-between; gap: .25rem;
  padding: 0 .58rem; border-right: 1px solid #222730;
  font: 700 .8rem/1.56rem var(--mono); color: #9ec5fe;
  font-variant-numeric: tabular-nums; cursor: pointer;
}
.gutter-rz {
  position: absolute; top: 0; bottom: 0; left: calc(var(--lane-gutter) - 3px);
  width: 7px; cursor: ew-resize; z-index: 12; touch-action: none;
}
.gutter-rz:hover, .gutter-rz.is-active { background: rgba(124, 196, 255, 0.35); }
.lanes-stage.all-floating .gutter-rz { display: none; }
html.handles-hidden .gutter-rz { display: none; }
.lanes-gutter:hover { background: #151b26; color: #fff; }
.lanes-ruler { position: relative; overflow: hidden; cursor: pointer; }
.ruler-tick {
  position: absolute; top: 0; bottom: 0; border-left: 1px solid #2a303b;
  padding-left: .28rem; font: 700 .72rem/1.52rem var(--mono); color: #fff;
  font-variant-numeric: tabular-nums; pointer-events: none; white-space: nowrap;
}
.lane-gridline {
  position: absolute; top: 0; bottom: 0; border-left: 1px solid rgba(255, 255, 255, 0.05);
  pointer-events: none; z-index: 0;
}
.ruler-ov-pill {
  position: absolute; top: 2px; bottom: 2px; background: #261d04;
  border: 1px solid var(--gold); border-radius: 3px; padding: 0 .22rem;
  font: 800 .68rem/1.15rem var(--mono); color: var(--gold); white-space: nowrap;
  overflow: hidden; text-overflow: clip; pointer-events: none; z-index: 3;
}
.ruler-note-pin {
  position: absolute; top: 2px; bottom: 2px; min-width: 6px; padding: 0 .28rem;
  border-radius: 3px; background: #141a24; border: 1px solid var(--cat-color, var(--accent));
  font: 700 .66rem/1.15rem var(--mono); color: #fff; white-space: nowrap;
  z-index: 4; cursor: pointer; transform: translateX(-2px);
}
.ruler-note-pin:hover { background: #1f2a3a; }
.lane-ann-span {
  position: absolute; top: 0; height: 3px; background: var(--cat-color, var(--accent));
  opacity: .8; pointer-events: none; z-index: 4;
}
.ann-live {
  display: flex; flex-wrap: wrap; align-items: baseline; gap: .35rem .6rem;
  padding: .42rem .65rem; background: #11151d; border-top: 1px solid #252c38;
  border-left: 3px solid var(--cat-color, var(--accent)); font-size: .88rem;
}
.ann-live-cat {
  display: inline-block; padding: .04rem .38rem; border-radius: 4px;
  border: 1px solid var(--cat-color, var(--accent)); font-size: .76rem; font-weight: 800;
  color: var(--cat-color, var(--accent)); white-space: nowrap;
}
.ann-live-title { font-weight: 800; color: #fff; }
.ann-live-note { color: #fff; flex: 1 1 18rem; }
.ann-live button { font-size: .76rem; padding: .12rem .4rem; margin-left: auto; }

/* Per-speaker deck inside the docked swimlane (supports separate height, width & subcomponents) */
.spk-deck {
  --spk-scale: 1;
  position: relative; display: flex; flex-direction: column;
  border-bottom: 2px solid #293242; background: #08090c;
}
.spk-deck:last-child { border-bottom: 0; }
.spk-deck.deck-narrow {
  border-left: 1px solid #293242; border-right: 1px solid #293242;
}
.spk-deck-resizer {
  height: 5px; background: transparent; cursor: ns-resize; touch-action: none;
  position: relative; z-index: 6; margin-top: -2px;
}
.spk-deck-resizer::after {
  content: ""; position: absolute; left: 50%; top: 50%; transform: translate(-50%, -50%);
  width: 36px; height: 2px; border-radius: 99px; background: var(--spk-color, #64748b);
}
.spk-deck-resizer:hover { background: rgba(124, 196, 255, 0.16); }

.lane-row {
  display: grid; grid-template-columns: var(--lane-gutter) minmax(0, 1fr);
  border-bottom: 1px solid #1b1f27;
  height: calc(var(--row-base-rem, 3.0rem) * var(--spk-scale, 1));
}
.spk-deck.no-gutter .lane-row { grid-template-columns: minmax(0, 1fr); }
.spk-deck.no-gutter .lane-label { display: none; }
.lane-row:last-of-type { border-bottom: 0; }
.deck-mini-ruler {
  display: grid; grid-template-columns: var(--lane-gutter) minmax(0, 1fr);
  height: 1.25rem; background: #0d1015; border-top: 1px solid #222730;
}
.spk-deck.no-gutter .deck-mini-ruler { grid-template-columns: minmax(0, 1fr); }
.spk-deck.no-gutter .deck-mini-ruler .lanes-gutter { display: none; }
.deck-mini-ruler .ruler-tick { font-size: .68rem; line-height: 1.25rem; }

.lane-label {
  display: flex; align-items: center; gap: .44rem; padding: 0 .45rem 0 .38rem;
  border-right: 1px solid #222730; font-size: calc(.96rem * min(1.25, var(--spk-scale, 1)));
  font-weight: 800; color: var(--spk-color, #fff); background: #0c0e12;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; cursor: grab; touch-action: none;
}
.lane-label::before {
  content: ""; width: .52rem; height: .52rem; border-radius: 999px; flex: 0 0 auto;
  background: var(--spk-color, #fff);
}
.lane-label:hover { background: #151922; }
.lane-label.filtered { background: #182130; box-shadow: inset 3px 0 var(--spk-color, #fff); }
.lane-label.sub-lbl {
  font-size: calc(.84rem * min(1.2, var(--spk-scale, 1))); font-weight: 700;
  color: #e2e8f0; background: #090b0f;
  padding-left: .62rem; box-shadow: inset 3px 0 var(--spk-color, #fff); cursor: pointer;
}
.lane-label.sub-lbl::before, .lane-label.has-avatar::before { display: none; }
.lbl-stack {
  display: flex; flex-direction: column; justify-content: center;
  min-width: 0; flex: 1 1 auto; gap: 1px; line-height: 1.18;
}
.lbl-txt { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
.lbl-sub {
  font-size: .72rem; font-weight: 600; color: #94a3b8;
  overflow: hidden; text-overflow: ellipsis; line-height: 1.15;
}
.lbl-cfg-btn {
  margin-left: auto; padding: .08rem .32rem; font-size: .78rem; line-height: 1.2;
  border-radius: 4px; border: 1px solid #334155; background: #111620; color: #cbd5e1;
  flex: 0 0 auto; cursor: pointer;
}
.lbl-cfg-btn:hover { border-color: #7cc4ff; color: #fff; background: #1d283a; }
.lbl-grip {
  color: rgba(255, 255, 255, 0.34); font-size: .85em; line-height: 1; flex: 0 0 auto;
  letter-spacing: -1px;
}
.lane-label:hover .lbl-grip { color: rgba(255, 255, 255, 0.88); }
.spk-deck.is-dragging { opacity: .45; }
.spk-deck.drag-over-top { box-shadow: inset 0 2.5px 0 var(--gold); }
.spk-deck.drag-over-bot { box-shadow: inset 0 -2.5px 0 var(--gold); }
.lane-row.is-row-dragging { opacity: .45; }
.lane-row.row-over-top { box-shadow: inset 0 2px 0 var(--accent); }
.lane-row.row-over-bot { box-shadow: inset 0 -2px 0 var(--accent); }

.spk-avatar {
  width: 30px; height: 30px; border-radius: 999px; object-fit: cover; flex: 0 0 auto;
  border: 2px solid var(--spk-color, #7cc4ff); background: #141820;
}
.spk-avatar.av-sm { width: 21px; height: 21px; border-width: 1.5px; }
.spk-avatar.av-xs { width: 18px; height: 18px; border-width: 1.5px; }

.lane-track { position: relative; overflow: hidden; cursor: pointer; background: #08090c; }
.lane-ov-band {
  position: absolute; top: 0; bottom: 0;
  background: linear-gradient(180deg, rgba(255, 210, 64, 0.14), rgba(255, 210, 64, 0.08));
  border-top: 1px solid rgba(255, 210, 64, 0.55);
  border-bottom: 1px solid rgba(255, 210, 64, 0.55);
  pointer-events: none; z-index: 1;
}
.lane-block {
  position: absolute; top: 4px; bottom: 4px; min-width: 4px; border-radius: 5px;
  border: 1.5px solid var(--spk-color, #7cc4ff);
  background: var(--spk-bg, rgba(124, 196, 255, 0.2));
  color: #fff; padding: 0 .4rem;
  font-size: calc(.88rem * var(--spk-scale, 1) * var(--dense-scale, 1)); font-weight: 600;
  line-height: calc(var(--row-base-rem, 3.0rem) * var(--spk-scale, 1) - 10px);
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; z-index: 2; cursor: pointer;
}
.lane-block.has-words { padding: 0; text-overflow: clip; }
.lane-words { position: relative; width: 100%; height: 100%; overflow: hidden; z-index: 2; }
.lane-txt-top {
  position: relative; z-index: 2; display: block; height: 52%;
  line-height: calc(1.55rem * var(--spk-scale, 1));
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.lane-block.has-tone-blk {
  line-height: calc(1.68rem * var(--spk-scale, 1));
}
.lane-block.has-tone-blk .lane-words {
  height: 52%; line-height: calc(1.68rem * var(--spk-scale, 1));
}
.lane-block.lb-tone-only {
  padding: 0; background: rgba(5, 7, 11, 0.88); border-width: 1px;
}
.lane-block.lb-tone-only .tone-svg {
  height: 100%; border-top: 0; background: transparent;
}
.bg-meter-strip {
  position: absolute; left: 0; right: 0; bottom: 0; height: 28%;
  pointer-events: none; z-index: 1; background: rgba(6, 9, 14, 0.55);
  border-top: 1px solid rgba(255, 255, 255, 0.12);
}
.bg-tag-pill {
  position: absolute; left: 3px; bottom: 2px; z-index: 4;
  padding: 0 .24rem; border-radius: 3px; font: 700 .62rem/1.25 var(--mono);
  background: rgba(8, 11, 18, 0.9); border: 1px solid var(--trk-color, #ff85a2);
  color: var(--trk-color, #fff); pointer-events: none; white-space: nowrap;
}
.bg-ann-band {
  position: absolute; top: 1px; bottom: 1px; pointer-events: none; z-index: 1;
  background: rgba(124, 196, 255, 0.12);
  border-top: 2px solid var(--cat-color, #7cc4ff);
  border-bottom: 2px solid var(--cat-color, #7cc4ff);
}
.bg-ann-tag {
  position: absolute; left: 3px; top: 1px; font: 700 .6rem/1.2 var(--mono);
  color: var(--cat-color, #7cc4ff); background: rgba(7, 9, 14, 0.86);
  padding: 0 .22rem; border-radius: 2px; white-space: nowrap;
}
.lane-block.ja-furi-blk { line-height: 1.24; font-size: calc(.9rem * var(--spk-scale, 1) * var(--dense-scale, 1)); }
.lane-block.ja-furi-blk .lane-word { top: auto; bottom: 3px; line-height: 1.24; }
.lane-block.ja-furi-blk.has-tone-blk .lane-words { height: 55%; }
.lane-block.ja-furi-blk rt { display: ruby-text !important; }
.lane-block.ja-plain-blk rt { display: none !important; }
.lane-block.lb-ww {
  top: 3px; bottom: 3px; border: 1px dashed var(--spk-color, #7cc4ff);
  background: var(--spk-bg, rgba(124, 196, 255, 0.16));
  font-size: calc(.77rem * var(--spk-scale, 1) * var(--dense-scale, 1)); font-weight: 600;
  line-height: 1.15;
}
.lane-block.lb-ww .lane-word {
  color: #fff; font-weight: 600;
  display: inline-flex; flex-direction: column; justify-content: center;
  padding: 0 2px;
}
.lane-block.lb-ww .ww-g { display: block; line-height: 1.15; }
.lane-block.lb-ww .ww-c {
  display: block; font-size: .72em; font-weight: 700; line-height: 1.1;
  color: #fde68a; opacity: .92; margin-top: 1px;
}
.lane-block.lb-ww .lane-word.has-nuance .ww-g {
  text-decoration: underline dotted rgba(253, 230, 138, 0.65);
  text-underline-offset: 2px;
}
.lane-block.lb-ww.now { border-style: solid; border-color: #fff; background: var(--spk-bg-hi, rgba(124, 196, 255, 0.36)); }
.lane-block.lb-ww .lane-word.lw-now { color: #fff; background: rgba(255, 255, 255, 0.32); }
.lane-block.lb-en {
  top: 3px; bottom: 3px; border: 1px solid var(--spk-color, #7cc4ff);
  border-left: 3px solid var(--spk-color, #7cc4ff);
  background: var(--spk-bg, rgba(124, 196, 255, 0.14)); color: #fff;
  font-size: calc(.82rem * var(--spk-scale, 1)); font-weight: 500; padding: 0 .45rem;
}
.lane-block.lb-en.now { border-color: #fff; background: var(--spk-bg-hi, rgba(124, 196, 255, 0.38)); }
.lane-block.lb-std {
  top: 3px; bottom: 3px; border: 1px dotted var(--spk-color, #7cc4ff);
  border-left: 3px solid var(--spk-color, #7cc4ff);
  background: rgba(20, 26, 38, 0.72); color: #e2e8f0;
  font-size: calc(.8rem * var(--spk-scale, 1)); font-weight: 500; padding: 0 .45rem;
}
.lane-block.lb-std.now { border-style: solid; border-color: #fff; background: var(--spk-bg-hi, rgba(124, 196, 255, 0.36)); color: #fff; }

/* Extensible data/analysis track blocks (text, tag, meter, analysis, delivery) */
.lane-block.lb-custom-text {
  top: 3px; bottom: 3px; border: 1px solid var(--trk-color, #a9d6ff);
  border-left: 3px solid var(--trk-color, #a9d6ff);
  background: rgba(18, 24, 36, 0.84); color: #f1f5f9;
  font-size: calc(.78rem * var(--spk-scale, 1)); font-weight: 500; padding: 0 .42rem;
}
.lane-block.lb-custom-tag {
  top: 3px; bottom: 3px; border: 1px solid var(--trk-color, #ff85a2);
  background: rgba(20, 18, 28, 0.88); color: #fff;
  font-size: calc(.74rem * var(--spk-scale, 1)); font-weight: 700; padding: 0 .38rem;
  display: flex; align-items: center; gap: .28rem;
}
.tag-dot {
  width: 7px; height: 7px; border-radius: 999px; flex: 0 0 auto;
  background: var(--trk-color, #ff85a2);
}
.lane-block.lb-custom-meter {
  top: 3px; bottom: 3px; border: 1px solid rgba(255, 255, 255, 0.24);
  background: rgba(10, 14, 22, 0.9); color: #fff; padding: 0;
  font-size: calc(.72rem * var(--spk-scale, 1)); font-weight: 700;
}
.meter-fill {
  position: absolute; top: 0; bottom: 0; pointer-events: none; opacity: .55;
}
.meter-mid {
  position: absolute; top: 0; bottom: 0; left: 50%; width: 1px;
  background: rgba(255, 255, 255, 0.35); pointer-events: none;
}
.meter-lbl {
  position: relative; z-index: 2; padding: 0 .38rem;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; display: block;
}
.lane-block.lb-analysis {
  top: 3px; bottom: 3px; border: 1px solid var(--cat-color, #7cc4ff);
  border-left: 3px solid var(--cat-color, #7cc4ff);
  background: rgba(17, 22, 33, 0.92); color: #fff;
  font-size: calc(.75rem * var(--spk-scale, 1)); font-weight: 700; padding: 0 .4rem;
}
.lane-block.lb-delivery {
  top: 3px; bottom: 3px; border: 1px dashed rgba(148, 163, 184, 0.5);
  background: rgba(12, 16, 24, 0.88); color: #cbd5e1;
  font: 700 calc(.7rem * var(--spk-scale, 1))/calc(var(--row-base-rem, 1.9rem) * var(--spk-scale, 1) - 8px) var(--mono);
  padding: 0 .38rem;
}

.tone-svg {
  position: absolute; left: 0; right: 0; bottom: 0; height: 48%; width: 100%;
  background: rgba(5, 7, 11, 0.64); border-top: 1px solid rgba(255, 255, 255, 0.14);
  pointer-events: none; z-index: 1; display: block;
}
.tone-badges-wrap {
  position: absolute; z-index: 4; display: inline-flex; align-items: center; gap: 2px;
  pointer-events: auto;
}
.tone-badges-wrap.pos-br { bottom: 2px; right: 3px; }
.tone-badges-wrap.pos-tr { top: 2px; right: 3px; }
.tone-badges-wrap.pos-tl { top: 2px; left: 3px; }
.tone-badge {
  padding: 0 .26rem; border-radius: 3px; font: 800 .62rem/1.28 var(--mono);
  background: rgba(7, 8, 12, 0.92); border: 1px solid currentColor;
  white-space: nowrap;
}
.tone-badge.tb-falsetto { color: #ff5ca8; }
.tone-badge.tb-high { color: #ffd240; }
.tone-badge.tb-low { color: #9aa7ff; }
.tone-badge.tb-quiet { color: #94a3b8; }
.tone-badge.tb-fast { color: #66e3d8; }
.tone-badge.tb-slow { color: #c9b3ff; }
.tone-legend {
  display: flex; flex-wrap: wrap; align-items: center; gap: .25rem .7rem;
  padding: .26rem .6rem; background: #0b0e14; border-top: 1px solid #1e2430;
  font-size: .74rem; color: #cbd5e1;
}
.tone-legend .tl-spk { font-family: var(--mono); font-size: .72rem; }
.tone-swatch {
  display: inline-block; width: .68rem; height: 3px; border-radius: 2px;
  vertical-align: middle; margin-right: .22rem;
}
.lane-block.is-clipped .lane-words {
  -webkit-mask-image: linear-gradient(to right, #000 calc(100% - 18px), transparent 100%);
  mask-image: linear-gradient(to right, #000 calc(100% - 18px), transparent 100%);
}
.lane-word { position: absolute; top: 0; bottom: 0; white-space: nowrap; color: #fff; border-radius: 3px; }
.lane-word.lw-ov {
  text-decoration: underline; text-decoration-color: var(--ov-color, var(--gold));
  text-decoration-thickness: 2px; text-underline-offset: 3px;
}
.lane-word.lw-now {
  background: rgba(255, 255, 255, 0.30);
  box-shadow: 0 0 0 1.5px rgba(255, 255, 255, 0.58);
  text-shadow: 0 0 5px rgba(255, 255, 255, 0.45);
  color: #fff;
}
.lane-block.has-ov { box-shadow: inset 0 -2px 0 rgba(255, 210, 64, 0.85); }
.lane-block.now {
  border-color: #fff; background: var(--spk-bg-hi, rgba(124, 196, 255, 0.4));
  box-shadow: 0 0 0 1px rgba(255, 255, 255, 0.85); z-index: 3;
}
.lane-block.ov-linked { border-color: var(--gold); background: rgba(255, 210, 64, 0.3); z-index: 4; }
.tl-strip {
  position: absolute; top: 0; bottom: 0; left: 0; width: 300%;
  will-change: transform;
}
.jump-line {
  position: absolute; top: 0; bottom: 0; width: 0;
  border-left: 1.5px dashed rgba(255, 210, 64, 0.36);
  pointer-events: none; z-index: 5; transition: border-color .18s, box-shadow .18s;
}
.jump-line.is-soon {
  border-left-color: #ffd240;
  box-shadow: 0 0 8px rgba(255, 210, 64, 0.55);
}
.land-line {
  position: absolute; top: 0; bottom: 0; width: 0;
  border-left: 1px dotted rgba(124, 196, 255, 0.28);
  pointer-events: none; z-index: 4;
}
.jump-cue {
  position: absolute; top: 1px; transform: translateX(-100%);
  margin-left: -3px; padding: 0 .28rem; border-radius: 3px;
  font: 800 .64rem/1.25 var(--mono); font-variant-numeric: tabular-nums;
  color: rgba(255, 210, 64, 0.72); background: rgba(24, 18, 5, 0.78);
  border: 1px solid rgba(255, 210, 64, 0.34);
  pointer-events: none; z-index: 7; white-space: nowrap;
  transition: background .15s, color .15s, border-color .15s;
}
.jump-cue.is-soon {
  color: #111; background: #ffd240; border-color: #fff;
  box-shadow: 0 0 10px rgba(255, 210, 64, 0.55);
}
.land-notch {
  position: absolute; top: 1px; margin-left: 2px; padding: 0 .2rem;
  font: 800 .62rem/1.2 var(--mono); color: rgba(124, 196, 255, 0.65);
  pointer-events: none; z-index: 5;
}
.anchor-notch {
  position: absolute; top: 1px; transform: translateX(-50%);
  padding: 0 .24rem; border-radius: 3px;
  font: 800 .6rem/1.2 var(--mono); color: #7cc4ff;
  background: rgba(10, 18, 30, 0.84); border: 1px solid rgba(124, 196, 255, 0.45);
  pointer-events: none; z-index: 5; white-space: nowrap;
}
.lane-playhead {
  position: absolute; top: 0; bottom: 0; width: 2px; background: var(--red);
  box-shadow: 0 0 8px rgba(255, 71, 71, 0.7); pointer-events: none; z-index: 6;
}
.lanes-empty {
  padding: .55rem .9rem; font-size: .82rem; color: #cbd5e1; text-align: center;
  background: rgba(12, 15, 21, 0.85); cursor: context-menu;
}

.lanes-bar {
  display: flex; flex-wrap: wrap; align-items: center; gap: .32rem .55rem;
  padding: .34rem .58rem; background: #0d1015; border-top: 1px solid #20252e;
}
.lanes-status {
  flex: 1 1 8rem; min-width: 0; font-size: .8rem;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.lanes-status .ov-badge { color: var(--gold); font-weight: 800; margin-right: .35rem; }
.lanes-tools { display: flex; flex-wrap: wrap; align-items: center; gap: .28rem; margin-left: auto; }
.lanes-tools button, .lanes-tools select { padding: .18rem .44rem; font-size: .79rem; }
.lanes-tools label { display: inline-flex; align-items: center; gap: .26rem; font-size: .79rem; font-weight: 700; }

.lanes-minimap-wrap {
  position: relative; height: 22px; background: #050608;
  border-top: 1px solid #20252e; cursor: pointer;
}
.lanes-minimap { display: block; width: 100%; height: 22px; }
.minimap-viewport {
  position: absolute; top: 0; bottom: 0; border: 1px solid #fff;
  background: rgba(255, 255, 255, 0.14); pointer-events: none;
}
.minimap-playhead {
  position: absolute; top: 0; bottom: 0; width: 2px; background: var(--red);
  pointer-events: none;
}

/* Context menu & Config popovers (spacious, readable, plain-English) */
.stream-ctx-menu, .cfg-popover {
  position: fixed; z-index: 260; min-width: 19.5rem; max-width: 26rem;
  max-height: calc(100vh - 20px); overflow-y: auto;
  background: #10151f; border: 1px solid #425066; border-radius: 10px;
  box-shadow: 0 18px 44px rgba(0, 0, 0, 0.78); padding: .42rem 0;
  color: #f8fafc; font-size: .9rem; line-height: 1.35; user-select: none;
}
.stream-ctx-menu.is-dragging-pop, .cfg-popover.is-dragging-pop {
  border-color: #7cc4ff; box-shadow: 0 22px 54px rgba(0, 0, 0, 0.88);
}
.ctx-head {
  display: flex; align-items: center; gap: .5rem; padding: .42rem .95rem .54rem;
  font-size: .93rem; font-weight: 800; color: #e2efff; border-bottom: 1px solid #222b3a;
  cursor: move; touch-action: none;
}
.ctx-head::before {
  content: "⋮⋮"; color: #64748b; font-size: .82rem; letter-spacing: -1px; flex: 0 0 auto;
}
.ctx-head:hover::before { color: #9ec5fe; }
.ctx-head-close {
  margin-left: auto; padding: .1rem .48rem; font-size: .9rem; line-height: 1.25;
  border: 1px solid #334155; border-radius: 6px; background: transparent; color: #cbd5e1;
}
.ctx-head-close:hover { background: #1e293b; color: #fff; border-color: #64748b; }
.ctx-sec {
  padding: .62rem 1rem .26rem; font-size: .72rem; font-weight: 800;
  text-transform: uppercase; letter-spacing: .06em; color: #94a3b8;
}
.ctx-sep { height: 1px; background: #222b3a; margin: .48rem 0; }
.ctx-item {
  display: flex; align-items: center; gap: .6rem; width: 100%; border: 0;
  border-radius: 0; background: transparent; color: #f8fafc; text-align: left;
  padding: .52rem 1rem; font-size: .88rem; cursor: pointer;
}
.ctx-item:hover { background: #1b2436; }
.ctx-item.ctx-danger { color: #fca5a5; }
.ctx-item .ctx-act {
  margin-left: auto; font: 700 .74rem/1.2 var(--mono); padding: .1rem .42rem;
  border-radius: 4px; border: 1px solid #3c4657; color: #cbd5e1;
}
.ctx-item.is-on .ctx-act { border-color: #68c77b; color: #7ee787; background: #112416; }
.ctx-item.is-off .ctx-act { border-color: #7cc4ff; color: #7cc4ff; background: #0f1c2e; }
.ctx-inline-bar {
  display: flex; flex-wrap: wrap; align-items: center; gap: .42rem;
  padding: .34rem 1rem .44rem;
}
.ctx-opt-row {
  display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
  gap: .45rem .7rem; padding: .42rem 1rem;
}
.ctx-opt-lbl { font-size: .86rem; font-weight: 600; color: #e2e8f0; }
.ctx-opt-btns { display: inline-flex; flex-wrap: wrap; gap: .32rem; }
.ctx-inline-lbl {
  font-size: .82rem; font-weight: 700; color: #cbd5e1; margin-right: .2rem;
  min-width: 5.2rem;
}
.ctx-meta {
  margin-left: auto; font: 700 .8rem/1.2 var(--mono); color: #cbd5e1; min-width: 2.6rem; text-align: right;
}
.ctx-chip-btn {
  padding: .28rem .64rem; font-size: .82rem; font-weight: 700;
  border-radius: 6px; border: 1px solid #3a4659; background: #161d2b; color: #f1f5f9;
  cursor: pointer;
}
.ctx-chip-btn:hover:not(:disabled) { background: #222e44; border-color: #7cc4ff; color: #fff; }
.ctx-chip-btn.is-on { border-color: #68c77b; background: #132c1a; color: #86efac; }
.ctx-chip-btn.is-off { border-color: #4b5c74; background: #131926; color: #cbd5e1; }
.ctx-slider-row {
  display: flex; align-items: center; gap: .65rem; padding: .42rem 1rem;
}
.ctx-slider-row input[type="range"] { flex: 1 1 7rem; min-width: 6rem; }
.ctx-check-row {
  display: flex; align-items: flex-start; gap: .68rem; padding: .48rem 1rem;
  cursor: pointer; font-size: .88rem;
}
.ctx-check-row:hover { background: #182235; }
.ctx-check-row input[type="checkbox"] {
  margin: .14rem 0 0; width: 16px; height: 16px; flex: 0 0 auto;
  accent-color: #7cc4ff; cursor: pointer;
}
.ctx-check-txt { flex: 1 1 auto; min-width: 0; }
.ctx-check-main { display: block; font-weight: 600; color: #fff; }
.ctx-sub { display: block; font-size: .76rem; color: #94a3b8; margin-top: 1px; line-height: 1.3; }
.ctx-check-hint { margin-left: auto; font-size: .74rem; color: #94a3b8; font-family: var(--mono); }
.ctx-check-actions { display: inline-flex; align-items: center; gap: .25rem; margin-left: auto; flex: 0 0 auto; }
.ctx-tabs {
  display: flex; flex-wrap: wrap; gap: .38rem; padding: .52rem .9rem;
  border-bottom: 1px solid #222b3a; background: #0c1018;
}
.ctx-tab {
  display: inline-flex; align-items: center; gap: .36rem;
  padding: .28rem .66rem; font-size: .84rem; font-weight: 700;
  border-radius: 6px; border: 1px solid #334155; background: #141b28; color: #cbd5e1;
}
.ctx-tab:hover { border-color: #7cc4ff; color: #fff; }
.ctx-tab.is-on { border-color: var(--spk-color, #7cc4ff); background: #19283e; color: #fff; }
.ctx-lock-bar {
  display: flex; align-items: center; gap: .38rem; padding: .48rem .9rem;
  border-bottom: 1px solid #222b3a; background: #0c1018;
}
.ctx-lock-bar .ctx-chip-btn { flex: 1 1 0; text-align: center; }
.ctx-head-pill {
  margin-left: auto; padding: .14rem .48rem; font-size: .74rem; font-weight: 700;
  border-radius: 5px; border: 1px solid #3a4659; background: #161d2b; color: #cbd5e1;
  cursor: pointer; white-space: nowrap;
}
.ctx-head-pill:hover { background: #222e44; border-color: #7cc4ff; color: #fff; }
.ctx-head-pill + .ctx-head-close { margin-left: .25rem; }
.ctx-mode-list { display: flex; flex-direction: column; gap: .42rem; padding: .35rem .9rem .45rem; }
.ctx-mode-card {
  display: block; width: 100%; text-align: left; padding: .55rem .75rem;
  border-radius: 8px; border: 1px solid #334155; background: #141b28; color: #f1f5f9;
  cursor: pointer;
}
.ctx-mode-card:hover { border-color: #7cc4ff; background: #1a2436; }
.ctx-mode-card.is-on { border-color: #68c77b; background: #122819; }
.ctx-mode-title { display: block; font-size: .88rem; font-weight: 800; color: #fff; }
.ctx-mode-card.is-on .ctx-mode-title { color: #86efac; }
.ctx-mode-desc { display: block; font-size: .76rem; color: #cbd5e1; margin-top: 2px; line-height: 1.32; }
.ctx-more { border-top: 1px solid #222b3a; margin-top: .38rem; }
.ctx-more > summary {
  padding: .55rem 1rem; font-size: .82rem; font-weight: 700; color: #9ec5fe;
  cursor: pointer; list-style: none; display: flex; align-items: center; gap: .4rem;
}
.ctx-more > summary::-webkit-details-marker { display: none; }
.ctx-more > summary::before { content: "▸"; font-size: .78rem; transition: transform .15s; }
.ctx-more[open] > summary::before { transform: rotate(90deg); }
.ctx-more > summary:hover { background: #172030; color: #fff; }
.ctx-more-body { padding: .15rem 0 .4rem; }
.rc-mini-btn {
  padding: .16rem .46rem; font-size: .78rem; font-weight: 700; line-height: 1.25;
  border-radius: 5px; border: 1px solid #3a4659; background: #182130; color: #e2e8f0;
}
.rc-mini-btn:hover:not(:disabled) { border-color: #7cc4ff; color: #fff; background: #223047; }
.rc-mini-btn.rc-del { color: #fca5a5; }

.lane-pulse {
  position: absolute; top: 8px; bottom: 8px; min-width: 6px; border-radius: 4px;
  border: 1px dashed var(--spk-color, #7cc4ff); background: var(--spk-bg, rgba(124, 196, 255, 0.14));
  opacity: .72; pointer-events: auto; z-index: 2; cursor: pointer;
}
.lane-pulse.has-lbl {
  border-style: solid; border-color: rgba(255, 133, 162, 0.72);
  background: rgba(255, 133, 162, 0.18); opacity: .95; overflow: visible; z-index: 3;
}
.lane-pulse .pulse-lbl {
  position: absolute; left: 2px; top: 50%; transform: translateY(-50%);
  white-space: nowrap; font-size: .68rem; font-weight: 700; line-height: 1.1;
  padding: .1rem .34rem; border-radius: 999px;
  background: rgba(24, 14, 22, 0.9); border: 1px solid rgba(255, 133, 162, 0.62);
  color: #ffc2d4; pointer-events: none;
}
.lane-word.has-vocab { cursor: pointer; }
.word-inspector {
  display: flex; flex-wrap: wrap; align-items: baseline; gap: .35rem .65rem;
  padding: .46rem .7rem; background: #121722; border-top: 1px solid #2a3444;
  border-left: 3px solid var(--accent); font-size: .88rem;
}
.wi-ja { font-size: 1.25rem; font-weight: 700; color: #fff; line-height: 1.6; }
.wi-read { font-family: var(--mono); font-size: .82rem; color: #a9d6ff; }
.wi-gloss { font-weight: 800; color: #fff; }
.wi-role { font-size: .8rem; color: #cbd5e1; }
.wi-note { font-size: .82rem; color: #fde68a; flex: 1 1 16rem; }
.wi-btns { display: inline-flex; gap: .3rem; margin-left: auto; }
.wi-btns button { font-size: .76rem; padding: .12rem .45rem; }

.transcript {
  margin-top: .65rem; padding: .58rem .72rem; border: 1px solid var(--border);
  border-radius: 7px; background: var(--panel);
}
.transcript-controls { display: flex; flex-wrap: wrap; align-items: center; gap: .36rem; }
.transcript-controls label { display: inline-flex; align-items: center; gap: .28rem; font-size: .8rem; font-weight: 700; }
.transcript-controls button, .transcript-controls select, .transcript-controls input {
  font-size: .81rem; padding: .2rem .44rem;
}
.transcript-search { flex: 1 1 10rem; min-width: 7.5rem; }
.caption-box {
  margin-top: .42rem; border: 1px solid #222730; border-radius: 6px;
  background: #08090c; max-height: 28rem; overflow-y: auto;
}
.segment {
  display: grid; grid-template-columns: 4.5rem 7rem minmax(0, 1fr); gap: .48rem;
  align-items: baseline; padding: .38rem .58rem; border-bottom: 1px solid #191d24; cursor: pointer;
}
.segment:last-child { border-bottom: 0; }
.segment:hover { background: #141820; }
.segment.ov-child {
  background: #0d1017; box-shadow: inset 3px 0 var(--spk-color, #a9d6ff);
  padding-left: .8rem;
}
.segment.ov-linked { background: #242110 !important; box-shadow: inset 4px 0 var(--gold); }
.segment.now { background: #18271c; box-shadow: inset 4px 0 #68c77b; }
.segment.match { background: #28230f; }
.segment-time { font: 700 .84rem/1.4 var(--mono); font-variant-numeric: tabular-nums; white-space: nowrap; }
.ov-mark {
  display: inline-block; margin-left: .22rem; padding: 0 .2rem; border-radius: 3px;
  font: 800 .72rem/1.25 var(--mono); color: var(--gold); border: 1px solid #8a6e14; background: #1d1604;
}
.segment-speaker {
  display: inline-flex; align-items: center; gap: .32rem;
  color: var(--spk-color, #a9d6ff); font-size: .84rem; font-weight: 800;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.segment-text { line-height: 1.46; }
.segment-ja { font-size: 1.02rem; line-height: 2.05; }
html.no-furigana .segment-ja { line-height: 1.5; }
.segment-ww {
  margin-top: .16rem; font-size: .78rem; line-height: 1.45; color: #bcd0ea;
  display: flex; flex-wrap: wrap; gap: .15rem .45rem;
}
.segment-ww .ww-pair { white-space: nowrap; cursor: pointer; }
.segment-ww .ww-pair:hover { color: #fff; text-decoration: underline; }
.segment-ww .ww-ja { color: #90b4e8; margin-right: .15rem; }
.segment-std { margin-top: .16rem; font-size: .84rem; line-height: 1.4; color: #a9d6ff; }
.segment-en { margin-top: .2rem; font-size: .88rem; line-height: 1.42; color: #e2e8f0; }
.segment-fields {
  margin-top: .22rem; display: flex; flex-wrap: wrap; gap: .25rem;
}
.seg-field-chip {
  display: inline-flex; align-items: center; gap: .22rem; padding: .04rem .36rem;
  border-radius: 4px; border: 1px solid var(--trk-color, #7cc4ff);
  background: #111622; font-size: .74rem; color: #e2e8f0;
}
.seg-field-chip strong { color: var(--trk-color, #7cc4ff); }

.vocab-panel {
  margin-top: .7rem; padding: .6rem .75rem; border: 1px solid var(--border);
  border-radius: 7px; background: var(--panel);
}
.vocab-bar { display: flex; flex-wrap: wrap; align-items: center; gap: .38rem .5rem; }
.vocab-bar h2 { margin: 0; font-size: .95rem; }
.vocab-count { font: 700 .8rem/1.3 var(--mono); color: #9ec5fe; margin-right: .25rem; }
.vocab-bar select, .vocab-bar input, .vocab-bar button { font-size: .82rem; padding: .2rem .46rem; }
.vocab-bar input[type="search"] { flex: 1 1 11rem; min-width: 8rem; }
.vocab-list { margin-top: .5rem; display: grid; gap: .32rem; max-height: 30rem; overflow-y: auto; }
.vocab-row {
  display: grid; grid-template-columns: minmax(9rem, 13rem) 4.6rem minmax(0, 1fr) auto auto;
  gap: .45rem .65rem; align-items: baseline; padding: .38rem .55rem;
  border: 1px solid #222730; border-radius: 5px; background: #10131a; font-size: .86rem;
}
.vocab-row.is-known { opacity: .55; }
.v-word { display: flex; flex-wrap: wrap; align-items: baseline; gap: .15rem .4rem; }
.v-ja { font-size: 1.12rem; font-weight: 700; color: #fff; line-height: 1.7; }
html.no-furigana .v-ja { line-height: 1.35; }
.v-read { font-family: var(--mono); font-size: .76rem; color: #9ec5fe; }
.v-diff {
  display: inline-block; text-align: center; padding: .04rem .34rem; border-radius: 4px;
  font: 800 .72rem/1.3 var(--mono); text-transform: uppercase; border: 1px solid #475569;
  color: #fff; background: #181e29; white-space: nowrap;
}
.vd-mtg, .vd-domain, .vd-ar { border-color: #ffd240; color: #ffd240; background: #241c06; }
.vd-slang, .vd-econ { border-color: #ff85a2; color: #ff85a2; background: #261018; }
.vd-n1, .vd-c1 { border-color: #d2a8ff; color: #d2a8ff; background: #1e132b; }
.vd-n2, .vd-b2 { border-color: #7cc4ff; color: #7cc4ff; background: #102033; }
.vd-n3, .vd-b1 { border-color: #7ee787; color: #7ee787; background: #102414; }
.vd-basic { border-color: #64748b; color: #cbd5e1; background: #141820; }
.v-meaning { line-height: 1.42; }
.v-gloss { font-weight: 700; color: #fff; }
.v-role { font-size: .78rem; color: #b6c4d8; margin-left: .35rem; }
.v-note { display: block; margin-top: .12rem; font-size: .8rem; color: #fde68a; }
.v-times { display: flex; flex-wrap: wrap; gap: .22rem; justify-content: flex-end; max-width: 14rem; }
.v-time {
  font: 700 .76rem/1.25 var(--mono); padding: .08rem .34rem; border-radius: 4px;
  color: #7cc4ff; border: 1px solid #2b384d; background: #0c111a;
}
.v-time:hover { background: #182336; border-color: #7cc4ff; }
.v-known { font-size: .76rem; padding: .1rem .4rem; white-space: nowrap; }
.v-known[aria-pressed="true"] { border-color: #68c77b; background: #142618; color: #7ee787; }
.word { border-radius: 3px; }
.word:hover { background: #554b19; }
.word.word-ov { border-bottom: 2px solid var(--ov-color, var(--gold)); padding-bottom: 1px; }
.word.word-ov-hi { background: rgba(255, 210, 64, 0.28); }
.word.word-now { background: #2e5937; }
.ov-chip {
  display: inline-block; margin: 0 .22rem; padding: .02rem .38rem; border-radius: 4px;
  border: 1px solid var(--ov-color, var(--gold)); background: #12151b; color: #fff;
  font-size: .8em; line-height: 1.35; cursor: pointer; white-space: nowrap; max-width: 22rem;
  overflow: hidden; text-overflow: ellipsis; vertical-align: -0.12em;
}
.ov-chip strong { color: var(--ov-color, var(--gold)); }

.notes-panel {
  margin-top: .7rem; padding: .55rem .75rem; border: 1px solid var(--border);
  border-radius: 7px; background: var(--panel);
}
.notes-bar { display: flex; flex-wrap: wrap; align-items: center; gap: .38rem; }
.notes-bar h2 { margin: 0; font-size: .92rem; margin-right: .25rem; }
.notes-bar input.note-title-in { flex: 0 1 12rem; min-width: 8rem; font-size: .84rem; }
.notes-bar input.note-text-in { flex: 1 1 14rem; min-width: 10rem; font-size: .84rem; }
.notes-bar select, .notes-bar button { font-size: .82rem; }
.ann-filter-bar {
  display: flex; flex-wrap: wrap; align-items: center; gap: .38rem;
  margin-top: .45rem; padding-top: .45rem; border-top: 1px solid #1e232c;
}
.ann-filter-bar label { display: inline-flex; align-items: center; gap: .28rem; font-size: .8rem; font-weight: 700; }
.ann-filter-bar select, .ann-filter-bar button { font-size: .8rem; padding: .18rem .46rem; }
.ann-filter-bar .ann-actions { display: flex; flex-wrap: wrap; gap: .32rem; margin-left: auto; }
.notes-list { margin-top: .45rem; display: grid; gap: .3rem; }
.notes-list:empty { display: none; }
.note-row {
  display: grid; grid-template-columns: 4.5rem 10.5rem minmax(0, 1fr) auto; gap: .5rem;
  align-items: baseline; padding: .34rem .5rem; border: 1px solid #222730;
  border-left: 3px solid var(--cat-color, var(--accent)); border-radius: 4px;
  background: #101319; font-size: .85rem;
}
.note-row.ann-active { background: #182332; border-color: var(--cat-color, var(--accent)); }
.note-row .nt-time { font: 700 .84rem/1.3 var(--mono); color: #7cc4ff; cursor: pointer; white-space: nowrap; }
.note-row .nt-tag {
  font-weight: 800; font-size: .78rem; color: var(--cat-color, var(--gold));
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.note-row .nt-body { line-height: 1.42; }
.note-row .nt-title { font-weight: 800; color: #fff; margin-right: .35rem; }
.note-row .nt-src {
  display: inline-block; margin-left: .3rem; padding: 0 .28rem; border-radius: 3px;
  border: 1px solid #3c4657; font: 700 .68rem/1.25 var(--mono); color: #fff;
  vertical-align: middle;
}
.note-row .nt-btns { display: inline-flex; gap: .25rem; }
.note-row .nt-edit, .note-row .nt-del { padding: .08rem .38rem; font-size: .76rem; }
.note-edit-form {
  grid-column: 1 / -1; display: grid; gap: .35rem; margin-top: .3rem;
  padding-top: .35rem; border-top: 1px solid #242a35;
}
.note-edit-row { display: flex; flex-wrap: wrap; gap: .35rem; align-items: center; }
.note-edit-form input, .note-edit-form select, .note-edit-form textarea {
  font: inherit; font-size: .84rem; color: #fff; background: #0a0c10;
  border: 1px solid #3f4857; border-radius: 4px; padding: .24rem .45rem;
}
.note-edit-form input.ed-time { width: 5.5rem; font-family: var(--mono); }
.note-edit-form input.ed-title { flex: 1 1 12rem; }
.note-edit-form textarea.ed-note { width: 100%; min-height: 3.2rem; resize: vertical; }

@media (min-width: 1040px) {
  main.split-view {
    display: grid;
    grid-template-columns: var(--split-col-w, minmax(22rem, min(62vw, 960px))) minmax(20rem, 1fr);
    column-gap: .75rem; row-gap: .5rem; align-items: start;
  }
  main.split-view > .player-wrap { grid-column: 1; grid-row: 1; }
  main.split-view > .transcript {
    grid-column: 2; grid-row: 1; margin: 0;
    display: flex; flex-direction: column; overflow: hidden;
  }
  main.split-view > .transcript .caption-box { flex: 1 1 0; max-height: none; min-height: 0; }
  main.split-view > .viz-stage { grid-column: 1 / -1; grid-row: 2; margin-top: 0; }
  main.split-view > .vocab-panel,
  main.split-view > .notes-panel { grid-column: 1 / -1; margin-top: 0; }

  main.rows-beside {
    display: grid; column-gap: .75rem; row-gap: .55rem; align-items: start;
  }
  main.rows-beside.rows-left {
    grid-template-columns: var(--rows-side-w, 40%) minmax(0, 1fr);
  }
  main.rows-beside.rows-right {
    grid-template-columns: minmax(0, 1fr) var(--rows-side-w, 40%);
  }
  main.rows-beside.rows-left > .viz-stage { grid-column: 1; grid-row: 1; margin: 0; }
  main.rows-beside.rows-left > .player-wrap { grid-column: 2; grid-row: 1; }
  main.rows-beside.rows-right > .player-wrap { grid-column: 1; grid-row: 1; }
  main.rows-beside.rows-right > .viz-stage { grid-column: 2; grid-row: 1; margin: 0; }
  main.rows-beside > .transcript,
  main.rows-beside > .vocab-panel,
  main.rows-beside > .notes-panel { grid-column: 1 / -1; margin-top: 0; }
}
@media (max-width: 760px) {
  .lanes-stage { --lane-gutter: 8.5rem; }
  .segment { grid-template-columns: 4.2rem 5.8rem minmax(0, 1fr); gap: .38rem; }
  .note-row { grid-template-columns: 4rem 6rem minmax(0, 1fr) auto; }
  .vocab-row { grid-template-columns: minmax(0, 1fr) auto; }
  .v-times { grid-column: 1 / -1; justify-content: flex-start; max-width: none; }
}
"""

APP_JS = r"""(() => {
  'use strict';

  const SPEAKER_PALETTE = [
    {fg: '#7cc4ff', bg: 'rgba(124,196,255,0.20)', bgHi: 'rgba(124,196,255,0.40)'},
    {fg: '#ffb84d', bg: 'rgba(255,184,77,0.20)',  bgHi: 'rgba(255,184,77,0.40)'},
    {fg: '#7ee787', bg: 'rgba(126,231,135,0.20)', bgHi: 'rgba(126,231,135,0.40)'},
    {fg: '#d2a8ff', bg: 'rgba(210,168,255,0.20)', bgHi: 'rgba(210,168,255,0.40)'},
    {fg: '#ff85a2', bg: 'rgba(255,133,162,0.20)', bgHi: 'rgba(255,133,162,0.40)'},
    {fg: '#66e3d8', bg: 'rgba(102,227,216,0.20)', bgHi: 'rgba(102,227,216,0.40)'},
  ];
  const UNASSIGNED = {fg: '#a9d6ff', bg: 'rgba(169,214,255,0.16)', bgHi: 'rgba(169,214,255,0.36)'};
  const YT_ORIGIN = 'https://www.youtube-nocookie.com';
  const FLOAT_WINDOW_MAX = 14;

  let doc = null;
  let model = null;
  let iframe = null;
  let ytReady = false;
  let ytPlaying = false;
  let ytTime = 0;
  let ytStamp = 0;
  let ytRate = 1;
  let ytAvailRates = [];
  let desiredRate = Math.round(Math.max(0.25, Math.min(2.0, Number(localStorage.getItem('ovpub.rate')) || 1)) * 20) / 20;
  let ratePending = false;
  let coarseRateSnap = false;
  let speedCheckTimer = 0;
  let pendingHashSeek = parseHashTime();
  let pendingUserSeek = null;

  let rowByIndex = new Map();
  let activeKey = '';
  let activeWordSpans = [];
  let hoveredIndices = null;
  let hoveredKey = '';

  let lanesWindow = Number(localStorage.getItem('ovpub.window')) || 20;
  let lanesFollow = true;
  let showMinimap = localStorage.getItem('ovpub.minimap') === 'true';
  let showBadges = localStorage.getItem('ovpub.badges') === 'true';
  let showAnnotations = false;
  let splitView = localStorage.getItem('ovpub.split') !== 'false';
  let autoScroll = localStorage.getItem('ovpub.autoScroll') !== 'false';
  let syncSpeakers = localStorage.getItem('ovpub.syncSpeakers') !== 'false';
  let lastEditedSpeaker = '';

  // Stage & monitor layout settings (persisted globally)
  const DEFAULT_STAGE_CFG = {
    videoScale: 1.0,        // 0.40 .. 1.00 (strictly aspect-contained, never overzooms)
    videoAlignX: 'center',  // 'left' | 'center' | 'right'
    videoAlignY: 'center',  // 'top' | 'center' | 'bottom'
    videoAspect: '16:9',    // '16:9' | '4:3' | '21:9'
    rowsSide: 'below',      // 'below' | 'left' | 'right'
    rowsSidePct: 40,        // 25 .. 55 (% page width when rowsSide is 'left' or 'right')
    rowsWidthMode: 'full',  // 'video' (match video) | 'full' | 'custom'
    rowsWidthPct: 75,       // 40 .. 100 (when rowsWidthMode === 'custom')
    rowsAlign: 'center',    // 'left' | 'center' | 'right' (when rowsWidthMode === 'custom')
    gutterPx: 0,            // 0 = responsive default (200..270px), or 120..380px
    fsDock: 'bottom',       // 'bottom' | 'left' | 'right' | 'top' | 'off' (float only)
    fsDockH: 0,             // 0 = auto, >0 = explicit px dragged via splitter
    winStageH: 0,           // 0 = auto single-screen fit, >0 = dragged px
    timerPos: 'bottom',     // 'bottom' (DEFAULT) | 'top' | 'hidden'
    handlesMode: 'hover',   // 'hover' | 'show' | 'hidden' (locked)
  };
  let stageCfg = loadJsonStorage('ovpub.stageCfg', DEFAULT_STAGE_CFG);

  // Meta-label settings for prosody badges ('loud', 'falsetto', pitch, pace, etc.)
  const DEFAULT_META_LABELS = {
    enabled: true,
    format: 'words',        // 'words' | 'numeric' | 'both'
    position: 'br',         // 'br' | 'tr' | 'tl'
    sensitivity: 'normal',  // 'strict' | 'normal' | 'all'
    maxPerBlock: 1,         // 1 | 2
    kinds: {
      falsetto: true,
      high: true,
      low: true,
      loud: true,
      quiet: true,
      fast: true,
      slow: false,
    },
  };
  let metaLabels = loadMetaLabels();

  function loadJsonStorage(key, defaults) {
    try {
      const raw = JSON.parse(localStorage.getItem(key) || 'null');
      if (raw && typeof raw === 'object') return {...defaults, ...raw};
    } catch {}
    return {...defaults};
  }
  function saveStageCfg() {
    localStorage.setItem('ovpub.stageCfg', JSON.stringify(stageCfg));
  }
  const DEFAULT_SCROLL_CFG = {
    mode: 'page-slide',     // 'smooth' | 'page-slide' | 'page-snap'
    jumpAt: 0.85,           // 0.60 .. 0.95 (Page trigger fraction)
    landAt: 0.20,           // 0.05 .. 0.45 (Page landing / Smooth playhead anchor fraction)
    showGuide: true,        // show jump line, landing mark & live countdown
    slideMs: 280,           // gentle slide transition duration in page-slide mode
  };
  let scrollCfg = (() => {
    const c = loadJsonStorage('ovpub.scrollCfg', DEFAULT_SCROLL_CFG);
    if (!['smooth', 'page-slide', 'page-snap'].includes(c.mode)) c.mode = DEFAULT_SCROLL_CFG.mode;
    c.jumpAt = Math.max(0.55, Math.min(0.95, Number(c.jumpAt) || DEFAULT_SCROLL_CFG.jumpAt));
    const maxLand = c.mode === 'smooth' ? 0.80 : Math.min(0.45, c.jumpAt - 0.15);
    c.landAt = Math.max(0.05, Math.min(maxLand, Number(c.landAt) || DEFAULT_SCROLL_CFG.landAt));
    c.showGuide = c.showGuide !== false;
    c.slideMs = Math.max(120, Math.min(600, Number(c.slideMs) || DEFAULT_SCROLL_CFG.slideMs));
    return c;
  })();
  function saveScrollCfg() {
    localStorage.setItem('ovpub.scrollCfg', JSON.stringify(scrollCfg));
  }
  function syncScrollButton() {
    const btn = document.getElementById('open-scroll-menu');
    if (!btn) return;
    const lbl = scrollCfg.mode === 'smooth' ? 'Smooth' : scrollCfg.mode === 'page-snap' ? 'Snap' : 'Page';
    btn.textContent = 'Scroll: ' + lbl;
    btn.setAttribute('aria-pressed', String(scrollCfg.mode === 'smooth'));
  }
  function loadMetaLabels() {
    try {
      const raw = JSON.parse(localStorage.getItem('ovpub.metaLabels') || 'null');
      if (raw && typeof raw === 'object') {
        return {
          ...DEFAULT_META_LABELS,
          ...raw,
          kinds: {...DEFAULT_META_LABELS.kinds, ...(raw.kinds || {})},
        };
      }
    } catch {}
    return {...DEFAULT_META_LABELS, kinds: {...DEFAULT_META_LABELS.kinds}};
  }
  function saveMetaLabels() {
    localStorage.setItem('ovpub.metaLabels', JSON.stringify(metaLabels));
  }

  let hasStudy = false;
  let isCjk = false;
  let showFurigana = localStorage.getItem('ovpub.furigana') !== 'false';
  let showGloss = localStorage.getItem('ovpub.gloss') !== 'false';
  let showEnglish = localStorage.getItem('ovpub.english') !== 'false';
  let vocabById = new Map();
  let knownVocab = new Set();
  let vocabDiff = localStorage.getItem('ovpub.vocabDiff') || 'n3+';
  let vocabSort = 'first';
  let hideKnown = localStorage.getItem('ovpub.hideKnown') !== 'false';
  let inspectedVocabId = null;

  const DIFF_LABELS = {
    mtg: 'Game term', domain: 'Domain term', slang: 'Slang', n1: 'Advanced (N1)', n2: 'Upper-Int (N2)', n3: 'Intermediate (N3)', basic: 'Basic',
    ar: 'Argentinian', econ: 'Politics / Econ', c1: 'Advanced (C1)', b2: 'Upper-Int (B2)', b1: 'Intermediate (B1)',
  };
  const DIFF_ORDER = {
    mtg: 5, domain: 5, ar: 5, slang: 4, econ: 4, n1: 3, c1: 3, n2: 2, b2: 2, n3: 1, b1: 1, basic: 0,
  };

  // Unified subcomponent/stream registry (built-in speech/study + analysis + delivery + custom --tracks)
  let AVAILABLE_STREAMS = [];
  let STREAM_MAP = new Map();
  let STREAM_ORDER = new Map();
  let CUSTOM_TRACKS = [];
  let CUSTOM_TRACK_MAP = new Map();

  // Independent per-speaker state (order, dock/float placement, per-speaker geometry & subcomponents)
  let speakerOrder = [];
  let speakerConfigs = {};
  let ctxMenuState = null;
  let openPopoverKind = ''; // '' | 'layout' | 'labels' | 'scroll' | 'all-speakers' | 'speaker:<name>'
  const openMoreSections = new Set();
  let suppressDocClickUntil = 0;

  let hasProsody = false;
  let prosodyDt = 0.06;
  let prosodyByIndex = new Map();
  let prosodySpeakers = {};
  let showTone = localStorage.getItem('ovpub.tone') !== 'false';

  const DEFAULT_CATEGORIES = [
    {id: 'overlap', label: 'Cooperative overlap', color: '#ffd240'},
    {id: 'reaction', label: 'Vocal reaction / response cry', color: '#ff85a2'},
    {id: 'buy-in', label: 'Decision buy-in / ratification', color: '#7ee787'},
    {id: 'counterfactual', label: 'Challenging habit / counterfactual', color: '#7cc4ff'},
    {id: 'humility', label: 'Post-decision humility', color: '#d2a8ff'},
    {id: 'scoping', label: 'Scoped disagreement', color: '#66e3d8'},
    {id: 'risk-bound', label: 'Worst-case / risk bounding', color: '#ffa07a'},
    {id: 'repair', label: 'Self-repair & blame-free absorb', color: '#9be9a8'},
    {id: 'shorthand', label: 'Conceptual pact / shorthand', color: '#a9d6ff'},
    {id: 'zoom-out', label: 'Tactical ↔ macro synthesis', color: '#f5e050'},
    {id: 'completion', label: 'Joint completion & cognitive space', color: '#c9b3ff'},
    {id: 'banter', label: 'Tension release / humor', color: '#ff9e64'},
    {id: 'collision', label: 'Breakdown / collision (control)', color: '#ff6b6b'},
    {id: 'other', label: 'Other', color: '#ffffff'},
  ];

  let categories = DEFAULT_CATEGORIES;
  let catMap = new Map(DEFAULT_CATEGORIES.map(c => [c.id, c]));
  let seedAnnotations = [];
  let annState = {edits: {}, deleted: [], added: []};
  let annFilter = 'all';
  let editingAnnId = null;
  let lastLiveAnnId = '';

  let lanesWinStart = 0;
  let lanesBufStart = 0;
  let lanesBufDur = 60;
  let renderedBufStart = -9999;
  let renderedWinDur = -1;
  let lastLaneTrackPx = 0;
  let stripEls = [];
  let playheadEls = [];
  let jumpLineEls = [];
  let jumpCueEls = [];
  let landLineEls = [];
  let landNotchEls = [];
  let anchorNotchEls = [];
  let blockElsByIndex = new Map();
  let mainPageAnim = null; // {from, to, t0, dur}
  let lastClockStr = '';

  // Per-floating-speaker render tracking
  let floatRenderState = new Map(); // spk -> {winStart, bufStart, bufDur, winDur, trackPx, stripEls, playheadEls, jumpLineEls, jumpCueEls, landLineEls, landNotchEls, anchorNotchEls, blockElsByIndex, clockEl, anim}

  let laneMeasureCtx = null;
  let laneMeasureFont = '';
  let rafId = 0;

  function cancelAllPageAnims() {
    mainPageAnim = null;
    for (const st of floatRenderState.values()) st.anim = null;
  }
  function hasActivePageAnim() {
    if (mainPageAnim) return true;
    for (const st of floatRenderState.values()) {
      if (st.anim) return true;
    }
    return false;
  }
  function ensureTickRunning() {
    if (!rafId) rafId = requestAnimationFrame(tick);
  }
  function applyStripTransform(strips, winStart, bufStart, bufDur) {
    if (!strips || !strips.length || !(bufDur > 0)) return;
    const shiftPct = -((winStart - bufStart) / bufDur) * 100;
    const tf = 'translate3d(' + shiftPct.toFixed(4) + '%,0,0)';
    for (const el of strips) el.style.transform = tf;
  }
  function updateJumpGuides(els, time, winStart, winDur, followOn, animActive) {
    if (!els) return;
    const show = Boolean(model && scrollCfg.showGuide && followOn);
    const isSmooth = scrollCfg.mode === 'smooth';
    const hi = model ? Math.max(model.clipStart || 0, (model.clipEnd || model.duration) - winDur) : 0;
    const canJumpFwd = !isSmooth && winStart < hi - 0.35;
    const showJump = show && canJumpFwd;
    const showLand = show && (isSmooth || canJumpFwd);
    const showAnchor = show && isSmooth;
    const jumpPct = (scrollCfg.jumpAt * 100).toFixed(2) + '%';
    const landPct = (scrollCfg.landAt * 100).toFixed(2) + '%';
    const remSec = ((winStart + scrollCfg.jumpAt * winDur) - time) / (ytRate || 1);
    const soon = showJump && !animActive && remSec > 0 && remSec <= 3.0;
    const cueTxt = soon ? ('↻ ' + remSec.toFixed(1) + 's') : '↻';

    for (const el of (els.jumpLines || [])) {
      el.style.display = showJump ? '' : 'none';
      if (showJump) {
        el.style.left = jumpPct;
        el.classList.toggle('is-soon', soon);
      }
    }
    for (const el of (els.jumpCues || [])) {
      el.style.display = showJump ? '' : 'none';
      if (showJump) {
        el.style.left = jumpPct;
        el.classList.toggle('is-soon', soon);
        el.textContent = cueTxt;
      }
    }
    for (const el of (els.landLines || [])) {
      el.style.display = showLand ? '' : 'none';
      if (showLand) el.style.left = landPct;
    }
    for (const el of (els.landNotches || [])) {
      el.style.display = showJump ? '' : 'none';
      if (showJump) el.style.left = landPct;
    }
    for (const el of (els.anchorNotches || [])) {
      el.style.display = showAnchor ? '' : 'none';
      if (showAnchor) el.style.left = landPct;
    }
  }

  function spkDisplay(spk) {
    if (!spk) return 'Unassigned';
    const mapped = doc && doc.speaker_names && doc.speaker_names[spk];
    return mapped || spk;
  }
  function isPrimaryStreamKind(kind) {
    return kind === 'text' || kind === 'ja' || kind === 'ja-furi' || kind === 'es';
  }
  function defaultPrimaryKind() {
    if (!hasStudy) return 'text';
    if (isCjk) return showFurigana ? 'ja-furi' : 'ja';
    if (doc && doc.language === 'es') return 'es';
    return AVAILABLE_STREAMS[0]?.id || 'text';
  }

  function buildStreamRegistry() {
    const list = [];
    if (hasStudy && doc && doc.language === 'es') {
      const origLbl = doc.dialect === 'ar' ? 'Argentinian Spanish' : 'Spanish';
      list.push({
        id: 'es', label: origLbl, short: 'Spanish',
        tip: 'Original spoken Spanish', group: 'speech', baseRem: 2.9,
      });
      if (doc.segments.some(s => s.std)) {
        list.push({
          id: 'es-std', label: 'Standard Spanish', short: 'Standard Spanish',
          tip: 'Neutral Spanish without regional slang', group: 'study', baseRem: 2.1,
        });
      }
      if (doc.segments.some(s => s.tokens.length && s.tokens.some(t => t.gloss))) {
        list.push({
          id: 'literal', label: 'Word-by-word English', short: 'Word-by-word',
          tip: 'Literal word meanings with grammar and connotation cues', group: 'study', baseRem: 2.5,
        });
      }
      if (doc.segments.some(s => s.en)) {
        list.push({
          id: 'en', label: 'Translated English', short: 'English',
          tip: 'Natural English translation', group: 'study', baseRem: 2.15,
        });
      }
    } else if (hasStudy && isCjk) {
      const isZh = doc && doc.language === 'zh';
      list.push({
        id: 'ja-furi',
        label: isZh ? 'Mandarin (with pinyin)' : 'Japanese (with readings)',
        short: isZh ? 'Mandarin + pinyin' : 'Japanese + readings',
        tip: isZh ? 'Characters with pinyin above' : 'Japanese with furigana above kanji',
        group: 'speech', baseRem: 3.45,
      });
      list.push({
        id: 'ja',
        label: isZh ? 'Mandarin (plain)' : 'Japanese (plain)',
        short: isZh ? 'Mandarin' : 'Japanese',
        tip: 'Original script without readings above',
        group: 'speech', baseRem: 2.9,
      });
      if (doc.segments.some(s => s.tokens.length && s.tokens.some(t => t.gloss))) {
        list.push({
          id: 'literal', label: 'Word-by-word English', short: 'Word-by-word',
          tip: 'Literal word meanings with grammar and connotation cues', group: 'study', baseRem: 2.5,
        });
      }
      if (doc.segments.some(s => s.en)) {
        list.push({
          id: 'en', label: 'Translated English', short: 'English',
          tip: 'Natural English translation', group: 'study', baseRem: 2.15,
        });
      }
    } else {
      const langNames = {
        es: 'Spanish', ja: 'Japanese', zh: 'Mandarin', fr: 'French', de: 'German',
        ko: 'Korean', pt: 'Portuguese', it: 'Italian', ru: 'Russian', vi: 'Vietnamese', ar: 'Arabic',
      };
      const langName = doc && langNames[doc.language] ? langNames[doc.language] : '';
      list.push({
        id: 'text',
        label: langName || 'Speech',
        short: langName || 'Speech',
        tip: 'Spoken transcript synced to audio',
        group: 'speech', baseRem: 2.9,
      });
      if (doc && doc.segments.some(s => s.std)) {
        const stdLbl = langName ? ('Standard ' + langName) : 'Standard wording';
        list.push({
          id: 'es-std', label: stdLbl, short: stdLbl,
          tip: 'Neutral standard wording without regional slang', group: 'study', baseRem: 2.1,
        });
      }
      if (doc && doc.segments.some(s => s.tokens.length && s.tokens.some(t => t.gloss))) {
        list.push({
          id: 'literal', label: 'Word-by-word English', short: 'Word-by-word',
          tip: 'Literal word meanings with grammar and connotation cues', group: 'study', baseRem: 2.5,
        });
      }
      if (doc && doc.segments.some(s => s.en)) {
        list.push({
          id: 'en', label: 'Translated English', short: 'English',
          tip: 'Natural English translation', group: 'study', baseRem: 2.15,
        });
      }
    }

    // Custom extensible tracks from transcript.json (e.g. emotion, sarcasm, mood, status, translation)
    CUSTOM_TRACKS = (doc && Array.isArray(doc.tracks) ? doc.tracks : []).map(t => ({
      id: String(t.id || '').trim(),
      label: String(t.label || t.id || '').trim(),
      short: String(t.short || t.label || t.id || '').trim(),
      type: t.type === 'meter' || t.type === 'tag' ? t.type : 'text',
      color: String(t.color || '#a9d6ff'),
      defaultOn: Boolean(t.defaultOn),
      unsigned: Boolean(t.unsigned),
    })).filter(t => t.id);
    CUSTOM_TRACK_MAP = new Map(CUSTOM_TRACKS.map(t => [t.id, t]));
    for (const trk of CUSTOM_TRACKS) {
      list.push({
        id: 'track:' + trk.id,
        trackId: trk.id,
        label: trk.label,
        short: trk.short,
        tip: '',
        group: 'custom',
        trackType: trk.type,
        color: trk.color,
        defaultOn: trk.defaultOn,
        baseRem: trk.type === 'text' ? 2.05 : 1.85,
      });
    }

    // Built-in analytical & voice rows when annotations or prosody are present
    if (hasProsody) {
      list.push({
        id: 'tone', label: 'Tone wave', short: 'Tone wave',
        tip: 'Voice pitch and loudness curve on its own row',
        group: 'analysis', baseRem: 2.55,
      });
    }
    if (seedAnnotations.length || (annState.added && annState.added.length)) {
      list.push({
        id: 'analysis', label: 'Notes', short: 'Notes',
        tip: 'Interaction and language notes',
        group: 'analysis', baseRem: 1.95,
      });
    }
    if (hasProsody) {
      list.push({
        id: 'delivery', label: 'Voice stats', short: 'Voice stats',
        tip: 'Pitch, loudness, and speed numbers',
        group: 'analysis', baseRem: 1.85,
      });
    }

    AVAILABLE_STREAMS = list;
    STREAM_MAP = new Map(list.map(s => [s.id, s]));
    STREAM_ORDER = new Map(list.map((s, i) => [s.id, i]));
  }

  function combinableBgLayers(spk) {
    const out = [];
    if (hasProsody) {
      out.push({id: 'tone', label: 'Tone wave', short: 'Tone wave'});
      out.push({id: 'badges', label: 'Emphasis labels', short: 'Labels'});
    }
    const anyPulses = Boolean(doc && Array.isArray(doc.pulses) && doc.pulses.length);
    const spkPulses = Boolean(spk && (model?.pulsesBySpeaker?.get(spk) || []).length);
    if ((syncSpeakers || !spk) ? anyPulses : spkPulses) {
      out.push({id: 'pulses', label: 'Vocal reactions', short: 'Reactions'});
    }
    if (seedAnnotations.length || (annState.added && annState.added.length)) {
      out.push({id: 'analysis', label: 'Note highlights', short: 'Notes'});
    }
    for (const trk of CUSTOM_TRACKS) {
      out.push({id: 'track:' + trk.id, label: trk.label, short: trk.short});
    }
    return out;
  }
  function canMergeAsBg(kind) {
    return kind === 'tone' || kind === 'analysis' || kind.startsWith('track:');
  }
  function defaultBgForPrimary(spk) {
    const bg = [];
    if (hasProsody) { bg.push('tone'); bg.push('badges'); }
    const anyPulses = Boolean(doc && Array.isArray(doc.pulses) && doc.pulses.length);
    const spkPulses = Boolean(spk && (model?.pulsesBySpeaker?.get(spk) || []).length);
    if (syncSpeakers ? anyPulses : spkPulses) bg.push('pulses');
    return bg;
  }
  function normRowEntry(entry, spk, legacyFlags) {
    const remapKind = k => (k === 'text' && !STREAM_MAP.has('text') && STREAM_MAP.has(defaultPrimaryKind()) ? defaultPrimaryKind() : k);
    if (typeof entry === 'string') {
      const k = remapKind(entry);
      if (!STREAM_MAP.has(k)) return null;
      const bg = [];
      if (isPrimaryStreamKind(k)) {
        if (hasProsody && (!legacyFlags || legacyFlags.showTone !== false)) bg.push('tone');
        if (hasProsody && (!legacyFlags || legacyFlags.showBadges !== false)) bg.push('badges');
        if ((!legacyFlags || legacyFlags.showPulses !== false) && spk && (model?.pulsesBySpeaker?.get(spk) || []).length) {
          bg.push('pulses');
        }
      } else if (k === 'tone' && hasProsody && (!legacyFlags || legacyFlags.showBadges !== false)) {
        bg.push('badges');
      }
      return {kind: k, bg};
    }
    if (!entry || typeof entry !== 'object') return null;
    const k = remapKind(entry.kind);
    if (!STREAM_MAP.has(k)) return null;
    const validBgs = new Set(combinableBgLayers(spk).map(b => b.id));
    const bg = Array.isArray(entry.bg)
      ? [...new Set(entry.bg.filter(b => validBgs.has(b) && b !== k))]
      : [];
    return {kind: k, bg};
  }
  function speakerHasKind(cfg, kind) {
    return Boolean(cfg && Array.isArray(cfg.rows) && cfg.rows.some(r => r.kind === kind));
  }
  function rowHasBg(rowObj, bgId) {
    return Boolean(rowObj && Array.isArray(rowObj.bg) && rowObj.bg.includes(bgId));
  }

  function defaultFloatSlot(idx, total) {
    if (total === 1) return {x: 4, y: 74, w: 92};
    if (total === 2) {
      return idx === 0 ? {x: 1, y: 75, w: 48.5} : {x: 50.5, y: 75, w: 48.5};
    }
    const cols = total <= 4 ? 2 : 3;
    const col = idx % cols;
    const row = Math.floor(idx / cols);
    const totalRows = Math.ceil(total / cols);
    const w = Math.floor((98 - (cols - 1)) / cols * 10) / 10;
    const x = Math.round((1 + col * (w + 1)) * 10) / 10;
    const bandH = 19;
    const y = Math.max(8, 96 - (totalRows - row) * bandH);
    return {x, y, w};
  }

  function defaultSpeakerRows(spk, spkIndex) {
    const pBg = defaultBgForPrimary(spk);
    const out = [];
    if (hasStudy && doc && doc.language === 'es') {
      const hasEn = STREAM_MAP.has('en');
      if (!syncSpeakers && model.speakers.length >= 4) {
        let primary = model.speakers[0];
        let maxCnt = -1;
        for (const s of model.speakers) {
          const c = model.speakerCounts.get(s) || 0;
          if (c > maxCnt) { maxCnt = c; primary = s; }
        }
        out.push({kind: 'es', bg: [...pBg]});
        if (hasEn && spk === primary) out.push({kind: 'en', bg: []});
      } else {
        out.push({kind: 'es', bg: [...pBg]});
        if (hasEn) out.push({kind: 'en', bg: []});
      }
    } else if (hasStudy && isCjk) {
      out.push({kind: 'ja-furi', bg: [...pBg]});
      if (STREAM_MAP.has('literal')) out.push({kind: 'literal', bg: []});
      if (STREAM_MAP.has('en')) out.push({kind: 'en', bg: []});
    } else {
      out.push({kind: 'text', bg: [...pBg]});
      if (hasStudy && STREAM_MAP.has('en')) out.push({kind: 'en', bg: []});
    }
    for (const trk of CUSTOM_TRACKS) {
      if (trk.defaultOn) out.push({kind: 'track:' + trk.id, bg: []});
    }
    return out;
  }

  function defaultSpeakerOrder() {
    if (!model) return [];
    if (model.speakers.length > 4) {
      return [...model.speakers].sort((a, b) => (model.speakerCounts.get(b) || 0) - (model.speakerCounts.get(a) || 0));
    }
    if (hasStudy && doc && doc.language === 'es' && model.speakers.length >= 4) {
      let primary = model.speakers[0];
      let maxCnt = -1;
      for (const s of model.speakers) {
        const c = model.speakerCounts.get(s) || 0;
        if (c > maxCnt) { maxCnt = c; primary = s; }
      }
      return [primary, ...model.speakers.filter(s => s !== primary)];
    }
    return [...model.speakers];
  }

  function makeDefaultSpeakerCfg(spk, idx, total) {
    const slot = defaultFloatSlot(idx, total);
    const totalSegs = Math.max(1, doc?.segments?.length || 1);
    const spkCnt = model?.speakerCounts?.get(spk) || 0;
    const minorBit = total > 4 && idx >= 4 && (spkCnt / totalSegs) < 0.015;
    return {
      visible: !minorBit,
      placement: 'dock', // 'dock' | 'float'
      rows: defaultSpeakerRows(spk, idx),
      showLabel: true,
      timerPos: 'inherit', // 'inherit' | 'bottom' | 'top' | 'hidden'
      dockScale: 1.0,
      dockWidth: 100,
      dockAlign: 'left',
      x: slot.x,
      y: slot.y,
      w: slot.w,
      scale: 1.0,
      alpha: 0.90,
      windowSec: 0,
    };
  }

  function spkStorageKey() {
    return 'ovpub.spkCfg.v3.' + doc.video_id;
  }
  function loadSpeakerConfigs() {
    const order = defaultSpeakerOrder();
    const total = order.length;
    const cfgs = {};
    order.forEach((spk, idx) => { cfgs[spk] = makeDefaultSpeakerCfg(spk, idx, total); });
    try {
      const raw = JSON.parse(
        localStorage.getItem(spkStorageKey())
        || localStorage.getItem('ovpub.spkCfg.v2.' + doc.video_id)
        || 'null'
      );
      if (raw && typeof raw === 'object') {
        if (Array.isArray(raw.order)) {
          const valid = new Set(order);
          const cleanOrder = raw.order.filter(s => valid.has(s));
          for (const s of order) if (!cleanOrder.includes(s)) cleanOrder.push(s);
          speakerOrder = cleanOrder;
        } else {
          speakerOrder = order;
        }
        const saved = raw.configs || {};
        const prevKnownTracks = new Set(Array.isArray(raw.knownTracks) ? raw.knownTracks : []);
        const newDefaultTracks = CUSTOM_TRACKS
          .filter(t => t.defaultOn && !prevKnownTracks.has(t.id))
          .map(t => 'track:' + t.id);
        const hadPulses = Boolean(raw.hadPulses);
        for (const spk of order) {
          const sc = saved[spk];
          if (!sc || typeof sc !== 'object') continue;
          const base = cfgs[spk];
          const seenK = new Set();
          const rows = [];
          if (Array.isArray(sc.rows)) {
            for (const entry of sc.rows) {
              const nr = normRowEntry(entry, spk, sc);
              if (nr && !seenK.has(nr.kind)) { seenK.add(nr.kind); rows.push(nr); }
            }
          }
          if (!hadPulses && (model?.pulsesBySpeaker?.get(spk) || []).length) {
            const prim = rows.find(r => isPrimaryStreamKind(r.kind));
            if (prim && !prim.bg.includes('pulses')) prim.bg.push('pulses');
          }
          for (const tk of newDefaultTracks) {
            if (STREAM_MAP.has(tk) && !seenK.has(tk)) {
              seenK.add(tk);
              rows.push({kind: tk, bg: []});
            }
          }
          cfgs[spk] = {
            ...base,
            visible: sc.visible !== false,
            placement: sc.placement === 'float' ? 'float' : 'dock',
            rows: rows.length ? rows : base.rows,
            showLabel: sc.showLabel !== false,
            timerPos: ['inherit', 'bottom', 'top', 'hidden'].includes(sc.timerPos) ? sc.timerPos : 'inherit',
            dockScale: clampNum(sc.dockScale, 0.65, 2.0, base.dockScale),
            dockWidth: clampNum(sc.dockWidth, 35, 100, base.dockWidth),
            dockAlign: ['left', 'center', 'right'].includes(sc.dockAlign) ? sc.dockAlign : 'left',
            x: clampNum(sc.x, 0, 88, base.x),
            y: clampNum(sc.y, 0, 90, base.y),
            w: clampNum(sc.w, 18, 100, base.w),
            scale: clampNum(sc.scale, 0.6, 1.8, base.scale),
            alpha: clampNum(sc.alpha, 0.45, 0.98, base.alpha),
            windowSec: Number(sc.windowSec) || 0,
          };
        }
        speakerConfigs = cfgs;
        // If user already had saved per-speaker differences from before Lock existed
        // and hasn't explicitly chosen a Lock setting yet, preserve their custom diff.
        if (localStorage.getItem('ovpub.syncSpeakers') === null && speakerOrder.length > 1) {
          const vis = speakerOrder.filter(s => cfgs[s]?.visible);
          const checkList = vis.length >= 2 ? vis : speakerOrder;
          const sigs = new Set(checkList.map(s => JSON.stringify({
            rows: cfgs[s].rows,
            showLabel: cfgs[s].showLabel,
            placement: cfgs[s].placement,
          })));
          if (sigs.size > 1) syncSpeakers = false;
        }
        return;
      }
    } catch {}
    speakerOrder = order;
    speakerConfigs = cfgs;
  }
  function saveSpeakerConfigs() {
    const knownTracks = CUSTOM_TRACKS.map(t => t.id);
    const hadPulses = Boolean(doc && Array.isArray(doc.pulses) && doc.pulses.length);
    localStorage.setItem(spkStorageKey(), JSON.stringify({
      order: speakerOrder, configs: speakerConfigs, knownTracks, hadPulses,
    }));
  }
  function primaryTemplateSpeaker(preferredSpk) {
    if (preferredSpk && speakerConfigs[preferredSpk]) return preferredSpk;
    return speakerOrder.find(s => speakerConfigs[s]?.visible) || speakerOrder[0] || '';
  }
  function cloneRowsForSpeaker(rows, spk) {
    const validBgs = new Set(combinableBgLayers(spk).map(b => b.id));
    return rows.map(r => ({
      kind: r.kind,
      bg: (r.bg || []).filter(b => validBgs.has(b) && b !== r.kind),
    }));
  }
  function syncDisplayFrom(sourceSpk, opts) {
    if (!syncSpeakers) return;
    const src = speakerConfigs[sourceSpk];
    if (!src) return;
    const syncWidth = Boolean(opts && opts.syncFloatWidth);
    const syncPlacement = Boolean(opts && opts.syncPlacement);
    const total = speakerOrder.length;
    speakerOrder.forEach((s, idx) => {
      if (s === sourceSpk) return;
      const dst = speakerConfigs[s];
      if (!dst) return;
      dst.rows = cloneRowsForSpeaker(src.rows, s);
      dst.showLabel = src.showLabel;
      dst.timerPos = src.timerPos;
      dst.dockScale = src.dockScale;
      dst.dockWidth = src.dockWidth;
      dst.dockAlign = src.dockAlign;
      dst.scale = src.scale;
      dst.alpha = src.alpha;
      dst.windowSec = src.windowSec;
      if (syncWidth) {
        dst.w = src.w;
        dst.x = Math.min(dst.x, 100 - dst.w);
      }
      if (syncPlacement) {
        dst.placement = src.placement;
        if (src.placement === 'float' && (!Number.isFinite(dst.w) || dst.w > 98)) {
          const slot = defaultFloatSlot(idx, total);
          dst.x = slot.x; dst.y = slot.y; dst.w = slot.w;
        }
      }
    });
  }
  function syncLockButton() {
    const btn = document.getElementById('toggle-sync-speakers');
    if (!btn) return;
    const multi = speakerOrder.length > 1;
    btn.hidden = !multi;
    btn.setAttribute('aria-pressed', String(syncSpeakers));
    btn.textContent = syncSpeakers ? '🔒 Lock: All' : '🔓 Per speaker';
    btn.title = syncSpeakers
      ? 'Lock ON: edits to rows, layers, order, and style apply to all speakers together (hide/reorder speakers freely). Click to unlock per-speaker mode.'
      : 'Unlocked: edits apply to one speaker at a time. Click to lock and sync all speakers together.';
  }
  function setSyncSpeakers(on, sourceSpk) {
    syncSpeakers = Boolean(on);
    localStorage.setItem('ovpub.syncSpeakers', String(syncSpeakers));
    if (syncSpeakers) {
      const tpl = primaryTemplateSpeaker(sourceSpk);
      if (tpl) syncDisplayFrom(tpl, {syncPlacement: true});
    }
    refreshAllTimelines(true);
  }
  function clampNum(v, lo, hi, fallback) {
    const n = Number(v);
    return Number.isFinite(n) ? Math.max(lo, Math.min(hi, n)) : fallback;
  }
  function anyFloatingSpeakers() {
    return speakerOrder.some(s => speakerConfigs[s]?.visible && speakerConfigs[s]?.placement === 'float');
  }
  function anyDockedSpeakers() {
    return speakerOrder.some(s => speakerConfigs[s]?.visible && speakerConfigs[s]?.placement === 'dock');
  }
  function rowBaseRem(rowObj, withToneBg) {
    const kind = typeof rowObj === 'string' ? rowObj : rowObj.kind;
    const st = STREAM_MAP.get(kind);
    const base = st ? st.baseRem : 2.9;
    if (kind === 'tone') return base;
    const toneExtra = withToneBg ? 1.0 : 0;
    const extraBg = !withToneBg && typeof rowObj === 'object' && Array.isArray(rowObj.bg)
      && rowObj.bg.some(b => b.startsWith('track:') || b === 'analysis') ? 0.45 : 0;
    return base + toneExtra + extraBg;
  }
  function effectiveTimerPos(spkCfg) {
    if (spkCfg && spkCfg.timerPos && spkCfg.timerPos !== 'inherit') return spkCfg.timerPos;
    return stageCfg.timerPos || 'bottom';
  }

  function isPlayerFullscreen() {
    const pw = document.getElementById('player-wrap');
    return Boolean(pw && (document.fullscreenElement === pw || document.webkitFullscreenElement === pw));
  }
  function parseAspect(a) {
    if (a === '4:3') return 4 / 3;
    if (a === '21:9') return 21 / 9;
    return 16 / 9;
  }
  function applyGutterWidth() {
    const ls = document.getElementById('lanes-stage');
    if (!ls) return;
    if (stageCfg.gutterPx > 0) {
      ls.style.setProperty('--lane-gutter', clampNum(stageCfg.gutterPx, 120, 380, 220) + 'px');
    } else {
      ls.style.removeProperty('--lane-gutter');
    }
  }
  function syncRowsWidth() {
    const lanes = document.getElementById('speaker-lanes');
    const box = document.getElementById('video-box');
    if (!lanes) return;
    const fs = isPlayerFullscreen();
    const isBeside = fs
      ? (stageCfg.fsDock === 'left' || stageCfg.fsDock === 'right')
      : ((stageCfg.rowsSide === 'left' || stageCfg.rowsSide === 'right') && window.innerWidth >= 1040);

    if (isBeside || !anyDockedSpeakers()) {
      lanes.style.width = '';
      lanes.style.marginLeft = '';
      lanes.style.marginRight = '';
      return;
    }
    const mode = stageCfg.rowsWidthMode || 'full';
    if (mode === 'video' && box && lanes.parentElement) {
      const boxRect = box.getBoundingClientRect();
      const hostRect = lanes.parentElement.getBoundingClientRect();
      if (boxRect.width > 0 && hostRect.width > 0) {
        const w = Math.min(hostRect.width, Math.max(460, Math.round(boxRect.width)));
        const off = Math.max(0, Math.min(hostRect.width - w, Math.round(boxRect.left - hostRect.left)));
        lanes.style.width = w + 'px';
        lanes.style.marginLeft = off + 'px';
        lanes.style.marginRight = 'auto';
        return;
      }
    } else if (mode === 'custom') {
      const pct = clampNum(stageCfg.rowsWidthPct, 40, 100, 75);
      lanes.style.width = pct + '%';
      lanes.style.marginLeft = stageCfg.rowsAlign === 'left' ? '0' : 'auto';
      lanes.style.marginRight = stageCfg.rowsAlign === 'right' ? '0' : 'auto';
      return;
    }
    lanes.style.width = '';
    lanes.style.marginLeft = '';
    lanes.style.marginRight = '';
  }
  function fitVideoBox() {
    const area = document.getElementById('stage-video-area');
    const box = document.getElementById('video-box');
    if (!area || !box) return;
    const aw = area.clientWidth || area.getBoundingClientRect().width;
    const ah = area.clientHeight || area.getBoundingClientRect().height;
    if (aw <= 0 || ah <= 0) return;
    const ar = parseAspect(stageCfg.videoAspect);
    const keepMatte = isPlayerFullscreen() || anyFloatingSpeakers();
    const scale = keepMatte ? clampNum(stageCfg.videoScale, 0.4, 1.0, 1.0) : 1.0;
    let vw = aw * scale;
    let vh = vw / ar;
    if (vh > ah * scale) {
      vh = ah * scale;
      vw = vh * ar;
    }
    const wPx = Math.max(160, Math.floor(vw));
    const hPx = Math.max(90, Math.floor(vh));
    box.style.width = wPx + 'px';
    box.style.height = hPx + 'px';
    const ax = {left: 'flex-start', center: 'center', right: 'flex-end'};
    const ay = {top: 'flex-start', center: 'center', bottom: 'flex-end'};
    area.style.justifyContent = ax[stageCfg.videoAlignX] || 'center';
    area.style.alignItems = ay[stageCfg.videoAlignY] || 'center';
    const pxEl = document.getElementById('lay-vid-px');
    if (pxEl) pxEl.textContent = Math.round(stageCfg.videoScale * 100) + '% · ' + wPx + '×' + hPx;
    syncRowsWidth();
  }

  function applyHandlesMode() {
    const m = stageCfg.handlesMode || 'hover';
    document.documentElement.classList.toggle('handles-hover', m === 'hover');
    document.documentElement.classList.toggle('handles-show', m === 'show');
    document.documentElement.classList.toggle('handles-hidden', m === 'hidden');
  }
  function applyTimerPosClasses() {
    const ls = document.getElementById('lanes-stage');
    if (ls) {
      const p = stageCfg.timerPos || 'bottom';
      ls.classList.toggle('timer-bottom', p === 'bottom');
      ls.classList.toggle('timer-top', p === 'top');
      ls.classList.toggle('timer-hidden', p === 'hidden');
    }
  }
  function syncFloatButton() {
    const btn = document.getElementById('toggle-overlay');
    if (btn) btn.setAttribute('aria-pressed', String(anyFloatingSpeakers()));
  }
  function syncFullscreenButtons() {
    const fs = isPlayerFullscreen();
    const btn = document.getElementById('toggle-fullscreen');
    if (btn) {
      btn.setAttribute('aria-pressed', String(fs));
      btn.textContent = fs ? 'Exit Full' : 'Fullscreen';
    }
  }
  function syncDockHost() {
    const fs = isPlayerFullscreen();
    const pw = document.getElementById('player-wrap');
    const stageDock = document.getElementById('stage-dock');
    const splitter = document.getElementById('stage-splitter');
    const vizStage = document.getElementById('viz-stage');
    const speakerLanes = document.getElementById('speaker-lanes');
    const hud = document.getElementById('fs-corner-hud');
    if (!pw || !stageDock || !vizStage || !speakerLanes) return;

    const isSideDock = fs && (stageCfg.fsDock === 'left' || stageCfg.fsDock === 'right');
    pw.classList.toggle('dock-top', fs && stageCfg.fsDock === 'top');
    pw.classList.toggle('dock-left', fs && stageCfg.fsDock === 'left');
    pw.classList.toggle('dock-right', fs && stageCfg.fsDock === 'right');
    if (fs) {
      if (stageCfg.fsDock === 'off') {
        if (speakerLanes.parentElement !== vizStage) vizStage.appendChild(speakerLanes);
        stageDock.hidden = true;
        stageDock.style.height = '';
        stageDock.style.width = '';
        if (splitter) splitter.hidden = true;
        if (hud) hud.hidden = false;
      } else {
        if (speakerLanes.parentElement !== stageDock) stageDock.appendChild(speakerLanes);
        stageDock.hidden = false;
        if (splitter) splitter.hidden = false;
        if (hud) hud.hidden = true;
        if (isSideDock) {
          stageDock.style.height = '';
          stageDock.style.width = stageCfg.fsDockH > 0
            ? Math.min(Math.round(window.innerWidth * 0.58), Math.max(260, stageCfg.fsDockH)) + 'px'
            : '';
        } else {
          stageDock.style.width = '';
          stageDock.style.height = stageCfg.fsDockH > 0
            ? Math.min(Math.round(window.innerHeight * 0.65), Math.max(88, stageCfg.fsDockH)) + 'px'
            : '';
        }
      }
    } else {
      if (speakerLanes.parentElement !== vizStage) vizStage.appendChild(speakerLanes);
      stageDock.hidden = true;
      stageDock.style.height = '';
      stageDock.style.width = '';
      if (splitter) splitter.hidden = true;
      if (hud) hud.hidden = true;
    }
    fitVideoBox();
  }
  function togglePlayerFullscreen() {
    const pw = document.getElementById('player-wrap');
    if (!pw) return;
    if (isPlayerFullscreen()) {
      const exit = document.exitFullscreen || document.webkitExitFullscreen;
      if (exit) Promise.resolve(exit.call(document)).catch(() => {});
      return;
    }
    const req = pw.requestFullscreen || pw.webkitRequestFullscreen;
    if (req) Promise.resolve(req.call(pw)).catch(() => {});
  }
  function onFullscreenChange() {
    syncFullscreenButtons();
    closeAllPopovers();
    const host = document.fullscreenElement || document.webkitFullscreenElement || document.body;
    for (const id of ['stream-ctx-menu', 'cfg-popover']) {
      const el = document.getElementById(id);
      if (el && el.parentElement !== host) host.appendChild(el);
    }
    syncDockHost();
    applySplitLayout();
    requestAnimationFrame(() => {
      fitVideoBox();
      renderLanesWindow(true);
      renderAllFloatCards(true);
    });
  }

  function avatarHtml(spk, sizeCls) {
    const url = doc && doc.avatars && doc.avatars[spk];
    if (!url) return '';
    return '<img class="spk-avatar' + (sizeCls ? ' ' + sizeCls : '') + '" src="' + html(url)
      + '" alt="' + html(spkDisplay(spk)) + '" loading="lazy">';
  }

  function syncStudyToolbarButtons() {
    if (!hasStudy) return;
    const allKinds = speakerOrder.flatMap(s => (speakerConfigs[s]?.visible ? speakerConfigs[s].rows.map(r => r.kind) : []));
    const stdBtn = document.getElementById('toggle-std');
    if (stdBtn && !stdBtn.hidden) stdBtn.setAttribute('aria-pressed', String(allKinds.includes('es-std')));
    const gBtn = document.getElementById('toggle-gloss');
    if (gBtn && !gBtn.hidden) {
      showGloss = allKinds.includes('literal');
      gBtn.setAttribute('aria-pressed', String(showGloss));
    }
    const eBtn = document.getElementById('toggle-english');
    if (eBtn && !eBtn.hidden) {
      showEnglish = allKinds.includes('en');
      eBtn.setAttribute('aria-pressed', String(showEnglish));
    }
  }

  function refreshAllTimelines(recalcLayout) {
    saveSpeakerConfigs();
    syncFloatButton();
    syncLockButton();
    syncStudyToolbarButtons();
    syncDockHost();
    renderLanesWindow(true);
    renderAllFloatCards(true);
    paintTranscript();
    if (recalcLayout) applySplitLayout();
    else fitVideoBox();
  }

  function addRowToSpeaker(spk, kind, bg) {
    const cfg = speakerConfigs[spk];
    if (!cfg || !STREAM_MAP.has(kind)) return;
    if (speakerHasKind(cfg, kind)) return;
    const initBg = Array.isArray(bg)
      ? bg
      : (isPrimaryStreamKind(kind) ? defaultBgForPrimary(spk) : (kind === 'tone' && hasProsody ? ['badges'] : []));
    cfg.rows = [...cfg.rows, {kind, bg: initBg}];
    if (!syncSpeakers) cfg.visible = true;
    syncDisplayFrom(spk);
    refreshAllTimelines(true);
  }
  function removeRowFromSpeaker(spk, kindOrIdx) {
    const cfg = speakerConfigs[spk];
    if (!cfg) return;
    const nextRows = typeof kindOrIdx === 'number'
      ? cfg.rows.filter((_, i) => i !== kindOrIdx)
      : cfg.rows.filter(r => r.kind !== kindOrIdx);
    if (syncSpeakers && !nextRows.length) return;
    cfg.rows = nextRows;
    if (!cfg.rows.length) cfg.visible = false;
    syncDisplayFrom(spk);
    refreshAllTimelines(true);
  }
  function moveRowWithinSpeaker(spk, fromIdx, toIdx) {
    const cfg = speakerConfigs[spk];
    if (!cfg || fromIdx < 0 || fromIdx >= cfg.rows.length) return;
    toIdx = Math.max(0, Math.min(cfg.rows.length - 1, toIdx));
    if (fromIdx === toIdx) return;
    const next = [...cfg.rows];
    const [item] = next.splice(fromIdx, 1);
    next.splice(toIdx, 0, item);
    cfg.rows = next;
    syncDisplayFrom(spk);
    refreshAllTimelines(false);
  }
  function toggleBgOnRow(spk, rowIdx, bgId) {
    const cfg = speakerConfigs[spk];
    if (!cfg || !cfg.rows[rowIdx]) return;
    const row = cfg.rows[rowIdx];
    if (row.kind === bgId) return;
    const nextBg = row.bg.includes(bgId) ? row.bg.filter(b => b !== bgId) : [...row.bg, bgId];
    cfg.rows[rowIdx] = {...row, bg: nextBg};
    syncDisplayFrom(spk);
    refreshAllTimelines(true);
  }
  function mergeRowIntoAbove(spk, rowIdx) {
    const cfg = speakerConfigs[spk];
    if (!cfg || rowIdx <= 0 || rowIdx >= cfg.rows.length) return;
    const src = cfg.rows[rowIdx];
    const dst = cfg.rows[rowIdx - 1];
    if (!canMergeAsBg(src.kind) || src.kind === dst.kind) return;
    const validBgs = new Set(combinableBgLayers(spk).map(b => b.id));
    const mergedBg = [...new Set([...dst.bg, src.kind, ...src.bg])].filter(b => validBgs.has(b) && b !== dst.kind);
    cfg.rows[rowIdx - 1] = {...dst, bg: mergedBg};
    cfg.rows.splice(rowIdx, 1);
    syncDisplayFrom(spk);
    refreshAllTimelines(true);
  }
  function splitBgToOwnRow(spk, rowIdx, bgId) {
    const cfg = speakerConfigs[spk];
    if (!cfg || !cfg.rows[rowIdx] || !STREAM_MAP.has(bgId)) return;
    const row = cfg.rows[rowIdx];
    cfg.rows[rowIdx] = {...row, bg: row.bg.filter(b => b !== bgId)};
    if (!speakerHasKind(cfg, bgId)) {
      const carryBadges = bgId === 'tone' && row.bg.includes('badges');
      if (carryBadges) cfg.rows[rowIdx].bg = cfg.rows[rowIdx].bg.filter(b => b !== 'badges');
      cfg.rows.splice(rowIdx + 1, 0, {kind: bgId, bg: carryBadges ? ['badges'] : []});
    }
    syncDisplayFrom(spk);
    refreshAllTimelines(true);
  }
  function toggleRowForAllSpeakers(kind) {
    const visSpks = speakerOrder.filter(s => speakerConfigs[s]?.visible);
    const checkTargets = visSpks.length ? visSpks : speakerOrder;
    const applyTargets = syncSpeakers ? speakerOrder : checkTargets;
    const allHave = checkTargets.length > 0 && checkTargets.every(s => speakerHasKind(speakerConfigs[s], kind));
    for (const s of applyTargets) {
      const cfg = speakerConfigs[s];
      if (!cfg) continue;
      if (allHave) {
        cfg.rows = cfg.rows.filter(r => r.kind !== kind);
        if (!cfg.rows.length) cfg.rows = [{kind: defaultPrimaryKind(), bg: defaultBgForPrimary(s)}];
      } else if (!speakerHasKind(cfg, kind)) {
        const bg = isPrimaryStreamKind(kind) ? defaultBgForPrimary(s) : (kind === 'tone' && hasProsody ? ['badges'] : []);
        cfg.rows = [...cfg.rows, {kind, bg}];
      }
    }
    refreshAllTimelines(true);
  }
  function moveSpeakerOrder(fromIdx, toIdx) {
    if (fromIdx < 0 || fromIdx >= speakerOrder.length) return;
    toIdx = Math.max(0, Math.min(speakerOrder.length - 1, toIdx));
    if (fromIdx === toIdx) return;
    const [spk] = speakerOrder.splice(fromIdx, 1);
    speakerOrder.splice(toIdx, 0, spk);
    refreshAllTimelines(false);
  }
  function setAllSpeakersPlacement(placement) {
    const total = speakerOrder.length;
    speakerOrder.forEach((spk, idx) => {
      const cfg = speakerConfigs[spk];
      cfg.placement = placement;
      if (placement === 'float' && (!Number.isFinite(cfg.w) || cfg.w > 98)) {
        const slot = defaultFloatSlot(idx, total);
        cfg.x = slot.x; cfg.y = slot.y; cfg.w = slot.w;
      }
    });
    refreshAllTimelines(true);
  }

  function closeStreamMenu() {
    const menu = document.getElementById('stream-ctx-menu');
    if (menu) { menu.hidden = true; menu.innerHTML = ''; }
    ctxMenuState = null;
  }
  function closeCfgPopover() {
    const pop = document.getElementById('cfg-popover');
    if (pop) { pop.hidden = true; pop.innerHTML = ''; }
    openPopoverKind = '';
  }
  function closeAllPopovers() {
    closeStreamMenu();
    closeCfgPopover();
  }
  function positionFixedPopover(el, anchorX, anchorY) {
    const host = document.fullscreenElement || document.webkitFullscreenElement || document.body;
    if (el.parentElement !== host) host.appendChild(el);
    el.hidden = false;
    const mw = el.offsetWidth || 300;
    const mh = el.offsetHeight || 360;
    const x = Math.max(8, Math.min(anchorX, window.innerWidth - mw - 10));
    const y = Math.max(8, Math.min(anchorY, window.innerHeight - mh - 10));
    el.style.left = x + 'px';
    el.style.top = y + 'px';
    return {x, y};
  }

  function wirePopoverDragging(el, onMove) {
    if (!el) return;
    let pDrag = null;
    el.addEventListener('pointerdown', ev => {
      if (ev.button !== 0 || ev.target.closest('button, input, select')) return;
      const head = ev.target.closest('.ctx-head');
      if (!head) return;
      ev.preventDefault();
      ev.stopPropagation();
      const r = el.getBoundingClientRect();
      pDrag = {startX: ev.clientX, startY: ev.clientY, origX: r.left, origY: r.top, moved: false};
      el.classList.add('is-dragging-pop');
      document.body.classList.add('is-dragging-layout');
      try { head.setPointerCapture(ev.pointerId); } catch {}
    });
    window.addEventListener('pointermove', ev => {
      if (!pDrag) return;
      const dx = ev.clientX - pDrag.startX;
      const dy = ev.clientY - pDrag.startY;
      if (!pDrag.moved && (Math.abs(dx) >= 3 || Math.abs(dy) >= 3)) pDrag.moved = true;
      const mw = el.offsetWidth || 320;
      const mh = el.offsetHeight || 260;
      const nx = Math.max(8, Math.min(window.innerWidth - mw - 8, Math.round(pDrag.origX + dx)));
      const ny = Math.max(8, Math.min(window.innerHeight - mh - 8, Math.round(pDrag.origY + dy)));
      el.style.left = nx + 'px';
      el.style.top = ny + 'px';
      el.dataset.anchorX = String(nx);
      el.dataset.anchorY = String(ny);
      if (onMove) onMove(nx, ny);
    });
    const done = () => {
      if (!pDrag) return;
      if (pDrag.moved) suppressDocClickUntil = performance.now() + 180;
      pDrag = null;
      el.classList.remove('is-dragging-pop');
      document.body.classList.remove('is-dragging-layout');
    };
    window.addEventListener('pointerup', done);
    window.addEventListener('pointercancel', done);
  }

  function buildLockBarHtml(srcSpk) {
    if (speakerOrder.length <= 1) return '';
    const srcAttr = srcSpk ? ' data-sync-src="' + html(srcSpk) + '"' : '';
    return '<div class="ctx-lock-bar">'
      + '<button type="button" class="ctx-chip-btn' + (syncSpeakers ? ' is-on' : '') + '" data-sync-set="true"' + srcAttr
      + ' title="Lock ON: edit one display layout and all speakers match instantly">🔒 All speakers</button>'
      + '<button type="button" class="ctx-chip-btn' + (!syncSpeakers ? ' is-on' : '') + '" data-sync-set="false"' + srcAttr
      + ' title="Unlock: customize each speaker separately">Per speaker</button>'
      + '</div>';
  }
  function buildSpeakerTabsHtml(activeTab) {
    return '<div class="ctx-tabs">'
      + speakerOrder.map(s => {
        const c = model.colorOf(s);
        return '<button type="button" class="ctx-tab' + (activeTab === s ? ' is-on' : '')
          + '" style="--spk-color:' + c.fg + '" data-tab-spk="' + html(s) + '">'
          + avatarHtml(s, 'av-xs') + '<span style="color:' + c.fg + '">' + html(spkDisplay(s)) + '</span></button>';
      }).join('')
      + '<button type="button" class="ctx-tab' + (activeTab === '__all__' ? ' is-on' : '')
      + '" data-tab-spk="__all__">All</button></div>';
  }
  function moreOpenAttr(key) {
    return openMoreSections.has(key) ? ' open' : '';
  }

  // All-Speakers overview: unified single-template editor when Lock is ON; quick overview when Unlocked
  function renderAllSpeakersPopover(anchorX, anchorY) {
    const pop = document.getElementById('cfg-popover');
    if (!pop || !model) return;
    closeStreamMenu();
    openPopoverKind = 'all-speakers';
    const visSpks = speakerOrder.filter(s => speakerConfigs[s]?.visible);
    const targets = visSpks.length ? visSpks : speakerOrder;
    const tplSpk = primaryTemplateSpeaker(lastEditedSpeaker);
    const tplCfg = tplSpk ? speakerConfigs[tplSpk] : null;

    if (syncSpeakers && tplCfg && speakerOrder.length > 1) {
      const isFloat = tplCfg.placement === 'float';
      const bgOpts = combinableBgLayers(tplSpk);
      const shownKinds = new Set(tplCfg.rows.map(r => r.kind));
      const spkOpen = openMoreSections.has('lock-speakers')
        || (!openMoreSections.has('lock-speakers:closed') && speakerOrder.length <= 4);

      let out = '<div class="ctx-head" title="Drag to move"><span>Rows &amp; Speakers</span>'
        + '<button type="button" class="ctx-head-close" data-pop-close="1">×</button></div>'
        + buildLockBarHtml(tplSpk);

      out += '<div class="ctx-sec">Rows (all speakers)</div>';
      tplCfg.rows.forEach((row, ri) => {
        const st = STREAM_MAP.get(row.kind);
        const lbl = st ? st.label : row.kind;
        const tip = st && st.tip ? ' title="' + html(st.tip) + '"' : '';
        const lastRow = tplCfg.rows.length <= 1;
        out += '<div class="ctx-check-row"' + tip + '>'
          + '<label style="display:flex;align-items:center;gap:.65rem;flex:1 1 auto;min-width:0;cursor:pointer">'
          + '<input type="checkbox" checked' + (lastRow ? ' disabled title="Keep at least one row; hide speakers individually below"' : '')
          + ' data-sc-row="' + html(row.kind) + '" data-spk="' + html(tplSpk) + '" data-stay="all">'
          + '<span class="ctx-check-txt"><span class="ctx-check-main">' + html(lbl) + '</span></span></label>'
          + (tplCfg.rows.length > 1
            ? '<span class="ctx-check-actions">'
              + '<button type="button" class="rc-mini-btn" data-rc="up" data-spk="' + html(tplSpk) + '" data-ri="' + ri + '" data-stay="all"' + (ri <= 0 ? ' disabled' : '') + ' title="Move up">↑</button>'
              + '<button type="button" class="rc-mini-btn" data-rc="dn" data-spk="' + html(tplSpk) + '" data-ri="' + ri + '" data-stay="all"' + (ri >= tplCfg.rows.length - 1 ? ' disabled' : '') + ' title="Move down">↓</button>'
              + '</span>'
            : '')
          + '</div>';
      });
      for (const st of AVAILABLE_STREAMS) {
        if (shownKinds.has(st.id)) continue;
        out += '<label class="ctx-check-row"' + (st.tip ? ' title="' + html(st.tip) + '"' : '') + '>'
          + '<input type="checkbox" data-sc-row="' + html(st.id) + '" data-spk="' + html(tplSpk) + '" data-stay="all">'
          + '<span class="ctx-check-txt"><span class="ctx-check-main">' + html(st.label) + '</span></span></label>';
      }

      out += '<div class="ctx-sep"></div>'
        + '<div class="ctx-opt-row"><span class="ctx-opt-lbl">Placement</span><span class="ctx-opt-btns">'
        + '<button type="button" class="ctx-chip-btn' + (!isFloat ? ' is-on' : '') + '" data-sc="place" data-spk="' + html(tplSpk) + '" data-val="dock" data-stay="all">Docked</button>'
        + '<button type="button" class="ctx-chip-btn' + (isFloat ? ' is-on' : '') + '" data-sc="place" data-spk="' + html(tplSpk) + '" data-val="float" data-stay="all">Floating</button>'
        + '</span></div>';

      if (isFloat) {
        out += '<div class="ctx-slider-row"><span class="ctx-inline-lbl">Card width</span>'
          + '<input type="range" min="18" max="100" step="1" value="' + Math.round(tplCfg.w) + '" data-sc-rng="w" data-spk="' + html(tplSpk) + '">'
          + '<span class="ctx-meta">' + Math.round(tplCfg.w) + '%</span></div>'
          + '<div class="ctx-slider-row"><span class="ctx-inline-lbl">Text size</span>'
          + '<input type="range" min="60" max="180" step="5" value="' + Math.round(tplCfg.scale * 100) + '" data-sc-rng="scale" data-spk="' + html(tplSpk) + '">'
          + '<span class="ctx-meta">' + Math.round(tplCfg.scale * 100) + '%</span></div>';
      } else {
        out += '<div class="ctx-slider-row"><span class="ctx-inline-lbl">Row height</span>'
          + '<input type="range" min="65" max="200" step="5" value="' + Math.round(tplCfg.dockScale * 100) + '" data-sc-rng="dockScale" data-spk="' + html(tplSpk) + '">'
          + '<span class="ctx-meta">' + Math.round(tplCfg.dockScale * 100) + '%</span></div>';
      }

      if (bgOpts.length && tplCfg.rows.length) {
        out += '<details class="ctx-more" data-more-key="spk-bg"' + moreOpenAttr('spk-bg') + '>'
          + '<summary>Behind rows</summary><div class="ctx-more-body">';
        tplCfg.rows.forEach((row, ri) => {
          const availBgs = bgOpts.filter(b => b.id !== row.kind);
          if (!availBgs.length) return;
          const rowLbl = STREAM_MAP.get(row.kind)?.short || row.kind;
          out += '<div class="ctx-sec">Behind ' + html(rowLbl) + '</div>';
          for (const b of availBgs) {
            const on = row.bg.includes(b.id);
            out += '<label class="ctx-check-row">'
              + '<input type="checkbox"' + (on ? ' checked' : '')
              + ' data-sc-bg="' + html(b.id) + '" data-spk="' + html(tplSpk) + '" data-ri="' + ri + '" data-stay="all">'
              + '<span class="ctx-check-txt"><span class="ctx-check-main">' + html(b.label) + '</span></span></label>';
          }
        });
        out += '</div></details>';
      }

      out += '<details class="ctx-more" data-more-key="lock-speakers"' + (spkOpen ? ' open' : '') + '>'
        + '<summary>Speakers (' + visSpks.length + '/' + speakerOrder.length + ')</summary><div class="ctx-more-body">';
      speakerOrder.forEach((spk, i) => {
        const sc = speakerConfigs[spk];
        const c = model.colorOf(spk);
        const name = spkDisplay(spk);
        out += '<div class="ctx-opt-row">'
          + '<span style="display:inline-flex;align-items:center;gap:.4rem;font-weight:700;color:' + c.fg + '">'
          + avatarHtml(spk, 'av-xs') + html(name) + '</span>'
          + '<span class="ctx-opt-btns">'
          + '<button type="button" class="rc-mini-btn" data-sc="order-up" data-spk="' + html(spk) + '" data-stay="all"' + (i <= 0 ? ' disabled' : '') + ' title="Move up">↑</button>'
          + '<button type="button" class="rc-mini-btn" data-sc="order-dn" data-spk="' + html(spk) + '" data-stay="all"' + (i >= speakerOrder.length - 1 ? ' disabled' : '') + ' title="Move down">↓</button>'
          + '<button type="button" class="ctx-chip-btn' + (sc.visible ? ' is-on' : ' is-off') + '" data-all-act="vis" data-spk="' + html(spk) + '">'
          + (sc.visible ? 'On' : 'Off') + '</button>'
          + '</span></div>';
      });
      out += '</div></details>';

      out += '<details class="ctx-more" data-more-key="spk-more"' + moreOpenAttr('spk-more') + '>'
        + '<summary>More</summary><div class="ctx-more-body">';
      if (isFloat) {
        out += '<div class="ctx-slider-row"><span class="ctx-inline-lbl">Opacity</span>'
          + '<input type="range" min="45" max="98" step="2" value="' + Math.round(tplCfg.alpha * 100) + '" data-sc-rng="alpha" data-spk="' + html(tplSpk) + '">'
          + '<span class="ctx-meta">' + Math.round(tplCfg.alpha * 100) + '%</span></div>'
          + '<div class="ctx-opt-row"><span class="ctx-opt-lbl">Timer bar</span><span class="ctx-opt-btns">'
          + [['inherit', 'Auto'], ['bottom', 'Bottom'], ['top', 'Top'], ['hidden', 'Off']].map(([v, lbl]) =>
            '<button type="button" class="ctx-chip-btn' + (tplCfg.timerPos === v ? ' is-on' : '') + '" data-sc="timerPos" data-spk="' + html(tplSpk) + '" data-val="' + v + '" data-stay="all">' + lbl + '</button>'
          ).join('') + '</span></div>';
      } else {
        out += '<div class="ctx-slider-row"><span class="ctx-inline-lbl">Speaker width</span>'
          + '<input type="range" min="35" max="100" step="5" value="' + Math.round(tplCfg.dockWidth) + '" data-sc-rng="dockWidth" data-spk="' + html(tplSpk) + '">'
          + '<span class="ctx-meta">' + Math.round(tplCfg.dockWidth) + '%</span></div>';
        if (tplCfg.dockWidth < 100) {
          out += '<div class="ctx-opt-row"><span class="ctx-opt-lbl">Align</span><span class="ctx-opt-btns">'
            + [['left', 'Left'], ['center', 'Center'], ['right', 'Right']].map(([a, lbl]) =>
              '<button type="button" class="ctx-chip-btn' + (tplCfg.dockAlign === a ? ' is-on' : '') + '" data-sc="dockAlign" data-spk="' + html(tplSpk) + '" data-val="' + a + '" data-stay="all">' + lbl + '</button>'
            ).join('') + '</span></div>';
        }
      }
      out += '<label class="ctx-check-row">'
        + '<input type="checkbox"' + (tplCfg.showLabel ? ' checked' : '') + ' data-sc-flag="showLabel" data-spk="' + html(tplSpk) + '">'
        + '<span class="ctx-check-txt"><span class="ctx-check-main">Show name column</span></span></label>'
        + '<div class="ctx-inline-bar" style="padding-top:.35rem">'
        + '<button type="button" class="ctx-chip-btn" data-all-act="reset-all">Reset all</button>'
        + '</div></div></details>';

      pop.innerHTML = out;
      pop.dataset.anchorX = String(anchorX);
      pop.dataset.anchorY = String(anchorY);
      positionFixedPopover(pop, anchorX, anchorY);
      return;
    }

    let out = '<div class="ctx-head" title="Drag to move"><span>Rows &amp; Speakers</span>'
      + '<button type="button" class="ctx-head-close" data-pop-close="1">×</button></div>'
      + buildLockBarHtml(tplSpk)
      + buildSpeakerTabsHtml('__all__');

    out += '<div class="ctx-sec">Rows (all speakers)</div>';
    for (const st of AVAILABLE_STREAMS) {
      const allHave = targets.length > 0 && targets.every(s => speakerHasKind(speakerConfigs[s], st.id));
      out += '<label class="ctx-check-row"' + (st.tip ? ' title="' + html(st.tip) + '"' : '') + '>'
        + '<input type="checkbox"' + (allHave ? ' checked' : '') + ' data-all-row="' + html(st.id) + '">'
        + '<span class="ctx-check-txt"><span class="ctx-check-main">' + html(st.label) + '</span></span></label>';
    }

    out += '<details class="ctx-more" data-more-key="all-speakers"' + moreOpenAttr('all-speakers') + '>'
      + '<summary>Speakers (' + visSpks.length + '/' + speakerOrder.length + ')</summary><div class="ctx-more-body">';
    speakerOrder.forEach((spk, i) => {
      const sc = speakerConfigs[spk];
      const c = model.colorOf(spk);
      const name = spkDisplay(spk);
      out += '<div class="ctx-opt-row">'
        + '<span style="display:inline-flex;align-items:center;gap:.4rem;font-weight:700;color:' + c.fg + '">'
        + avatarHtml(spk, 'av-xs') + html(name) + '</span>'
        + '<span class="ctx-opt-btns">'
        + '<button type="button" class="rc-mini-btn" data-sc="order-up" data-spk="' + html(spk) + '" data-stay="all"' + (i <= 0 ? ' disabled' : '') + ' title="Move up">↑</button>'
        + '<button type="button" class="rc-mini-btn" data-sc="order-dn" data-spk="' + html(spk) + '" data-stay="all"' + (i >= speakerOrder.length - 1 ? ' disabled' : '') + ' title="Move down">↓</button>'
        + '<button type="button" class="ctx-chip-btn' + (sc.visible ? ' is-on' : ' is-off') + '" data-all-act="vis" data-spk="' + html(spk) + '">'
        + (sc.visible ? 'On' : 'Off') + '</button>'
        + '<button type="button" class="ctx-chip-btn' + (sc.placement === 'float' ? ' is-on' : '') + '" data-all-act="float" data-spk="' + html(spk) + '">'
        + (sc.placement === 'float' ? 'Float' : 'Dock') + '</button>'
        + '</span></div>';
    });
    out += '<div class="ctx-inline-bar" style="padding-top:.4rem">'
      + '<button type="button" class="ctx-chip-btn" data-all-act="reset-all">Reset all</button>'
      + '</div></div></details>';

    pop.innerHTML = out;
    pop.dataset.anchorX = String(anchorX);
    pop.dataset.anchorY = String(anchorY);
    positionFixedPopover(pop, anchorX, anchorY);
  }

  // Per-speaker settings: when Lock is ON, delegates to the unified All-speakers editor
  function renderSpeakerConfigPopover(spk, anchorX, anchorY) {
    const pop = document.getElementById('cfg-popover');
    const cfg = speakerConfigs[spk];
    if (!pop || !cfg || !model) return;
    lastEditedSpeaker = spk;
    if (syncSpeakers && speakerOrder.length > 1) {
      renderAllSpeakersPopover(anchorX, anchorY);
      return;
    }
    closeStreamMenu();
    openPopoverKind = 'speaker:' + spk;
    const c = model.colorOf(spk);
    const name = spkDisplay(spk);
    const idx = speakerOrder.indexOf(spk);
    const isFloat = cfg.placement === 'float';
    const bgOpts = combinableBgLayers(spk);

    let out = '<div class="ctx-head" title="Drag to move">'
      + avatarHtml(spk, 'av-xs')
      + '<span style="color:' + c.fg + '">' + html(name) + '</span>'
      + '<button type="button" class="ctx-head-close" data-pop-close="1">×</button></div>'
      + buildLockBarHtml(spk)
      + (speakerOrder.length > 1 ? buildSpeakerTabsHtml(spk) : '');

    out += '<div class="ctx-sec">Rows</div>';
    const shownKinds = new Set(cfg.rows.map(r => r.kind));
    cfg.rows.forEach((row, ri) => {
      const st = STREAM_MAP.get(row.kind);
      const lbl = st ? st.label : row.kind;
      const tip = st && st.tip ? ' title="' + html(st.tip) + '"' : '';
      out += '<div class="ctx-check-row"' + tip + '>'
        + '<label style="display:flex;align-items:center;gap:.65rem;flex:1 1 auto;min-width:0;cursor:pointer">'
        + '<input type="checkbox" checked data-sc-row="' + html(row.kind) + '" data-spk="' + html(spk) + '">'
        + '<span class="ctx-check-txt"><span class="ctx-check-main">' + html(lbl) + '</span></span></label>'
        + (cfg.rows.length > 1
          ? '<span class="ctx-check-actions">'
            + '<button type="button" class="rc-mini-btn" data-rc="up" data-spk="' + html(spk) + '" data-ri="' + ri + '"' + (ri <= 0 ? ' disabled' : '') + ' title="Move up">↑</button>'
            + '<button type="button" class="rc-mini-btn" data-rc="dn" data-spk="' + html(spk) + '" data-ri="' + ri + '"' + (ri >= cfg.rows.length - 1 ? ' disabled' : '') + ' title="Move down">↓</button>'
            + '</span>'
          : '')
        + '</div>';
    });
    for (const st of AVAILABLE_STREAMS) {
      if (shownKinds.has(st.id)) continue;
      out += '<label class="ctx-check-row"' + (st.tip ? ' title="' + html(st.tip) + '"' : '') + '>'
        + '<input type="checkbox" data-sc-row="' + html(st.id) + '" data-spk="' + html(spk) + '">'
        + '<span class="ctx-check-txt"><span class="ctx-check-main">' + html(st.label) + '</span></span></label>';
    }

    out += '<div class="ctx-sep"></div>'
      + '<div class="ctx-opt-row"><span class="ctx-opt-lbl">Placement</span><span class="ctx-opt-btns">'
      + '<button type="button" class="ctx-chip-btn' + (!isFloat ? ' is-on' : '') + '" data-sc="place" data-spk="' + html(spk) + '" data-val="dock">Docked</button>'
      + '<button type="button" class="ctx-chip-btn' + (isFloat ? ' is-on' : '') + '" data-sc="place" data-spk="' + html(spk) + '" data-val="float">Floating</button>'
      + '</span></div>';

    if (isFloat) {
      out += '<div class="ctx-slider-row"><span class="ctx-inline-lbl">Card width</span>'
        + '<input type="range" min="18" max="100" step="1" value="' + Math.round(cfg.w) + '" data-sc-rng="w" data-spk="' + html(spk) + '">'
        + '<span class="ctx-meta">' + Math.round(cfg.w) + '%</span></div>'
        + '<div class="ctx-slider-row"><span class="ctx-inline-lbl">Text size</span>'
        + '<input type="range" min="60" max="180" step="5" value="' + Math.round(cfg.scale * 100) + '" data-sc-rng="scale" data-spk="' + html(spk) + '">'
        + '<span class="ctx-meta">' + Math.round(cfg.scale * 100) + '%</span></div>';
    } else {
      out += '<div class="ctx-slider-row"><span class="ctx-inline-lbl">Row height</span>'
        + '<input type="range" min="65" max="200" step="5" value="' + Math.round(cfg.dockScale * 100) + '" data-sc-rng="dockScale" data-spk="' + html(spk) + '">'
        + '<span class="ctx-meta">' + Math.round(cfg.dockScale * 100) + '%</span></div>';
    }

    if (bgOpts.length && cfg.rows.length) {
      out += '<details class="ctx-more" data-more-key="spk-bg"' + moreOpenAttr('spk-bg') + '>'
        + '<summary>Behind rows</summary><div class="ctx-more-body">';
      cfg.rows.forEach((row, ri) => {
        const availBgs = bgOpts.filter(b => b.id !== row.kind);
        if (!availBgs.length) return;
        const rowLbl = STREAM_MAP.get(row.kind)?.short || row.kind;
        out += '<div class="ctx-sec">Behind ' + html(rowLbl) + '</div>';
        for (const b of availBgs) {
          const on = row.bg.includes(b.id);
          out += '<label class="ctx-check-row">'
            + '<input type="checkbox"' + (on ? ' checked' : '')
            + ' data-sc-bg="' + html(b.id) + '" data-spk="' + html(spk) + '" data-ri="' + ri + '">'
            + '<span class="ctx-check-txt"><span class="ctx-check-main">' + html(b.label) + '</span></span></label>';
        }
      });
      out += '</div></details>';
    }

    out += '<details class="ctx-more" data-more-key="spk-more"' + moreOpenAttr('spk-more') + '>'
      + '<summary>More</summary><div class="ctx-more-body">'
      + '<div class="ctx-opt-row"><span class="ctx-opt-lbl">Speaker order</span><span class="ctx-opt-btns">'
      + '<button type="button" class="ctx-chip-btn" data-sc="order-up" data-spk="' + html(spk) + '"' + (idx <= 0 ? ' disabled' : '') + '>↑ Up</button>'
      + '<button type="button" class="ctx-chip-btn" data-sc="order-dn" data-spk="' + html(spk) + '"' + (idx >= speakerOrder.length - 1 ? ' disabled' : '') + '>↓ Down</button>'
      + '</span></div>';

    if (isFloat) {
      out += '<div class="ctx-slider-row"><span class="ctx-inline-lbl">Opacity</span>'
        + '<input type="range" min="45" max="98" step="2" value="' + Math.round(cfg.alpha * 100) + '" data-sc-rng="alpha" data-spk="' + html(spk) + '">'
        + '<span class="ctx-meta">' + Math.round(cfg.alpha * 100) + '%</span></div>'
        + '<div class="ctx-opt-row"><span class="ctx-opt-lbl">Timer bar</span><span class="ctx-opt-btns">'
        + [['inherit', 'Auto'], ['bottom', 'Bottom'], ['top', 'Top'], ['hidden', 'Off']].map(([v, lbl]) =>
          '<button type="button" class="ctx-chip-btn' + (cfg.timerPos === v ? ' is-on' : '') + '" data-sc="timerPos" data-spk="' + html(spk) + '" data-val="' + v + '">' + lbl + '</button>'
        ).join('') + '</span></div>';
    } else {
      out += '<div class="ctx-slider-row"><span class="ctx-inline-lbl">Speaker width</span>'
        + '<input type="range" min="35" max="100" step="5" value="' + Math.round(cfg.dockWidth) + '" data-sc-rng="dockWidth" data-spk="' + html(spk) + '">'
        + '<span class="ctx-meta">' + Math.round(cfg.dockWidth) + '%</span></div>';
      if (cfg.dockWidth < 100) {
        out += '<div class="ctx-opt-row"><span class="ctx-opt-lbl">Align</span><span class="ctx-opt-btns">'
          + [['left', 'Left'], ['center', 'Center'], ['right', 'Right']].map(([a, lbl]) =>
            '<button type="button" class="ctx-chip-btn' + (cfg.dockAlign === a ? ' is-on' : '') + '" data-sc="dockAlign" data-spk="' + html(spk) + '" data-val="' + a + '">' + lbl + '</button>'
          ).join('') + '</span></div>';
      }
    }

    out += '<label class="ctx-check-row">'
      + '<input type="checkbox"' + (cfg.showLabel ? ' checked' : '') + ' data-sc-flag="showLabel" data-spk="' + html(spk) + '">'
      + '<span class="ctx-check-txt"><span class="ctx-check-main">Show name column</span></span></label>'
      + '<div class="ctx-inline-bar" style="padding-top:.35rem">'
      + '<button type="button" class="ctx-chip-btn" data-sc="reset-spk" data-spk="' + html(spk) + '">Reset</button>'
      + '<button type="button" class="ctx-chip-btn" style="color:#fca5a5" data-sc="hide-spk" data-spk="' + html(spk) + '">Hide</button>'
      + '</div></div></details>';

    pop.innerHTML = out;
    pop.dataset.anchorX = String(anchorX);
    pop.dataset.anchorY = String(anchorY);
    positionFixedPopover(pop, anchorX, anchorY);
  }

  // Layout modal: draggable, clear Rows position (Below/Left/Right/Float), Match-video width, and live video size
  function renderLayoutPopover(anchorX, anchorY) {
    const pop = document.getElementById('cfg-popover');
    if (!pop || !model) return;
    closeStreamMenu();
    openPopoverKind = 'layout';
    const fs = isPlayerFullscreen();
    const allFloat = anyFloatingSpeakers() && !anyDockedSpeakers();
    const side = allFloat ? 'float' : (stageCfg.rowsSide || 'below');
    const wMode = stageCfg.rowsWidthMode || 'full';
    const box = document.getElementById('video-box');
    const br = box ? box.getBoundingClientRect() : null;
    const vidPx = br && br.width > 0 ? (' · ' + Math.round(br.width) + '×' + Math.round(br.height)) : '';
    const gEl = document.getElementById('lanes-gutter');
    const curGutter = stageCfg.gutterPx > 0 ? stageCfg.gutterPx : (gEl ? Math.round(gEl.getBoundingClientRect().width) : 220);

    let out = '<div class="ctx-head" title="Drag to move"><span>Layout</span>'
      + '<button type="button" class="ctx-head-close" data-pop-close="1">×</button></div>';

    out += '<div class="ctx-opt-row"><span class="ctx-opt-lbl">Rows position</span><span class="ctx-opt-btns">'
      + [['below', 'Below'], ['left', 'Left'], ['right', 'Right'], ['float', 'Float']].map(([v, lbl]) =>
        '<button type="button" class="ctx-chip-btn' + (side === v ? ' is-on' : '') + '" data-lay="rowsSide" data-val="' + v + '">' + lbl + '</button>'
      ).join('') + '</span></div>';

    if (side === 'below') {
      out += '<div class="ctx-opt-row"><span class="ctx-opt-lbl">Rows width</span><span class="ctx-opt-btns">'
        + [['video', 'Match video'], ['full', 'Full'], ['custom', 'Custom']].map(([v, lbl]) =>
          '<button type="button" class="ctx-chip-btn' + (wMode === v ? ' is-on' : '') + '" data-lay="rowsWidthMode" data-val="' + v + '">' + lbl + '</button>'
        ).join('') + '</span></div>';
      if (wMode === 'custom') {
        out += '<div class="ctx-slider-row"><span class="ctx-inline-lbl">Width</span>'
          + '<input type="range" min="40" max="100" step="2" value="' + Math.round(stageCfg.rowsWidthPct || 75) + '" data-lay-rng="rowsWidthPct">'
          + '<span class="ctx-meta">' + Math.round(stageCfg.rowsWidthPct || 75) + '%</span></div>'
          + '<div class="ctx-opt-row"><span class="ctx-opt-lbl">Rows align</span><span class="ctx-opt-btns">'
          + [['left', 'Left'], ['center', 'Center'], ['right', 'Right']].map(([v, lbl]) =>
            '<button type="button" class="ctx-chip-btn' + (stageCfg.rowsAlign === v ? ' is-on' : '') + '" data-lay="rowsAlign" data-val="' + v + '">' + lbl + '</button>'
          ).join('') + '</span></div>';
      }
      out += '<div class="ctx-opt-row"><span class="ctx-opt-lbl">Transcript</span><span class="ctx-opt-btns">'
        + '<button type="button" class="ctx-chip-btn' + (splitView ? ' is-on' : '') + '" data-lay="split" data-val="true">Beside video</button>'
        + '<button type="button" class="ctx-chip-btn' + (!splitView ? ' is-on' : '') + '" data-lay="split" data-val="false">Below rows</button>'
        + '</span></div>';
    } else if (side === 'left' || side === 'right') {
      out += '<div class="ctx-slider-row"><span class="ctx-inline-lbl">Side width</span>'
        + '<input type="range" min="25" max="55" step="1" value="' + Math.round(stageCfg.rowsSidePct || 40) + '" data-lay-rng="rowsSidePct">'
        + '<span class="ctx-meta">' + Math.round(stageCfg.rowsSidePct || 40) + '%</span></div>';
    }

    out += '<div class="ctx-slider-row" title="Fits above the rows at exact aspect ratio; drag the bottom edge of the video to change stage height"><span class="ctx-inline-lbl">Video size</span>'
      + '<input type="range" min="40" max="100" step="2" value="' + Math.round(stageCfg.videoScale * 100) + '" data-lay-rng="videoScale">'
      + '<span class="ctx-meta" id="lay-vid-px">' + Math.round(stageCfg.videoScale * 100) + '%' + vidPx + '</span></div>'
      + '<div class="ctx-opt-row"><span class="ctx-opt-lbl">Timer bar</span><span class="ctx-opt-btns">'
      + [['bottom', 'Bottom'], ['top', 'Top'], ['hidden', 'Off']].map(([v, lbl]) =>
        '<button type="button" class="ctx-chip-btn' + (stageCfg.timerPos === v ? ' is-on' : '') + '" data-lay="timerPos" data-val="' + v + '">' + lbl + '</button>'
      ).join('') + '</span></div>';

    out += '<details class="ctx-more" data-more-key="layout-adv"' + moreOpenAttr('layout-adv') + '>'
      + '<summary>More</summary><div class="ctx-more-body">'
      + '<div class="ctx-slider-row"><span class="ctx-inline-lbl">Name width</span>'
      + '<input type="range" min="120" max="380" step="5" value="' + Math.round(curGutter || 220) + '" data-lay-rng="gutterPx">'
      + '<span class="ctx-meta">' + (stageCfg.gutterPx > 0 ? stageCfg.gutterPx + 'px' : 'Auto') + '</span></div>'
      + '<div class="ctx-opt-row"><span class="ctx-opt-lbl">Video align X</span><span class="ctx-opt-btns">'
      + [['left', 'Left'], ['center', 'Center'], ['right', 'Right']].map(([v, lbl]) =>
        '<button type="button" class="ctx-chip-btn' + (stageCfg.videoAlignX === v ? ' is-on' : '') + '" data-lay="videoAlignX" data-val="' + v + '">' + lbl + '</button>'
      ).join('') + '</span></div>'
      + '<div class="ctx-opt-row"><span class="ctx-opt-lbl">Video align Y</span><span class="ctx-opt-btns">'
      + [['top', 'Top'], ['center', 'Center'], ['bottom', 'Bottom']].map(([v, lbl]) =>
        '<button type="button" class="ctx-chip-btn' + (stageCfg.videoAlignY === v ? ' is-on' : '') + '" data-lay="videoAlignY" data-val="' + v + '">' + lbl + '</button>'
      ).join('') + '</span></div>'
      + '<div class="ctx-opt-row"><span class="ctx-opt-lbl">Aspect</span><span class="ctx-opt-btns">'
      + ['16:9', '4:3', '21:9'].map(v =>
        '<button type="button" class="ctx-chip-btn' + (stageCfg.videoAspect === v ? ' is-on' : '') + '" data-lay="videoAspect" data-val="' + v + '">' + v + '</button>'
      ).join('') + '</span></div>'
      + '<div class="ctx-opt-row"><span class="ctx-opt-lbl">Fullscreen</span><span class="ctx-opt-btns">'
      + [['bottom', 'Below'], ['left', 'Left'], ['right', 'Right'], ['top', 'Top'], ['off', 'Float']].map(([v, lbl]) =>
        '<button type="button" class="ctx-chip-btn' + (stageCfg.fsDock === v ? ' is-on' : '') + '" data-lay="fsDock" data-val="' + v + '">' + lbl + '</button>'
      ).join('') + '</span></div>'
      + '<div class="ctx-opt-row"><span class="ctx-opt-lbl">Handles</span><span class="ctx-opt-btns">'
      + [['hover', 'Hover'], ['show', 'Show'], ['hidden', 'Locked']].map(([v, lbl]) =>
        '<button type="button" class="ctx-chip-btn' + (stageCfg.handlesMode === v ? ' is-on' : '') + '" data-lay="handlesMode" data-val="' + v + '">' + lbl + '</button>'
      ).join('') + '</span></div>'
      + '<div class="ctx-inline-bar" style="padding-top:.25rem">'
      + '<button type="button" class="ctx-chip-btn" data-lay="matte-float">Video top + Float below</button>'
      + '</div></div></details>';

    out += '<div class="ctx-sep"></div><div class="ctx-inline-bar">'
      + '<button type="button" class="ctx-chip-btn" data-lay="toggle-fs">' + (fs ? 'Exit Fullscreen (F)' : 'Fullscreen (F)') + '</button>'
      + '<button type="button" class="ctx-chip-btn" data-lay="open-scroll">Scroll…</button>'
      + '<button type="button" class="ctx-chip-btn" data-lay="reset-layout">Reset</button>'
      + '</div>';

    pop.innerHTML = out;
    pop.dataset.anchorX = String(anchorX);
    pop.dataset.anchorY = String(anchorY);
    positionFixedPopover(pop, anchorX, anchorY);
  }

  // Scroll & Focus Spot Popover (draggable, direct, concise)
  function renderScrollPopover(anchorX, anchorY) {
    const pop = document.getElementById('cfg-popover');
    if (!pop) return;
    closeStreamMenu();
    openPopoverKind = 'scroll';
    const sc = scrollCfg;
    const isSmooth = sc.mode === 'smooth';

    let out = '<div class="ctx-head" title="Drag to move"><span>Scroll</span>'
      + '<button type="button" class="ctx-head-close" data-pop-close="1">×</button></div>';

    out += '<div class="ctx-mode-list">'
      + [
          ['page-slide', 'Page (smooth glide)', 'Still text; glides at the gold line.'],
          ['smooth', 'Continuous', 'Smooth scroll; red line stays fixed.'],
          ['page-snap', 'Page (instant)', 'Still text; snaps at the gold line.'],
        ].map(([v, title, desc]) =>
          '<button type="button" class="ctx-mode-card' + (sc.mode === v ? ' is-on' : '') + '" data-scr="mode" data-val="' + v + '">'
          + '<span class="ctx-mode-title">' + (sc.mode === v ? '✓ ' : '') + title + '</span>'
          + '<span class="ctx-mode-desc">' + desc + '</span></button>'
        ).join('')
      + '</div>';

    out += '<label class="ctx-check-row">'
      + '<input type="checkbox"' + (sc.showGuide ? ' checked' : '') + ' data-scr-flag="showGuide">'
      + '<span class="ctx-check-txt"><span class="ctx-check-main">'
      + (isSmooth ? 'Show anchor mark' : 'Show jump line &amp; countdown')
      + '</span></span></label>';

    const jp = Math.round(sc.jumpAt * 100);
    const lp = Math.round(sc.landAt * 100);
    if (!isSmooth) {
      out += '<div class="ctx-slider-row"><span class="ctx-inline-lbl">Jump at</span>'
        + '<input type="range" min="55" max="95" step="1" value="' + jp + '" data-scr-rng="jumpAt">'
        + '<span class="ctx-meta">' + jp + '%</span></div>'
        + '<div class="ctx-slider-row"><span class="ctx-inline-lbl">Focus spot</span>'
        + '<input type="range" min="5" max="45" step="1" value="' + lp + '" data-scr-rng="landAt">'
        + '<span class="ctx-meta">' + lp + '%</span></div>';
    } else {
      out += '<div class="ctx-slider-row"><span class="ctx-inline-lbl">Focus spot</span>'
        + '<input type="range" min="5" max="80" step="1" value="' + lp + '" data-scr-rng="landAt">'
        + '<span class="ctx-meta">' + lp + '%</span></div>';
    }

    out += '<details class="ctx-more" data-more-key="scroll-adv"' + moreOpenAttr('scroll-adv') + '>'
      + '<summary>More</summary><div class="ctx-more-body">';
    if (sc.mode === 'page-slide') {
      out += '<div class="ctx-opt-row"><span class="ctx-opt-lbl">Glide speed</span><span class="ctx-opt-btns">'
        + [[180, 'Fast'], [280, 'Gentle'], [420, 'Slow']].map(([v, lbl]) =>
          '<button type="button" class="ctx-chip-btn' + (sc.slideMs === v ? ' is-on' : '') + '" data-scr="slideMs" data-val="' + v + '">' + lbl + '</button>'
        ).join('') + '</span></div>';
    }
    if (!isSmooth) {
      out += '<div class="ctx-opt-row"><span class="ctx-opt-lbl">Jump presets</span><span class="ctx-opt-btns">'
        + [75, 85, 92].map(v =>
          '<button type="button" class="ctx-chip-btn' + (Math.abs(jp - v) <= 1 ? ' is-on' : '') + '" data-scr="jumpAt" data-val="' + (v / 100) + '">' + v + '%</button>'
        ).join('') + '</span></div>'
        + '<div class="ctx-opt-row"><span class="ctx-opt-lbl">Focus presets</span><span class="ctx-opt-btns">'
        + [12, 20, 30].map(v =>
          '<button type="button" class="ctx-chip-btn' + (Math.abs(lp - v) <= 1 ? ' is-on' : '') + '" data-scr="landAt" data-val="' + (v / 100) + '">' + v + '%</button>'
        ).join('') + '</span></div>';
    }
    out += '<div class="ctx-inline-bar" style="padding-top:.3rem">'
      + '<button type="button" class="ctx-chip-btn" data-scr="reset">Reset</button>'
      + '</div></div></details>';

    pop.innerHTML = out;
    pop.dataset.anchorX = String(anchorX);
    pop.dataset.anchorY = String(anchorY);
    positionFixedPopover(pop, anchorX, anchorY);
  }

  // Emphasis Labels popover (draggable, crisp, direct)
  function renderLabelsPopover(anchorX, anchorY) {
    const pop = document.getElementById('cfg-popover');
    if (!pop) return;
    closeStreamMenu();
    openPopoverKind = 'labels';
    const ml = metaLabels;

    let out = '<div class="ctx-head" title="Drag to move"><span>Emphasis Labels</span>'
      + '<button type="button" class="ctx-head-close" data-pop-close="1">×</button></div>';

    out += '<label class="ctx-check-row">'
      + '<input type="checkbox"' + (ml.enabled ? ' checked' : '') + ' data-ml-flag="enabled">'
      + '<span class="ctx-check-txt"><span class="ctx-check-main">Show emphasis labels</span></span></label>';

    out += '<div class="ctx-opt-row"><span class="ctx-opt-lbl">Style</span><span class="ctx-opt-btns">'
      + [['words', 'Words'], ['numeric', 'Numbers'], ['both', 'Both']].map(([v, lbl]) =>
        '<button type="button" class="ctx-chip-btn' + (ml.format === v ? ' is-on' : '') + '" data-ml="format" data-val="' + v + '">' + lbl + '</button>'
      ).join('') + '</span></div>'
      + '<div class="ctx-opt-row"><span class="ctx-opt-lbl">Amount</span><span class="ctx-opt-btns">'
      + [['strict', 'Few'], ['normal', 'Normal'], ['all', 'More']].map(([v, lbl]) =>
        '<button type="button" class="ctx-chip-btn' + (ml.sensitivity === v ? ' is-on' : '') + '" data-ml="sensitivity" data-val="' + v + '">' + lbl + '</button>'
      ).join('') + '</span></div>';

    out += '<details class="ctx-more" data-more-key="labels-adv"' + moreOpenAttr('labels-adv') + '>'
      + '<summary>Types &amp; corner</summary><div class="ctx-more-body">'
      + '<div class="ctx-opt-row"><span class="ctx-opt-lbl">Corner</span><span class="ctx-opt-btns">'
      + [['br', 'Bot-right'], ['tr', 'Top-right'], ['tl', 'Top-left']].map(([v, lbl]) =>
        '<button type="button" class="ctx-chip-btn' + (ml.position === v ? ' is-on' : '') + '" data-ml="position" data-val="' + v + '">' + lbl + '</button>'
      ).join('') + '</span></div>'
      + '<div class="ctx-opt-row"><span class="ctx-opt-lbl">Max per turn</span><span class="ctx-opt-btns">'
      + [1, 2].map(v =>
        '<button type="button" class="ctx-chip-btn' + (ml.maxPerBlock === v ? ' is-on' : '') + '" data-ml="maxPerBlock" data-val="' + v + '">' + v + '</button>'
      ).join('') + '</span></div>'
      + '<div class="ctx-sep"></div>';

    const defs = [
      ['falsetto', 'Falsetto', '9.5+ semitones above normal'],
      ['high', 'Rising pitch', '6+ semitones rising'],
      ['low', 'Low pitch', '3.5+ semitones below normal'],
      ['loud', 'Loud', '7.5+ dB louder than normal'],
      ['quiet', 'Quiet', '6.5+ dB softer than normal'],
      ['fast', 'Fast', '1.45× normal speed or faster'],
      ['slow', 'Slow', '0.62× normal speed or slower'],
    ];
    for (const [k, lbl, tip] of defs) {
      out += '<label class="ctx-check-row" title="' + html(tip) + '">'
        + '<input type="checkbox"' + (ml.kinds[k] ? ' checked' : '') + ' data-ml-kind="' + k + '">'
        + '<span class="ctx-check-txt"><span class="ctx-check-main">' + lbl + '</span></span></label>';
    }
    out += '</div></details>';

    pop.innerHTML = out;
    pop.dataset.anchorX = String(anchorX);
    pop.dataset.anchorY = String(anchorY);
    positionFixedPopover(pop, anchorX, anchorY);
  }

  // Right-click menu on rows: edits all speakers together when Lock is ON, or clicked speaker when Unlocked
  function renderStreamMenu(anchorX, anchorY) {
    const menu = document.getElementById('stream-ctx-menu');
    if (!menu || !ctxMenuState || !model) return;
    closeCfgPopover();
    const {hitSpk, hitKind} = ctxMenuState;
    const multi = speakerOrder.length > 1;
    const locked = syncSpeakers && multi;
    const editSpk = hitSpk || (locked ? primaryTemplateSpeaker() : '');
    const sc = editSpk ? speakerConfigs[editSpk] : null;
    const spkName = hitSpk ? spkDisplay(hitSpk) : '';
    const hitRi = sc && hitKind ? sc.rows.findIndex(r => r.kind === hitKind) : -1;
    ctxMenuState.hitRi = hitRi;

    const headTitle = locked
      ? '🔒 All speakers · Rows'
      : (hitSpk ? (spkName + ' · Rows') : 'All Speakers · Rows');
    const lockPill = multi
      ? '<button type="button" class="ctx-head-pill" data-act="toggle-sync"'
        + (editSpk ? ' data-spk="' + html(editSpk) + '"' : '')
        + ' title="' + (locked ? 'Unlock to edit only this speaker' : 'Lock and copy this layout to all speakers') + '">'
        + (locked ? 'Unlock' : '🔒 Lock all') + '</button>'
      : '';

    let out = '<div class="ctx-head" title="Drag to move">'
      + (!locked && hitSpk ? avatarHtml(hitSpk, 'av-xs') : '')
      + '<span>' + html(headTitle) + '</span>'
      + lockPill
      + '<button type="button" class="ctx-head-close" data-act="close-menu">×</button></div>';

    if (sc) {
      const lastRow = locked && sc.rows.length <= 1;
      for (const st of AVAILABLE_STREAMS) {
        const checked = speakerHasKind(sc, st.id);
        out += '<label class="ctx-check-row"' + (st.tip ? ' title="' + html(st.tip) + '"' : '') + '>'
          + '<input type="checkbox"' + (checked ? ' checked' : '')
          + (checked && lastRow ? ' disabled title="Keep at least one row; hide speakers individually"' : '')
          + ' data-ctx-row="' + html(st.id) + '" data-spk="' + html(editSpk) + '">'
          + '<span class="ctx-check-txt"><span class="ctx-check-main">' + html(st.label) + '</span></span></label>';
      }

      if (hitRi >= 0) {
        const row = sc.rows[hitRi];
        const rowLabel = STREAM_MAP.get(row.kind)?.short || row.kind;
        const bgOpts = combinableBgLayers(editSpk).filter(b => b.id !== row.kind);
        if (bgOpts.length) {
          out += '<div class="ctx-sep"></div>'
            + '<div class="ctx-sec">Behind ' + html(rowLabel) + '</div>';
          for (const b of bgOpts) {
            const on = row.bg.includes(b.id);
            out += '<label class="ctx-check-row">'
              + '<input type="checkbox"' + (on ? ' checked' : '')
              + ' data-ctx-bg="' + html(b.id) + '" data-spk="' + html(editSpk) + '" data-ri="' + hitRi + '">'
              + '<span class="ctx-check-txt"><span class="ctx-check-main">' + html(b.label) + '</span></span></label>';
          }
        }
        if (sc.rows.length > 1) {
          out += '<div class="ctx-sep"></div>'
            + '<div class="ctx-opt-row"><span class="ctx-opt-lbl">Move ' + html(rowLabel) + '</span>'
            + '<span class="ctx-opt-btns">'
            + '<button type="button" class="ctx-chip-btn" data-act="row-up" data-spk="' + html(editSpk) + '" data-ri="' + hitRi + '"' + (hitRi <= 0 ? ' disabled' : '') + '>↑ Up</button>'
            + '<button type="button" class="ctx-chip-btn" data-act="row-dn" data-spk="' + html(editSpk) + '" data-ri="' + hitRi + '"' + (hitRi >= sc.rows.length - 1 ? ' disabled' : '') + '>↓ Down</button>'
            + '</span></div>';
        }
      }

      out += '<div class="ctx-sep"></div>'
        + '<button type="button" class="ctx-item" data-act="toggle-spk-float" data-spk="' + html(editSpk) + '">'
        + '<span>' + (sc.placement === 'float' ? 'Dock below video' : 'Float over video') + '</span></button>';
      if (hitSpk && multi) {
        out += '<button type="button" class="ctx-item ctx-danger" data-act="hide-spk" data-spk="' + html(hitSpk) + '">'
          + '<span>Hide ' + html(spkName) + '</span></button>';
      }
      out += '<button type="button" class="ctx-item" data-act="' + (locked ? 'open-all' : 'open-spk-cfg') + '" data-spk="' + html(editSpk) + '">'
        + '<span>More settings…</span></button>';
    } else {
      const visSpks = speakerOrder.filter(s => speakerConfigs[s]?.visible);
      const targets = visSpks.length ? visSpks : speakerOrder;
      for (const st of AVAILABLE_STREAMS) {
        const allHave = targets.length > 0 && targets.every(s => speakerHasKind(speakerConfigs[s], st.id));
        out += '<label class="ctx-check-row"' + (st.tip ? ' title="' + html(st.tip) + '"' : '') + '>'
          + '<input type="checkbox"' + (allHave ? ' checked' : '')
          + ' data-ctx-all-row="' + html(st.id) + '">'
          + '<span class="ctx-check-txt"><span class="ctx-check-main">' + html(st.label) + '</span></span></label>';
      }
      out += '<div class="ctx-sep"></div>'
        + '<button type="button" class="ctx-item" data-act="open-all"><span>More settings…</span></button>';
    }

    menu.innerHTML = out;
    const pos = positionFixedPopover(menu, anchorX, anchorY);
    ctxMenuState.x = pos.x;
    ctxMenuState.y = pos.y;
  }
  function showStreamMenu(ev) {
    if (!model) return;
    ev.preventDefault();
    ev.stopPropagation();
    const rowEl = ev.target.closest('[data-row-spk]');
    const deckEl = ev.target.closest('[data-spk]');
    const hitSpk = rowEl ? rowEl.dataset.rowSpk : (deckEl ? deckEl.dataset.spk : '');
    const hitKind = rowEl ? rowEl.dataset.rowKind : '';
    ctxMenuState = {hitSpk, hitKind, x: ev.clientX, y: ev.clientY};
    renderStreamMenu(ev.clientX, ev.clientY);
  }

  function rubyHtml(ruby, fallback) {
    if (!ruby || !Array.isArray(ruby) || !ruby.length) return html(fallback || '');
    return ruby.map(pair => {
      const t = pair[0] || '';
      const r = pair[1] || '';
      if (!r) return html(t);
      return '<ruby>' + html(t) + '<rp>(</rp><rt>' + html(r) + '</rt><rp>)</rp></ruby>';
    }).join('');
  }
  function loadKnownVocab() {
    try {
      const arr = JSON.parse(localStorage.getItem('ovpub.knownVocab') || '[]');
      knownVocab = new Set(Array.isArray(arr) ? arr.map(String) : []);
    } catch { knownVocab = new Set(); }
  }
  function saveKnownVocab() {
    localStorage.setItem('ovpub.knownVocab', JSON.stringify([...knownVocab]));
  }
  function vocabKey(v) {
    return (v.base || '') + '|' + (v.kana || '');
  }

  function catInfo(id) {
    return catMap.get(id) || {id: id || 'other', label: id || 'Other', color: '#7cc4ff'};
  }
  function parseClockInput(str) {
    const s = String(str || '').trim();
    if (/^\d+(?:\.\d+)?$/.test(s)) return Number(s);
    const parts = s.split(':').map(Number);
    if (parts.some(n => !Number.isFinite(n) || n < 0)) return NaN;
    if (parts.length === 2) return parts[0] * 60 + parts[1];
    if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
    return NaN;
  }
  function mergedAnnotations(includeSeed) {
    const deletedSet = new Set(annState.deleted || []);
    const edits = annState.edits || {};
    const out = [];
    if (includeSeed) {
      for (const item of seedAnnotations) {
        if (deletedSet.has(item.id)) continue;
        const patch = edits[item.id];
        out.push(patch ? {...item, ...patch, _origin: 'edited'} : {...item, _origin: 'ai'});
      }
    }
    for (const item of (annState.added || [])) out.push({...item, _origin: 'user'});
    out.sort((a, b) => (a.t - b.t) || String(a.id).localeCompare(String(b.id)));
    return out;
  }
  function visibleTimelineAnnotations() {
    if (!showAnnotations) return mergedAnnotations(false);
    const list = mergedAnnotations(true);
    return annFilter === 'all' ? list : list.filter(a => a.cat === annFilter);
  }

  function html(s) {
    return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }
  function clock(t) {
    t = Math.max(0, Math.floor(Number(t) || 0));
    const h = Math.floor(t / 3600);
    const m = Math.floor(t / 60) % 60;
    const s = t % 60;
    return h ? h + ':' + String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0')
      : m + ':' + String(s).padStart(2, '0');
  }
  function clockPrecise(t) {
    t = Math.max(0, Number(t) || 0);
    const whole = Math.floor(t);
    const tenths = Math.floor((t - whole) * 10);
    return clock(whole) + '.' + tenths;
  }
  function clipText(text, maxLen) {
    const s = String(text || '').trim();
    return s.length > maxLen ? s.slice(0, maxLen - 1).trimEnd() + '…' : s;
  }
  function parseHashTime() {
    const m = location.hash.match(/(?:^#|&)t=([0-9]+(?:\.[0-9]+)?)/);
    return m ? Number(m[1]) : null;
  }
  function currentTime() {
    if (ytPlaying && ytStamp > 0) {
      const dt = Math.min(0.8, (performance.now() - ytStamp) / 1000);
      return Math.max(0, Math.min(model ? model.duration : 1e9, ytTime + dt * ytRate));
    }
    return ytTime;
  }

  function postYT(func, args) {
    if (!iframe || !iframe.contentWindow) return;
    iframe.contentWindow.postMessage(
      JSON.stringify({event: 'command', func, args: args || [], id: 1, channel: 'widget'}),
      YT_ORIGIN
    );
  }
  function seekAndPlay(t) {
    t = Math.max(0, Number(t) || 0);
    ytTime = t;
    ytStamp = performance.now();
    cancelAllPageAnims();
    if (!ytReady) pendingUserSeek = t;
    postYT('seekTo', [t, true]);
    postYT('playVideo', []);
    syncAll(true);
  }

  function fmtRatePct(r) {
    return Math.round((Number(r) || 1) * 100) + '%';
  }
  function nextDiscreteRate(cur, dir) {
    const rates = (ytAvailRates.length >= 2 ? ytAvailRates : [0.25, 0.5, 0.75, 1, 1.25, 1.5, 1.75, 2])
      .slice().sort((a, b) => a - b);
    if (dir < 0) {
      for (let i = rates.length - 1; i >= 0; i--) {
        if (rates[i] < cur - 0.005) return rates[i];
      }
      return rates[0];
    }
    for (let i = 0; i < rates.length; i++) {
      if (rates[i] > cur + 0.005) return rates[i];
    }
    return rates[rates.length - 1];
  }
  function syncSpeedUi() {
    const shown = (!ytReady || ratePending) ? desiredRate : ytRate;
    const txt = fmtRatePct(shown);
    const custom = Math.abs(shown - 1) > 0.005;
    const stepLblDown = coarseRateSnap ? '−' : '−5%';
    const stepLblUp = coarseRateSnap ? '+' : '+5%';
    const downTip = coarseRateSnap
      ? 'Slower (' + fmtRatePct(nextDiscreteRate(shown, -1)) + ' — YouTube embed snaps to discrete steps)  ['
      : 'Slower (−5%)  [';
    const upTip = coarseRateSnap
      ? 'Faster (' + fmtRatePct(nextDiscreteRate(shown, 1)) + ' — YouTube embed snaps to discrete steps)  ]'
      : 'Faster (+5%)  ]';
    const valTip = coarseRateSnap
      ? 'Playback speed ' + txt + ' (YouTube embed snaps to available steps). Click or press \\ to reset to 100%.'
      : 'Playback speed ' + txt + '. Click or press \\ to reset to 100%.';
    for (const [dId, vId, uId] of [['speed-down', 'speed-val', 'speed-up'], ['hud-speed-down', 'hud-speed-val', 'hud-speed-up']]) {
      const d = document.getElementById(dId);
      const v = document.getElementById(vId);
      const u = document.getElementById(uId);
      if (d) { d.textContent = stepLblDown; d.title = downTip; d.disabled = shown <= 0.255; }
      if (v) { v.textContent = txt; v.title = valTip; v.classList.toggle('is-custom', custom); }
      if (u) { u.textContent = stepLblUp; u.title = upTip; u.disabled = shown >= 1.995; }
    }
  }
  function setPlaybackSpeed(rate, persist) {
    const clamped = Math.round(clampNum(rate, 0.25, 2.0, 1.0) * 20) / 20;
    desiredRate = clamped;
    if (persist !== false) localStorage.setItem('ovpub.rate', String(clamped));
    if (ytReady) {
      ratePending = true;
      postYT('setPlaybackRate', [clamped]);
    } else {
      ytRate = clamped;
    }
    syncSpeedUi();
  }
  function stepPlaybackSpeed(dir) {
    if (speedCheckTimer) { clearTimeout(speedCheckTimer); speedCheckTimer = 0; }
    const base = (!ytReady || ratePending) ? desiredRate : ytRate;
    const target = coarseRateSnap
      ? nextDiscreteRate(base, dir)
      : Math.round(clampNum(base + dir * 0.05, 0.25, 2.0, 1.0) * 20) / 20;
    if (Math.abs(target - base) < 0.004) return;
    const prevRate = ytReady ? ytRate : base;
    setPlaybackSpeed(target, true);
    if (ytReady && !coarseRateSnap) {
      speedCheckTimer = setTimeout(() => {
        speedCheckTimer = 0;
        if (Math.abs(ytRate - target) > 0.015 && Math.abs(ytRate - prevRate) < 0.015) {
          ratePending = false;
          coarseRateSnap = true;
          const snapped = nextDiscreteRate(prevRate, dir);
          if (Math.abs(snapped - ytRate) > 0.005) setPlaybackSpeed(snapped, true);
          else { desiredRate = ytRate; syncSpeedUi(); }
        }
      }, 360);
    }
  }

  function setupYouTube(videoId) {
    iframe = document.getElementById('yt-frame');
    if (pendingHashSeek == null && model && model.clipStart > 0) {
      pendingHashSeek = model.clipStart;
    }
    if (pendingHashSeek != null && pendingHashSeek > 0) ytTime = pendingHashSeek;
    const originParam = /^https?:\/\//.test(location.origin)
      ? '&origin=' + encodeURIComponent(location.origin)
      : '';
    const startParam = pendingHashSeek != null ? '&start=' + Math.floor(pendingHashSeek) : '';
    iframe.src = YT_ORIGIN + '/embed/' + encodeURIComponent(videoId)
      + '?enablejsapi=1&rel=0&playsinline=1&cc_load_policy=0&iv_load_policy=3' + originParam + startParam;

    let handshakeTries = 0;
    let handshakeTimer = 0;
    function ping() {
      if (ytReady || handshakeTries > 40 || !iframe.contentWindow) {
        if (handshakeTimer) { clearInterval(handshakeTimer); handshakeTimer = 0; }
        return;
      }
      handshakeTries += 1;
      iframe.contentWindow.postMessage(
        JSON.stringify({event: 'listening', id: 1, channel: 'widget'}),
        YT_ORIGIN
      );
      postYT('addEventListener', ['onStateChange']);
      postYT('addEventListener', ['onPlaybackRateChange']);
      postYT('addEventListener', ['onError']);
    }
    iframe.addEventListener('load', () => {
      ping();
      if (!handshakeTimer) handshakeTimer = setInterval(ping, 350);
    });

    window.addEventListener('message', event => {
      if (event.origin !== YT_ORIGIN && event.origin !== 'https://www.youtube.com') return;
      if (typeof event.data !== 'string') return;
      let msg;
      try { msg = JSON.parse(event.data); } catch { return; }
      if (!msg || typeof msg !== 'object') return;
      if (!ytReady) {
        ytReady = true;
        if (handshakeTimer) { clearInterval(handshakeTimer); handshakeTimer = 0; }
        if (Math.abs(desiredRate - 1) > 0.005) postYT('setPlaybackRate', [desiredRate]);
        if (pendingUserSeek != null) {
          const target = pendingUserSeek;
          pendingUserSeek = null;
          postYT('seekTo', [target, true]);
          postYT('playVideo', []);
        } else if (pendingHashSeek != null && pendingHashSeek > 0) {
          ytTime = pendingHashSeek;
          ytStamp = performance.now();
          pendingHashSeek = null;
          syncAll(true);
        }
        syncSpeedUi();
      }
      if ((msg.event === 'infoDelivery' || msg.event === 'initialDelivery') && msg.info) {
        if (typeof msg.info.currentTime === 'number') {
          ytTime = msg.info.currentTime;
          ytStamp = performance.now();
        }
        if (Array.isArray(msg.info.availablePlaybackRates) && msg.info.availablePlaybackRates.length) {
          ytAvailRates = msg.info.availablePlaybackRates.map(Number).filter(n => Number.isFinite(n) && n > 0);
        }
        if (typeof msg.info.playbackRate === 'number' && msg.info.playbackRate > 0) {
          ytRate = msg.info.playbackRate;
          if (!ratePending || Math.abs(ytRate - desiredRate) < 0.015) {
            desiredRate = ytRate;
            ratePending = false;
          }
          syncSpeedUi();
        }
        if (typeof msg.info.playerState === 'number') {
          const playing = msg.info.playerState === 1;
          if (playing !== ytPlaying) {
            ytPlaying = playing;
            if (playing && !rafId) rafId = requestAnimationFrame(tick);
            if (!playing && rafId && !hasActivePageAnim()) { cancelAnimationFrame(rafId); rafId = 0; }
          }
        }
        syncAll(false);
      } else if (msg.event === 'onPlaybackRateChange' && typeof msg.info === 'number' && msg.info > 0) {
        ytRate = msg.info;
        desiredRate = msg.info;
        ratePending = false;
        syncSpeedUi();
      } else if (msg.event === 'onStateChange') {
        const playing = msg.info === 1;
        ytPlaying = playing;
        if (playing && !rafId) rafId = requestAnimationFrame(tick);
        if (!playing && rafId && !hasActivePageAnim()) { cancelAnimationFrame(rafId); rafId = 0; }
        syncAll(false);
      } else if (msg.event === 'onError') {
        const code = Number(msg.info);
        if ((code === 101 || code === 150) && iframe && iframe.parentElement) {
          let banner = iframe.parentElement.querySelector('.yt-embed-error');
          if (!banner) {
            banner = document.createElement('div');
            banner.className = 'yt-embed-error';
            banner.style.cssText = 'position:absolute;inset:0;z-index:8;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:10px;padding:18px;text-align:center;background:rgba(7,8,10,0.92);color:#fff;';
            iframe.parentElement.appendChild(banner);
          }
          banner.innerHTML = '<strong>YouTube embedding is disabled for this video (error ' + code + ').</strong>'
            + '<span style="color:#b8c0cc;font-size:13px">The uploader blocked embedded playback on external sites.</span>'
            + '<a href="https://www.youtube.com/watch?v=' + encodeURIComponent(videoId) + '" target="_blank" rel="noopener" '
            + 'style="color:#7cc4ff;text-decoration:underline;font-size:13px">Open on YouTube</a>';
        }
      }
    });
  }

  function expandCompact(raw) {
    const spks = raw.speakers || [];
    const segments = (raw.segments || []).map(s => {
      const tokens = Array.isArray(s.tk)
        ? s.tk.map(tk => ({
            start: Number(tk[0]),
            end: Number(tk[1]),
            word: String(tk[2] || ''),
            ruby: tk[3] || '',
            gloss: String(tk[4] || ''),
            vid: tk[5] == null ? -1 : Number(tk[5]),
          }))
        : [];
      const words = tokens.length
        ? tokens
        : (s.w || []).map(w => ({start: Number(w[0]), end: Number(w[1]), word: String(w[2]), ruby: '', gloss: '', vid: -1}));
      return {
        index: s.i,
        start: Number(s.s),
        end: Number(s.e),
        speaker: spks[s.k] || '',
        text: s.t || '',
        std: String(s.std || ''),
        en: String(s.en || ''),
        fields: s.f && typeof s.f === 'object' ? s.f : {},
        words,
        tokens,
      };
    });
    const vocab = (raw.vocab || []).map(v => ({
      id: Number(v.id),
      base: String(v.b || v.base || ''),
      ruby: v.rb || v.ruby || '',
      kana: String(v.k || v.kana || ''),
      romaji: String(v.rm || v.romaji || ''),
      diff: String(v.d || v.diff || 'basic'),
      gloss: String(v.g || v.gloss || ''),
      role: String(v.rl || v.role || ''),
      note: String(v.n || v.note || ''),
      count: Number(v.c || v.count || 0),
      times: Array.isArray(v.t || v.times) ? (v.t || v.times).map(Number) : [],
    }));
    const acousticOverlaps = (raw.overlaps || []).map(ov => ({
      start: Number(ov[0]),
      end: Number(ov[1]),
      speakers: (ov[2] || []).map(k => spks[k] || '').filter(Boolean),
    }));
    const pulses = (raw.pulses || []).map(p => ({
      start: Number(p[0]),
      end: Number(p[1]),
      speaker: spks[p[2]] || '',
      label: p[3] ? String(p[3]) : '',
      note: p[4] ? String(p[4]) : '',
    }));
    return {
      video_id: raw.video_id,
      language: String(raw.language || ''),
      dialect: String(raw.dialect || ''),
      title: raw.title,
      channel: raw.channel,
      upload_date: raw.upload_date,
      duration: Number(raw.duration) || 0,
      clip_start: raw.clip_start != null ? Number(raw.clip_start) : null,
      clip_end: raw.clip_end != null ? Number(raw.clip_end) : null,
      chapters: raw.chapters || [],
      avatars: raw.avatars && typeof raw.avatars === 'object' ? raw.avatars : {},
      speaker_names: raw.speaker_names && typeof raw.speaker_names === 'object' ? raw.speaker_names : {},
      tracks: Array.isArray(raw.tracks) ? raw.tracks : [],
      segments,
      vocab,
      acousticOverlaps,
      pulses,
    };
  }

  function buildOverlapModel(data) {
    const segments = data.segments || [];
    let maxEnd = Number(data.duration) || 0;
    const speakers = [];
    const speakerCounts = new Map();
    const byIndex = new Map();
    const infoByIndex = new Map();
    for (const seg of segments) {
      if (seg.end > maxEnd) maxEnd = seg.end;
      byIndex.set(seg.index, seg);
      infoByIndex.set(seg.index, {partners: [], overlapsPrev: false, chipsByWord: new Map(), endChips: []});
      const spk = seg.speaker || '';
      if (spk) {
        if (!speakerCounts.has(spk)) speakers.push(spk);
        speakerCounts.set(spk, (speakerCounts.get(spk) || 0) + 1);
      }
    }
    const colorMap = new Map();
    speakers.forEach((s, i) => colorMap.set(s, SPEAKER_PALETTE[i % SPEAKER_PALETTE.length]));
    const colorOf = s => (s && colorMap.get(s)) || UNASSIGNED;

    const sorted = [...segments].sort((a, b) => (a.start - b.start) || (a.end - b.end));
    const active = [];
    const rawOverlaps = [];

    function attachChip(host, guest, ovStart, ovEnd) {
      const info = infoByIndex.get(host.index);
      const chip = {other: guest, color: colorOf(guest.speaker).fg, ovStart, ovEnd};
      const words = host.words || [];
      if (!words.length) { info.endChips.push(chip); return; }
      let anchor = -1;
      for (let i = 0; i < words.length; i++) {
        if (words[i].start < ovEnd && words[i].end > ovStart) anchor = i;
      }
      if (anchor === -1) {
        for (let i = 0; i < words.length; i++) {
          if (words[i].start <= guest.start) anchor = i; else break;
        }
        if (anchor === -1) anchor = 0;
      }
      if (!info.chipsByWord.has(anchor)) info.chipsByWord.set(anchor, []);
      info.chipsByWord.get(anchor).push(chip);
    }

    for (const seg of sorted) {
      for (let i = active.length - 1; i >= 0; i--) {
        if (active[i].end <= seg.start + 0.05) active.splice(i, 1);
      }
      for (const prev of active) {
        if ((prev.speaker || '') === (seg.speaker || '')) continue;
        const ovStart = Math.max(prev.start, seg.start);
        const ovEnd = Math.min(prev.end, seg.end);
        if (ovEnd - ovStart < 0.05) continue;
        infoByIndex.get(prev.index).partners.push({other: seg, ovStart, ovEnd});
        infoByIndex.get(seg.index).partners.push({other: prev, ovStart, ovEnd});
        infoByIndex.get(seg.index).overlapsPrev = true;
        rawOverlaps.push({
          start: ovStart, end: ovEnd,
          speakers: [prev.speaker || 'Unassigned', seg.speaker || 'Unassigned'],
          indices: [prev.index, seg.index],
        });
        if (seg.start >= prev.start + 0.15 || prev.end > seg.end + 0.8) attachChip(prev, seg, ovStart, ovEnd);
        else if (seg.end > prev.end + 0.8) attachChip(seg, prev, ovStart, ovEnd);
      }
      active.push(seg);
    }
    for (const ov of (data.acousticOverlaps || [])) {
      rawOverlaps.push({
        start: ov.start, end: ov.end,
        speakers: ov.speakers.length ? ov.speakers : ['Unassigned'],
        indices: [],
      });
    }
    rawOverlaps.sort((a, b) => a.start - b.start || a.end - b.end);
    const overlapSpans = [];
    for (const ov of rawOverlaps) {
      const last = overlapSpans[overlapSpans.length - 1];
      if (last && ov.start <= last.end + 0.15) {
        if (ov.end > last.end) last.end = ov.end;
        ov.speakers.forEach(s => last.speakers.add(s));
        ov.indices.forEach(id => last.indices.add(id));
      } else {
        overlapSpans.push({
          start: ov.start, end: ov.end,
          speakers: new Set(ov.speakers), indices: new Set(ov.indices),
        });
      }
    }
    const bySpeaker = new Map();
    const pulsesBySpeaker = new Map();
    for (const s of speakers) { bySpeaker.set(s, []); pulsesBySpeaker.set(s, []); }
    for (const seg of sorted) {
      if (seg.speaker && bySpeaker.has(seg.speaker)) bySpeaker.get(seg.speaker).push(seg);
    }
    for (const p of (data.pulses || [])) {
      if (p.speaker && pulsesBySpeaker.has(p.speaker)) pulsesBySpeaker.get(p.speaker).push(p);
    }
    if ((data.acousticOverlaps || []).length) {
      for (const seg of sorted) {
        const info = infoByIndex.get(seg.index);
        for (const ov of overlapSpans) {
          if (ov.end <= seg.start) continue;
          if (ov.start >= seg.end) break;
          if (ov.speakers.has(seg.speaker)) {
            info.hasAcousticOv = true;
            for (const otherSpk of ov.speakers) {
              if (otherSpk !== seg.speaker) {
                info.acousticBands = info.acousticBands || [];
                info.acousticBands.push({start: Math.max(seg.start, ov.start), end: Math.min(seg.end, ov.end), speaker: otherSpk});
              }
            }
          }
        }
      }
    }
    const clipStart = data.clip_start != null && Number.isFinite(data.clip_start) ? Math.max(0, data.clip_start) : 0;
    const clipEnd = data.clip_end != null && Number.isFinite(data.clip_end) && data.clip_end > clipStart
      ? data.clip_end
      : Math.max(clipStart + 1, maxEnd);
    return {
      duration: Math.max(1, maxEnd),
      clipStart, clipEnd,
      speakers, speakerCounts, colorOf, byIndex, infoByIndex, overlapSpans, sorted, bySpeaker, pulsesBySpeaker,
    };
  }

  function getLaneMeasurer(scaleRem) {
    if (!laneMeasureCtx) {
      laneMeasureCtx = document.createElement('canvas').getContext('2d');
    }
    const rootPx = parseFloat(getComputedStyle(document.documentElement).fontSize) || 15;
    const family = getComputedStyle(document.body).fontFamily || 'sans-serif';
    const font = '600 ' + (scaleRem * rootPx).toFixed(2) + 'px ' + family;
    if (laneMeasureCtx && font !== laneMeasureFont) {
      laneMeasureCtx.font = font;
      laneMeasureFont = font;
    }
    return laneMeasureCtx;
  }

  function laneTokensForSpan(seg, s0, s1) {
    const rawWords = seg.words || [];
    const tokens = [];
    if (rawWords.length) {
      for (const w of rawWords) {
        const txt = String(w.word || '').trim();
        if (!txt) continue;
        if (!isCjk && tokens.length && /^[,.;:!?)]/.test(txt)) {
          const prev = tokens[tokens.length - 1];
          prev.word += txt;
          if (w.end > prev.end) prev.end = w.end;
        } else {
          tokens.push({
            word: txt, start: w.start, end: Math.max(w.start, w.end),
            ruby: w.ruby || '', gloss: w.gloss || '', vid: w.vid == null ? -1 : w.vid,
          });
        }
      }
    } else {
      const parts = String(seg.text || '').trim().split(/\s+/).filter(Boolean);
      const totalWt = parts.reduce((a, w) => a + w.length + 1, 0) || 1;
      const dur = Math.max(0.001, seg.end - seg.start);
      let acc = 0;
      for (const p of parts) {
        const wt = p.length + 1;
        const ws = seg.start + (acc / totalWt) * dur;
        acc += wt;
        tokens.push({word: p, start: ws, end: seg.start + (acc / totalWt) * dur, ruby: '', gloss: '', vid: -1});
      }
    }
    const visible = tokens.filter(t => t.end > s0 + 0.005 && t.start < s1 - 0.005);
    return visible.length ? visible : tokens.slice(0, 1);
  }

  function solveTimedWordPositions(ideals, widths, spacePx, innerPx, totalPx) {
    const n = ideals.length;
    const maxShift = Math.max(0, innerPx - totalPx);
    const cum = new Array(n);
    const blocks = [];
    let cur = 0;
    for (let i = 0; i < n; i++) {
      cum[i] = cur;
      blocks.push({sum: ideals[i] - cur, count: 1});
      while (
        blocks.length >= 2
        && (blocks[blocks.length - 2].sum / blocks[blocks.length - 2].count)
           > (blocks[blocks.length - 1].sum / blocks[blocks.length - 1].count)
      ) {
        const last = blocks.pop();
        blocks[blocks.length - 1].sum += last.sum;
        blocks[blocks.length - 1].count += last.count;
      }
      cur += widths[i] + spacePx;
    }
    const xs = new Array(n);
    let idx = 0;
    for (const blk of blocks) {
      const shift = Math.max(0, Math.min(maxShift, blk.sum / blk.count));
      for (let k = 0; k < blk.count; k++) {
        xs[idx] = shift + cum[idx];
        idx += 1;
      }
    }
    return xs;
  }

  function wordOverlapColor(tok, info) {
    if (!info) return '';
    for (const p of (info.partners || [])) {
      if (tok.start < p.ovEnd && tok.end > p.ovStart) return model.colorOf(p.other.speaker).fg;
    }
    for (const ab of (info.acousticBands || [])) {
      if (tok.start < ab.end && tok.end > ab.start) return model.colorOf(ab.speaker).fg;
    }
    return '';
  }

  function shortGrammarCue(v) {
    if (!v) return '';
    const r = String(v.role || '').toLowerCase();
    const n = String(v.note || '').toLowerCase();
    if (r.startsWith('particle')) {
      const sub = r.replace(/^particle\s*[:,-]?\s*/, '').trim();
      return sub ? sub.split(/[,/]/)[0].trim().slice(0, 14) : 'particle';
    }
    if (r.includes('humble') || n.includes('humble')) return 'humble';
    if (r.includes('honorific') || r.includes('respectful')) return 'respectful';
    if (r.includes('polite past')) return 'polite past';
    if (r.includes('polite request')) return 'polite req';
    if (r.includes('polite')) return 'polite';
    if (r.includes('voseo')) return 'AR voseo';
    if (r.includes('humorous') || r.includes('ironic') || n.includes('joking')) return 'humorous';
    if (r.includes('metaphor') || r.includes('figurative')) return 'figurative';
    if (r.includes('discourse') || r.includes('filler') || r.includes('hedge') || n.includes('filler')) return 'filler / hedge';
    if (r.includes('slang') || v.diff === 'slang') return 'slang';
    if (r.includes('rioplatense') || r.includes('idiom') || v.diff === 'ar') return 'local idiom';
    if (r.includes('colloquial') || r.includes('spoken') || r.includes('contraction')) return 'casual';
    if (r.includes('conjecture')) return 'guess';
    if (r.includes('question')) return 'question';
    if (r.includes('passive')) return 'passive';
    if (r.includes('subjunctive')) return 'subjunctive';
    if (r.includes('potential')) return 'can / able';
    if (v.diff === 'mtg') return 'game term';
    if (v.diff === 'domain') return 'domain';
    if (v.diff === 'econ') return 'econ / pol';
    return '';
  }
  function wordTooltipText(tok) {
    const v = tok && tok.vid >= 0 ? vocabById.get(tok.vid) : null;
    if (!tok || (!tok.gloss && !v)) return '';
    const parts = [tok.word + (tok.gloss ? ' = ' + tok.gloss : '')];
    if (v && v.role) parts.push('[' + v.role + ']');
    if (v && v.note) parts.push('— ' + v.note);
    return parts.join(' ');
  }

  const MIN_DENSE_SCALE = 0.82;

  function solveElasticWordLayout(tokens, s0, s1, blockPx, baseRem, rightReservePx, mode, measureTokenFn) {
    const borderPx = 3;
    const contentPx = Math.max(0, blockPx - borderPx);
    const padLeft = 6;
    const padRight = Math.max(6, Math.min(contentPx * 0.42, rightReservePx || 0));
    const innerPx = contentPx - padLeft - padRight;
    if (innerPx < 28 || !tokens.length) return null;

    const rootPx = parseFloat(getComputedStyle(document.documentElement).fontSize) || 15;
    const fontPx = Math.max(8, baseRem * rootPx);
    const sDur = Math.max(0.001, s1 - s0);
    const n = tokens.length;

    let gPref;
    let gMin;
    let cushion;
    if (mode === 'gloss') {
      gPref = Math.max(10, Math.round(fontPx * 0.90));
      gMin = Math.max(7, Math.round(fontPx * 0.58));
      cushion = 2;
    } else if (isCjk) {
      gPref = Math.max(5, Math.round(fontPx * 0.38));
      gMin = Math.max(3, Math.round(fontPx * 0.22));
      cushion = 1;
    } else {
      gPref = Math.max(9, Math.round(fontPx * 0.65));
      gMin = Math.max(6, Math.round(fontPx * 0.42));
      cushion = 2;
    }

    const measureAt = (scale, cush) => {
      const ctx = getLaneMeasurer(baseRem * scale);
      if (!ctx) return null;
      return tokens.map(t => measureTokenFn(t, ctx) + cush);
    };

    let widths = measureAt(1.0, cushion);
    if (!widths) return null;
    let sumW = widths.reduce((a, b) => a + b, 0);
    let minTotal = sumW + Math.max(0, n - 1) * gMin;
    let denseScale = 1.0;
    let condensed = false;
    let clipped = false;
    let gap = gPref;
    let xs;

    if (minTotal <= innerPx) {
      gap = n > 1 ? Math.max(gMin, Math.min(gPref, (innerPx - sumW) / (n - 1))) : 0;
      const totalPx = sumW + Math.max(0, n - 1) * gap;
      const ideals = tokens.map((t, i) => {
        const raw = ((t.start - s0) / sDur) * innerPx;
        return Math.max(0, Math.min(innerPx - widths[i], raw));
      });
      xs = solveTimedWordPositions(ideals, widths, gap, innerPx, totalPx);
    } else {
      condensed = true;
      denseScale = Math.max(MIN_DENSE_SCALE, Math.min(0.96, (innerPx / minTotal) * 0.98));
      const gMin2 = Math.max(mode === 'gloss' ? 6 : (isCjk ? 3 : 5), Math.round(gMin * denseScale));
      const gPref2 = Math.max(gMin2, Math.round(gPref * denseScale));
      const w2 = measureAt(denseScale, Math.max(1, Math.round(cushion * denseScale)));
      if (w2) {
        widths = w2;
        sumW = widths.reduce((a, b) => a + b, 0);
      }
      const minTotal2 = sumW + Math.max(0, n - 1) * gMin2;
      if (minTotal2 <= innerPx) {
        gap = n > 1 ? Math.max(gMin2, Math.min(gPref2, (innerPx - sumW) / (n - 1))) : 0;
        const totalPx = sumW + Math.max(0, n - 1) * gap;
        const ideals = tokens.map((t, i) => {
          const raw = ((t.start - s0) / sDur) * innerPx;
          return Math.max(0, Math.min(innerPx - widths[i], raw));
        });
        xs = solveTimedWordPositions(ideals, widths, gap, innerPx, totalPx);
      } else {
        clipped = true;
        gap = gMin2;
        xs = [];
        let cur = 0;
        for (let i = 0; i < n; i++) {
          xs.push(cur);
          cur += widths[i] + gap;
        }
      }
    }
    return {xs, widths, gap, contentPx, padLeft, innerPx, denseScale, condensed, clipped};
  }

  function buildLaneBlockContent(seg, s0, s1, blockPx, info, baseRem, withFuri, rightReservePx) {
    if (blockPx < 34) return {cls: '', styleExtra: '', dataExtra: '', inner: html(seg.text)};
    const tokens = laneTokensForSpan(seg, s0, s1);
    if (!tokens.length) return {cls: '', styleExtra: '', dataExtra: '', inner: ''};

    const useFuri = Boolean(isCjk && withFuri);
    const layout = solveElasticWordLayout(
      tokens, s0, s1, blockPx, baseRem, rightReservePx || 0, 'speech',
      (t, ctx) => {
        const baseW = Math.ceil(ctx.measureText(t.word).width);
        if (useFuri && Array.isArray(t.ruby)) {
          const reading = t.ruby.map(p => p[1] || p[0] || '').join('');
          return Math.max(baseW, Math.ceil(ctx.measureText(reading).width * 0.58));
        }
        return baseW;
      }
    );
    if (!layout) return {cls: '', styleExtra: '', dataExtra: '', inner: html(seg.text)};

    const spans = [];
    for (let i = 0; i < tokens.length; i++) {
      if (layout.clipped && layout.xs[i] >= layout.innerPx) break;
      const tok = tokens[i];
      const ovColor = wordOverlapColor(tok, info);
      const leftPct = ((layout.padLeft + layout.xs[i]) / layout.contentPx) * 100;
      const vAttr = tok.vid >= 0 ? ' data-v="' + tok.vid + '"' : '';
      const tipStr = wordTooltipText(tok);
      const tipAttr = tipStr ? ' title="' + html(tipStr) + '"' : '';
      const innerTxt = useFuri && tok.ruby ? rubyHtml(tok.ruby, tok.word) : html(tok.word);
      spans.push(
        '<span class="lane-word' + (ovColor ? ' lw-ov' : '') + (tok.vid >= 0 ? ' has-vocab' : '') + '"'
        + ' data-t="' + tok.start + '" data-e="' + tok.end + '"' + vAttr + tipAttr
        + ' style="left:' + leftPct.toFixed(3) + '%'
        + (ovColor ? ';--ov-color:' + ovColor : '') + '">'
        + innerTxt + '</span>'
      );
    }
    const langAttr = doc && doc.language ? ' lang="' + html(doc.language) + '"' : '';
    const styleExtra = layout.condensed ? ';--dense-scale:' + layout.denseScale.toFixed(3) : '';
    const dataExtra = layout.condensed ? ' data-dense-scale="' + layout.denseScale.toFixed(2) + '"' : '';
    return {
      cls: ' has-words' + (layout.condensed ? ' is-condensed' : '') + (layout.clipped ? ' is-clipped' : ''),
      styleExtra,
      dataExtra,
      inner: '<div class="lane-words"' + langAttr + '>' + spans.join('') + '</div>',
    };
  }

  function buildGlossBlockContent(seg, s0, s1, blockPx, baseRem, rightReservePx) {
    const allTokens = laneTokensForSpan(seg, s0, s1).filter(t => t.gloss);
    if (!allTokens.length) return {cls: '', styleExtra: '', dataExtra: '', inner: ''};
    if (blockPx < 34) {
      return {cls: '', styleExtra: '', dataExtra: '', inner: html(allTokens.map(t => t.gloss).join(' · '))};
    }
    const measureGloss = (t, ctx) => {
      const gw = Math.ceil(ctx.measureText(t.gloss).width);
      const v = t.vid >= 0 ? vocabById.get(t.vid) : null;
      const cue = shortGrammarCue(v);
      const cw = cue ? Math.ceil(ctx.measureText(cue).width * 0.78) : 0;
      return Math.max(gw, cw) + 4;
    };
    let tokens = allTokens;
    let layout = solveElasticWordLayout(tokens, s0, s1, blockPx, baseRem, rightReservePx || 0, 'gloss', measureGloss);
    if (layout && layout.clipped) {
      const contentOnly = allTokens.filter(t => {
        const v = t.vid >= 0 ? vocabById.get(t.vid) : null;
        return !v || !v.role.toLowerCase().startsWith('particle');
      });
      if (contentOnly.length && contentOnly.length < allTokens.length) {
        tokens = contentOnly;
        layout = solveElasticWordLayout(tokens, s0, s1, blockPx, baseRem, rightReservePx || 0, 'gloss', measureGloss);
      }
    }
    if (!layout) {
      return {cls: '', styleExtra: '', dataExtra: '', inner: html(tokens.map(t => t.gloss).join(' · '))};
    }
    const spans = [];
    for (let i = 0; i < tokens.length; i++) {
      if (layout.clipped && layout.xs[i] >= layout.innerPx) break;
      const tok = tokens[i];
      const v = tok.vid >= 0 ? vocabById.get(tok.vid) : null;
      const cue = shortGrammarCue(v);
      const hasNuance = Boolean(v && v.note);
      const tipStr = wordTooltipText(tok) || (tok.word + ' = ' + tok.gloss);
      const leftPct = ((layout.padLeft + layout.xs[i]) / layout.contentPx) * 100;
      const vAttr = tok.vid >= 0 ? ' data-v="' + tok.vid + '"' : '';
      spans.push(
        '<span class="lane-word' + (tok.vid >= 0 ? ' has-vocab' : '') + (hasNuance ? ' has-nuance' : '') + '"'
        + ' data-t="' + tok.start + '" data-e="' + tok.end + '"' + vAttr
        + ' style="left:' + leftPct.toFixed(3) + '%" title="' + html(tipStr) + '">'
        + '<span class="ww-g">' + html(tok.gloss) + '</span>'
        + (cue ? '<span class="ww-c">' + html(cue) + '</span>' : '')
        + '</span>'
      );
    }
    const styleExtra = layout.condensed ? ';--dense-scale:' + layout.denseScale.toFixed(3) : '';
    const dataExtra = layout.condensed ? ' data-dense-scale="' + layout.denseScale.toFixed(2) + '"' : '';
    return {
      cls: ' has-words' + (layout.condensed ? ' is-condensed' : '') + (layout.clipped ? ' is-clipped' : ''),
      styleExtra,
      dataExtra,
      inner: '<div class="lane-words">' + spans.join('') + '</div>',
    };
  }

  function fmtSigned(n) {
    const v = Number(n) || 0;
    return (v >= 0 ? '+' : '') + v.toFixed(1);
  }
  function buildMetaBadgesHtml(pr, blockPx, allowBadges) {
    if (!pr || !metaLabels.enabled || !allowBadges || blockPx < 64) return {html: '', reservePx: 0};
    const sens = metaLabels.sensitivity || 'normal';
    const th = sens === 'strict'
      ? {fal: 13.0, hiPk: 8.5, hiSl: 4.0, lo: -5.0, loud: 10.5, quiet: -8.5, fast: 1.65, slow: 0.52}
      : sens === 'all'
        ? {fal: 8.0, hiPk: 4.5, hiSl: 2.0, lo: -2.8, loud: 5.5, quiet: -5.0, fast: 1.32, slow: 0.72}
        : {fal: 9.5, hiPk: 6.0, hiSl: 3.5, lo: -3.5, loud: 7.5, quiet: -6.5, fast: 1.45, slow: 0.62};

    const hits = [];
    const k = metaLabels.kinds || {};
    if (k.falsetto && pr.pk >= th.fal) {
      hits.push({
        cls: 'tb-falsetto', word: 'falsetto', num: '↑+' + Math.round(pr.pk) + 'st',
        tip: 'Falsetto / pitch peak: +' + pr.pk.toFixed(1) + ' semitones above baseline',
      });
    } else if (k.high && pr.pk >= th.hiPk && (pr.sl >= th.hiSl || sens === 'all')) {
      hits.push({
        cls: 'tb-high', word: 'rising', num: '↗+' + Math.round(pr.pk) + 'st',
        tip: 'Rising / high pitch: +' + pr.pk.toFixed(1) + ' semitones above baseline',
      });
    }
    if (k.low && pr.md <= th.lo) {
      hits.push({
        cls: 'tb-low', word: 'low', num: '↓' + Math.round(pr.md) + 'st',
        tip: 'Low pitch drop: ' + pr.md.toFixed(1) + ' semitones below baseline',
      });
    }
    if (k.loud && pr.pdb >= th.loud) {
      hits.push({
        cls: 'tb-high', word: 'loud', num: '+' + Math.round(pr.pdb) + 'dB',
        tip: 'Loud peak: +' + pr.pdb.toFixed(1) + ' dB above speaker normal volume',
      });
    } else if (k.quiet && pr.db <= th.quiet) {
      hits.push({
        cls: 'tb-quiet', word: 'quiet', num: Math.round(pr.db) + 'dB',
        tip: 'Quiet voice: ' + pr.db.toFixed(1) + ' dB below speaker normal volume',
      });
    }
    if (k.fast && pr.rt >= th.fast) {
      hits.push({
        cls: 'tb-fast', word: 'fast', num: pr.rt.toFixed(1) + '×',
        tip: 'Fast pace: ' + pr.rt.toFixed(2) + '× speaker normal syllables/sec',
      });
    } else if (k.slow && pr.rt > 0 && pr.rt <= th.slow) {
      hits.push({
        cls: 'tb-slow', word: 'slow', num: pr.rt.toFixed(1) + '×',
        tip: 'Slow / drawn-out pace: ' + pr.rt.toFixed(2) + '× speaker normal syllables/sec',
      });
    }
    if (!hits.length) return {html: '', reservePx: 0};
    const maxB = Number(metaLabels.maxPerBlock) || 1;
    const fmt = metaLabels.format || 'words';
    const pos = metaLabels.position || 'br';
    const shown = hits.slice(0, maxB);
    let estPx = 8;
    const badges = shown.map(h => {
      const txt = fmt === 'numeric' ? h.num : fmt === 'both' ? (h.word + ' ' + h.num) : h.word;
      estPx += Math.ceil(txt.length * 6.8 + 14);
      return '<span class="tone-badge ' + h.cls + '" title="' + html(h.tip) + '">' + html(txt) + '</span>';
    }).join('');
    const rightSide = pos === 'br' || pos === 'tr';
    return {
      html: '<span class="tone-badges-wrap pos-' + html(pos) + '">' + badges + '</span>',
      reservePx: rightSide ? estPx : 0,
      pos,
    };
  }

  function buildToneOverlay(seg, s0, s1, blockPx, spkColor, wantCurve, wantBadges) {
    if (!hasProsody) return null;
    const pr = prosodyByIndex.get(seg.index);
    if (!pr || !Array.isArray(pr.p) || !pr.p.length) return null;
    const bMeta = buildMetaBadgesHtml(pr, blockPx, wantBadges);
    const badgeHtml = bMeta.html;
    const tags = Array.isArray(pr.tg) && pr.tg.length ? ' [' + pr.tg.join(', ') + ']' : '';
    const tip = ' | pitch ' + fmtSigned(pr.md) + 'st (peak ' + fmtSigned(pr.pk) + 'st) · vol '
      + fmtSigned(pr.db) + 'dB · ' + (Number(pr.rt) || 1).toFixed(2) + '× pace' + tags;
    if (!wantCurve) {
      return badgeHtml ? {svg: '', badge: badgeHtml, badgeReservePx: bMeta.reservePx, tip, hasCurve: false} : null;
    }

    const span = Math.max(0.01, s1 - s0);
    const dt = prosodyDt || 0.06;
    const pArr = pr.p;
    const dArr = pr.d || [];
    const kStart = Math.max(0, Math.floor((s0 - seg.start) / dt));
    const kEnd = Math.min(pArr.length, Math.ceil((s1 - seg.start) / dt) + 1);
    if (kEnd <= kStart) return null;

    const pts = [];
    for (let k = kStart; k < kEnd; k++) {
      const t = seg.start + (k + 0.5) * dt;
      const x = Math.max(0, Math.min(1000, ((t - s0) / span) * 1000));
      const pRaw = pArr[k];
      const st = pRaw == null ? null : pRaw / 10;
      const db = dArr[k] != null ? dArr[k] / 2 : -14;
      pts.push({x, st, db});
    }
    if (!pts.length) return null;

    const polyPts = [pts[0].x.toFixed(1) + ',98'];
    for (const pt of pts) {
      const frac = Math.max(0.04, Math.min(1, (pt.db + 16) / 28));
      const ly = 98 - frac * 86;
      polyPts.push(pt.x.toFixed(1) + ',' + ly.toFixed(1));
    }
    polyPts.push(pts[pts.length - 1].x.toFixed(1) + ',98');

    const stToY = st => Math.max(5, Math.min(95, 65 - st * 3.333));
    const pitchClr = st => (st >= 9.5 ? '#ff5ca8' : st >= 5.0 ? '#ffd240' : st <= -3.5 ? '#9aa7ff' : spkColor);
    const dbStyle = db => (db >= 4.5 ? {w: 4.8, o: 1.0} : db <= -5.0 ? {w: 2.2, o: 0.78} : {w: 3.2, o: 0.96});

    const paths = [];
    let curKey = '';
    let curD = '';
    let curMeta = null;
    const flush = () => {
      if (curD && curMeta) {
        paths.push(
          '<path d="' + curD + '" fill="none" stroke="' + curMeta.clr + '" stroke-width="' + curMeta.w
          + '" stroke-opacity="' + curMeta.o + '" stroke-linecap="round" stroke-linejoin="round"/>'
        );
      }
      curKey = ''; curD = ''; curMeta = null;
    };
    for (let i = 0; i < pts.length; i++) {
      const a = pts[i];
      if (a.st == null) continue;
      const b = i + 1 < pts.length ? pts[i + 1] : null;
      const ya = stToY(a.st);
      if (b && b.st != null) {
        const yb = stToY(b.st);
        const midSt = (a.st + b.st) * 0.5;
        const midDb = (a.db + b.db) * 0.5;
        const clr = pitchClr(midSt);
        const ds = dbStyle(midDb);
        const key = clr + '|' + ds.w;
        if (key !== curKey) {
          flush();
          curKey = key;
          curMeta = {clr, w: ds.w, o: ds.o};
          curD = 'M' + a.x.toFixed(1) + ' ' + ya.toFixed(1) + 'L' + b.x.toFixed(1) + ' ' + yb.toFixed(1);
        } else {
          curD += 'M' + a.x.toFixed(1) + ' ' + ya.toFixed(1) + 'L' + b.x.toFixed(1) + ' ' + yb.toFixed(1);
        }
      } else if (i === 0 || pts[i - 1].st == null) {
        const clr = pitchClr(a.st);
        const ds = dbStyle(a.db);
        paths.push('<circle cx="' + a.x.toFixed(1) + '" cy="' + ya.toFixed(1) + '" r="' + (ds.w * 0.6).toFixed(1)
          + '" fill="' + clr + '" fill-opacity="' + ds.o + '"/>');
      }
    }
    flush();

    const svg = '<svg class="tone-svg" viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden="true">'
      + '<line x1="0" y1="31.7" x2="1000" y2="31.7" stroke="rgba(255,92,168,0.18)" stroke-dasharray="10,12" stroke-width="1"/>'
      + '<line x1="0" y1="65" x2="1000" y2="65" stroke="rgba(255,255,255,0.28)" stroke-dasharray="14,10" stroke-width="1"/>'
      + '<polygon points="' + polyPts.join(' ') + '" fill="' + spkColor + '" fill-opacity="0.26"/>'
      + paths.join('') + '</svg>';
    return {svg, badge: badgeHtml, badgeReservePx: bMeta.pos === 'tr' ? bMeta.reservePx : 0, tip, hasCurve: true};
  }

  function buildCustomTrackBlock(seg, trk, posStyle, hasOv) {
    const raw = seg.fields ? seg.fields[trk.id] : null;
    if (raw == null || raw === '') return '';
    const isObj = typeof raw === 'object' && !Array.isArray(raw);
    const clr = (isObj && raw.color) || trk.color || '#a9d6ff';
    const note = isObj && raw.note ? ' — ' + raw.note : '';
    const style = posStyle + ';--trk-color:' + clr;

    if (trk.type === 'meter') {
      const val = isObj ? Number(raw.value ?? raw.score ?? 0) : Number(raw);
      if (!Number.isFinite(val)) return '';
      const lbl = (isObj && raw.label) ? String(raw.label) : ((val >= 0 && !trk.unsigned ? '+' : '') + val.toFixed(2));
      let fillHtml = '';
      if (trk.unsigned) {
        const pct = Math.max(0, Math.min(100, val * 100));
        fillHtml = '<span class="meter-fill" style="left:0;width:' + pct.toFixed(1) + '%;background:' + clr + '"></span>';
      } else {
        const clamped = Math.max(-1, Math.min(1, val));
        const pct = Math.abs(clamped) * 50;
        const left = clamped >= 0 ? 50 : 50 - pct;
        const barClr = clamped >= 0 ? '#ffd240' : '#7cc4ff';
        fillHtml = '<span class="meter-mid"></span><span class="meter-fill" style="left:'
          + left.toFixed(1) + '%;width:' + pct.toFixed(1) + '%;background:' + barClr + '"></span>';
      }
      return '<div class="lane-block lb-custom-meter' + (hasOv ? ' has-ov' : '') + '" data-index="' + seg.index
        + '" style="' + style + '" title="' + html(trk.label + ': ' + lbl + note) + '">'
        + fillHtml + '<span class="meter-lbl">' + html(lbl) + '</span></div>';
    }
    if (trk.type === 'tag') {
      const lbl = isObj ? String(raw.label ?? raw.value ?? '') : String(raw);
      if (!lbl) return '';
      const scoreTxt = isObj && raw.score != null ? ' ' + Math.round(Number(raw.score) * 100) + '%' : '';
      return '<div class="lane-block lb-custom-tag' + (hasOv ? ' has-ov' : '') + '" data-index="' + seg.index
        + '" style="' + style + '" title="' + html(trk.label + ': ' + lbl + scoreTxt + note) + '">'
        + '<span class="tag-dot"></span><span>' + html(lbl + scoreTxt) + '</span></div>';
    }
    const txt = isObj ? String(raw.text ?? raw.label ?? '') : String(raw);
    if (!txt) return '';
    return '<div class="lane-block lb-custom-text' + (hasOv ? ' has-ov' : '') + '" data-index="' + seg.index
      + '" style="' + style + '" title="' + html(trk.label + ': ' + txt + note) + '">' + html(txt) + '</div>';
  }

  function applyToneState() {
    const active = hasProsody && showTone;
    const btn = document.getElementById('toggle-tone');
    if (btn) {
      btn.hidden = !hasProsody;
      btn.setAttribute('aria-pressed', String(active));
    }
    const lBtn = document.getElementById('open-labels-menu');
    if (lBtn) {
      lBtn.hidden = !hasProsody;
      lBtn.setAttribute('aria-pressed', String(hasProsody && metaLabels.enabled));
    }
    const leg = document.getElementById('tone-legend');
    if (leg) {
      leg.hidden = !active;
      if (active) {
        const spkNotes = Object.entries(prosodySpeakers || {}).map(([s, st]) => {
          const c = model ? model.colorOf(s).fg : '#fff';
          return '<span class="tl-spk" style="color:' + c + '">' + html(spkDisplay(s)) + ' '
            + Math.round(st.median_f0_hz || 0) + 'Hz · ' + (st.median_sps || 0).toFixed(1) + 'syl/s</span>';
        }).join('');
        leg.innerHTML =
          '<span><strong>Tone:</strong> height = pitch vs baseline</span>'
          + '<span><span class="tone-swatch" style="background:#9aa7ff"></span>low (&le;−3.5st)</span>'
          + '<span><span class="tone-swatch" style="background:#7cc4ff"></span>normal</span>'
          + '<span><span class="tone-swatch" style="background:#ffd240"></span>high (+5st)</span>'
          + '<span><span class="tone-swatch" style="background:#ff5ca8"></span>falsetto (+9.5st+)</span>'
          + '<span>thickness/fill = loudness</span>'
          + spkNotes;
      }
    }
    if (model) {
      renderLanesWindow(true);
      renderAllFloatCards(true);
      applySplitLayout();
    }
  }

  function clampWinStart(start, winDur) {
    if (!model) return 0;
    const dur = winDur || lanesWindow;
    const lo = model.clipStart || 0;
    const hi = Math.max(lo, (model.clipEnd || model.duration) - dur);
    return Math.max(lo, Math.min(start, hi));
  }

  function buildRulerHtml(bufStart, bufDur, winDur, isCompact) {
    const bufEnd = bufStart + bufDur;
    const step = winDur <= 8 ? 1 : winDur <= 12 ? 2 : winDur <= 20 ? 4 : winDur <= 30 ? 5 : 10;
    const firstTick = Math.max(0, Math.ceil(bufStart / step) * step);
    const ticks = [];
    const gridlines = [];
    for (let t = firstTick; t <= bufEnd; t += step) {
      const pct = ((t - bufStart) / bufDur) * 100;
      ticks.push('<span class="ruler-tick" style="left:' + pct.toFixed(3) + '%">' + clock(t) + '</span>');
      gridlines.push('<span class="lane-gridline" style="left:' + pct.toFixed(3) + '%"></span>');
    }
    const visibleOverlaps = model.overlapSpans.filter(ov => ov.end > bufStart && ov.start < bufEnd);
    const pills = showBadges ? visibleOverlaps.map(ov => {
      const s0 = Math.max(ov.start, bufStart);
      const s1 = Math.min(ov.end, bufEnd);
      const left = ((s0 - bufStart) / bufDur) * 100;
      const width = Math.max(0.1, ((s1 - s0) / bufDur) * 100);
      if (((s1 - s0) / winDur) * 100 < (isCompact ? 3.5 : 2.6)) return '';
      const dur = Math.max(0.1, ov.end - ov.start);
      return '<span class="ruler-ov-pill" style="left:' + left.toFixed(3)
        + '%;max-width:' + width.toFixed(3) + '%">∥ ' + dur.toFixed(1) + 's</span>';
    }).join('') : '';

    const visAnns = visibleTimelineAnnotations();
    const annSpans = visAnns.filter(a => a.end && a.end > a.t && a.end > bufStart && a.t < bufEnd).map(a => {
      const ci = catInfo(a.cat);
      const left = ((Math.max(a.t, bufStart) - bufStart) / bufDur) * 100;
      const right = ((Math.min(a.end, bufEnd) - bufStart) / bufDur) * 100;
      return '<span class="lane-ann-span" style="left:' + left.toFixed(3)
        + '%;width:' + Math.max(0.15, right - left).toFixed(3)
        + '%;--cat-color:' + ci.color + '"></span>';
    }).join('');
    const notePins = visAnns.filter(n => n.t >= bufStart && n.t <= bufEnd).map(n => {
      const ci = catInfo(n.cat);
      const pct = ((n.t - bufStart) / bufDur) * 100;
      const spanTxt = n.end && n.end > n.t ? clock(n.t) + '–' + clock(n.end) : clock(n.t);
      const tip = spanTxt + ' [' + ci.label + ']'
        + (n.title ? ' ' + n.title : '')
        + (n.note ? ' — ' + n.note : '');
      const label = clipText(n.title || ci.label, isCompact ? 13 : 18);
      return '<span class="ruler-note-pin" data-ann-id="' + html(n.id) + '" data-t="' + n.t
        + '" style="left:' + pct.toFixed(3) + '%;--cat-color:' + ci.color + '" title="'
        + html(tip) + '">' + html(label) + '</span>';
    }).join('');
    const bands = visibleOverlaps.map(ov => {
      const left = ((Math.max(ov.start, bufStart) - bufStart) / bufDur) * 100;
      const right = ((Math.min(ov.end, bufEnd) - bufStart) / bufDur) * 100;
      return '<div class="lane-ov-band" style="left:' + left.toFixed(3)
        + '%;width:' + Math.max(0.1, right - left).toFixed(3) + '%"></div>';
    }).join('');

    const rulerOverlays =
      '<div class="land-line"></div>'
      + '<div class="jump-line"></div>'
      + '<span class="land-notch" title="Page landing position">↳</span>'
      + '<span class="anchor-notch" title="Smooth scroll playhead anchor">▼</span>'
      + '<span class="jump-cue" title="Page jump trigger line &amp; countdown">↻</span>'
      + '<div class="lane-playhead"></div>';

    return {
      rulerHtml: '<div class="tl-strip">' + ticks.join('') + pills + annSpans + notePins + '</div>' + rulerOverlays,
      gridHtml: gridlines.join(''),
      bandsHtml: bands,
    };
  }

  function buildCustomTrackBgHtml(seg, bgIds) {
    if (!seg.fields || !bgIds || !bgIds.length) return '';
    let out = '';
    for (const bgId of bgIds) {
      if (!bgId.startsWith('track:')) continue;
      const trk = CUSTOM_TRACK_MAP.get(bgId.slice(6));
      if (!trk) continue;
      const raw = seg.fields[trk.id];
      if (raw == null || raw === '') continue;
      const isObj = typeof raw === 'object' && !Array.isArray(raw);
      const clr = (isObj && raw.color) || trk.color || '#a9d6ff';
      if (trk.type === 'meter') {
        const val = isObj ? Number(raw.value ?? raw.score ?? 0) : Number(raw);
        if (!Number.isFinite(val)) continue;
        let fill = '';
        if (trk.unsigned) {
          const pct = Math.max(0, Math.min(100, val * 100));
          fill = '<span class="meter-fill" style="left:0;width:' + pct.toFixed(1) + '%;background:' + clr + '"></span>';
        } else {
          const clamped = Math.max(-1, Math.min(1, val));
          const pct = Math.abs(clamped) * 50;
          const left = clamped >= 0 ? 50 : 50 - pct;
          fill = '<span class="meter-mid"></span><span class="meter-fill" style="left:'
            + left.toFixed(1) + '%;width:' + pct.toFixed(1) + '%;background:' + (clamped >= 0 ? '#ffd240' : '#7cc4ff') + '"></span>';
        }
        out += '<span class="bg-meter-strip" title="' + html(trk.label + ': ' + (isObj && raw.label ? raw.label : val)) + '">' + fill + '</span>';
      } else {
        const lbl = isObj ? String(raw.label ?? raw.text ?? raw.value ?? '') : String(raw);
        if (lbl) {
          out += '<span class="bg-tag-pill" style="--trk-color:' + html(clr) + '" title="' + html(trk.label + ': ' + lbl) + '">'
            + html(trk.short + ': ' + lbl) + '</span>';
        }
      }
    }
    return out;
  }

  function buildSpeakerRowsHtml(spk, spkCfg, bufStart, bufDur, winDur, trackPx, gridHtml, bandsHtml, isFloat) {
    const bufEnd = bufStart + bufDur;
    const c = model.colorOf(spk);
    const segs = model.bySpeaker.get(spk) || [];
    const scaleMul = isFloat ? (spkCfg.scale || 1) : (spkCfg.dockScale || 1);
    const speechBaseRem = (isFloat ? 0.84 : 0.88) * scaleMul;
    const furiBaseRem = (isFloat ? 0.84 : 0.90) * scaleMul;
    const glossBaseRem = (isFloat ? 0.74 : 0.77) * scaleMul;
    const filter = document.getElementById('transcript-filter')?.value || 'all';
    const isFiltered = !isFloat && filter === 'spk:' + spk;
    const rowCls = isFloat ? 'fc-row' : 'lane-row';
    const lblCls = isFloat ? 'fc-label' : 'lane-label';
    const trkCls = isFloat ? 'fc-track' : 'lane-track';
    const rows = spkCfg.rows && spkCfg.rows.length ? spkCfg.rows : [{kind: defaultPrimaryKind(), bg: defaultBgForPrimary(spk)}];
    const allAnns = mergedAnnotations(true);

    return rows.map((rowObj, ri) => {
      const kind = rowObj.kind;
      const bg = rowObj.bg || [];
      const sameAsPrev = ri > 0;
      const wantToneBg = hasProsody && showTone && bg.includes('tone') && kind !== 'tone';
      const wantBadges = hasProsody && bg.includes('badges');
      const baseRem = rowBaseRem(rowObj, wantToneBg);
      const blocks = [];

      if (kind === 'analysis') {
        for (const a of allAnns) {
          const aEnd = Math.max(a.end || 0, a.t + 3.0);
          if (aEnd <= bufStart || a.t >= bufEnd) continue;
          const s0 = Math.max(a.t, bufStart);
          const s1 = Math.min(aEnd, bufEnd);
          const left = ((s0 - bufStart) / bufDur) * 100;
          const width = Math.max(0.28, ((s1 - s0) / bufDur) * 100);
          const ci = catInfo(a.cat);
          const label = a.title || ci.label;
          blocks.push(
            '<div class="lane-block lb-analysis" data-t="' + a.t + '" style="left:' + left.toFixed(3)
            + '%;width:' + width.toFixed(3) + '%;--cat-color:' + ci.color + '"'
            + ' title="' + html('[' + ci.label + '] ' + label + (a.note ? ' — ' + a.note : '')) + '">'
            + html(label) + '</div>'
          );
        }
      } else {
        for (const seg of segs) {
          if (seg.end <= bufStart) continue;
          if (seg.start >= bufEnd) break;
          const s0 = Math.max(seg.start, bufStart);
          const s1 = Math.min(seg.end, bufEnd);
          const left = ((s0 - bufStart) / bufDur) * 100;
          const width = Math.max(0.14, ((s1 - s0) / bufDur) * 100);
          const blockPx = trackPx > 0 ? trackPx * ((s1 - s0) / winDur) : 0;
          const info = model.infoByIndex.get(seg.index);
          const hasOv = Boolean(info && (info.partners.length || info.hasAcousticOv));
          const title = spk + ' (' + clockPrecise(seg.start) + '–' + clockPrecise(seg.end) + '): '
            + seg.text + (seg.en ? ' — ' + seg.en : '');
          const posStyle = 'left:' + left.toFixed(3) + '%;width:' + width.toFixed(3) + '%;'
            + '--spk-color:' + c.fg + ';--spk-bg:' + c.bg + ';--spk-bg-hi:' + c.bgHi;
          const tone = (kind === 'tone')
            ? buildToneOverlay(seg, s0, s1, blockPx, c.fg, hasProsody && showTone, wantBadges)
            : buildToneOverlay(seg, s0, s1, blockPx, c.fg, wantToneBg, wantBadges);
          const toneBgHtml = tone ? tone.svg + tone.badge : '';
          const badgeReservePx = tone ? (tone.badgeReservePx || 0) : 0;
          const toneCls = tone && tone.hasCurve && kind !== 'tone' ? ' has-tone-blk' : '';
          const customBgHtml = buildCustomTrackBgHtml(seg, bg);
          const fullTitle = title + (tone ? tone.tip : '');

          if (kind === 'tone') {
            if (tone && (tone.svg || tone.badge)) {
              blocks.push(
                '<div class="lane-block lb-tone-only' + (hasOv ? ' has-ov' : '') + '" data-index="' + seg.index + '"'
                + ' style="' + posStyle + '" title="' + html(fullTitle) + '">' + toneBgHtml + customBgHtml + '</div>'
              );
            }
          } else if (kind === 'literal') {
            const gc = buildGlossBlockContent(seg, s0, s1, blockPx, glossBaseRem, badgeReservePx);
            if (gc.inner) {
              blocks.push(
                '<div class="lane-block lb-ww' + toneCls + (hasOv ? ' has-ov' : '') + gc.cls + '" data-index="' + seg.index + '"'
                + gc.dataExtra + ' style="' + posStyle + gc.styleExtra + '" title="' + html(fullTitle) + '">'
                + toneBgHtml + customBgHtml + gc.inner + '</div>'
              );
            }
          } else if (kind === 'es-std') {
            if (seg.std) {
              const inner = toneCls ? '<span class="lane-txt-top">' + html(seg.std) + '</span>' : html(seg.std);
              blocks.push(
                '<div class="lane-block lb-std' + toneCls + (hasOv ? ' has-ov' : '') + '" data-index="' + seg.index + '"'
                + ' style="' + posStyle + '" title="' + html(spkDisplay(spk) + ' (standard): ' + seg.std + (tone ? tone.tip : '')) + '">'
                + toneBgHtml + customBgHtml + inner + '</div>'
              );
            }
          } else if (kind === 'en') {
            if (seg.en) {
              const inner = toneCls ? '<span class="lane-txt-top">' + html(seg.en) + '</span>' : html(seg.en);
              blocks.push(
                '<div class="lane-block lb-en' + toneCls + (hasOv ? ' has-ov' : '') + '" data-index="' + seg.index + '"'
                + ' style="' + posStyle + '" title="' + html(spkDisplay(spk) + ': ' + seg.en + (tone ? tone.tip : '')) + '">'
                + toneBgHtml + customBgHtml + inner + '</div>'
              );
            }
          } else if (kind === 'delivery') {
            const pr = prosodyByIndex.get(seg.index);
            if (pr) {
              const parts = [];
              if (pr.pk >= 6) parts.push('pk ' + fmtSigned(pr.pk) + 'st');
              else parts.push(fmtSigned(pr.md) + 'st');
              parts.push(fmtSigned(pr.db) + 'dB');
              parts.push((Number(pr.rt) || 1).toFixed(2) + '×');
              if (Array.isArray(pr.tg) && pr.tg.length) parts.push(pr.tg.slice(0, 2).join(','));
              blocks.push(
                '<div class="lane-block lb-delivery' + (hasOv ? ' has-ov' : '') + '" data-index="' + seg.index + '"'
                + ' style="' + posStyle + '" title="' + html(parts.join(' · ')) + '">'
                + customBgHtml + html(parts.join(' · ')) + '</div>'
              );
            }
          } else if (kind.startsWith('track:')) {
            const trk = CUSTOM_TRACK_MAP.get(kind.slice(6));
            if (trk) {
              let b = buildCustomTrackBlock(seg, trk, posStyle, hasOv);
              if (b && (toneBgHtml || customBgHtml)) {
                b = b.replace('</div>', toneBgHtml + customBgHtml + '</div>');
                if (toneCls) b = b.replace('class="lane-block ', 'class="lane-block' + toneCls + ' ');
              }
              if (b) blocks.push(b);
            }
          } else {
            const withFuri = kind === 'ja-furi';
            const content = buildLaneBlockContent(
              seg, s0, s1, blockPx, info, withFuri ? furiBaseRem : speechBaseRem, withFuri, badgeReservePx
            );
            const extraBlkCls = kind === 'ja-furi' ? ' ja-furi-blk' : kind === 'ja' ? ' ja-plain-blk' : '';
            blocks.push(
              '<div class="lane-block' + extraBlkCls + toneCls + (hasOv ? ' has-ov' : '') + content.cls + '"'
              + ' data-index="' + seg.index + '"' + content.dataExtra + ' style="' + posStyle + content.styleExtra + '"'
              + ' title="' + html(fullTitle) + '">' + toneBgHtml + customBgHtml + content.inner + '</div>'
            );
          }
        }
      }

      const bgAnnHtml = bg.includes('analysis') && kind !== 'analysis'
        ? allAnns.filter(a => Math.max(a.end || 0, a.t + 3.0) > bufStart && a.t < bufEnd).map(a => {
            const aEnd = Math.max(a.end || 0, a.t + 3.0);
            const left = ((Math.max(a.t, bufStart) - bufStart) / bufDur) * 100;
            const width = Math.max(0.28, ((Math.min(aEnd, bufEnd) - Math.max(a.t, bufStart)) / bufDur) * 100);
            const ci = catInfo(a.cat);
            return '<div class="bg-ann-band" style="left:' + left.toFixed(3) + '%;width:' + width.toFixed(3)
              + '%;--cat-color:' + ci.color + '"><span class="bg-ann-tag">' + html(a.title || ci.label) + '</span></div>';
          }).join('')
        : '';

      const pulses = bg.includes('pulses') ? (model.pulsesBySpeaker?.get(spk) || []).filter(p => p.end > bufStart && p.start < bufEnd).map(p => {
        const p0 = Math.max(p.start, bufStart);
        const p1 = Math.min(p.end, bufEnd);
        const left = ((p0 - bufStart) / bufDur) * 100;
        const width = Math.max(0.14, ((p1 - p0) / bufDur) * 100);
        const dur = (p.end - p.start).toFixed(1);
        const tip = p.label
          ? (spkDisplay(spk) + ': ' + p.label + (p.note ? ' — ' + p.note : '') + ' (' + dur + 's)')
          : (spkDisplay(spk) + ' vocal reaction / backchannel (' + dur + 's)');
        const lbl = p.label ? '<span class="pulse-lbl">' + html(p.label) + '</span>' : '';
        return '<div class="lane-pulse' + (p.label ? ' has-lbl' : '') + '" data-t="' + p.start + '" style="left:' + left.toFixed(3)
          + '%;width:' + width.toFixed(3) + '%;--spk-color:' + c.fg + ';--spk-bg:' + c.bg + '"'
          + ' title="' + html(tip) + '">' + lbl + '</div>';
      }).join('') : '';

      const spkName = spkDisplay(spk);
      const av = avatarHtml(spk, isFloat ? 'av-sm' : (sameAsPrev ? 'av-sm' : ''));
      const kindShort = STREAM_MAP.get(kind)?.short || kind;
      const bgExtras = bg.filter(b => b !== 'pulses' && !(isPrimaryStreamKind(kind) && (b === 'tone' || b === 'badges')));
      const kindBadge = kindShort + (bgExtras.length ? ' + ' + bgExtras.map(b => b === 'tone' ? 'curve' : b === 'badges' ? 'labels' : b.replace(/^track:/, '')).join(', ') : '');
      const grip = !isFloat ? '<span class="lbl-grip" aria-hidden="true">⋮</span>' : '';
      const cfgBtn = !sameAsPrev
        ? '<button type="button" class="lbl-cfg-btn" data-cfg-spk="' + html(spk) + '" title="Customize ' + html(spkName) + ' rows and size">⚙</button>'
        : '';
      const showSubKind = rows.length > 1 || !isPrimaryStreamKind(kind) || bgExtras.length > 0;
      const labelHtml = !sameAsPrev
        ? grip + av + '<span class="lbl-stack"><span class="lbl-txt">' + html(spkName) + '</span>'
          + (showSubKind ? '<span class="lbl-sub">' + html(kindBadge) + '</span>' : '')
          + '</span>' + cfgBtn
        : grip + av + '<span class="lbl-txt">' + html(kindBadge) + '</span>';

      return '<div class="' + rowCls + '" style="--row-base-rem:' + baseRem.toFixed(2) + 'rem"'
        + ' data-row-spk="' + html(spk) + '" data-row-kind="' + html(kind) + '" data-row-idx="' + ri + '">'
        + '<div class="' + lblCls + (av ? ' has-avatar' : '') + (sameAsPrev ? ' sub-lbl' : '') + (isFiltered ? ' filtered' : '') + '"'
        + ' data-speaker="' + html(spk) + '" style="--spk-color:' + c.fg + '"'
        + ' title="' + html(spkName + (spkName !== spk ? ' (' + spk + ')' : '') + ' — right-click to show/hide rows') + '">'
        + labelHtml + '</div>'
        + '<div class="' + trkCls + '"><div class="tl-strip">' + gridHtml + bandsHtml + bgAnnHtml + pulses + blocks.join('') + '</div>'
        + '<div class="land-line"></div><div class="jump-line"></div><div class="lane-playhead"></div></div></div>';
    }).join('');
  }

  function indexLaneBlocks(container) {
    const map = new Map();
    container.querySelectorAll('.lane-block[data-index]').forEach(el => {
      const idx = Number(el.dataset.index);
      if (!map.has(idx)) map.set(idx, []);
      map.get(idx).push(el);
    });
    return map;
  }

  function renderLanesWindow(force, customBufStart) {
    if (!model) return;
    const stage = document.getElementById('lanes-stage');
    const ruler = document.getElementById('lanes-ruler');
    const body = document.getElementById('lanes-body');
    if (!stage || !ruler || !body) return;
    applyTimerPosClasses();

    const dockedSpks = speakerOrder.filter(s => speakerConfigs[s]?.visible && speakerConfigs[s]?.placement === 'dock');
    const winStart = clampWinStart(lanesWinStart, lanesWindow);
    const winDur = lanesWindow;
    lanesWinStart = winStart;
    const fullW = stage.getBoundingClientRect().width || 900;
    const gutterEl = document.getElementById('lanes-gutter');
    const rawGutter = gutterEl ? gutterEl.getBoundingClientRect().width : 0;
    const measuredGutterPx = rawGutter > 40 ? rawGutter : (stageCfg.gutterPx > 0 ? stageCfg.gutterPx : Math.min(288, Math.max(200, fullW * 0.15)));
    const trackPx = ruler.getBoundingClientRect().width || Math.max(120, fullW - measuredGutterPx);
    const outOfBuf = renderedBufStart < -9000
      || winStart < lanesBufStart + winDur * 0.18
      || winStart > lanesBufStart + winDur * 1.82;
    const needsRebuild = Boolean(
      force
      || customBufStart != null
      || winDur !== renderedWinDur
      || Math.abs(trackPx - lastLaneTrackPx) >= 1
      || outOfBuf
    );

    if (!needsRebuild) {
      applyStripTransform(stripEls, winStart, lanesBufStart, lanesBufDur);
      const tNow = currentTime();
      updatePlayheadOn(playheadEls, blockElsByIndex, tNow, lanesWinStart, lanesWindow);
      updateJumpGuides({
        jumpLines: jumpLineEls, jumpCues: jumpCueEls,
        landLines: landLineEls, landNotches: landNotchEls, anchorNotches: anchorNotchEls,
      }, tNow, lanesWinStart, lanesWindow, lanesFollow, Boolean(mainPageAnim));
      return;
    }

    lanesBufStart = customBufStart != null ? customBufStart : (winStart - winDur);
    lanesBufDur = winDur * 3;
    renderedBufStart = lanesBufStart;
    renderedWinDur = winDur;
    lastLaneTrackPx = trackPx;

    const rData = buildRulerHtml(lanesBufStart, lanesBufDur, winDur, false);
    ruler.innerHTML = rData.rulerHtml;

    if (!dockedSpks.length) {
      if (anyFloatingSpeakers()) {
        body.innerHTML = '';
        stage.classList.add('all-floating');
        document.getElementById('lanes-ruler-row').hidden = true;
      } else {
        stage.classList.remove('all-floating');
        document.getElementById('lanes-ruler-row').hidden = false;
        body.innerHTML = '<div class="lanes-empty">No speakers shown — click Layers or right-click here to add speakers</div>';
      }
      stripEls = [...stage.querySelectorAll('.tl-strip')];
      playheadEls = [...stage.querySelectorAll('.lane-playhead')];
      jumpLineEls = [...stage.querySelectorAll('.jump-line')];
      jumpCueEls = [...stage.querySelectorAll('.jump-cue')];
      landLineEls = [...stage.querySelectorAll('.land-line')];
      landNotchEls = [...stage.querySelectorAll('.land-notch')];
      anchorNotchEls = [...stage.querySelectorAll('.anchor-notch')];
      blockElsByIndex = new Map();
      applyStripTransform(stripEls, winStart, lanesBufStart, lanesBufDur);
      return;
    }
    stage.classList.remove('all-floating');
    document.getElementById('lanes-ruler-row').hidden = stageCfg.timerPos === 'hidden';

    const deckFullW = stage.getBoundingClientRect().width || fullW || 900;
    body.innerHTML = dockedSpks.map((spk, di) => {
      const sc = speakerConfigs[spk];
      const c = model.colorOf(spk);
      const isNarrow = sc.dockWidth < 99.5;
      const deckW = isNarrow ? sc.dockWidth + '%' : '100%';
      const mLeft = isNarrow ? (sc.dockAlign === 'center' ? 'auto' : sc.dockAlign === 'right' ? 'auto' : '0') : '0';
      const mRight = isNarrow ? (sc.dockAlign === 'center' ? 'auto' : sc.dockAlign === 'left' ? 'auto' : '0') : '0';
      const estTrackPx = (!isNarrow && sc.showLabel && trackPx > 80)
        ? trackPx
        : Math.max(120, deckFullW * (sc.dockWidth / 100) - (sc.showLabel ? measuredGutterPx : 0));
      const rowsHtml = buildSpeakerRowsHtml(spk, sc, lanesBufStart, lanesBufDur, winDur, estTrackPx, rData.gridHtml, rData.bandsHtml, false);
      const miniRuler = isNarrow && stageCfg.timerPos !== 'hidden'
        ? '<div class="deck-mini-ruler"><div class="lanes-gutter"><span class="live-clock">' + clock(currentTime()) + '</span></div>'
          + '<div class="lanes-ruler">' + rData.rulerHtml + '</div></div>'
        : '';
      return '<div class="spk-deck' + (isNarrow ? ' deck-narrow' : '') + (sc.showLabel ? '' : ' no-gutter') + '"'
        + ' data-spk="' + html(spk) + '" data-deck-idx="' + di + '"'
        + ' style="--spk-scale:' + sc.dockScale.toFixed(2) + ';--spk-color:' + c.fg
        + ';width:' + deckW + ';margin-left:' + mLeft + ';margin-right:' + mRight + '">'
        + rowsHtml + miniRuler
        + '<div class="spk-deck-resizer" data-resize-spk="' + html(spk) + '" title="Drag to resize ' + html(spk) + ' scroller height"></div>'
        + '</div>';
    }).join('');

    stripEls = [...stage.querySelectorAll('.tl-strip')];
    playheadEls = [...stage.querySelectorAll('.lane-playhead')];
    jumpLineEls = [...stage.querySelectorAll('.jump-line')];
    jumpCueEls = [...stage.querySelectorAll('.jump-cue')];
    landLineEls = [...stage.querySelectorAll('.land-line')];
    landNotchEls = [...stage.querySelectorAll('.land-notch')];
    anchorNotchEls = [...stage.querySelectorAll('.anchor-notch')];
    blockElsByIndex = indexLaneBlocks(body);
    applyStripTransform(stripEls, winStart, lanesBufStart, lanesBufDur);
    const tNow = currentTime();
    updatePlayheadOn(playheadEls, blockElsByIndex, tNow, lanesWinStart, lanesWindow);
    updateJumpGuides({
      jumpLines: jumpLineEls, jumpCues: jumpCueEls,
      landLines: landLineEls, landNotches: landNotchEls, anchorNotches: anchorNotchEls,
    }, tNow, lanesWinStart, lanesWindow, lanesFollow, Boolean(mainPageAnim));
  }

  // Independent floating per-speaker cards on #stage-float-layer
  function renderAllFloatCards(force) {
    const layer = document.getElementById('stage-float-layer');
    if (!layer || !model) return;
    const floatSpks = speakerOrder.filter(s => speakerConfigs[s]?.visible && speakerConfigs[s]?.placement === 'float');
    if (!floatSpks.length) {
      if (layer.childElementCount) layer.innerHTML = '';
      floatRenderState.clear();
      return;
    }

    // Remove stale cards
    const wantSet = new Set(floatSpks);
    for (const child of [...layer.children]) {
      const s = child.dataset.spk;
      if (!wantSet.has(s)) { child.remove(); floatRenderState.delete(s); }
    }

    const t = currentTime();
    const nowMs = performance.now();
    const stageW = layer.clientWidth || document.getElementById('player-wrap')?.clientWidth || 900;
    for (const spk of floatSpks) {
      const sc = speakerConfigs[spk];
      const c = model.colorOf(spk);
      let card = [...layer.children].find(el => el.dataset && el.dataset.spk === spk) || null;
      if (!card) {
        card = document.createElement('div');
        card.className = 'spk-float-card';
        card.setAttribute('data-spk', spk);
        card.dataset.spk = spk;
        const spkName = spkDisplay(spk);
        card.innerHTML =
          '<div class="fc-bar" data-move-spk="' + html(spk) + '" title="Drag to move ' + html(spkName) + ' anywhere on stage">'
          + '<span class="fc-bar-grip">⋮⋮</span>'
          + avatarHtml(spk, 'av-xs')
          + '<span class="fc-bar-name">' + html(spkName) + '</span>'
          + '<span class="fc-bar-btns">'
          + '<button type="button" class="fc-bar-btn" data-fc-act="cfg" data-spk="' + html(spk) + '" title="Show/hide rows and size">⚙</button>'
          + '<button type="button" class="fc-bar-btn" data-fc-act="dock" data-spk="' + html(spk) + '" title="Dock below video">⊟</button>'
          + '<button type="button" class="fc-bar-btn" data-fc-act="hide" data-spk="' + html(spk) + '" title="Hide speaker">×</button>'
          + '</span></div>'
          + '<div class="fc-stage"><div class="fc-rows"></div>'
          + '<div class="fc-ruler-row"><div class="fc-gutter"><span class="live-clock">0:00</span></div>'
          + '<div class="fc-ruler"></div></div></div>'
          + '<div class="fc-rz fc-rz-w" data-rz="w" data-spk="' + html(spk) + '"></div>'
          + '<div class="fc-rz fc-rz-e" data-rz="e" data-spk="' + html(spk) + '"></div>'
          + '<div class="fc-rz fc-rz-s" data-rz="s" data-spk="' + html(spk) + '"></div>'
          + '<div class="fc-rz fc-rz-se" data-rz="se" data-spk="' + html(spk) + '"></div>';
        layer.appendChild(card);
      }
      card.style.left = sc.x.toFixed(2) + '%';
      card.style.top = sc.y.toFixed(2) + '%';
      card.style.width = sc.w.toFixed(2) + '%';
      card.style.setProperty('--spk-color', c.fg);
      card.style.setProperty('--fc-scale', sc.scale.toFixed(3));
      card.style.setProperty('--fc-alpha', String(sc.alpha));
      card.style.setProperty('--spk-scale', sc.scale.toFixed(3));

      const fcStage = card.querySelector('.fc-stage');
      const tPos = effectiveTimerPos(sc);
      fcStage.classList.toggle('timer-bottom', tPos === 'bottom');
      fcStage.classList.toggle('timer-top', tPos === 'top');
      fcStage.classList.toggle('timer-hidden', tPos === 'hidden');
      fcStage.classList.toggle('no-gutter', !sc.showLabel);

      const winDur = sc.windowSec > 0 ? sc.windowSec : Math.min(FLOAT_WINDOW_MAX, Math.max(4, lanesWindow));
      const prev = floatRenderState.get(spk);
      const cardPx = Math.max(170, stageW * (sc.w / 100));
      const rootPx = parseFloat(getComputedStyle(document.documentElement).fontSize) || 15;
      const liveFcTrack = card.querySelector('.fc-ruler')?.getBoundingClientRect().width || 0;
      const trackPx = liveFcTrack > 80
        ? liveFcTrack
        : Math.max(100, cardPx - (sc.showLabel ? Math.round(8.8 * rootPx) : 0));

      let winStart = prev ? prev.winStart : clampWinStart(t - winDur * scrollCfg.landAt, winDur);
      let anim = prev ? prev.anim : null;
      let preCenterBuf = null;

      if (scrollCfg.mode === 'smooth') {
        anim = null;
        winStart = clampWinStart(t - winDur * scrollCfg.landAt, winDur);
      } else if (anim) {
        const p = Math.min(1, (nowMs - anim.t0) / Math.max(40, anim.dur));
        const ease = 1 - Math.pow(1 - p, 3);
        winStart = anim.from + (anim.to - anim.from) * ease;
        if (p >= 1) { winStart = anim.to; anim = null; }
      } else {
        const hitFwd = t >= winStart + winDur * scrollCfg.jumpAt;
        const hitBack = t < winStart + winDur * 0.02;
        if (!prev || hitFwd || hitBack) {
          const target = clampWinStart(t - winDur * scrollCfg.landAt, winDur);
          if (!prev || force || scrollCfg.mode === 'page-snap' || Math.abs(target - winStart) > winDur * 1.05) {
            winStart = target;
          } else if (Math.abs(target - winStart) > 0.25) {
            if (target < prev.bufStart + winDur * 0.02 || target > prev.bufStart + winDur * 1.98) {
              preCenterBuf = Math.min(winStart, target) - winDur * 0.5;
            }
            anim = {from: winStart, to: target, t0: nowMs, dur: scrollCfg.slideMs};
            ensureTickRunning();
          }
        }
      }

      const outOfBuf = !prev
        || winStart < prev.bufStart + winDur * 0.18
        || winStart > prev.bufStart + winDur * 1.82;
      const needsRebuild = Boolean(
        force || !prev || preCenterBuf != null
        || prev.winDur !== winDur || Math.abs(trackPx - prev.trackPx) >= 6
        || (!anim && outOfBuf)
      );

      if (needsRebuild) {
        const bufStart = preCenterBuf != null ? preCenterBuf : (winStart - winDur);
        const bufDur = winDur * 3;
        const rData = buildRulerHtml(bufStart, bufDur, winDur, true);
        const fcRuler = card.querySelector('.fc-ruler');
        const fcRows = card.querySelector('.fc-rows');
        fcRuler.innerHTML = rData.rulerHtml;
        fcRows.innerHTML = buildSpeakerRowsHtml(spk, sc, bufStart, bufDur, winDur, trackPx, rData.gridHtml, rData.bandsHtml, true);
        const st = {
          winStart, bufStart, bufDur, winDur, trackPx, anim,
          stripEls: [...card.querySelectorAll('.tl-strip')],
          playheadEls: [...card.querySelectorAll('.lane-playhead')],
          jumpLineEls: [...card.querySelectorAll('.jump-line')],
          jumpCueEls: [...card.querySelectorAll('.jump-cue')],
          landLineEls: [...card.querySelectorAll('.land-line')],
          landNotchEls: [...card.querySelectorAll('.land-notch')],
          anchorNotchEls: [...card.querySelectorAll('.anchor-notch')],
          blockElsByIndex: indexLaneBlocks(fcRows),
          clockEl: card.querySelector('.live-clock'),
        };
        floatRenderState.set(spk, st);
        applyStripTransform(st.stripEls, st.winStart, st.bufStart, st.bufDur);
        updatePlayheadOn(st.playheadEls, st.blockElsByIndex, t, st.winStart, st.winDur);
        updateJumpGuides({
          jumpLines: st.jumpLineEls, jumpCues: st.jumpCueEls,
          landLines: st.landLineEls, landNotches: st.landNotchEls, anchorNotches: st.anchorNotchEls,
        }, t, st.winStart, st.winDur, true, Boolean(st.anim));
        if (st.clockEl) st.clockEl.textContent = clock(t);
      } else {
        prev.winStart = winStart;
        prev.anim = anim;
        applyStripTransform(prev.stripEls, prev.winStart, prev.bufStart, prev.bufDur);
        updatePlayheadOn(prev.playheadEls, prev.blockElsByIndex, t, prev.winStart, prev.winDur);
        updateJumpGuides({
          jumpLines: prev.jumpLineEls, jumpCues: prev.jumpCueEls,
          landLines: prev.landLineEls, landNotches: prev.landNotchEls, anchorNotches: prev.anchorNotchEls,
        }, t, prev.winStart, prev.winDur, true, Boolean(prev.anim));
        if (prev.clockEl) prev.clockEl.textContent = clock(t);
      }
    }
  }

  function updatePlayheadOn(phEls, blkMap, time, winStart, winDur) {
    const pct = ((time - winStart) / winDur) * 100;
    const visible = pct >= 0 && pct <= 100;
    for (const el of phEls) {
      el.style.display = visible ? '' : 'none';
      if (visible) el.style.left = pct.toFixed(3) + '%';
    }
    for (const [idx, blks] of blkMap.entries()) {
      const seg = model.byIndex.get(idx);
      const isNow = Boolean(seg && time >= seg.start && time < seg.end);
      for (const blk of blks) {
        blk.classList.toggle('now', isNow);
        if (isNow) {
          blk.querySelectorAll('.lane-word').forEach(w => {
            const ws = Number(w.dataset.t);
            const we = Number(w.dataset.e);
            w.classList.toggle('lw-now', time >= ws && time <= Math.max(we, ws + 0.08));
          });
        } else {
          blk.querySelectorAll('.lane-word.lw-now').forEach(w => w.classList.remove('lw-now'));
        }
      }
    }
  }

  function updateClocks(time) {
    const s = clock(time);
    if (s === lastClockStr) return;
    lastClockStr = s;
    const mainClk = document.getElementById('lanes-live-clock');
    if (mainClk) mainClk.textContent = s;
    document.querySelectorAll('.deck-mini-ruler .live-clock').forEach(el => { el.textContent = s; });
    for (const st of floatRenderState.values()) {
      if (st.clockEl) st.clockEl.textContent = s;
    }
  }

  function updateLanesPlayhead(time) {
    if (!model) return;
    updateClocks(time);
    const winDur = lanesWindow;

    if (lanesFollow) {
      if (scrollCfg.mode === 'smooth') {
        mainPageAnim = null;
        const target = clampWinStart(time - winDur * scrollCfg.landAt, winDur);
        if (Math.abs(target - lanesWinStart) > 0.0005) {
          lanesWinStart = target;
          renderLanesWindow(false);
        }
      } else if (mainPageAnim) {
        const p = Math.min(1, (performance.now() - mainPageAnim.t0) / Math.max(40, mainPageAnim.dur));
        const ease = 1 - Math.pow(1 - p, 3);
        lanesWinStart = mainPageAnim.from + (mainPageAnim.to - mainPageAnim.from) * ease;
        if (p >= 1) {
          lanesWinStart = mainPageAnim.to;
          mainPageAnim = null;
        }
        applyStripTransform(stripEls, lanesWinStart, lanesBufStart, lanesBufDur);
      } else if (time >= lanesWinStart + winDur * scrollCfg.jumpAt || time < lanesWinStart + winDur * 0.02) {
        const target = clampWinStart(time - winDur * scrollCfg.landAt, winDur);
        if (Math.abs(target - lanesWinStart) > 0.25) {
          if (scrollCfg.mode === 'page-slide' && Math.abs(target - lanesWinStart) <= winDur * 1.05) {
            if (target < lanesBufStart + winDur * 0.02 || target > lanesBufStart + winDur * 1.98
              || lanesWinStart < lanesBufStart + winDur * 0.02 || lanesWinStart > lanesBufStart + winDur * 1.98) {
              renderLanesWindow(true, Math.min(lanesWinStart, target) - winDur * 0.5);
            }
            mainPageAnim = {from: lanesWinStart, to: target, t0: performance.now(), dur: scrollCfg.slideMs};
            ensureTickRunning();
          } else {
            lanesWinStart = target;
            renderLanesWindow(false);
          }
        }
      }
    } else {
      mainPageAnim = null;
    }

    updatePlayheadOn(playheadEls, blockElsByIndex, time, lanesWinStart, lanesWindow);
    updateJumpGuides({
      jumpLines: jumpLineEls, jumpCues: jumpCueEls,
      landLines: landLineEls, landNotches: landNotchEls, anchorNotches: anchorNotchEls,
    }, time, lanesWinStart, lanesWindow, lanesFollow, Boolean(mainPageAnim));

    if (showMinimap) {
      const vp = document.getElementById('minimap-viewport');
      const mp = document.getElementById('minimap-playhead');
      const c0 = model.clipStart || 0;
      const cSpan = Math.max(1, (model.clipEnd || model.duration) - c0);
      if (vp) {
        vp.style.left = Math.max(0, Math.min(100, ((lanesWinStart - c0) / cSpan) * 100)).toFixed(3) + '%';
        vp.style.width = Math.min(100, (lanesWindow / cSpan) * 100).toFixed(3) + '%';
      }
      if (mp) mp.style.left = Math.max(0, Math.min(100, ((time - c0) / cSpan) * 100)).toFixed(3) + '%';
    }
    if (!hoveredIndices) paintLanesStatus(time);
  }

  function visibleDensityStats() {
    const body = document.getElementById('lanes-body');
    const stats = {total: 0, condensed: 0, clipped: 0, minScale: 1};
    if (!body || !model) return stats;
    const w0 = lanesWinStart;
    const w1 = lanesWinStart + lanesWindow;
    body.querySelectorAll('.lane-block.has-words[data-index]').forEach(el => {
      const seg = model.byIndex.get(Number(el.dataset.index));
      if (!seg || seg.end <= w0 || seg.start >= w1) return;
      stats.total += 1;
      if (el.classList.contains('is-condensed')) {
        stats.condensed += 1;
        const ds = Number(el.dataset.denseScale) || 1;
        if (ds < stats.minScale) stats.minScale = ds;
      }
      if (el.classList.contains('is-clipped')) stats.clipped += 1;
    });
    if (typeof window !== 'undefined') window.__ovLayoutStats = stats;
    return stats;
  }
  function tighterWindowStep(cur) {
    const steps = [6, 8, 10, 12, 20, 30, 60];
    for (let i = steps.length - 1; i >= 0; i--) {
      if (steps[i] < cur) return steps[i];
    }
    return 6;
  }
  function paintLanesStatus(time) {
    const status = document.getElementById('lanes-status');
    if (!status || !model) return;
    const dens = visibleDensityStats();
    let densHtml = '';
    if (lanesWindow > 6 && (dens.clipped > 0 || (dens.total >= 2 && dens.condensed / dens.total >= 0.45))) {
      const nextW = tighterWindowStep(lanesWindow);
      const lbl = dens.clipped > 0
        ? (dens.clipped + ' clipped · try ' + nextW + 's Window')
        : (dens.condensed + ' tight turns · try ' + nextW + 's Window');
      densHtml = '<button type="button" class="density-hint" data-try-win="' + nextW + '" title="Switch timeline zoom to ' + nextW + 's for more word room">' + html(lbl) + '</button>';
    }
    if (!showBadges) {
      status.innerHTML = densHtml;
      return;
    }
    const t = time != null ? time : currentTime();
    const ovIdx = model.overlapSpans.findIndex(ov => t >= ov.start && t <= ov.end);
    if (ovIdx !== -1) {
      const ov = model.overlapSpans[ovIdx];
      const dur = Math.max(0.1, ov.end - ov.start);
      const who = [...ov.speakers].map(s => '<strong style="color:' + model.colorOf(s).fg + '">' + html(spkDisplay(s)) + '</strong>').join(' + ');
      status.innerHTML = '<span class="ov-badge">∥ ' + (ovIdx + 1) + '/' + model.overlapSpans.length + ' · ' + dur.toFixed(1) + 's</span>' + who + densHtml;
      return;
    }
    status.innerHTML = html(model.overlapSpans.length + ' overlaps') + densHtml;
  }

  function applyMinimapState() {
    const wrap = document.getElementById('lanes-minimap-wrap');
    const btn = document.getElementById('toggle-minimap');
    if (btn) btn.setAttribute('aria-pressed', String(showMinimap));
    if (!wrap) return;
    wrap.hidden = !showMinimap;
    if (showMinimap) {
      requestAnimationFrame(() => {
        drawMinimap();
        updateLanesPlayhead(currentTime());
      });
    }
    if (model) applySplitLayout();
  }
  function applyBadgesState() {
    const btn = document.getElementById('toggle-badges');
    if (btn) btn.setAttribute('aria-pressed', String(showBadges));
    renderLanesWindow(true);
    renderAllFloatCards(true);
    paintLanesStatus();
  }

  function drawMinimap() {
    if (!showMinimap) return;
    const canvas = document.getElementById('lanes-minimap');
    if (!canvas || !model) return;
    const rect = canvas.getBoundingClientRect();
    const width = Math.max(200, Math.round(rect.width * (window.devicePixelRatio || 1)));
    const height = Math.round(22 * (window.devicePixelRatio || 1));
    if (canvas.width !== width || canvas.height !== height) { canvas.width = width; canvas.height = height; }
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = '#050608';
    ctx.fillRect(0, 0, width, height);
    const rowH = height / Math.max(1, model.speakers.length);
    const c0 = model.clipStart || 0;
    const cSpan = Math.max(1, (model.clipEnd || model.duration) - c0);
    model.speakers.forEach((spk, i) => {
      ctx.fillStyle = model.colorOf(spk).fg;
      const y = Math.floor(i * rowH) + 1;
      const h = Math.max(2, Math.floor(rowH) - 2);
      for (const seg of (model.bySpeaker.get(spk) || [])) {
        ctx.fillRect(((seg.start - c0) / cSpan) * width, y, Math.max(1.5, ((seg.end - seg.start) / cSpan) * width), h);
      }
    });
    ctx.fillStyle = '#ffd240';
    for (const ov of model.overlapSpans) {
      const x0 = ((ov.start - c0) / cSpan) * width;
      const w = Math.max(2, ((ov.end - ov.start) / cSpan) * width);
      ctx.fillRect(x0, 0, w, Math.max(3, Math.round(height * 0.22)));
      ctx.fillRect(x0, height - Math.max(3, Math.round(height * 0.22)), w, Math.max(3, Math.round(height * 0.22)));
    }
    if (showAnnotations) {
      for (const a of visibleTimelineAnnotations()) {
        const x0 = ((a.t - c0) / cSpan) * width;
        const w = Math.max(3, (((a.end && a.end > a.t ? a.end : a.t) - a.t) / cSpan) * width);
        ctx.fillStyle = catInfo(a.cat).color;
        ctx.fillRect(x0, 0, w, Math.max(4, Math.round(height * 0.32)));
      }
    }
  }

  function chipHtml(chip) {
    const spk = spkDisplay(chip.other.speaker);
    return ' <span class="ov-chip" data-target="' + chip.other.index + '" style="--ov-color:' + chip.color + '"'
      + ' title="' + html(spk + ': ' + chip.other.text) + '">∥ <strong>' + html(spk) + '</strong>: “'
      + html(clipText(chip.other.text, 40)) + '”</span>';
  }

  function activeCustomTrackIds() {
    const out = new Set();
    for (const s of speakerOrder) {
      const sc = speakerConfigs[s];
      if (!sc || !sc.visible) continue;
      for (const r of sc.rows) {
        if (r.kind.startsWith('track:')) out.add(r.kind.slice(6));
        for (const b of (r.bg || [])) {
          if (b.startsWith('track:')) out.add(b.slice(6));
        }
      }
    }
    return [...out];
  }

  function paintTranscript() {
    const box = document.getElementById('caption-box');
    const query = (document.getElementById('transcript-search').value || '').trim().toLowerCase();
    const filter = document.getElementById('transcript-filter').value || 'all';
    const shownTracks = activeCustomTrackIds();

    box.innerHTML = doc.segments.map(seg => {
      const info = model.infoByIndex.get(seg.index);
      const partners = info ? info.partners : [];
      const hasOv = partners.length > 0 || Boolean(info && info.hasAcousticOv);
      let passF = true;
      if (filter === 'overlaps') passF = hasOv;
      else if (filter.startsWith('spk:')) passF = seg.speaker === filter.slice(4);
      const passQ = !query
        || seg.text.toLowerCase().includes(query)
        || seg.speaker.toLowerCase().includes(query)
        || (seg.en && seg.en.toLowerCase().includes(query))
        || (hasStudy && seg.tokens.some(tk => {
          const v = tk.vid >= 0 ? vocabById.get(tk.vid) : null;
          return tk.gloss.toLowerCase().includes(query)
            || (v && (v.kana.includes(query) || v.romaji.toLowerCase().includes(query)));
        }));
      const vis = passF && passQ;
      const color = model.colorOf(seg.speaker);
      const partnerIds = partners.length ? [...new Set(partners.map(p => p.other.index))].join(',') : '';
      let body = '';
      if (seg.words.length) {
        body = seg.words.map((w, wi) => {
          const gap = !isCjk && wi && !/^[,.;:!?)]/.test(w.word) ? ' ' : '';
          const ovColor = wordOverlapColor(w, info);
          const vAttr = w.vid >= 0 ? ' data-v="' + w.vid + '"' : '';
          const tipAttr = w.gloss ? ' title="' + html(w.word + ' — ' + w.gloss) + '"' : '';
          let span = '<span class="word' + (ovColor ? ' word-ov' : '') + (w.vid >= 0 ? ' has-vocab' : '') + '"'
            + ' data-t="' + w.start + '" data-e="' + w.end + '"' + vAttr + tipAttr;
          if (ovColor) span += ' style="--ov-color:' + ovColor + '"';
          span += '>' + (isCjk && w.ruby ? rubyHtml(w.ruby, w.word) : html(w.word)) + '</span>';
          const chips = info && info.chipsByWord.get(wi);
          if (chips) span += chips.map(chipHtml).join('');
          return gap + span;
        }).join('');
      } else {
        body = html(seg.text);
      }
      let extraHtml = '';
      if (hasStudy && seg.std && seg.std !== seg.text) {
        extraHtml += '<div class="segment-std" title="Neutral Spanish equivalent">→ ' + html(seg.std) + '</div>';
      }
      if (hasStudy && showGloss && seg.tokens.length) {
        const pairs = seg.tokens.filter(tk => tk.gloss).map(tk => {
          const v = tk.vid >= 0 ? vocabById.get(tk.vid) : null;
          const cue = shortGrammarCue(v);
          const tip = wordTooltipText(tk);
          return '<span class="ww-pair" data-t="' + tk.start + '"' + (tk.vid >= 0 ? ' data-v="' + tk.vid + '"' : '')
            + (tip ? ' title="' + html(tip) + '"' : '') + '>'
            + '<span class="ww-ja"' + (doc.language ? ' lang="' + html(doc.language) + '"' : '') + '>' + html(tk.word) + '</span>'
            + html(tk.gloss) + (cue ? ' <span style="color:#fde68a;font-size:.86em">(' + html(cue) + ')</span>' : '')
            + '</span>';
        }).join('');
        if (pairs) extraHtml += '<div class="segment-ww">' + pairs + '</div>';
      }
      if (hasStudy && showEnglish && seg.en) {
        extraHtml += '<div class="segment-en">' + html(seg.en) + '</div>';
      }
      if (shownTracks.length && seg.fields) {
        const chips = [];
        for (const tid of shownTracks) {
          const val = seg.fields[tid];
          if (val == null || val === '') continue;
          const trk = CUSTOM_TRACK_MAP.get(tid);
          if (!trk) continue;
          const txt = typeof val === 'object' ? (val.label ?? val.text ?? val.value ?? '') : String(val);
          if (txt === '') continue;
          chips.push('<span class="seg-field-chip" style="--trk-color:' + html(trk.color) + '"><strong>'
            + html(trk.short) + ':</strong> ' + html(txt) + '</span>');
        }
        if (chips.length) extraHtml += '<div class="segment-fields">' + chips.join('') + '</div>';
      }
      const ovMark = hasOv ? '<span class="ov-mark">∥</span>' : '';
      const segLang = doc.language ? ' lang="' + html(doc.language) + '"' : '';
      return '<div class="segment' + (query && vis ? ' match' : '') + (info && info.overlapsPrev ? ' ov-child' : '') + '"'
        + (vis ? '' : ' hidden') + ' style="--spk-color:' + color.fg + '"'
        + ' data-index="' + seg.index + '" data-start="' + seg.start + '" data-end="' + seg.end + '"'
        + (partnerIds ? ' data-partners="' + partnerIds + '"' : '') + '>'
        + '<span class="segment-time">' + clock(seg.start) + ovMark + '</span>'
        + '<span class="segment-speaker">' + avatarHtml(seg.speaker, 'av-xs') + '<span>' + html(spkDisplay(seg.speaker)) + '</span></span>'
        + '<div class="segment-text"><div' + (isCjk ? ' class="segment-ja"' : '') + segLang + '>' + body + '</div>'
        + extraHtml + '</div></div>';
    }).join('');
    rowByIndex = new Map();
    box.querySelectorAll('.segment').forEach(r => rowByIndex.set(Number(r.dataset.index), r));
    activeKey = '';
    syncAll(true);
  }

  function syncTranscript(time, force) {
    const box = document.getElementById('caption-box');
    const activeIndices = [];
    for (const seg of doc.segments) {
      if (time >= seg.start && time < seg.end) activeIndices.push(seg.index);
    }
    const nextKey = activeIndices.join(',');
    if (force || nextKey !== activeKey) {
      activeKey = nextKey;
      const set = new Set(activeIndices);
      for (const [idx, row] of rowByIndex.entries()) row.classList.toggle('now', set.has(idx));
      if (autoScroll && activeIndices.length && !document.getElementById('transcript-search').value) {
        const first = rowByIndex.get(activeIndices[0]);
        if (first && !first.hidden && box) {
          const top = first.offsetTop - box.offsetTop;
          const viewTop = box.scrollTop;
          const viewBot = viewTop + box.clientHeight;
          if (top < viewTop + 20 || top + first.offsetHeight > viewBot - 20) {
            box.scrollTop = Math.max(0, top - box.clientHeight * 0.25);
          }
        }
      }
    }
    for (const w of activeWordSpans) w.classList.remove('word-now');
    activeWordSpans = [];
    for (const idx of activeIndices) {
      const row = rowByIndex.get(idx);
      if (!row || row.hidden) continue;
      row.querySelectorAll('.word').forEach(w => {
        const ws = Number(w.dataset.t), we = Number(w.dataset.e);
        if (time >= ws && time <= Math.max(we, ws + 0.08)) {
          w.classList.add('word-now');
          activeWordSpans.push(w);
        }
      });
    }
  }

  function syncAll(force) {
    if (!model) return;
    const t = currentTime();
    syncTranscript(t, force);
    updateLanesPlayhead(t);
    renderAllFloatCards(force);
    updateLiveAnnotation(t, force);
  }

  function tick() {
    if (!ytPlaying && !hasActivePageAnim()) { rafId = 0; return; }
    const t = currentTime();
    updateLanesPlayhead(t);
    renderAllFloatCards(false);
    syncTranscript(t, false);
    updateLiveAnnotation(t, false);
    if (ytPlaying || hasActivePageAnim()) rafId = requestAnimationFrame(tick);
    else rafId = 0;
  }

  function jumpOverlap(dir) {
    if (!model || !model.overlapSpans.length) return;
    const t = currentTime();
    const spans = model.overlapSpans;
    let target = null;
    if (dir > 0) target = spans.find(ov => ov.start > t + 0.5) || spans[0];
    else {
      for (let i = spans.length - 1; i >= 0; i--) {
        if (spans[i].start < t - 1.0) { target = spans[i]; break; }
      }
      if (!target) target = spans[spans.length - 1];
    }
    cancelAllPageAnims();
    lanesFollow = true;
    document.getElementById('lanes-follow').setAttribute('aria-pressed', 'true');
    lanesWinStart = clampWinStart(target.start - lanesWindow * scrollCfg.landAt, lanesWindow);
    renderLanesWindow(false);
    seekAndPlay(Math.max(0, target.start - 0.3));
  }

  function applySplitLayout() {
    const main = document.querySelector('main');
    const pw = document.getElementById('player-wrap');
    const panel = document.getElementById('transcript-panel');
    const btn = document.getElementById('toggle-split-view');
    applyGutterWidth();
    if (isPlayerFullscreen()) {
      if (pw) pw.style.height = '';
      syncDockHost();
      fitVideoBox();
      renderLanesWindow(true);
      renderAllFloatCards(true);
      return;
    }
    const wide = window.innerWidth >= 1040;
    const rowsBeside = wide && (stageCfg.rowsSide === 'left' || stageCfg.rowsSide === 'right') && anyDockedSpeakers();
    const active = !rowsBeside && splitView && wide;
    main.classList.toggle('split-view', active);
    main.classList.toggle('rows-beside', rowsBeside);
    main.classList.toggle('rows-left', rowsBeside && stageCfg.rowsSide === 'left');
    main.classList.toggle('rows-right', rowsBeside && stageCfg.rowsSide === 'right');
    if (rowsBeside) {
      main.style.setProperty('--rows-side-w', clampNum(stageCfg.rowsSidePct, 25, 55, 40) + '%');
    } else {
      main.style.removeProperty('--rows-side-w');
    }
    if (btn) {
      btn.setAttribute('aria-pressed', String(splitView));
      btn.textContent = splitView ? 'Split' : 'Below';
    }
    const hdr = document.querySelector('header.top');
    const viz = document.getElementById('viz-stage');
    const hdrH = hdr ? Math.ceil(hdr.getBoundingClientRect().height) : 50;
    const vizH = !rowsBeside && viz ? Math.ceil(viz.getBoundingClientRect().height) : 0;
    const budgetH = Math.max(220, window.innerHeight - hdrH - vizH - 22);
    const ar = parseAspect(stageCfg.videoAspect);
    const hasFloat = anyFloatingSpeakers();
    const scaleMul = hasFloat ? 1.0 : clampNum(stageCfg.videoScale, 0.4, 1.0, 1.0);

    if (rowsBeside) {
      main.style.removeProperty('--split-col-w');
      const autoH = Math.max(240, Math.min(Math.round(window.innerHeight * 0.78), window.innerHeight - hdrH - 28));
      const baseH = stageCfg.winStageH > 0
        ? Math.max(180, Math.min(Math.round(window.innerHeight * 0.88), stageCfg.winStageH))
        : autoH;
      if (pw) pw.style.height = Math.max(180, Math.round(baseH * scaleMul)) + 'px';
      if (panel) panel.style.height = '';
    } else if (!active) {
      main.style.removeProperty('--split-col-w');
      const autoH = Math.max(220, Math.min(Math.round(window.innerHeight * 0.72), budgetH));
      const baseH = stageCfg.winStageH > 0
        ? Math.max(180, Math.min(Math.round(window.innerHeight * 0.88), stageCfg.winStageH))
        : autoH;
      if (pw) pw.style.height = Math.max(180, Math.round(baseH * scaleMul)) + 'px';
      if (panel) panel.style.height = '';
    } else {
      const autoH = Math.max(230, Math.min(Math.round(window.innerHeight * 0.66), budgetH));
      const baseH = stageCfg.winStageH > 0
        ? Math.max(200, Math.min(Math.round(window.innerHeight * 0.85), stageCfg.winStageH))
        : autoH;
      const targetH = Math.max(180, Math.round(baseH * scaleMul));
      const maxColW = Math.min(Math.round(window.innerWidth * 0.65), Math.round(targetH * ar));
      main.style.setProperty('--split-col-w', Math.max(360, maxColW) + 'px');
      if (pw) pw.style.height = targetH + 'px';
      if (panel) panel.style.height = targetH + 'px';
    }

    fitVideoBox();
    requestAnimationFrame(() => {
      fitVideoBox();
      if (active && pw && panel) {
        const h = Math.round(pw.getBoundingClientRect().height);
        if (h >= 200) panel.style.height = h + 'px';
      }
      if (showMinimap) drawMinimap();
      renderLanesWindow(false);
      renderAllFloatCards(true);
    });
  }

  function setHover(indices) {
    const key = indices && indices.length ? [...new Set(indices)].sort((a, b) => a - b).join(',') : '';
    if (key === hoveredKey) return;
    hoveredKey = key;
    hoveredIndices = key ? new Set(indices) : null;
    for (const [idx, row] of rowByIndex.entries()) row.classList.toggle('ov-linked', Boolean(hoveredIndices && hoveredIndices.has(idx)));
    for (const [idx, blks] of blockElsByIndex.entries()) {
      const linked = Boolean(hoveredIndices && hoveredIndices.has(idx));
      for (const blk of blks) blk.classList.toggle('ov-linked', linked);
    }
    const status = document.getElementById('lanes-status');
    if (status && showBadges && hoveredIndices && hoveredIndices.size) {
      const segs = [...hoveredIndices].map(i => model.byIndex.get(i)).filter(Boolean).sort((a, b) => a.start - b.start);
      status.innerHTML = segs.map(s =>
        '<strong style="color:' + model.colorOf(s.speaker).fg + '">' + html(spkDisplay(s.speaker)) + '</strong>: “' + html(clipText(s.text, 48)) + '”'
      ).join(' <span style="color:var(--gold)">∥</span> ');
    } else {
      paintLanesStatus();
    }
  }

  function annStorageKey() {
    return 'ovpub.annState.' + doc.video_id;
  }
  function loadAnnState() {
    annState = {edits: {}, deleted: [], added: []};
    const raw = localStorage.getItem(annStorageKey());
    if (raw) {
      try {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === 'object') {
          annState = {
            edits: parsed.edits && typeof parsed.edits === 'object' ? parsed.edits : {},
            deleted: Array.isArray(parsed.deleted) ? parsed.deleted : [],
            added: Array.isArray(parsed.added) ? parsed.added : [],
          };
          return;
        }
      } catch {}
    }
    try {
      const legacy = JSON.parse(localStorage.getItem('ovpub.notes.' + doc.video_id) || '[]');
      if (Array.isArray(legacy) && legacy.length) {
        annState.added = legacy.map((n, i) => ({
          id: 'u' + (i + 1),
          t: Number(n.t) || 0,
          end: Number(n.t) || 0,
          cat: n.tag || 'other',
          title: '',
          note: String(n.note || n.quote || '').trim(),
          quote: String(n.quote || ''),
        }));
      }
    } catch {}
  }
  function saveAnnState() {
    localStorage.setItem(annStorageKey(), JSON.stringify(annState));
    lastLiveAnnId = '';
    buildStreamRegistry();
    populateCategorySelects();
    paintNotes();
    renderLanesWindow(true);
    renderAllFloatCards(true);
    if (showMinimap) drawMinimap();
    updateLiveAnnotation(currentTime(), true);
  }
  function populateCategorySelects() {
    const tagSel = document.getElementById('note-tag');
    if (tagSel) {
      const prev = tagSel.value;
      tagSel.innerHTML = categories.map(c =>
        '<option value="' + html(c.id) + '">' + html(c.label) + '</option>'
      ).join('');
      if (prev && categories.some(c => c.id === prev)) tagSel.value = prev;
    }
    const fltSel = document.getElementById('ann-filter');
    if (fltSel) {
      const all = mergedAnnotations(true);
      const counts = new Map();
      for (const a of all) counts.set(a.cat, (counts.get(a.cat) || 0) + 1);
      const prev = annFilter;
      fltSel.innerHTML = '<option value="all">all (' + all.length + ')</option>'
        + categories.map(c => {
          const n = counts.get(c.id) || 0;
          return '<option value="' + html(c.id) + '">' + html(c.label) + ' (' + n + ')</option>';
        }).join('');
      if (prev !== 'all' && categories.some(c => c.id === prev)) fltSel.value = prev;
      else { annFilter = 'all'; fltSel.value = 'all'; }
    }
  }
  function applyAnnotationsState() {
    const btn = document.getElementById('toggle-annotations');
    if (btn) {
      btn.setAttribute('aria-pressed', String(showAnnotations));
      const count = mergedAnnotations(true).length;
      btn.title = 'Show or hide ' + count + ' editable behavior annotations on timeline and page';
    }
    const bar = document.getElementById('ann-filter-bar');
    if (bar) bar.hidden = !showAnnotations;
    lastLiveAnnId = '';
    populateCategorySelects();
    paintNotes();
    renderLanesWindow(true);
    renderAllFloatCards(true);
    if (showMinimap) drawMinimap();
    updateLiveAnnotation(currentTime(), true);
  }
  function updateLiveAnnotation(time, force) {
    const el = document.getElementById('ann-live');
    if (!el) return;
    if (!showAnnotations) {
      if (lastLiveAnnId !== '__off__') {
        el.hidden = true;
        el.innerHTML = '';
        lastLiveAnnId = '__off__';
        document.querySelectorAll('#notes-list .note-row.ann-active')
          .forEach(r => r.classList.remove('ann-active'));
      }
      return;
    }
    const vis = visibleTimelineAnnotations();
    let active = null;
    for (const a of vis) {
      const end = Math.max(Number(a.end) || a.t, a.t + 5);
      if (time >= a.t - 1.0 && time <= end + 1.0) {
        if (!active || a.t >= active.t) active = a;
      }
    }
    const key = active ? active.id : '';
    if (!force && key === lastLiveAnnId) return;
    lastLiveAnnId = key;
    document.querySelectorAll('#notes-list .note-row').forEach(r => {
      r.classList.toggle('ann-active', Boolean(active && r.dataset.annId === active.id));
    });
    if (!active) {
      el.hidden = true;
      el.innerHTML = '';
      return;
    }
    const ci = catInfo(active.cat);
    el.style.setProperty('--cat-color', ci.color);
    el.hidden = false;
    const spanTxt = active.end && active.end > active.t
      ? clock(active.t) + '–' + clock(active.end)
      : clock(active.t);
    el.innerHTML =
      '<span class="ann-live-cat">' + html(ci.label) + '</span>'
      + '<span class="ann-live-title">' + html(active.title || spanTxt) + '</span>'
      + '<span class="ann-live-note">' + html(active.note || active.quote || '') + '</span>'
      + '<button type="button" data-edit-id="' + html(active.id) + '">Edit</button>';
  }
  function paintNotes() {
    const list = document.getElementById('notes-list');
    const resetBtn = document.getElementById('reset-ann-btn');
    if (resetBtn) {
      const hasMods = Object.keys(annState.edits || {}).length > 0 || (annState.deleted || []).length > 0;
      resetBtn.hidden = !hasMods;
    }
    const items = showAnnotations ? visibleTimelineAnnotations() : mergedAnnotations(false);
    if (!items.length) {
      list.innerHTML = '';
      return;
    }
    list.innerHTML = items.map(n => {
      const ci = catInfo(n.cat);
      const isEditing = editingAnnId === n.id;
      const isActive = showAnnotations && lastLiveAnnId === n.id;
      const spanTxt = n.end && n.end > n.t ? clock(n.t) + '–' + clock(n.end) : clock(n.t);
      const srcBadge = n._origin === 'ai' ? 'AI' : n._origin === 'edited' ? 'edited' : 'yours';
      let editForm = '';
      if (isEditing) {
        const endClk = n.end && n.end > n.t ? clock(n.end) : '';
        const catOpts = categories.map(c =>
          '<option value="' + html(c.id) + '"' + (c.id === n.cat ? ' selected' : '') + '>' + html(c.label) + '</option>'
        ).join('') + (catMap.has(n.cat) ? '' : '<option value="' + html(n.cat) + '" selected>' + html(n.cat) + '</option>');
        editForm = '<div class="note-edit-form" data-edit-for="' + html(n.id) + '">'
          + '<div class="note-edit-row">'
          + '<input type="text" class="ed-time ed-start" value="' + html(clock(n.t))
          + '" data-orig-clock="' + html(clock(n.t)) + '" data-orig-val="' + n.t + '" placeholder="start">'
          + '<input type="text" class="ed-time ed-end" value="' + html(endClk)
          + '" data-orig-clock="' + html(endClk) + '" data-orig-val="' + (n.end || '') + '" placeholder="end">'
          + '<select class="ed-cat">' + catOpts + '</select>'
          + '<input type="text" class="ed-title" value="' + html(n.title || '') + '" placeholder="short title…">'
          + '</div>'
          + '<textarea class="ed-note" placeholder="note…">' + html(n.note || n.quote || '') + '</textarea>'
          + '<div class="note-edit-row">'
          + '<button type="button" class="ed-save">Save</button>'
          + '<button type="button" class="ed-cancel">Cancel</button>'
          + '</div></div>';
      }
      return '<div class="note-row' + (isActive ? ' ann-active' : '') + '"'
        + ' data-ann-id="' + html(n.id) + '" style="--cat-color:' + ci.color + '">'
        + '<span class="nt-time" data-t="' + n.t + '">' + html(spanTxt) + '</span>'
        + '<span class="nt-tag" title="' + html(ci.label) + '">' + html(ci.label) + '</span>'
        + '<span class="nt-body">'
        + (n.title ? '<span class="nt-title">' + html(n.title) + '</span>' : '')
        + html(n.note || n.quote || '')
        + '<span class="nt-src">' + srcBadge + '</span></span>'
        + '<span class="nt-btns">'
        + '<button type="button" class="nt-edit" data-edit="' + html(n.id) + '">Edit</button>'
        + '<button type="button" class="nt-del" data-del="' + html(n.id) + '" title="Remove annotation">×</button>'
        + '</span>'
        + editForm + '</div>';
    }).join('');
  }
  function openAnnotationEditor(id) {
    editingAnnId = id;
    paintNotes();
    const row = document.querySelector('#notes-list .note-row[data-ann-id="' + CSS.escape(id) + '"]');
    if (row) {
      row.scrollIntoView({behavior: 'smooth', block: 'nearest'});
      const focusEl = row.querySelector('.ed-note') || row.querySelector('.ed-title');
      if (focusEl) focusEl.focus();
    }
  }
  function saveAnnotationEdit(form) {
    const id = form.dataset.editFor;
    const startIn = form.querySelector('.ed-start');
    const endIn = form.querySelector('.ed-end');
    const cat = form.querySelector('.ed-cat').value;
    const title = form.querySelector('.ed-title').value.trim();
    const note = form.querySelector('.ed-note').value.trim();
    let t = Number(startIn.dataset.origVal) || 0;
    if (startIn.value.trim() !== startIn.dataset.origClock) {
      const parsed = parseClockInput(startIn.value);
      if (Number.isFinite(parsed)) t = Math.round(parsed * 10) / 10;
    }
    let end = 0;
    if (endIn.value.trim() === '') {
      end = 0;
    } else if (endIn.value.trim() === endIn.dataset.origClock && endIn.dataset.origVal) {
      end = Number(endIn.dataset.origVal) || 0;
    } else {
      const parsed = parseClockInput(endIn.value);
      if (Number.isFinite(parsed) && parsed > t) end = Math.round(parsed * 10) / 10;
    }
    const addedIdx = (annState.added || []).findIndex(a => a.id === id);
    if (addedIdx !== -1) {
      annState.added[addedIdx] = {...annState.added[addedIdx], t, end, cat, title, note};
    } else {
      annState.edits[id] = {t, end, cat, title, note};
    }
    editingAnnId = null;
    saveAnnState();
  }
  function deleteAnnotation(id) {
    const addedIdx = (annState.added || []).findIndex(a => a.id === id);
    if (addedIdx !== -1) annState.added.splice(addedIdx, 1);
    else {
      if (!annState.deleted.includes(id)) annState.deleted.push(id);
      delete annState.edits[id];
    }
    if (editingAnnId === id) editingAnnId = null;
    saveAnnState();
  }
  function addMomentNote() {
    const t = Math.round(currentTime() * 10) / 10;
    const cat = document.getElementById('note-tag').value || 'other';
    const titleIn = document.getElementById('note-title');
    const textIn = document.getElementById('note-text');
    const active = doc.segments.filter(s => t >= s.start - 0.5 && t <= s.end + 0.5)
      .map(s => s.speaker + ': "' + clipText(s.text, 60) + '"').join(' // ');
    const id = 'u' + Date.now().toString(36) + Math.random().toString(36).slice(2, 5);
    annState.added.push({
      id, t, end: 0, cat,
      title: titleIn ? titleIn.value.trim() : '',
      note: textIn.value.trim(),
      quote: active,
    });
    if (titleIn) titleIn.value = '';
    textIn.value = '';
    saveAnnState();
  }
  function jumpAnnotation(dir) {
    const items = visibleTimelineAnnotations();
    if (!items.length) return;
    const t = currentTime();
    let target = null;
    if (dir > 0) target = items.find(a => a.t > t + 0.5) || items[0];
    else {
      for (let i = items.length - 1; i >= 0; i--) {
        if (items[i].t < t - 1.0) { target = items[i]; break; }
      }
      if (!target) target = items[items.length - 1];
    }
    cancelAllPageAnims();
    lanesFollow = true;
    document.getElementById('lanes-follow').setAttribute('aria-pressed', 'true');
    lanesWinStart = clampWinStart(target.t - lanesWindow * scrollCfg.landAt, lanesWindow);
    renderLanesWindow(false);
    seekAndPlay(Math.max(0, target.t - 0.3));
  }
  async function exportAnnotationsJson() {
    const payload = {
      version: 1,
      video_id: doc.video_id,
      categories,
      items: mergedAnnotations(true).map(a => ({
        id: a.id,
        t: a.t,
        ...(a.end && a.end > a.t ? {end: a.end} : {}),
        cat: a.cat,
        ...(a.title ? {title: a.title} : {}),
        note: a.note || a.quote || '',
        source: a._origin === 'ai' ? 'ai' : a._origin === 'edited' ? 'edited' : 'user',
      })),
    };
    const jsonText = JSON.stringify(payload, null, 2) + '\n';
    try { await navigator.clipboard.writeText(jsonText); } catch {}
    try {
      const blob = new Blob([jsonText], {type: 'application/json'});
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'annotations-' + doc.video_id + '.json';
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch {}
    const btn = document.getElementById('export-ann-btn');
    if (btn) {
      btn.textContent = 'Exported ' + payload.items.length;
      setTimeout(() => { btn.textContent = 'Export JSON'; }, 1500);
    }
  }

  function applyFuriganaState() {
    document.documentElement.classList.toggle('no-furigana', !showFurigana);
    const btn = document.getElementById('toggle-furigana');
    if (btn) btn.setAttribute('aria-pressed', String(showFurigana));
    if (model) {
      renderLanesWindow(true);
      renderAllFloatCards(true);
    }
  }
  function showWordInspector(vid) {
    const el = document.getElementById('word-inspector');
    if (!el) return;
    if (vid == null || vid < 0 || !vocabById.has(vid)) {
      inspectedVocabId = null;
      el.hidden = true;
      el.innerHTML = '';
      return;
    }
    const v = vocabById.get(vid);
    inspectedVocabId = vid;
    const isKnown = knownVocab.has(vocabKey(v));
    const reading = [v.kana && v.kana !== v.base ? v.kana : '', v.romaji].filter(Boolean).join(' · ');
    const diffLbl = DIFF_LABELS[v.diff] || v.diff;
    const langAttr = doc && doc.language ? ' lang="' + html(doc.language) + '"' : '';
    el.hidden = false;
    el.innerHTML =
      '<span class="wi-ja"' + langAttr + '>' + (isCjk && v.ruby ? rubyHtml(v.ruby, v.base) : html(v.base)) + '</span>'
      + (reading ? '<span class="wi-read">' + html(reading) + '</span>' : '')
      + '<span class="v-diff vd-' + html(v.diff) + '">' + html(diffLbl) + '</span>'
      + '<span class="wi-gloss">' + html(v.gloss) + '</span>'
      + (v.role ? '<span class="wi-role">(' + html(v.role) + ')</span>' : '')
      + (v.note ? '<span class="wi-note">' + html(v.note) + '</span>' : '')
      + '<span class="wi-btns">'
      + '<button type="button" class="wi-known" data-vid="' + v.id + '" aria-pressed="' + String(isKnown) + '">'
      + (isKnown ? 'Known ✓' : 'Mark known') + '</button>'
      + '<button type="button" class="wi-close" title="Close">×</button>'
      + '</span>';
  }
  function vocabMatchesDiff(diff, filter) {
    if (filter === 'all') return true;
    if (filter === 'mtg') return diff === 'mtg' || diff === 'domain';
    if (filter === 'slang') return diff === 'slang';
    if (filter === 'ar') return diff === 'ar';
    if (filter === 'econ') return diff === 'econ';
    if (filter === 'c1+') return diff === 'c1' || diff === 'econ' || diff === 'ar' || diff === 'slang' || diff === 'mtg' || diff === 'domain';
    if (filter === 'b2+') return diff === 'b2' || diff === 'c1' || diff === 'econ' || diff === 'ar' || diff === 'slang' || diff === 'mtg' || diff === 'domain';
    if (filter === 'n1+') return diff === 'n1' || diff === 'slang' || diff === 'mtg' || diff === 'domain';
    if (filter === 'n2+') return diff === 'n2' || diff === 'n1' || diff === 'slang' || diff === 'mtg' || diff === 'domain';
    return diff !== 'basic';
  }
  function paintVocab() {
    const panel = document.getElementById('vocab-panel');
    if (!panel || !doc || !doc.vocab || !doc.vocab.length) return;
    panel.hidden = false;
    const q = (document.getElementById('vocab-search')?.value || '').trim().toLowerCase();
    const listEl = document.getElementById('vocab-list');
    const countEl = document.getElementById('vocab-count');
    const hideBtn = document.getElementById('vocab-hide-known');
    const resetBtn = document.getElementById('vocab-reset-known');

    let knownInDoc = 0;
    for (const v of doc.vocab) if (knownVocab.has(vocabKey(v))) knownInDoc += 1;
    if (hideBtn) {
      hideBtn.setAttribute('aria-pressed', String(hideKnown));
      hideBtn.textContent = knownInDoc ? 'Hide known (' + knownInDoc + ')' : 'Hide known';
    }
    if (resetBtn) resetBtn.hidden = knownInDoc === 0;

    let items = doc.vocab.filter(v => {
      if (!v.base || !v.gloss) return false;
      if (!vocabMatchesDiff(v.diff, vocabDiff)) return false;
      if (hideKnown && knownVocab.has(vocabKey(v))) return false;
      if (q) {
        const hay = (v.base + ' ' + v.kana + ' ' + v.romaji + ' ' + v.gloss + ' ' + v.note).toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    if (vocabSort === 'freq') {
      items.sort((a, b) => (b.count - a.count) || (a.id - b.id));
    } else if (vocabSort === 'hard') {
      items.sort((a, b) => ((DIFF_ORDER[b.diff] || 0) - (DIFF_ORDER[a.diff] || 0)) || (b.count - a.count));
    } else {
      items.sort((a, b) => ((a.times[0] || 0) - (b.times[0] || 0)) || (a.id - b.id));
    }
    if (countEl) countEl.textContent = items.length + ' / ' + doc.vocab.length;
    if (!items.length) {
      listEl.innerHTML = '<div style="padding:.4rem;font-size:.86rem">No vocabulary items match this filter.</div>';
      return;
    }
    listEl.innerHTML = items.map(v => {
      const isKnown = knownVocab.has(vocabKey(v));
      const reading = [v.kana && v.kana !== v.base ? v.kana : '', v.romaji].filter(Boolean).join(' · ');
      const diffLbl = DIFF_LABELS[v.diff] || v.diff;
      const jumps = v.times.slice(0, 5).map(t =>
        '<button type="button" class="v-time" data-t="' + t + '" title="Jump to ' + clock(t) + '">' + clock(t) + '</button>'
      ).join('') + (v.times.length > 5 ? '<span class="v-read">+' + (v.times.length - 5) + '</span>' : '');
      const vLangAttr = doc && doc.language ? ' lang="' + html(doc.language) + '"' : '';
      return '<div class="vocab-row' + (isKnown ? ' is-known' : '') + '" data-vid="' + v.id + '">'
        + '<div class="v-word"><span class="v-ja"' + vLangAttr + '>'
        + (isCjk && v.ruby ? rubyHtml(v.ruby, v.base) : html(v.base)) + '</span>'
        + (reading ? '<span class="v-read">' + html(reading) + '</span>' : '')
        + '</div>'
        + '<span class="v-diff vd-' + html(v.diff) + '">' + html(diffLbl) + '</span>'
        + '<div class="v-meaning"><span class="v-gloss">' + html(v.gloss) + '</span>'
        + (v.role ? '<span class="v-role">' + html(v.role) + '</span>' : '')
        + (v.note ? '<span class="v-note">' + html(v.note) + '</span>' : '')
        + '</div>'
        + '<div class="v-times">' + jumps + '</div>'
        + '<button type="button" class="v-known" data-vid="' + v.id + '" aria-pressed="' + String(isKnown)
        + '" title="Mark word as already known">' + (isKnown ? 'Known ✓' : 'Know ✓') + '</button>'
        + '</div>';
    }).join('');
  }

  function wirePopoverInteractions() {
    const pop = document.getElementById('cfg-popover');
    if (!pop) return;
    wirePopoverDragging(pop);
    pop.addEventListener('click', ev => {
      ev.stopPropagation();
      if (ev.target.closest('[data-pop-close]')) { closeCfgPopover(); return; }

      const ax = Number(pop.dataset.anchorX) || 120;
      const ay = Number(pop.dataset.anchorY) || 120;

      // Layout popover actions
      const layBtn = ev.target.closest('button[data-lay]');
      if (layBtn) {
        const k = layBtn.dataset.lay;
        const v = layBtn.dataset.val;
        if (k === 'videoScale') stageCfg.videoScale = clampNum(v, 0.4, 1.0, 1.0);
        else if (k === 'videoAlignX') stageCfg.videoAlignX = v;
        else if (k === 'videoAlignY') stageCfg.videoAlignY = v;
        else if (k === 'videoAspect') stageCfg.videoAspect = v;
        else if (k === 'fsDock') {
          stageCfg.fsDock = v;
          stageCfg.fsDockH = 0;
        } else if (k === 'timerPos') stageCfg.timerPos = v;
        else if (k === 'handlesMode') stageCfg.handlesMode = v;
        else if (k === 'rowsWidthMode') stageCfg.rowsWidthMode = v;
        else if (k === 'rowsAlign') stageCfg.rowsAlign = v;
        else if (k === 'rowsSide') {
          if (v === 'float') {
            setAllSpeakersPlacement('float');
            renderLayoutPopover(ax, ay);
            return;
          }
          stageCfg.rowsSide = v === 'left' || v === 'right' ? v : 'below';
          if (Math.abs(stageCfg.videoScale - 0.76) < 0.01 && stageCfg.videoAlignY === 'top') {
            stageCfg.videoScale = 1.0;
            stageCfg.videoAlignY = 'center';
          }
          saveStageCfg();
          setAllSpeakersPlacement('dock');
          renderLayoutPopover(ax, ay);
          return;
        } else if (k === 'split') {
          splitView = v === 'true';
          localStorage.setItem('ovpub.split', String(splitView));
        } else if (k === 'all-dock') {
          stageCfg.rowsSide = 'below';
          saveStageCfg();
          setAllSpeakersPlacement('dock');
          renderLayoutPopover(ax, ay);
          return;
        } else if (k === 'all-float') {
          setAllSpeakersPlacement('float');
          renderLayoutPopover(ax, ay);
          return;
        } else if (k === 'matte-float') {
          stageCfg.videoScale = 0.76;
          stageCfg.videoAlignY = 'top';
          stageCfg.videoAlignX = 'center';
          stageCfg.handlesMode = 'show';
          saveStageCfg();
          applyHandlesMode();
          const total = speakerOrder.length;
          speakerOrder.forEach((spk, idx) => {
            const sc = speakerConfigs[spk];
            const slot = defaultFloatSlot(idx, total);
            sc.placement = 'float';
            sc.visible = true;
            sc.x = slot.x;
            sc.w = slot.w;
            sc.y = Math.max(77, slot.y);
          });
          refreshAllTimelines(true);
          renderLayoutPopover(ax, ay);
          return;
        } else if (k === 'open-scroll') {
          renderScrollPopover(ax, ay);
          return;
        } else if (k === 'toggle-fs') {
          closeCfgPopover();
          togglePlayerFullscreen();
          return;
        } else if (k === 'reset-layout') {
          stageCfg = {...DEFAULT_STAGE_CFG};
          saveStageCfg();
          applyHandlesMode();
          applyTimerPosClasses();
          applyGutterWidth();
          setAllSpeakersPlacement('dock');
          applySplitLayout();
          renderLayoutPopover(ax, ay);
          return;
        }
        saveStageCfg();
        applyHandlesMode();
        applyTimerPosClasses();
        applyGutterWidth();
        syncDockHost();
        applySplitLayout();
        renderLanesWindow(true);
        renderAllFloatCards(true);
        renderLayoutPopover(ax, ay);
        return;
      }

      // Scroll & Jump popover actions
      const scrBtn = ev.target.closest('button[data-scr]');
      if (scrBtn) {
        const k = scrBtn.dataset.scr;
        const v = scrBtn.dataset.val;
        if (k === 'open-layout') {
          renderLayoutPopover(ax, ay);
          return;
        }
        if (k === 'reset') {
          scrollCfg = {...DEFAULT_SCROLL_CFG};
        } else if (k === 'mode' && ['smooth', 'page-slide', 'page-snap'].includes(v)) {
          scrollCfg.mode = v;
          if (v !== 'smooth' && scrollCfg.landAt > 0.45) scrollCfg.landAt = 0.20;
        } else if (k === 'jumpAt') {
          scrollCfg.jumpAt = clampNum(v, 0.55, 0.95, 0.85);
        } else if (k === 'landAt') {
          const hi = scrollCfg.mode === 'smooth' ? 0.80 : 0.45;
          scrollCfg.landAt = clampNum(v, 0.05, hi, 0.20);
        } else if (k === 'slideMs') {
          scrollCfg.slideMs = clampNum(v, 120, 600, 280);
        }
        saveScrollCfg();
        syncScrollButton();
        cancelAllPageAnims();
        syncAll(false);
        renderScrollPopover(ax, ay);
        return;
      }

      // Meta-labels popover buttons
      const mlBtn = ev.target.closest('button[data-ml]');
      if (mlBtn) {
        const k = mlBtn.dataset.ml;
        const v = mlBtn.dataset.val;
        metaLabels[k] = k === 'maxPerBlock' ? Number(v) : v;
        saveMetaLabels();
        applyToneState();
        renderLabelsPopover(ax, ay);
        return;
      }

      // Lock / Per-speaker mode toggle inside Rows & Speakers popover
      const syncBtn = ev.target.closest('button[data-sync-set]');
      if (syncBtn) {
        const nextLock = syncBtn.dataset.syncSet === 'true';
        const srcSpk = syncBtn.dataset.syncSrc || primaryTemplateSpeaker(lastEditedSpeaker);
        setSyncSpeakers(nextLock, srcSpk);
        if (nextLock) renderAllSpeakersPopover(ax, ay);
        else if (srcSpk && speakerConfigs[srcSpk]) renderSpeakerConfigPopover(srcSpk, ax, ay);
        else renderAllSpeakersPopover(ax, ay);
        return;
      }

      // Tab switch inside Per-Speaker / All-Speakers Composer
      const tabBtn = ev.target.closest('button[data-tab-spk]');
      if (tabBtn) {
        const target = tabBtn.dataset.tabSpk;
        if (target === '__all__') renderAllSpeakersPopover(ax, ay);
        else if (speakerConfigs[target]) renderSpeakerConfigPopover(target, ax, ay);
        return;
      }

      // All-Speakers overview actions
      const allKindBtn = ev.target.closest('button[data-all-kind]');
      if (allKindBtn) {
        toggleRowForAllSpeakers(allKindBtn.dataset.allKind);
        renderAllSpeakersPopover(ax, ay);
        return;
      }
      const allActBtn = ev.target.closest('button[data-all-act]');
      if (allActBtn) {
        const act = allActBtn.dataset.allAct;
        const spk = allActBtn.dataset.spk;
        if (act === 'vis' && spk && speakerConfigs[spk]) {
          speakerConfigs[spk].visible = !speakerConfigs[spk].visible;
          refreshAllTimelines(true);
        } else if (act === 'float' && spk && speakerConfigs[spk]) {
          const nextP = speakerConfigs[spk].placement === 'float' ? 'dock' : 'float';
          if (syncSpeakers) setAllSpeakersPlacement(nextP);
          else {
            speakerConfigs[spk].placement = nextP;
            speakerConfigs[spk].visible = true;
            refreshAllTimelines(true);
          }
        } else if (act === 'reset-all') {
          syncSpeakers = true;
          localStorage.setItem('ovpub.syncSpeakers', 'true');
          localStorage.removeItem(spkStorageKey());
          loadSpeakerConfigs();
          refreshAllTimelines(true);
        }
        renderAllSpeakersPopover(ax, ay);
        return;
      }

      // Per-speaker / Unified Row Composer actions (free order ↑/↓, combine BG, merge ↑, split ↗, add/remove row)
      const rcBtn = ev.target.closest('button[data-rc]');
      if (rcBtn && !rcBtn.disabled) {
        const act = rcBtn.dataset.rc;
        const spk = rcBtn.dataset.spk;
        const ri = Number(rcBtn.dataset.ri);
        if (act === 'up') moveRowWithinSpeaker(spk, ri, ri - 1);
        else if (act === 'dn') moveRowWithinSpeaker(spk, ri, ri + 1);
        else if (act === 'merge') mergeRowIntoAbove(spk, ri);
        else if (act === 'bg') toggleBgOnRow(spk, ri, rcBtn.dataset.bg);
        else if (act === 'split') splitBgToOwnRow(spk, ri, rcBtn.dataset.bg);
        else if (act === 'add') addRowToSpeaker(spk, rcBtn.dataset.kind);
        else if (act === 'rm') removeRowFromSpeaker(spk, ri);
        if (rcBtn.dataset.stay === 'all' || syncSpeakers) renderAllSpeakersPopover(ax, ay);
        else renderSpeakerConfigPopover(spk, ax, ay);
        return;
      }

      // Per-speaker / Unified config buttons
      const scBtn = ev.target.closest('button[data-sc]');
      if (scBtn) {
        const spk = scBtn.dataset.spk;
        const act = scBtn.dataset.sc;
        const cfg = speakerConfigs[spk];
        if (!cfg) return;
        if (act === 'place') {
          const nextP = scBtn.dataset.val === 'float' ? 'float' : 'dock';
          if (syncSpeakers) setAllSpeakersPlacement(nextP);
          else {
            cfg.placement = nextP;
            refreshAllTimelines(true);
          }
        } else if (act === 'order-up') {
          const i = speakerOrder.indexOf(spk);
          moveSpeakerOrder(i, i - 1);
        } else if (act === 'order-dn') {
          const i = speakerOrder.indexOf(spk);
          moveSpeakerOrder(i, i + 1);
        } else if (act === 'dockAlign') {
          cfg.dockAlign = scBtn.dataset.val;
          syncDisplayFrom(spk);
          refreshAllTimelines(false);
        } else if (act === 'timerPos') {
          cfg.timerPos = scBtn.dataset.val;
          syncDisplayFrom(spk);
          refreshAllTimelines(false);
        } else if (act === 'hide-spk') {
          cfg.visible = false;
          refreshAllTimelines(true);
          closeCfgPopover();
          return;
        } else if (act === 'reset-spk') {
          const idx = speakerOrder.indexOf(spk);
          speakerConfigs[spk] = makeDefaultSpeakerCfg(spk, idx, speakerOrder.length);
          syncDisplayFrom(spk, {syncPlacement: true});
          refreshAllTimelines(true);
        }
        if (scBtn.dataset.stay === 'all' || syncSpeakers) renderAllSpeakersPopover(ax, ay);
        else renderSpeakerConfigPopover(spk, ax, ay);
      }
    });

    pop.addEventListener('toggle', ev => {
      const det = ev.target;
      if (det && det.dataset && det.dataset.moreKey) {
        const mk = det.dataset.moreKey;
        if (det.open) {
          openMoreSections.add(mk);
          openMoreSections.delete(mk + ':closed');
        } else {
          openMoreSections.delete(mk);
          openMoreSections.add(mk + ':closed');
        }
      }
    }, true);

    pop.addEventListener('change', ev => {
      ev.stopPropagation();
      const t = ev.target;
      const ax = Number(pop.dataset.anchorX) || 120;
      const ay = Number(pop.dataset.anchorY) || 120;
      if (t.dataset.scRow) {
        const spk = t.dataset.spk;
        if (t.checked) addRowToSpeaker(spk, t.dataset.scRow);
        else removeRowFromSpeaker(spk, t.dataset.scRow);
        if (t.dataset.stay === 'all' || syncSpeakers) renderAllSpeakersPopover(ax, ay);
        else renderSpeakerConfigPopover(spk, ax, ay);
        return;
      }
      if (t.dataset.scBg) {
        const spk = t.dataset.spk;
        toggleBgOnRow(spk, Number(t.dataset.ri), t.dataset.scBg);
        if (t.dataset.stay === 'all' || syncSpeakers) renderAllSpeakersPopover(ax, ay);
        else renderSpeakerConfigPopover(spk, ax, ay);
        return;
      }
      if (t.dataset.allRow) {
        toggleRowForAllSpeakers(t.dataset.allRow);
        renderAllSpeakersPopover(ax, ay);
        return;
      }
      if (t.dataset.scFlag) {
        const spk = t.dataset.spk;
        const cfg = speakerConfigs[spk];
        if (cfg) {
          cfg[t.dataset.scFlag] = Boolean(t.checked);
          syncDisplayFrom(spk);
          refreshAllTimelines(true);
        }
        return;
      }
      if (t.dataset.scrFlag) {
        scrollCfg[t.dataset.scrFlag] = Boolean(t.checked);
        saveScrollCfg();
        syncAll(false);
        return;
      }
      if (t.dataset.mlFlag) {
        metaLabels[t.dataset.mlFlag] = Boolean(t.checked);
        saveMetaLabels();
        applyToneState();
        return;
      }
      if (t.dataset.mlKind) {
        metaLabels.kinds[t.dataset.mlKind] = Boolean(t.checked);
        saveMetaLabels();
        applyToneState();
      }
    });

    pop.addEventListener('input', ev => {
      ev.stopPropagation();
      const t = ev.target;
      const metaEl = t.parentElement?.querySelector('.ctx-meta');
      if (t.dataset.scrRng) {
        const k = t.dataset.scrRng;
        const raw = Number(t.value);
        if (k === 'jumpAt') {
          scrollCfg.jumpAt = clampNum(raw / 100, 0.55, 0.95, 0.85);
          if (scrollCfg.landAt > scrollCfg.jumpAt - 0.12) scrollCfg.landAt = Math.max(0.05, scrollCfg.jumpAt - 0.15);
          if (metaEl) metaEl.textContent = Math.round(scrollCfg.jumpAt * 100) + '%';
        } else if (k === 'landAt') {
          const hi = scrollCfg.mode === 'smooth' ? 0.80 : Math.min(0.45, scrollCfg.jumpAt - 0.12);
          scrollCfg.landAt = clampNum(raw / 100, 0.05, hi, 0.20);
          if (metaEl) metaEl.textContent = Math.round(scrollCfg.landAt * 100) + '%';
        }
        saveScrollCfg();
        cancelAllPageAnims();
        syncAll(false);
        return;
      }
      if (t.dataset.layRng) {
        const k = t.dataset.layRng;
        const raw = Number(t.value);
        if (k === 'videoScale') {
          stageCfg.videoScale = clampNum(raw / 100, 0.4, 1.0, 1.0);
          saveStageCfg();
          applySplitLayout();
        } else if (k === 'rowsSidePct') {
          stageCfg.rowsSidePct = clampNum(raw, 25, 55, 40);
          if (metaEl) metaEl.textContent = Math.round(stageCfg.rowsSidePct) + '%';
          saveStageCfg();
          applySplitLayout();
        } else if (k === 'rowsWidthPct') {
          stageCfg.rowsWidthPct = clampNum(raw, 40, 100, 75);
          if (metaEl) metaEl.textContent = Math.round(stageCfg.rowsWidthPct) + '%';
          saveStageCfg();
          syncRowsWidth();
          renderLanesWindow(false);
        } else if (k === 'gutterPx') {
          stageCfg.gutterPx = Math.round(clampNum(raw, 120, 380, 220));
          if (metaEl) metaEl.textContent = stageCfg.gutterPx + 'px';
          saveStageCfg();
          applyGutterWidth();
          renderLanesWindow(false);
        }
        return;
      }
      if (t.dataset.scRng) {
        const spk = t.dataset.spk;
        const cfg = speakerConfigs[spk];
        if (!cfg) return;
        const k = t.dataset.scRng;
        const raw = Number(t.value);
        if (k === 'w') {
          cfg.w = clampNum(raw, 18, 100, 48);
          cfg.x = Math.min(cfg.x, 100 - cfg.w);
          if (metaEl) metaEl.textContent = Math.round(cfg.w) + '%';
        } else if (k === 'scale') {
          cfg.scale = clampNum(raw / 100, 0.6, 1.8, 1.0);
          if (metaEl) metaEl.textContent = Math.round(cfg.scale * 100) + '%';
        } else if (k === 'alpha') {
          cfg.alpha = clampNum(raw / 100, 0.45, 0.98, 0.9);
          if (metaEl) metaEl.textContent = Math.round(cfg.alpha * 100) + '%';
        } else if (k === 'dockScale') {
          cfg.dockScale = clampNum(raw / 100, 0.65, 2.0, 1.0);
          if (metaEl) metaEl.textContent = Math.round(cfg.dockScale * 100) + '%';
        } else if (k === 'dockWidth') {
          cfg.dockWidth = clampNum(raw, 35, 100, 100);
          if (metaEl) metaEl.textContent = Math.round(cfg.dockWidth) + '%';
        }
        syncDisplayFrom(spk, {syncFloatWidth: k === 'w'});
        saveSpeakerConfigs();
        renderLanesWindow(true);
        renderAllFloatCards(true);
        if (k === 'dockScale') applySplitLayout();
      }
    });
    pop.addEventListener('contextmenu', ev => ev.preventDefault());
  }

  function wireFloatingCardInteractions() {
    const layer = document.getElementById('stage-float-layer');
    if (!layer) return;

    layer.addEventListener('contextmenu', ev => showStreamMenu(ev));

    layer.addEventListener('click', ev => {
      ev.stopPropagation();
      const actBtn = ev.target.closest('button[data-fc-act]');
      if (actBtn) {
        const spk = actBtn.dataset.spk;
        const act = actBtn.dataset.fcAct;
        const cfg = speakerConfigs[spk];
        if (!cfg) return;
        if (act === 'cfg') {
          const r = actBtn.getBoundingClientRect();
          renderSpeakerConfigPopover(spk, r.left, Math.max(12, r.top - 260));
        } else if (act === 'dock') {
          if (syncSpeakers) setAllSpeakersPlacement('dock');
          else {
            cfg.placement = 'dock';
            refreshAllTimelines(true);
          }
        } else if (act === 'hide') {
          cfg.visible = false;
          refreshAllTimelines(true);
        }
        return;
      }
      const cfgBtn = ev.target.closest('button[data-cfg-spk]');
      if (cfgBtn) {
        const r = cfgBtn.getBoundingClientRect();
        renderSpeakerConfigPopover(cfgBtn.dataset.cfgSpk, r.left, Math.max(12, r.top - 260));
        return;
      }
      closeAllPopovers();
      const pin = ev.target.closest('.ruler-note-pin, .lb-analysis, .lane-pulse');
      if (pin && pin.dataset.t != null) { seekAndPlay(Number(pin.dataset.t)); return; }
      const lw = ev.target.closest('.lane-word[data-v]');
      if (lw) showWordInspector(Number(lw.dataset.v));
      const trk = ev.target.closest('.fc-track, .fc-ruler');
      if (!trk || !model) return;
      const card = trk.closest('.spk-float-card');
      const st = card ? floatRenderState.get(card.dataset.spk) : null;
      if (!st) return;
      const rect = trk.getBoundingClientRect();
      if (rect.width <= 0) return;
      const frac = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
      seekAndPlay(st.winStart + frac * st.winDur);
    });

    // Independent Move & Resize per floating speaker card
    let fDrag = null;
    layer.addEventListener('pointerdown', ev => {
      if (ev.button !== 0 || ev.target.closest('button')) return;
      if (stageCfg.handlesMode === 'hidden') return;
      const rzEl = ev.target.closest('.fc-rz[data-rz]');
      const mvEl = ev.target.closest('[data-move-spk]');
      if (!rzEl && !mvEl) return;
      const spk = rzEl ? rzEl.dataset.spk : mvEl.dataset.moveSpk;
      const cfg = speakerConfigs[spk];
      const card = [...layer.children].find(el => el.dataset && el.dataset.spk === spk) || null;
      if (!cfg || !card) return;
      ev.preventDefault();
      ev.stopPropagation();
      closeAllPopovers();
      const stageRect = layer.getBoundingClientRect();
      if (stageRect.width <= 0 || stageRect.height <= 0) return;
      fDrag = {
        mode: rzEl ? 'rz-' + rzEl.dataset.rz : 'move',
        spk, card, stageRect,
        startX: ev.clientX, startY: ev.clientY,
        origX: cfg.x, origY: cfg.y, origW: cfg.w, origScale: cfg.scale,
      };
      card.classList.add('is-moving');
      document.body.classList.add('is-dragging-layout');
      try { (rzEl || mvEl).setPointerCapture(ev.pointerId); } catch {}
    });

    window.addEventListener('pointermove', ev => {
      if (!fDrag) return;
      const cfg = speakerConfigs[fDrag.spk];
      if (!cfg) return;
      const dxPct = ((ev.clientX - fDrag.startX) / fDrag.stageRect.width) * 100;
      const dyPct = ((ev.clientY - fDrag.startY) / fDrag.stageRect.height) * 100;
      const dyPx = ev.clientY - fDrag.startY;
      const cardHPct = Math.min(85, ((fDrag.card.offsetHeight || 70) / fDrag.stageRect.height) * 100);

      if (fDrag.mode === 'move') {
        cfg.x = clampNum(fDrag.origX + dxPct, 0, Math.max(0, 100 - cfg.w), cfg.x);
        cfg.y = clampNum(fDrag.origY + dyPct, 0, Math.max(0, 100 - cardHPct), cfg.y);
        fDrag.card.style.left = cfg.x.toFixed(2) + '%';
        fDrag.card.style.top = cfg.y.toFixed(2) + '%';
      } else if (fDrag.mode === 'rz-e') {
        cfg.w = clampNum(fDrag.origW + dxPct, 18, 100 - cfg.x, cfg.w);
        fDrag.card.style.width = cfg.w.toFixed(2) + '%';
      } else if (fDrag.mode === 'rz-w') {
        const rightEdge = fDrag.origX + fDrag.origW;
        const nextX = clampNum(fDrag.origX + dxPct, 0, rightEdge - 18, cfg.x);
        cfg.x = nextX;
        cfg.w = clampNum(rightEdge - nextX, 18, 100, cfg.w);
        fDrag.card.style.left = cfg.x.toFixed(2) + '%';
        fDrag.card.style.width = cfg.w.toFixed(2) + '%';
      } else if (fDrag.mode === 'rz-s') {
        cfg.scale = clampNum(fDrag.origScale + dyPx / 120, 0.6, 1.8, cfg.scale);
        fDrag.card.style.setProperty('--fc-scale', cfg.scale.toFixed(3));
        fDrag.card.style.setProperty('--spk-scale', cfg.scale.toFixed(3));
      } else if (fDrag.mode === 'rz-se') {
        cfg.w = clampNum(fDrag.origW + dxPct, 18, 100 - cfg.x, cfg.w);
        cfg.scale = clampNum(fDrag.origScale + dyPx / 120, 0.6, 1.8, cfg.scale);
        fDrag.card.style.width = cfg.w.toFixed(2) + '%';
        fDrag.card.style.setProperty('--fc-scale', cfg.scale.toFixed(3));
        fDrag.card.style.setProperty('--spk-scale', cfg.scale.toFixed(3));
      }
    });

    const finishFloatDrag = () => {
      if (!fDrag) return;
      fDrag.card.classList.remove('is-moving');
      document.body.classList.remove('is-dragging-layout');
      fDrag = null;
      saveSpeakerConfigs();
      renderAllFloatCards(true);
    };
    window.addEventListener('pointerup', finishFloatDrag);
    window.addEventListener('pointercancel', finishFloatDrag);
  }

  function wireStageSplitters() {
    // 1) Fullscreen dock <-> video splitter (supports bottom/top AND left/right)
    const splitter = document.getElementById('stage-splitter');
    const stageDock = document.getElementById('stage-dock');
    if (splitter && stageDock) {
      let spDrag = null;
      splitter.addEventListener('pointerdown', ev => {
        if (ev.button !== 0) return;
        ev.preventDefault();
        const isSide = stageCfg.fsDock === 'left' || stageCfg.fsDock === 'right';
        const r = stageDock.getBoundingClientRect();
        spDrag = {
          isSide,
          startX: ev.clientX, startY: ev.clientY,
          startW: r.width || 420, startH: r.height || 200,
          isTop: stageCfg.fsDock === 'top',
          isLeft: stageCfg.fsDock === 'left',
        };
        splitter.classList.add('is-active');
        document.body.classList.add('is-dragging-layout');
        try { splitter.setPointerCapture(ev.pointerId); } catch {}
      });
      splitter.addEventListener('pointermove', ev => {
        if (!spDrag) return;
        if (spDrag.isSide) {
          const dx = spDrag.isLeft ? (ev.clientX - spDrag.startX) : (spDrag.startX - ev.clientX);
          const nextW = clampNum(spDrag.startW + dx, 260, Math.round(window.innerWidth * 0.58), 420);
          stageCfg.fsDockH = Math.round(nextW);
          stageDock.style.width = stageCfg.fsDockH + 'px';
        } else {
          const dy = spDrag.isTop ? (ev.clientY - spDrag.startY) : (spDrag.startY - ev.clientY);
          const nextH = clampNum(spDrag.startH + dy, 84, Math.round(window.innerHeight * 0.65), 220);
          stageCfg.fsDockH = Math.round(nextH);
          stageDock.style.height = stageCfg.fsDockH + 'px';
        }
        fitVideoBox();
      });
      const done = () => {
        if (!spDrag) return;
        spDrag = null;
        splitter.classList.remove('is-active');
        document.body.classList.remove('is-dragging-layout');
        saveStageCfg();
        fitVideoBox();
        renderLanesWindow(true);
      };
      splitter.addEventListener('pointerup', done);
      splitter.addEventListener('pointercancel', done);
    }

    // 2) Windowed theater stage bottom edge resizer
    const winRz = document.getElementById('stage-win-resize');
    const pw = document.getElementById('player-wrap');
    if (winRz && pw) {
      let wDrag = null;
      winRz.addEventListener('pointerdown', ev => {
        if (ev.button !== 0 || isPlayerFullscreen() || stageCfg.handlesMode === 'hidden') return;
        ev.preventDefault();
        wDrag = {startY: ev.clientY, startH: pw.getBoundingClientRect().height || 400};
        document.body.classList.add('is-dragging-layout');
        try { winRz.setPointerCapture(ev.pointerId); } catch {}
      });
      winRz.addEventListener('pointermove', ev => {
        if (!wDrag) return;
        const nextH = clampNum(wDrag.startH + (ev.clientY - wDrag.startY), 180, Math.round(window.innerHeight * 0.88), 420);
        stageCfg.winStageH = Math.round(nextH);
        stageCfg.videoScale = 1.0;
        pw.style.height = stageCfg.winStageH + 'px';
        if (splitView && stageCfg.rowsSide === 'below' && window.innerWidth >= 1040) {
          const panel = document.getElementById('transcript-panel');
          if (panel) panel.style.height = stageCfg.winStageH + 'px';
        }
        fitVideoBox();
      });
      const done = () => {
        if (!wDrag) return;
        wDrag = null;
        document.body.classList.remove('is-dragging-layout');
        saveStageCfg();
        fitVideoBox();
        renderLanesWindow(true);
        renderAllFloatCards(true);
      };
      winRz.addEventListener('pointerup', done);
      winRz.addEventListener('pointercancel', done);
    }

    // 3) Draggable speaker-name column width resizer (#gutter-rz)
    const gutterRz = document.getElementById('gutter-rz');
    const lanesStage = document.getElementById('lanes-stage');
    if (gutterRz && lanesStage) {
      let gDrag = null;
      gutterRz.addEventListener('pointerdown', ev => {
        if (ev.button !== 0 || stageCfg.handlesMode === 'hidden') return;
        ev.preventDefault();
        ev.stopPropagation();
        const gEl = document.getElementById('lanes-gutter');
        const curW = gEl ? Math.round(gEl.getBoundingClientRect().width) : 220;
        gDrag = {startX: ev.clientX, startW: curW || 220};
        gutterRz.classList.add('is-active');
        document.body.classList.add('is-dragging-layout');
        try { gutterRz.setPointerCapture(ev.pointerId); } catch {}
      });
      gutterRz.addEventListener('pointermove', ev => {
        if (!gDrag) return;
        stageCfg.gutterPx = Math.round(clampNum(gDrag.startW + (ev.clientX - gDrag.startX), 120, 380, 220));
        applyGutterWidth();
      });
      const doneG = () => {
        if (!gDrag) return;
        gDrag = null;
        gutterRz.classList.remove('is-active');
        document.body.classList.remove('is-dragging-layout');
        saveStageCfg();
        renderLanesWindow(true);
      };
      gutterRz.addEventListener('pointerup', doneG);
      gutterRz.addEventListener('pointercancel', doneG);
    }
  }

  async function init() {
    const res = await fetch('transcript.json');
    if (!res.ok) throw new Error('Could not load transcript.json');
    doc = expandCompact(await res.json());
    isCjk = doc.language === 'ja' || doc.language === 'zh';
    hasStudy = Boolean(isCjk || (doc.vocab && doc.vocab.length) || doc.segments.some(s => s.en || s.std || s.tokens.length));
    vocabById = new Map((doc.vocab || []).map(v => [v.id, v]));
    loadKnownVocab();
    model = buildOverlapModel(doc);
    lanesWinStart = model.clipStart || 0;

    const annUrl = document.querySelector('main')?.dataset.annotations || '';
    if (annUrl) {
      try {
        const annRes = await fetch(annUrl);
        if (annRes.ok) {
          const annDoc = await annRes.json();
          if (Array.isArray(annDoc.categories) && annDoc.categories.length) {
            categories = annDoc.categories;
            catMap = new Map(categories.map(c => [c.id, c]));
          }
          if (Array.isArray(annDoc.items)) {
            seedAnnotations = annDoc.items.map((it, idx) => ({
              id: String(it.id || ('s' + (idx + 1))),
              t: Number(it.t) || 0,
              end: Number(it.end) || 0,
              cat: String(it.cat || 'other'),
              title: String(it.title || ''),
              note: String(it.note || ''),
              quote: String(it.quote || ''),
            }));
          }
        }
      } catch {}
    }

    const prosodyUrl = document.querySelector('main')?.dataset.prosody || '';
    if (prosodyUrl) {
      try {
        const prRes = await fetch(prosodyUrl);
        if (prRes.ok) {
          const prDoc = await prRes.json();
          if (prDoc && Array.isArray(prDoc.segments) && prDoc.segments.length) {
            hasProsody = true;
            prosodyDt = Number(prDoc.dt) || 0.06;
            prosodySpeakers = prDoc.speakers && typeof prDoc.speakers === 'object' ? prDoc.speakers : {};
            prosodyByIndex = new Map(prDoc.segments.map(s => [Number(s.i), s]));
          }
        }
      } catch {}
    }

    loadAnnState();
    buildStreamRegistry();
    loadSpeakerConfigs();
    applyHandlesMode();
    applyTimerPosClasses();

    document.title = doc.title;
    document.getElementById('vid-title').textContent = doc.title;
    const ytLink = document.getElementById('yt-orig-link');
    ytLink.href = 'https://www.youtube.com/watch?v=' + encodeURIComponent(doc.video_id);

    if (doc.chapters.length) {
      const c0 = model.clipStart || 0;
      const c1 = model.clipEnd || model.duration;
      const chs = c0 > 0 || (doc.clip_end != null)
        ? doc.chapters.filter(c => c.e > c0 && c.s < c1)
        : doc.chapters;
      if (chs.length) {
        const chEl = document.getElementById('chapters');
        chEl.hidden = false;
        chEl.innerHTML = chs.map(c =>
          '<button type="button" data-t="' + c.s + '">' + clock(c.s) + ' ' + html(c.t) + '</button>'
        ).join('');
        chEl.addEventListener('click', ev => {
          const b = ev.target.closest('button[data-t]');
          if (b) seekAndPlay(Number(b.dataset.t));
        });
      }
    }

    const filterSel = document.getElementById('transcript-filter');
    filterSel.innerHTML = '<option value="all">all</option>'
      + '<option value="overlaps">overlaps (' + model.overlapSpans.length + ')</option>'
      + model.speakers.map(s => '<option value="spk:' + html(s) + '">' + html(spkDisplay(s)) + ' (' + model.speakerCounts.get(s) + ')</option>').join('');

    const winSel = document.getElementById('lanes-window');
    if (hasStudy && !localStorage.getItem('ovpub.window')) lanesWindow = isCjk ? 10 : 12;
    if (![...winSel.options].some(o => Number(o.value) === lanesWindow)) lanesWindow = isCjk ? 10 : 20;
    winSel.value = String(lanesWindow);
    document.getElementById('toggle-autoscroll').setAttribute('aria-pressed', String(autoScroll));

    if (hasStudy) {
      const fBtn = document.getElementById('toggle-furigana');
      if (fBtn) fBtn.hidden = !isCjk;
      const stdBtn = document.getElementById('toggle-std');
      const gBtn = document.getElementById('toggle-gloss');
      const eBtn = document.getElementById('toggle-english');
      if (stdBtn) {
        stdBtn.hidden = !STREAM_MAP.has('es-std');
        if (STREAM_MAP.has('es-std')) stdBtn.textContent = STREAM_MAP.get('es-std').short;
      }
      if (gBtn) gBtn.hidden = !STREAM_MAP.has('literal');
      if (eBtn) eBtn.hidden = !STREAM_MAP.has('en');
      syncStudyToolbarButtons();
      const vDiffSel = document.getElementById('vocab-diff');
      if (vDiffSel) {
        if (doc.language === 'es' && doc.dialect === 'ar') {
          vDiffSel.innerHTML =
            '<option value="b2+">Argentinian slang · Politics · Intermediate+ (hide basic)</option>'
            + '<option value="c1+">Argentinian slang · Politics · Advanced only</option>'
            + '<option value="ar">Argentinian idioms &amp; slang</option>'
            + '<option value="econ">Politics &amp; economics terms</option>'
            + '<option value="all">All words (including basic)</option>';
          const saved = localStorage.getItem('ovpub.vocabDiff.' + doc.language);
          vocabDiff = saved && [...vDiffSel.options].some(o => o.value === saved) ? saved : 'b2+';
        } else if (!isCjk && doc.language && doc.language !== 'en') {
          vDiffSel.innerHTML =
            '<option value="b2+">Slang · Domain terms · Intermediate+ (hide basic)</option>'
            + '<option value="c1+">Slang · Domain terms · Advanced only</option>'
            + '<option value="slang">Idioms &amp; slang</option>'
            + '<option value="mtg">Game / domain terms</option>'
            + '<option value="all">All words (including basic)</option>';
          const saved = localStorage.getItem('ovpub.vocabDiff.' + doc.language);
          vocabDiff = saved && [...vDiffSel.options].some(o => o.value === saved) ? saved : 'b2+';
        }
        vDiffSel.value = vocabDiff;
      }
      if (isCjk) applyFuriganaState();
    }

    showAnnotations = seedAnnotations.length > 0
      && localStorage.getItem('ovpub.annotations.' + doc.video_id) === 'true';

    setupYouTube(doc.video_id);
    paintTranscript();
    applyToneState();
    syncFloatButton();
    syncLockButton();
    syncScrollButton();
    applyMinimapState();
    applyBadgesState();
    applyAnnotationsState();
    applySplitLayout();
    if (hasStudy) paintVocab();

    wirePopoverInteractions();
    wireFloatingCardInteractions();
    wireStageSplitters();

    // Fullscreen corner HUD buttons (when dock is hidden)
    const hudLayout = document.getElementById('hud-layout-btn');
    if (hudLayout) {
      hudLayout.onclick = ev => {
        ev.stopPropagation();
        const r = hudLayout.getBoundingClientRect();
        renderLayoutPopover(r.left - 220, r.bottom + 6);
      };
    }
    const hudExit = document.getElementById('hud-exit-fs');
    if (hudExit) hudExit.onclick = togglePlayerFullscreen;

    const fsBtn = document.getElementById('toggle-fullscreen');
    if (fsBtn) fsBtn.onclick = togglePlayerFullscreen;
    document.addEventListener('fullscreenchange', onFullscreenChange);
    document.addEventListener('webkitfullscreenchange', onFullscreenChange);
    syncFullscreenButtons();

    // Docked per-speaker deck reordering + independent height resizing + ⚙ button
    const lanesStage = document.getElementById('lanes-stage');
    if (lanesStage) {
      lanesStage.addEventListener('contextmenu', ev => showStreamMenu(ev));

      // Per-speaker height resize handle in dock
      let deckRz = null;
      lanesStage.addEventListener('pointerdown', ev => {
        if (ev.button !== 0 || stageCfg.handlesMode === 'hidden') return;
        const rz = ev.target.closest('.spk-deck-resizer[data-resize-spk]');
        if (!rz) return;
        const spk = rz.dataset.resizeSpk;
        const sc = speakerConfigs[spk];
        if (!sc) return;
        ev.preventDefault();
        ev.stopPropagation();
        deckRz = {spk, startY: ev.clientY, origScale: sc.dockScale, deckEl: rz.closest('.spk-deck')};
        document.body.classList.add('is-dragging-layout');
        try { rz.setPointerCapture(ev.pointerId); } catch {}
      });
      window.addEventListener('pointermove', ev => {
        if (!deckRz) return;
        const sc = speakerConfigs[deckRz.spk];
        if (!sc) return;
        sc.dockScale = clampNum(deckRz.origScale + (ev.clientY - deckRz.startY) / 110, 0.65, 2.0, sc.dockScale);
        if (deckRz.deckEl) deckRz.deckEl.style.setProperty('--spk-scale', sc.dockScale.toFixed(2));
      });
      const finishDeckRz = () => {
        if (!deckRz) return;
        deckRz = null;
        document.body.classList.remove('is-dragging-layout');
        saveSpeakerConfigs();
        renderLanesWindow(true);
        applySplitLayout();
      };
      window.addEventListener('pointerup', finishDeckRz);
      window.addEventListener('pointercancel', finishDeckRz);

      // Drag row label vertically: within same speaker reorders rows freely; across speakers reorders speaker decks
      let rd = null;
      lanesStage.addEventListener('pointerdown', ev => {
        if (ev.button !== 0 || ev.target.closest('button')) return;
        const lbl = ev.target.closest('.lane-label');
        if (!lbl) return;
        const rowEl = lbl.closest('.lane-row');
        const deckEl = lbl.closest('.spk-deck');
        if (!deckEl || !rowEl) return;
        const spk = deckEl.dataset.spk;
        const fromIdx = speakerOrder.indexOf(spk);
        const fromRowIdx = Number(rowEl.dataset.rowIdx);
        if (fromIdx < 0) return;
        ev.stopPropagation();
        rd = {
          spk, fromIdx, fromRowIdx, mode: 'deck',
          targetSpk: spk, targetRowIdx: fromRowIdx, placeAfter: false,
          startY: ev.clientY, moved: false,
          deckEl, rowEl, canDrag: stageCfg.handlesMode !== 'hidden',
        };
        try { lbl.setPointerCapture(ev.pointerId); } catch {}
      });
      lanesStage.addEventListener('pointermove', ev => {
        if (!rd || !rd.canDrag) return;
        if (!rd.moved && Math.abs(ev.clientY - rd.startY) >= 6) {
          rd.moved = true;
          closeAllPopovers();
        }
        if (!rd.moved) return;
        lanesStage.querySelectorAll('.is-dragging, .drag-over-top, .drag-over-bot, .is-row-dragging, .row-over-top, .row-over-bot')
          .forEach(el => el.classList.remove('is-dragging', 'drag-over-top', 'drag-over-bot', 'is-row-dragging', 'row-over-top', 'row-over-bot'));

        const deckRect = rd.deckEl.getBoundingClientRect();
        const rowEls = [...rd.deckEl.querySelectorAll('.lane-row')];
        if (rowEls.length > 1 && ev.clientY >= deckRect.top - 4 && ev.clientY <= deckRect.bottom + 4) {
          rd.mode = 'row';
          rd.rowEl.classList.add('is-row-dragging');
          let overRow = rowEls[0];
          let placeAfter = false;
          for (const el of rowEls) {
            const r = el.getBoundingClientRect();
            if (ev.clientY < r.top + r.height / 2) { overRow = el; placeAfter = false; break; }
            overRow = el;
            placeAfter = true;
          }
          if (overRow) {
            rd.targetRowIdx = Number(overRow.dataset.rowIdx);
            rd.placeAfter = placeAfter;
            if (rd.targetRowIdx !== rd.fromRowIdx) {
              overRow.classList.add(placeAfter ? 'row-over-bot' : 'row-over-top');
            }
          }
          return;
        }
        rd.mode = 'deck';
        rd.deckEl.classList.add('is-dragging');
        const decks = [...lanesStage.querySelectorAll('.spk-deck')];
        let overEl = decks[0];
        let placeAfter = false;
        for (const el of decks) {
          const r = el.getBoundingClientRect();
          if (ev.clientY < r.top + r.height / 2) { overEl = el; placeAfter = false; break; }
          overEl = el;
          placeAfter = true;
        }
        if (overEl) {
          rd.targetSpk = overEl.dataset.spk;
          rd.placeAfter = placeAfter;
          if (rd.targetSpk !== rd.spk) {
            overEl.classList.add(placeAfter ? 'drag-over-bot' : 'drag-over-top');
          }
        }
      });
      const finishDeckReorder = ev => {
        if (!rd) return;
        const d = rd;
        rd = null;
        lanesStage.querySelectorAll('.is-dragging, .drag-over-top, .drag-over-bot, .is-row-dragging, .row-over-top, .row-over-bot')
          .forEach(el => el.classList.remove('is-dragging', 'drag-over-top', 'drag-over-bot', 'is-row-dragging', 'row-over-top', 'row-over-bot'));
        if (d.moved && d.mode === 'row' && Number.isInteger(d.targetRowIdx) && d.targetRowIdx !== d.fromRowIdx) {
          const ins = d.placeAfter ? d.targetRowIdx + 1 : d.targetRowIdx;
          const toIdx = ins > d.fromRowIdx ? ins - 1 : ins;
          moveRowWithinSpeaker(d.spk, d.fromRowIdx, toIdx);
        } else if (d.moved && d.mode === 'deck' && d.targetSpk && d.targetSpk !== d.spk) {
          const targetIdx = speakerOrder.indexOf(d.targetSpk);
          const ins = d.placeAfter ? targetIdx + 1 : targetIdx;
          const toIdx = ins > d.fromIdx ? ins - 1 : ins;
          moveSpeakerOrder(d.fromIdx, toIdx);
        } else if (ev && ev.type === 'pointerup') {
          const val = 'spk:' + d.spk;
          filterSel.value = filterSel.value === val ? 'all' : val;
          paintTranscript();
        }
      };
      lanesStage.addEventListener('pointerup', finishDeckReorder);
      lanesStage.addEventListener('pointercancel', () => finishDeckReorder(null));

      // Per-speaker ⚙ gear click inside docked deck + gutter clock click
      lanesStage.addEventListener('click', ev => {
        const cfgBtn = ev.target.closest('button[data-cfg-spk]');
        if (cfgBtn) {
          ev.stopPropagation();
          const r = cfgBtn.getBoundingClientRect();
          renderSpeakerConfigPopover(cfgBtn.dataset.cfgSpk, r.right + 6, Math.max(12, r.top - 220));
          return;
        }
        if (ev.target.closest('#lanes-gutter')) {
          ev.stopPropagation();
          document.getElementById('copy-link-btn')?.click();
        }
      });

      // Timeline seek, pan, and hover
      lanesStage.addEventListener('mouseover', ev => {
        const blk = ev.target.closest('.lane-block[data-index]');
        if (!blk) { setHover(null); return; }
        const idx = Number(blk.dataset.index);
        const info = model.infoByIndex.get(idx);
        if (info && info.partners.length) setHover([idx, ...info.partners.map(p => p.other.index)]);
        else setHover([idx]);
      });
      lanesStage.addEventListener('mouseleave', () => setHover(null));

      let drag = null;
      lanesStage.addEventListener('pointerdown', ev => {
        if (ev.button !== 0) return;
        const pin = ev.target.closest('.ruler-note-pin, .lb-analysis, .lane-pulse');
        if (pin && pin.dataset.t != null) { seekAndPlay(Number(pin.dataset.t)); return; }
        const trk = ev.target.closest('.lane-track, .lanes-ruler');
        if (!trk) return;
        const lw = ev.target.closest('.lane-word[data-v]');
        const vid = lw ? Number(lw.dataset.v) : null;
        drag = {startX: ev.clientX, startWin: lanesWinStart, rect: trk.getBoundingClientRect(), moved: false, vid};
        try { lanesStage.setPointerCapture(ev.pointerId); } catch {}
      });
      lanesStage.addEventListener('pointermove', ev => {
        if (!drag) return;
        const dx = ev.clientX - drag.startX;
        if (!drag.moved && Math.abs(dx) >= 5) {
          drag.moved = true;
          cancelAllPageAnims();
          lanesFollow = false;
          document.getElementById('lanes-follow').setAttribute('aria-pressed', 'false');
        }
        if (drag.moved && drag.rect.width > 0) {
          lanesWinStart = clampWinStart(drag.startWin - (dx / drag.rect.width) * lanesWindow, lanesWindow);
          renderLanesWindow(false);
        }
      });
      lanesStage.addEventListener('pointerup', ev => {
        if (!drag) return;
        const wasDrag = drag.moved, rect = drag.rect, vid = drag.vid;
        drag = null;
        if (!wasDrag && rect.width > 0) {
          if (vid != null && vid >= 0) showWordInspector(vid);
          const frac = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
          seekAndPlay(lanesWinStart + frac * lanesWindow);
        }
      });
      lanesStage.addEventListener('pointercancel', () => { drag = null; });
      lanesStage.addEventListener('wheel', ev => {
        if (Math.abs(ev.deltaX) > Math.abs(ev.deltaY) || ev.shiftKey) {
          ev.preventDefault();
          const delta = Math.abs(ev.deltaX) > Math.abs(ev.deltaY) ? ev.deltaX : ev.deltaY;
          cancelAllPageAnims();
          lanesFollow = false;
          document.getElementById('lanes-follow').setAttribute('aria-pressed', 'false');
          lanesWinStart = clampWinStart(lanesWinStart + (delta / 300) * lanesWindow * 0.4, lanesWindow);
          renderLanesWindow(false);
        }
      }, {passive: false});
    }

    // Right-click row/speaker context menu actions
    const ctxMenu = document.getElementById('stream-ctx-menu');
    if (ctxMenu) {
      wirePopoverDragging(ctxMenu, (nx, ny) => {
        if (ctxMenuState) { ctxMenuState.x = nx; ctxMenuState.y = ny; }
      });
      ctxMenu.addEventListener('change', ev => {
        ev.stopPropagation();
        if (!ctxMenuState) return;
        const t = ev.target;
        const x = ctxMenuState.x;
        const y = ctxMenuState.y;
        if (t.dataset.ctxRow) {
          const spk = t.dataset.spk;
          if (t.checked) addRowToSpeaker(spk, t.dataset.ctxRow);
          else removeRowFromSpeaker(spk, t.dataset.ctxRow);
          renderStreamMenu(x, y);
          return;
        }
        if (t.dataset.ctxAllRow) {
          toggleRowForAllSpeakers(t.dataset.ctxAllRow);
          renderStreamMenu(x, y);
          return;
        }
        if (t.dataset.ctxBg) {
          toggleBgOnRow(t.dataset.spk, Number(t.dataset.ri), t.dataset.ctxBg);
          renderStreamMenu(x, y);
        }
      });
      ctxMenu.addEventListener('click', ev => {
        ev.stopPropagation();
        const btn = ev.target.closest('button[data-act]');
        if (!btn || btn.disabled || !ctxMenuState) return;
        const act = btn.dataset.act;
        const spk = btn.dataset.spk;
        const ri = Number(btn.dataset.ri);
        const x = ctxMenuState.x;
        const y = ctxMenuState.y;
        if (act === 'close-menu') { closeStreamMenu(); return; }
        if (act === 'toggle-sync') {
          setSyncSpeakers(!syncSpeakers, spk || ctxMenuState.hitSpk);
          renderStreamMenu(x, y);
          return;
        }
        if (act === 'hide-spk' && spk && speakerConfigs[spk]) {
          speakerConfigs[spk].visible = false;
          refreshAllTimelines(true);
          closeStreamMenu();
          return;
        }
        if (act === 'open-spk-cfg' && spk) { renderSpeakerConfigPopover(spk, x, y); return; }
        if (act === 'open-all') { renderAllSpeakersPopover(x, y); return; }
        if (act === 'open-scroll') { renderScrollPopover(x, y); return; }
        if (act === 'open-layout') { renderLayoutPopover(x, y); return; }
        if (act === 'open-labels') { renderLabelsPopover(x, y); return; }
        if (act === 'row-up' && spk) {
          moveRowWithinSpeaker(spk, ri, ri - 1);
          renderStreamMenu(x, y);
          return;
        }
        if (act === 'row-dn' && spk) {
          moveRowWithinSpeaker(spk, ri, ri + 1);
          renderStreamMenu(x, y);
          return;
        }
        if (act === 'toggle-spk-float' && spk && speakerConfigs[spk]) {
          const nextP = speakerConfigs[spk].placement === 'float' ? 'dock' : 'float';
          if (syncSpeakers) setAllSpeakersPlacement(nextP);
          else {
            speakerConfigs[spk].placement = nextP;
            speakerConfigs[spk].visible = true;
            refreshAllTimelines(true);
          }
          renderStreamMenu(x, y);
        }
      });
      ctxMenu.addEventListener('contextmenu', ev => ev.preventDefault());
    }

    document.addEventListener('click', () => {
      if (performance.now() < suppressDocClickUntil) return;
      closeAllPopovers();
    });
    document.addEventListener('keydown', ev => {
      if (ev.key === 'Escape') { closeAllPopovers(); return; }
      if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
      const tag = ev.target && ev.target.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (ev.target && ev.target.isContentEditable)) return;
      if (ev.key === 'f' || ev.key === 'F') {
        ev.preventDefault();
        togglePlayerFullscreen();
      } else if (ev.key === 'o' || ev.key === 'O') {
        ev.preventDefault();
        setAllSpeakersPlacement(anyFloatingSpeakers() ? 'dock' : 'float');
      } else if ((ev.key === 't' || ev.key === 'T') && hasProsody) {
        ev.preventDefault();
        showTone = !showTone;
        localStorage.setItem('ovpub.tone', String(showTone));
        applyToneState();
      } else if (ev.key === 'l' || ev.key === 'L') {
        ev.preventDefault();
        const order = ['hover', 'show', 'hidden'];
        stageCfg.handlesMode = order[(order.indexOf(stageCfg.handlesMode) + 1) % order.length];
        saveStageCfg();
        applyHandlesMode();
      } else if (ev.key === '[') {
        ev.preventDefault();
        stepPlaybackSpeed(-1);
      } else if (ev.key === ']') {
        ev.preventDefault();
        stepPlaybackSpeed(1);
      } else if (ev.key === '\\') {
        ev.preventDefault();
        setPlaybackSpeed(1.0, true);
      }
    });

    for (const [dId, vId, uId] of [['speed-down', 'speed-val', 'speed-up'], ['hud-speed-down', 'hud-speed-val', 'hud-speed-up']]) {
      const d = document.getElementById(dId);
      const v = document.getElementById(vId);
      const u = document.getElementById(uId);
      if (d) d.onclick = () => stepPlaybackSpeed(-1);
      if (v) v.onclick = () => setPlaybackSpeed(1.0, true);
      if (u) u.onclick = () => stepPlaybackSpeed(1);
    }
    syncSpeedUi();

    const lanesStatusEl = document.getElementById('lanes-status');
    if (lanesStatusEl) {
      lanesStatusEl.addEventListener('click', ev => {
        const btn = ev.target.closest('button[data-try-win]');
        if (!btn) return;
        const nextW = Number(btn.dataset.tryWin) || 8;
        lanesWindow = nextW;
        winSel.value = String(nextW);
        localStorage.setItem('ovpub.window', String(nextW));
        cancelAllPageAnims();
        lanesWinStart = clampWinStart(currentTime() - lanesWindow * scrollCfg.landAt, lanesWindow);
        renderLanesWindow(true);
        renderAllFloatCards(true);
      });
    }

    // Toolbar controls
    document.getElementById('transcript-search').addEventListener('input', paintTranscript);
    filterSel.addEventListener('change', paintTranscript);
    winSel.addEventListener('change', () => {
      lanesWindow = Number(winSel.value) || 20;
      localStorage.setItem('ovpub.window', String(lanesWindow));
      cancelAllPageAnims();
      lanesWinStart = clampWinStart(currentTime() - lanesWindow * scrollCfg.landAt, lanesWindow);
      renderLanesWindow(true);
      renderAllFloatCards(true);
    });
    document.getElementById('lanes-follow').onclick = () => {
      lanesFollow = !lanesFollow;
      document.getElementById('lanes-follow').setAttribute('aria-pressed', String(lanesFollow));
      cancelAllPageAnims();
      updateLanesPlayhead(currentTime());
    };
    const scrollMenuBtn = document.getElementById('open-scroll-menu');
    if (scrollMenuBtn) {
      scrollMenuBtn.onclick = ev => {
        ev.stopPropagation();
        if (openPopoverKind === 'scroll') { closeCfgPopover(); return; }
        const r = scrollMenuBtn.getBoundingClientRect();
        renderScrollPopover(r.left, Math.max(12, r.top - 360));
      };
    }
    document.getElementById('prev-overlap').onclick = () => jumpOverlap(-1);
    document.getElementById('next-overlap').onclick = () => jumpOverlap(1);

    const furiBtn = document.getElementById('toggle-furigana');
    if (furiBtn) {
      furiBtn.onclick = () => {
        showFurigana = !showFurigana;
        localStorage.setItem('ovpub.furigana', String(showFurigana));
        if (hasStudy && model) {
          const from = showFurigana ? 'ja' : 'ja-furi';
          const to = showFurigana ? 'ja-furi' : 'ja';
          for (const s of speakerOrder) {
            const cfg = speakerConfigs[s];
            if (!cfg) continue;
            const seen = new Set();
            const next = [];
            for (const r of cfg.rows) {
              const nk = r.kind === from ? to : r.kind;
              if (!seen.has(nk)) { seen.add(nk); next.push({kind: nk, bg: [...r.bg]}); }
            }
            cfg.rows = next;
          }
          saveSpeakerConfigs();
        }
        applyFuriganaState();
      };
    }
    const stdBtn = document.getElementById('toggle-std');
    if (stdBtn) stdBtn.onclick = () => { if (hasStudy && model) toggleRowForAllSpeakers('es-std'); };
    const glossBtn = document.getElementById('toggle-gloss');
    if (glossBtn) glossBtn.onclick = () => { if (hasStudy && model) toggleRowForAllSpeakers('literal'); };
    const engBtn = document.getElementById('toggle-english');
    if (engBtn) engBtn.onclick = () => { if (hasStudy && model) toggleRowForAllSpeakers('en'); };

    const rowsMenuBtn = document.getElementById('open-rows-menu');
    if (rowsMenuBtn) {
      rowsMenuBtn.onclick = ev => {
        ev.stopPropagation();
        if (openPopoverKind.startsWith('speaker:') || openPopoverKind === 'all-speakers') {
          closeCfgPopover();
          return;
        }
        const r = rowsMenuBtn.getBoundingClientRect();
        if (syncSpeakers && speakerOrder.length > 1) {
          renderAllSpeakersPopover(r.left, Math.max(12, r.top - 440));
          return;
        }
        const firstSpk = speakerOrder.find(s => speakerConfigs[s]?.visible) || speakerOrder[0];
        if (firstSpk) renderSpeakerConfigPopover(firstSpk, r.left, Math.max(12, r.top - 420));
        else renderAllSpeakersPopover(r.left, Math.max(12, r.top - 360));
      };
    }
    const syncLockBtn = document.getElementById('toggle-sync-speakers');
    if (syncLockBtn) {
      syncLockBtn.onclick = ev => {
        ev.stopPropagation();
        setSyncSpeakers(!syncSpeakers, primaryTemplateSpeaker(lastEditedSpeaker));
        if (openPopoverKind.startsWith('speaker:') || openPopoverKind === 'all-speakers') {
          const pop = document.getElementById('cfg-popover');
          const ax = Number(pop?.dataset?.anchorX) || 120;
          const ay = Number(pop?.dataset?.anchorY) || 120;
          if (syncSpeakers) renderAllSpeakersPopover(ax, ay);
          else {
            const targetSpk = primaryTemplateSpeaker(lastEditedSpeaker);
            if (targetSpk) renderSpeakerConfigPopover(targetSpk, ax, ay);
          }
        } else if (ctxMenuState) {
          renderStreamMenu(ctxMenuState.x, ctxMenuState.y);
        }
      };
    }
    const layoutBtn = document.getElementById('open-layout-menu');
    if (layoutBtn) {
      layoutBtn.onclick = ev => {
        ev.stopPropagation();
        if (openPopoverKind === 'layout') { closeCfgPopover(); return; }
        const r = layoutBtn.getBoundingClientRect();
        renderLayoutPopover(r.left, Math.max(12, r.top - 390));
      };
    }
    const labelsBtn = document.getElementById('open-labels-menu');
    if (labelsBtn) {
      labelsBtn.onclick = ev => {
        ev.stopPropagation();
        if (openPopoverKind === 'labels') { closeCfgPopover(); return; }
        const r = labelsBtn.getBoundingClientRect();
        renderLabelsPopover(r.left, Math.max(12, r.top - 380));
      };
    }
    const toneBtn = document.getElementById('toggle-tone');
    if (toneBtn) {
      toneBtn.onclick = () => {
        showTone = !showTone;
        localStorage.setItem('ovpub.tone', String(showTone));
        applyToneState();
      };
    }
    document.getElementById('toggle-overlay').onclick = () => {
      setAllSpeakersPlacement(anyFloatingSpeakers() ? 'dock' : 'float');
    };
    document.getElementById('toggle-minimap').onclick = () => {
      showMinimap = !showMinimap;
      localStorage.setItem('ovpub.minimap', String(showMinimap));
      applyMinimapState();
    };
    document.getElementById('toggle-badges').onclick = () => {
      showBadges = !showBadges;
      localStorage.setItem('ovpub.badges', String(showBadges));
      applyBadgesState();
    };
    const annBtn = document.getElementById('toggle-annotations');
    if (annBtn) {
      annBtn.onclick = () => {
        showAnnotations = !showAnnotations;
        localStorage.setItem('ovpub.annotations.' + doc.video_id, String(showAnnotations));
        applyAnnotationsState();
      };
    }
    document.getElementById('toggle-split-view').onclick = () => {
      splitView = !splitView;
      localStorage.setItem('ovpub.split', String(splitView));
      applySplitLayout();
    };
    document.getElementById('toggle-autoscroll').onclick = () => {
      autoScroll = !autoScroll;
      localStorage.setItem('ovpub.autoScroll', String(autoScroll));
      document.getElementById('toggle-autoscroll').setAttribute('aria-pressed', String(autoScroll));
    };
    document.getElementById('copy-link-btn').onclick = async () => {
      const t = Math.floor(currentTime());
      const url = location.origin + location.pathname + '#t=' + t;
      history.replaceState(null, '', '#t=' + t);
      try { await navigator.clipboard.writeText(url); } catch {}
      const btn = document.getElementById('copy-link-btn');
      btn.textContent = 'Copied ' + clock(t);
      setTimeout(() => { btn.textContent = 'Copy link @ time'; }, 1400);
    };

    const wiEl = document.getElementById('word-inspector');
    if (wiEl) {
      wiEl.addEventListener('click', ev => {
        if (ev.target.closest('.wi-close')) { showWordInspector(null); return; }
        const kb = ev.target.closest('.wi-known');
        if (kb) {
          const v = vocabById.get(Number(kb.dataset.vid));
          if (v) {
            const k = vocabKey(v);
            if (knownVocab.has(k)) knownVocab.delete(k); else knownVocab.add(k);
            saveKnownVocab();
            showWordInspector(v.id);
            paintVocab();
          }
        }
      });
    }
    const vDiffEl = document.getElementById('vocab-diff');
    if (vDiffEl) {
      vDiffEl.addEventListener('change', () => {
        const useCefr = Boolean(doc && !isCjk && doc.language && doc.language !== 'en');
        vocabDiff = vDiffEl.value || (useCefr ? 'b2+' : 'n3+');
        localStorage.setItem(useCefr ? ('ovpub.vocabDiff.' + doc.language) : 'ovpub.vocabDiff', vocabDiff);
        paintVocab();
      });
    }
    const vSearchEl = document.getElementById('vocab-search');
    if (vSearchEl) vSearchEl.addEventListener('input', paintVocab);
    const vSortEl = document.getElementById('vocab-sort');
    if (vSortEl) vSortEl.addEventListener('change', () => { vocabSort = vSortEl.value || 'first'; paintVocab(); });
    const vHideBtn = document.getElementById('vocab-hide-known');
    if (vHideBtn) {
      vHideBtn.onclick = () => {
        hideKnown = !hideKnown;
        localStorage.setItem('ovpub.hideKnown', String(hideKnown));
        paintVocab();
      };
    }
    const vResetBtn = document.getElementById('vocab-reset-known');
    if (vResetBtn) {
      vResetBtn.onclick = () => {
        knownVocab.clear();
        saveKnownVocab();
        if (inspectedVocabId != null) showWordInspector(inspectedVocabId);
        paintVocab();
      };
    }
    const vListEl = document.getElementById('vocab-list');
    if (vListEl) {
      vListEl.addEventListener('click', ev => {
        const tm = ev.target.closest('.v-time');
        if (tm) { seekAndPlay(Number(tm.dataset.t)); return; }
        const kb = ev.target.closest('.v-known');
        if (kb) {
          const v = vocabById.get(Number(kb.dataset.vid));
          if (v) {
            const k = vocabKey(v);
            if (knownVocab.has(k)) knownVocab.delete(k); else knownVocab.add(k);
            saveKnownVocab();
            if (inspectedVocabId === v.id) showWordInspector(v.id);
            paintVocab();
          }
          return;
        }
        const row = ev.target.closest('.vocab-row');
        if (row) showWordInspector(Number(row.dataset.vid));
      });
    }

    document.getElementById('add-note-btn').onclick = addMomentNote;
    document.getElementById('note-text').addEventListener('keydown', ev => {
      if (ev.key === 'Enter') { ev.preventDefault(); addMomentNote(); }
    });
    const noteTitleEl = document.getElementById('note-title');
    if (noteTitleEl) {
      noteTitleEl.addEventListener('keydown', ev => {
        if (ev.key === 'Enter') { ev.preventDefault(); addMomentNote(); }
      });
    }
    document.getElementById('ann-filter').addEventListener('change', ev => {
      annFilter = ev.target.value || 'all';
      lastLiveAnnId = '';
      paintNotes();
      renderLanesWindow(true);
      renderAllFloatCards(true);
      if (showMinimap) drawMinimap();
      updateLiveAnnotation(currentTime(), true);
    });
    document.getElementById('prev-ann').onclick = () => jumpAnnotation(-1);
    document.getElementById('next-ann').onclick = () => jumpAnnotation(1);
    document.getElementById('export-ann-btn').onclick = exportAnnotationsJson;
    document.getElementById('reset-ann-btn').onclick = () => {
      annState.edits = {};
      annState.deleted = [];
      editingAnnId = null;
      saveAnnState();
    };
    document.getElementById('ann-live').addEventListener('click', ev => {
      const btn = ev.target.closest('button[data-edit-id]');
      if (btn) openAnnotationEditor(btn.dataset.editId);
    });
    document.getElementById('copy-notes-btn').onclick = async () => {
      const base = location.origin + location.pathname;
      const items = showAnnotations ? visibleTimelineAnnotations() : mergedAnnotations(false);
      const text = items.map(n => {
        const ci = catInfo(n.cat);
        const spanTxt = n.end && n.end > n.t ? clock(n.t) + '–' + clock(n.end) : clock(n.t);
        return '- ' + spanTxt + ' (' + base + '#t=' + Math.floor(n.t) + ') [' + ci.label + '] '
          + (n.title ? '**' + n.title + '** — ' : '') + (n.note || n.quote || '');
      }).join('\n');
      try { await navigator.clipboard.writeText(text); } catch {}
      const btn = document.getElementById('copy-notes-btn');
      btn.textContent = 'Copied ' + items.length;
      setTimeout(() => { btn.textContent = 'Copy Markdown'; }, 1500);
    };
    document.getElementById('notes-list').addEventListener('click', ev => {
      const tm = ev.target.closest('.nt-time');
      if (tm) { seekAndPlay(Number(tm.dataset.t)); return; }
      const edit = ev.target.closest('.nt-edit');
      if (edit) { openAnnotationEditor(edit.dataset.edit); return; }
      const save = ev.target.closest('.ed-save');
      if (save) {
        const form = save.closest('.note-edit-form');
        if (form) saveAnnotationEdit(form);
        return;
      }
      const cancel = ev.target.closest('.ed-cancel');
      if (cancel) { editingAnnId = null; paintNotes(); return; }
      const del = ev.target.closest('.nt-del');
      if (del) deleteAnnotation(del.dataset.del);
    });

    const captionBox = document.getElementById('caption-box');
    captionBox.addEventListener('mouseover', ev => {
      const row = ev.target.closest('.segment');
      if (!row || !row.dataset.partners) { setHover(null); return; }
      setHover([Number(row.dataset.index), ...row.dataset.partners.split(',').map(Number)]);
    });
    captionBox.addEventListener('mouseleave', () => setHover(null));
    captionBox.addEventListener('click', ev => {
      const chip = ev.target.closest('.ov-chip');
      if (chip) {
        ev.stopPropagation();
        const seg = model.byIndex.get(Number(chip.dataset.target));
        if (seg) seekAndPlay(seg.start);
        return;
      }
      const row = ev.target.closest('.segment');
      if (!row) return;
      const tokEl = ev.target.closest('.word, .ww-pair');
      if (tokEl && tokEl.dataset.v != null) showWordInspector(Number(tokEl.dataset.v));
      seekAndPlay(tokEl ? Number(tokEl.dataset.t) : Number(row.dataset.start));
    });

    const minimapWrap = document.getElementById('lanes-minimap-wrap');
    let scrubbing = false;
    const jumpMini = ev => {
      const rect = minimapWrap.getBoundingClientRect();
      if (rect.width <= 0) return;
      const c0 = model.clipStart || 0;
      const cSpan = Math.max(1, (model.clipEnd || model.duration) - c0);
      const t = c0 + Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width)) * cSpan;
      cancelAllPageAnims();
      lanesFollow = true;
      document.getElementById('lanes-follow').setAttribute('aria-pressed', 'true');
      lanesWinStart = clampWinStart(t - lanesWindow * scrollCfg.landAt, lanesWindow);
      renderLanesWindow(false);
      seekAndPlay(t);
    };
    minimapWrap.addEventListener('pointerdown', ev => {
      if (ev.button !== 0) return;
      scrubbing = true;
      minimapWrap.setPointerCapture(ev.pointerId);
      jumpMini(ev);
    });
    minimapWrap.addEventListener('pointermove', ev => { if (scrubbing) jumpMini(ev); });
    minimapWrap.addEventListener('pointerup', () => { scrubbing = false; });
    minimapWrap.addEventListener('pointercancel', () => { scrubbing = false; });

    if (typeof ResizeObserver !== 'undefined') {
      const lr = document.getElementById('lanes-ruler');
      if (lr) new ResizeObserver(() => renderLanesWindow(false)).observe(lr);
      const sva = document.getElementById('stage-video-area');
      if (sva) {
        new ResizeObserver(() => {
          fitVideoBox();
          renderAllFloatCards(false);
        }).observe(sva);
      }
    }
    window.addEventListener('resize', applySplitLayout);
    window.addEventListener('hashchange', () => {
      const t = parseHashTime();
      if (t != null) seekAndPlay(t);
    });
  }

  init().catch(err => {
    document.getElementById('vid-title').textContent = 'Error: ' + err.message;
  });
})();
"""


def _index_html(
    title: str,
    back_url: str,
    back_label: str,
    css_hash: str,
    js_hash: str,
    ann_url: str = "",
    has_study: bool = False,
    prosody_url: str = "",
) -> str:
    back = (
        f'<a href="{html.escape(back_url, quote=True)}">← {html.escape(back_label)}</a>'
        '<span class="sep">·</span>'
        if back_url
        else ""
    )
    ann_attr = f' data-annotations="{html.escape(ann_url, quote=True)}"' if ann_url else ""
    prosody_attr = f' data-prosody="{html.escape(prosody_url, quote=True)}"' if prosody_url else ""
    ann_btn_hidden = "" if ann_url else " hidden"
    tone_btn_hidden = "" if prosody_url else " hidden"
    study_hidden = "" if has_study else " hidden"
    sel10 = " selected" if has_study else ""
    sel20 = "" if has_study else " selected"
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<link rel="stylesheet" href="app.css?v={css_hash}">
</head>
<body>
<header class="top">
  <div class="top-row">
    <h1 id="vid-title">{html.escape(title)}</h1>
    <div class="top-nav">
      <span class="speed-ctrl" id="speed-ctrl">
        <button type="button" id="speed-down" title="Slower (−5%)  [">−5%</button>
        <button type="button" class="speed-val" id="speed-val" title="Reset speed to 100%  \\">100%</button>
        <button type="button" id="speed-up" title="Faster (+5%)  ]">+5%</button>
      </span>
      <span class="sep">·</span>
      {back}<a id="yt-orig-link" href="https://www.youtube.com/" target="_blank" rel="noopener noreferrer">YouTube</a>
      <span class="sep">·</span>
      <button type="button" id="copy-link-btn">Copy link @ time</button>
    </div>
  </div>
  <div class="chapters" id="chapters" hidden></div>
</header>
<main class="split-view"{ann_attr}{prosody_attr}>
  <div class="player-wrap" id="player-wrap">
    <div class="stage-video-area" id="stage-video-area">
      <div class="video-box" id="video-box">
        <iframe id="yt-frame" title="YouTube video player"
          allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share"
          allowfullscreen referrerpolicy="strict-origin-when-cross-origin"></iframe>
      </div>
    </div>
    <div class="stage-splitter" id="stage-splitter" hidden title="Drag up or down to resize video vs scrollers below"></div>
    <div class="stage-dock" id="stage-dock" hidden></div>
    <div class="stage-float-layer" id="stage-float-layer"></div>
    <div class="stage-win-resize" id="stage-win-resize" title="Drag to adjust video stage height"></div>
    <div class="fs-corner-hud" id="fs-corner-hud" hidden>
      <span class="speed-ctrl">
        <button type="button" id="hud-speed-down" title="Slower (−5%)">−5%</button>
        <button type="button" class="speed-val" id="hud-speed-val" title="Reset speed to 100%">100%</button>
        <button type="button" id="hud-speed-up" title="Faster (+5%)">+5%</button>
      </span>
      <button type="button" id="hud-layout-btn">Layout</button>
      <button type="button" id="hud-exit-fs">Exit (F)</button>
    </div>
  </div>

  <section class="viz-stage" id="viz-stage">
    <div class="speaker-lanes" id="speaker-lanes">
      <div class="lanes-stage timer-bottom" id="lanes-stage">
        <div class="gutter-rz" id="gutter-rz" title="Drag to resize speaker name column"></div>
        <div class="lanes-body" id="lanes-body"></div>
        <div class="lanes-ruler-row" id="lanes-ruler-row">
          <div class="lanes-gutter" id="lanes-gutter" title="Current time — click to copy timestamp link">
            <span class="live-clock" id="lanes-live-clock">0:00</span>
          </div>
          <div class="lanes-ruler" id="lanes-ruler"></div>
        </div>
      </div>
      <div class="lanes-minimap-wrap" id="lanes-minimap-wrap" hidden title="Click or drag to jump anywhere">
        <canvas class="lanes-minimap" id="lanes-minimap" height="22"></canvas>
        <div class="minimap-viewport" id="minimap-viewport"></div>
        <div class="minimap-playhead" id="minimap-playhead"></div>
      </div>
      <div class="word-inspector" id="word-inspector" hidden></div>
      <div class="ann-live" id="ann-live" hidden></div>
      <div class="tone-legend" id="tone-legend" hidden></div>
      <div class="lanes-bar">
        <span class="lanes-status" id="lanes-status"></span>
        <div class="lanes-tools">
          <button type="button" id="prev-overlap" title="Jump to previous overlap">◀ Prev</button>
          <button type="button" id="next-overlap" title="Jump to next overlap">Next ▶</button>
          <label>Window
            <select id="lanes-window">
              <option value="6">6s</option>
              <option value="8">8s</option>
              <option value="10"{sel10}>10s</option>
              <option value="12">12s</option>
              <option value="20"{sel20}>20s</option>
              <option value="30">30s</option>
              <option value="60">60s</option>
            </select>
          </label>
          <button type="button" id="lanes-follow" aria-pressed="true" title="Keep timeline synced to playback">Follow</button>
          <button type="button" id="open-scroll-menu" aria-pressed="false" title="Control smooth continuous scroll vs predictable page jump, jump line &amp; countdown">Scroll: Page</button>
          <button type="button" id="open-rows-menu" title="Rows, row order, combined BG layers &amp; speakers">Layers</button>
          <button type="button" id="toggle-sync-speakers" aria-pressed="true" title="Lock ON: edits to rows, layers, order, and style apply to all speakers together. Click to unlock per-speaker mode.">🔒 Lock: All</button>
          <button type="button" id="open-layout-menu" title="Video aspect fit, placement below/over, separate speakers, timer &amp; handles">Layout</button>
          <button type="button" id="toggle-tone" aria-pressed="true"{tone_btn_hidden} title="Show or hide live pitch &amp; loudness tone curve (T)">Tone</button>
          <button type="button" id="open-labels-menu" aria-pressed="true"{tone_btn_hidden} title="Configure or hide meta-labels (loud, falsetto, pitch, pace)">Labels</button>
          <button type="button" id="toggle-furigana" aria-pressed="true"{study_hidden} title="Show or hide pronunciation guides above characters">Readings</button>
          <button type="button" id="toggle-std" aria-pressed="false" hidden title="Show or hide standard Spanish wording">Standard Spanish</button>
          <button type="button" id="toggle-gloss" aria-pressed="true"{study_hidden} title="Show or hide word-by-word English with grammar and nuances">Word-by-word</button>
          <button type="button" id="toggle-english" aria-pressed="true"{study_hidden} title="Show or hide translated English">English</button>
          <button type="button" id="toggle-overlay" aria-pressed="false" title="Float speakers as independent movable &amp; resizable scrollers (O)">Float</button>
          <button type="button" id="toggle-fullscreen" aria-pressed="false" title="Fullscreen monitor stage with video + scrollers below or floating (F)">Fullscreen</button>
          <button type="button" id="toggle-minimap" aria-pressed="false" title="Show or hide full-video overview bar">Minimap</button>
          <button type="button" id="toggle-badges" aria-pressed="false" title="Show or hide overlap duration badges and counters">Badges</button>
          <button type="button" id="toggle-annotations" aria-pressed="false"{ann_btn_hidden} title="Show or hide editable behavior annotations on timeline and page">Annotations</button>
          <button type="button" id="toggle-split-view" aria-pressed="true" title="Toggle side-by-side Split or Below-video Theater layout">Split</button>
        </div>
      </div>
    </div>
  </section>

  <section class="transcript" id="transcript-panel">
    <div class="transcript-controls">
      <input class="transcript-search" id="transcript-search" type="search"
        placeholder="search words…" autocomplete="off">
      <label>Filter
        <select id="transcript-filter"><option value="all">all</option></select>
      </label>
      <button type="button" id="toggle-autoscroll" aria-pressed="true">Auto-scroll</button>
    </div>
    <div class="caption-box" id="caption-box"></div>
  </section>

  <section class="vocab-panel" id="vocab-panel" hidden>
    <div class="vocab-bar">
      <h2>Vocabulary</h2>
      <span class="vocab-count" id="vocab-count"></span>
      <label>Difficulty
        <select id="vocab-diff">
          <option value="n3+" selected>Intermediate+ · Slang · Game terms (hide basic)</option>
          <option value="n2+">Upper-intermediate+ · Slang · Game terms</option>
          <option value="n1+">Advanced · Slang · Game terms only</option>
          <option value="mtg">Game / domain terms only</option>
          <option value="slang">Slang &amp; casual speech only</option>
          <option value="all">All words (including basic)</option>
        </select>
      </label>
      <input type="search" id="vocab-search" placeholder="search word, reading, meaning…" autocomplete="off">
      <label>Sort
        <select id="vocab-sort">
          <option value="first" selected>First appearance</option>
          <option value="freq">Most frequent</option>
          <option value="hard">Hardest first</option>
        </select>
      </label>
      <button type="button" id="vocab-hide-known" aria-pressed="true" title="Hide words you marked as known">Hide known</button>
      <button type="button" id="vocab-reset-known" hidden title="Clear your known-words list">Reset known</button>
    </div>
    <div class="vocab-list" id="vocab-list"></div>
  </section>

  <section class="notes-panel" id="notes-panel">
    <div class="notes-bar">
      <h2>Notes</h2>
      <select id="note-tag"></select>
      <input type="text" class="note-title-in" id="note-title" placeholder="short title…">
      <input type="text" class="note-text-in" id="note-text" placeholder="note this moment…">
      <button type="button" id="add-note-btn">+ Note</button>
      <button type="button" id="copy-notes-btn">Copy Markdown</button>
    </div>
    <div class="ann-filter-bar" id="ann-filter-bar" hidden>
      <label>Category
        <select id="ann-filter"><option value="all">all</option></select>
      </label>
      <button type="button" id="prev-ann" title="Jump to previous annotation">◀ Prev note</button>
      <button type="button" id="next-ann" title="Jump to next annotation">Next note ▶</button>
      <span class="ann-actions">
        <button type="button" id="export-ann-btn" title="Download and copy current annotations as JSON">Export JSON</button>
        <button type="button" id="reset-ann-btn" hidden title="Restore deleted or edited built-in annotations">Reset edits</button>
      </span>
    </div>
    <div class="notes-list" id="notes-list"></div>
  </section>
</main>
<div class="stream-ctx-menu" id="stream-ctx-menu" hidden></div>
<div class="cfg-popover" id="cfg-popover" hidden></div>
<script src="app.js?v={js_hash}" defer></script>
</body>
</html>
"""


def _load_annotations(path: Path) -> dict:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("items"), list):
        raise ValueError(f"Annotations file must be a JSON object with an 'items' list: {path}")
    for i, item in enumerate(raw["items"]):
        if not isinstance(item, dict) or "t" not in item or not isinstance(item["t"], (int, float)):
            raise ValueError(f"Annotation item {i} in {path} must be an object with numeric 't'")
    return raw


def _load_study(path: Path) -> dict:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("segments"), list):
        raise ValueError(f"Study file must be a JSON object with a 'segments' list: {path}")
    if "vocab" in raw and not isinstance(raw["vocab"], list):
        raise ValueError(f"Study file 'vocab' must be a list: {path}")
    return raw


def _load_prosody(path: Path) -> dict:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("segments"), list):
        raise ValueError(f"Prosody file must be a JSON object with a 'segments' list: {path}")
    if not isinstance(raw.get("dt"), (int, float)) or float(raw["dt"]) <= 0:
        raise ValueError(f"Prosody file must define positive numeric 'dt': {path}")
    return raw


def _load_tracks(path: Path) -> dict:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("tracks"), list):
        raise ValueError(f"Tracks file must be a JSON object with a 'tracks' list: {path}")
    for i, trk in enumerate(raw["tracks"]):
        if not isinstance(trk, dict) or not str(trk.get("id") or "").strip():
            raise ValueError(f"Track {i} in {path} must be an object with non-empty 'id'")
        ttype = str(trk.get("type") or "text")
        if ttype not in ("text", "tag", "meter"):
            raise ValueError(f"Track {trk['id']!r} has invalid type {ttype!r} (expected text, tag, or meter)")
    segs = raw.get("segments")
    if segs is not None and not isinstance(segs, (dict, list)):
        raise ValueError(f"Tracks file 'segments' must be a dict or list: {path}")
    return raw


def _merge_tracks_into_compact(compact: dict, tracks_doc: dict) -> int:
    """Attach extensible per-segment data/analysis tracks (translations, emotion, sarcasm, mood, status, ...)."""
    existing = list(compact.get("tracks") or [])
    seen_ids = {t["id"] for t in existing}
    track_ids: list[str] = []
    for trk in tracks_doc["tracks"]:
        tid = str(trk["id"]).strip()
        track_ids.append(tid)
        if tid in seen_ids:
            continue
        seen_ids.add(tid)
        entry = {
            "id": tid,
            "label": str(trk.get("label") or tid).strip(),
            "short": str(trk.get("short") or trk.get("label") or tid).strip(),
            "type": str(trk.get("type") or "text"),
            "color": str(trk.get("color") or "#a9d6ff"),
            "defaultOn": bool(trk.get("defaultOn", False)),
        }
        if trk.get("unsigned"):
            entry["unsigned"] = True
        existing.append(entry)
    compact["tracks"] = existing

    seg_data = tracks_doc.get("segments")
    by_i: dict[int, dict] = {}
    if isinstance(seg_data, dict):
        for k, v in seg_data.items():
            if isinstance(v, dict):
                by_i[int(k)] = v
    elif isinstance(seg_data, list):
        for item in seg_data:
            if isinstance(item, dict) and "i" in item:
                by_i[int(item["i"])] = {k: v for k, v in item.items() if k != "i"}

    valid_ids = set(track_ids)
    for seg in compact["segments"]:
        fields = by_i.get(int(seg["i"]))
        if not fields:
            continue
        merged = dict(seg.get("f") or {})
        for k, v in fields.items():
            if k in valid_ids and v is not None and v != "":
                merged[k] = v
        if merged:
            seg["f"] = merged
    return len(existing)


def _merge_study_into_compact(compact: dict, study: dict) -> None:
    """Attach language-study streams (tokens, word glosses, neutral rewrite, English, vocab, overlaps)."""
    compact["language"] = str(study.get("language") or compact.get("language") or "ja")
    if study.get("dialect"):
        compact["dialect"] = str(study["dialect"])
    spk_idx = {s: i for i, s in enumerate(compact["speakers"])}
    by_i = {int(s["i"]): s for s in study["segments"]}
    for seg in compact["segments"]:
        st = by_i.get(int(seg["i"]))
        if not st:
            continue
        orig_txt = st.get("ja") or st.get("es") or st.get("text")
        if orig_txt:
            seg["t"] = str(orig_txt).strip()
        if st.get("std"):
            seg["std"] = str(st["std"]).strip()
        if st.get("en"):
            seg["en"] = str(st["en"]).strip()
        toks = st.get("tokens") or []
        if toks:
            seg["tk"] = [
                [
                    round(float(tk["s"]), 2),
                    round(float(tk["e"]), 2),
                    str(tk.get("ja") or tk.get("w") or tk.get("es") or ""),
                    tk.get("ruby") or "",
                    str(tk.get("g") or ""),
                    int(tk["v"]) if tk.get("v") is not None else -1,
                ]
                for tk in toks
            ]
            seg["w"] = []
    compact["vocab"] = [
        {
            "id": int(v["id"]),
            "b": str(v.get("base") or ""),
            "rb": v.get("ruby") or "",
            "k": str(v.get("kana") or ""),
            "rm": str(v.get("romaji") or ""),
            "d": str(v.get("diff") or "basic"),
            "g": str(v.get("gloss") or ""),
            "rl": str(v.get("role") or ""),
            "n": str(v.get("note") or ""),
            "c": int(v.get("count") or 0),
            "t": [round(float(x), 1) for x in (v.get("times") or [])],
        }
        for v in (study.get("vocab") or [])
    ]
    if study.get("acoustic_overlaps"):
        compact["overlaps"] = [
            [
                round(float(ov["start"]), 2),
                round(float(ov["end"]), 2),
                [spk_idx[s] for s in (ov.get("speakers") or []) if s in spk_idx],
            ]
            for ov in study["acoustic_overlaps"]
        ]
    if study.get("vocal_pulses"):
        compact["pulses"] = [
            [round(float(p["start"]), 2), round(float(p["end"]), 2), spk_idx[p["speaker"]]]
            for p in study["vocal_pulses"]
            if p.get("speaker") in spk_idx
        ]


def _copy_avatars(avatars_src: Path, out_dir: Path) -> dict[str, str]:
    """Copy speaker avatar images into out_dir/avatars/ and return {speaker: relative_url}."""
    if avatars_src.is_dir():
        manifest = avatars_src / "avatars.json"
        base_dir = avatars_src
    else:
        manifest = avatars_src
        base_dir = avatars_src.parent
    raw = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Avatars manifest must be a JSON object mapping speaker -> filename: {manifest}")
    av_out = out_dir / "avatars"
    av_out.mkdir(parents=True, exist_ok=True)
    result: dict[str, str] = {}
    for spk, rel in raw.items():
        fname = Path(str(rel)).name
        if not fname or Path(fname).suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp"):
            raise ValueError(f"Invalid avatar image filename for {spk!r}: {rel!r}")
        src_file = base_dir / str(rel)
        if not src_file.is_file():
            raise FileNotFoundError(f"Missing avatar image for {spk!r}: {src_file}")
        data = src_file.read_bytes()
        h = hashlib.sha256(data).hexdigest()[:10]
        (av_out / fname).write_bytes(data)
        result[str(spk)] = f"avatars/{fname}?v={h}"
    return result


def _merge_overlaps_into_compact(compact: dict, ov_doc: dict) -> None:
    spk_idx = {s: i for i, s in enumerate(compact["speakers"])}
    if ov_doc.get("acoustic_overlaps"):
        compact["overlaps"] = [
            [
                round(float(ov["start"]), 2),
                round(float(ov["end"]), 2),
                [spk_idx[s] for s in (ov.get("speakers") or []) if s in spk_idx],
            ]
            for ov in ov_doc["acoustic_overlaps"]
        ]
    if ov_doc.get("vocal_pulses"):
        pulses_out = []
        for p in ov_doc["vocal_pulses"]:
            if p.get("speaker") not in spk_idx:
                continue
            row = [round(float(p["start"]), 2), round(float(p["end"]), 2), spk_idx[p["speaker"]]]
            lbl = str(p.get("label") or "").strip()
            note = str(p.get("note") or "").strip()
            if lbl or note:
                row.append(lbl)
                if note:
                    row.append(note)
            pulses_out.append(row)
        compact["pulses"] = pulses_out


def _load_speaker_names(spec: str) -> dict[str, str]:
    raw_txt = spec.strip()
    if not raw_txt:
        return {}
    if raw_txt.startswith("{"):
        parsed = json.loads(raw_txt)
    else:
        parsed = json.loads(Path(raw_txt).expanduser().resolve().read_text(encoding="utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError(f"speaker names must be a JSON object mapping raw speaker -> English name: {spec!r}")
    return {str(k): str(v).strip() for k, v in parsed.items() if str(v).strip()}


def _is_non_english_language(lang: str) -> bool:
    code = (lang or "").strip().lower()
    if not code:
        return False
    return code.split("-")[0] != "en"


def _validate_non_english_layers(
    compact: dict,
    video_id: str,
    *,
    allow_missing_english: bool = False,
) -> None:
    """Enforce that non-English exports always provide Word-by-word English and Translated English."""
    if allow_missing_english:
        return
    lang = str(compact.get("language") or "").strip().lower()
    if not _is_non_english_language(lang):
        return
    spoken = [seg for seg in (compact.get("segments") or []) if str(seg.get("t") or "").strip()]
    if not spoken:
        return
    has_en = any(bool(str(seg.get("en") or "").strip()) for seg in spoken)
    has_word_glosses = any(
        any(len(tk) >= 5 and bool(str(tk[4] or "").strip()) for tk in (seg.get("tk") or []))
        for seg in spoken
    )
    if has_en and has_word_glosses:
        return
    missing = []
    if not has_word_glosses:
        missing.append("Word-by-word English glosses (tokens[].g)")
    if not has_en:
        missing.append("Translated English (segments[].en)")
    raise ValueError(
        f"Non-English export (language={lang!r}) is missing required English target layer(s): "
        f"{', '.join(missing)}. "
        f"Generate them first with:\n"
        f"  .venv/bin/python scripts/build_study_layer.py {video_id}\n"
        f"and re-run with --study data/{video_id}/_condensed/study.json "
        f"(or pass --allow-missing-english to export without English layers intentionally)."
    )


def export_page(
    data_dir: Path,
    video_id: str,
    out_dir: Path,
    *,
    title: str = "",
    annotations: Path | None = None,
    study: Path | None = None,
    overlaps: Path | None = None,
    prosody: Path | None = None,
    tracks: Path | None = None,
    avatars: Path | None = None,
    speaker_names: dict[str, str] | None = None,
    clip_start: float | None = None,
    clip_end: float | None = None,
    back_url: str = "",
    back_label: str = "home",
    allow_missing_english: bool = False,
    allow_unembeddable: bool = False,
) -> dict:
    video_id = parse_video_id(video_id)
    _check_embeddable(data_dir, video_id, allow_unembeddable=allow_unembeddable)
    compact = _compact_transcript(data_dir, video_id)
    if title.strip():
        compact["video_title"] = compact["title"]
        compact["title"] = title.strip()
    if clip_start is not None and clip_start > 0:
        compact["clip_start"] = round(float(clip_start), 2)
    if clip_end is not None and clip_end > 0:
        compact["clip_end"] = round(float(clip_end), 2)
    vocab_count = 0
    merged_names: dict[str, str] = {}
    if study is not None:
        study_doc = _load_study(study)
        _merge_study_into_compact(compact, study_doc)
        if isinstance(study_doc.get("speaker_names"), dict):
            for k, v in study_doc["speaker_names"].items():
                if str(v).strip():
                    merged_names[str(k)] = str(v).strip()
        vocab_count = len(compact.get("vocab") or [])
    _validate_non_english_layers(compact, video_id, allow_missing_english=allow_missing_english)
    if speaker_names:
        for k, v in speaker_names.items():
            if str(v).strip():
                merged_names[str(k)] = str(v).strip()
    if merged_names:
        compact["speaker_names"] = merged_names
    if overlaps is not None:
        ov_doc = json.loads(overlaps.read_text(encoding="utf-8"))
        _merge_overlaps_into_compact(compact, ov_doc)
    tracks_count = 0
    if tracks is not None:
        tracks_doc = _load_tracks(tracks)
        tracks_count = _merge_tracks_into_compact(compact, tracks_doc)
    out_dir.mkdir(parents=True, exist_ok=True)
    avatar_count = 0
    if avatars is not None:
        av_map = _copy_avatars(avatars, out_dir)
        compact["avatars"] = av_map
        avatar_count = len(av_map)

    css_bytes = APP_CSS.encode("utf-8")
    js_bytes = APP_JS.encode("utf-8")
    css_hash = hashlib.sha256(css_bytes).hexdigest()[:10]
    js_hash = hashlib.sha256(js_bytes).hexdigest()[:10]

    ann_url = ""
    ann_count = 0
    if annotations is not None:
        ann_doc = _load_annotations(annotations)
        ann_bytes = json.dumps(ann_doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ann_hash = hashlib.sha256(ann_bytes).hexdigest()[:10]
        (out_dir / "annotations.json").write_bytes(ann_bytes)
        ann_url = f"annotations.json?v={ann_hash}"
        ann_count = len(ann_doc["items"])

    prosody_url = ""
    prosody_count = 0
    if prosody is not None:
        pr_doc = _load_prosody(prosody)
        pr_bytes = json.dumps(pr_doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        pr_hash = hashlib.sha256(pr_bytes).hexdigest()[:10]
        (out_dir / "prosody.json").write_bytes(pr_bytes)
        prosody_url = f"prosody.json?v={pr_hash}"
        prosody_count = len(pr_doc["segments"])

    (out_dir / "app.css").write_bytes(css_bytes)
    (out_dir / "app.js").write_bytes(js_bytes)
    (out_dir / "transcript.json").write_text(
        json.dumps(compact, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    (out_dir / "index.html").write_text(
        _index_html(
            compact["title"],
            back_url,
            back_label,
            css_hash,
            js_hash,
            ann_url,
            has_study=study is not None,
            prosody_url=prosody_url,
        ),
        encoding="utf-8",
    )
    return {
        "video_id": video_id,
        "segments": len(compact["segments"]),
        "speakers": compact["speakers"],
        "annotations": ann_count,
        "prosody": prosody_count,
        "tracks": tracks_count,
        "vocab": vocab_count,
        "avatars": avatar_count,
        "out_dir": str(out_dir),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("target", help="YouTube URL or archived video id")
    ap.add_argument("out_dir", type=Path, help="Output directory for static bundle")
    ap.add_argument("--data", type=Path, default=default_data_dir())
    ap.add_argument("--title", default="", help="Optional custom page title overriding video title")
    ap.add_argument("--annotations", type=Path, default=None, help="Optional JSON file of seed annotations")
    ap.add_argument("--study", type=Path, default=None, help="Optional language-study JSON (furigana, glosses, English, vocab)")
    ap.add_argument("--overlaps", type=Path, default=None, help="Optional acoustic overlaps & vocal pulses JSON")
    ap.add_argument("--prosody", type=Path, default=None, help="Optional prosody JSON (per-segment pitch & loudness contours)")
    ap.add_argument("--tracks", type=Path, default=None, help="Optional custom per-segment tracks JSON (translations, emotion, sarcasm, mood, status)")
    ap.add_argument("--avatars", type=Path, default=None, help="Optional directory (with avatars.json) or avatars.json mapping speakers to face icons")
    ap.add_argument("--speaker-names", default="", help="Optional JSON object or file path mapping raw speaker IDs to English display names")
    ap.add_argument("--clip-start", type=float, default=None, help="Optional focus start timestamp in seconds")
    ap.add_argument("--clip-end", type=float, default=None, help="Optional focus end timestamp in seconds")
    ap.add_argument("--back-url", default="")
    ap.add_argument("--back-label", default="home")
    ap.add_argument(
        "--allow-missing-english",
        action="store_true",
        help="Allow exporting a non-English transcript without Word-by-word English and Translated English study layers",
    )
    ap.add_argument(
        "--allow-unembeddable",
        action="store_true",
        help="Allow exporting even when info.json reports playable_in_embed=false",
    )
    args = ap.parse_args(argv)
    info = export_page(
        args.data.expanduser().resolve(),
        args.target,
        args.out_dir.expanduser().resolve(),
        title=args.title,
        annotations=args.annotations.expanduser().resolve() if args.annotations else None,
        study=args.study.expanduser().resolve() if args.study else None,
        overlaps=args.overlaps.expanduser().resolve() if args.overlaps else None,
        prosody=args.prosody.expanduser().resolve() if args.prosody else None,
        tracks=args.tracks.expanduser().resolve() if args.tracks else None,
        avatars=args.avatars.expanduser().resolve() if args.avatars else None,
        speaker_names=_load_speaker_names(args.speaker_names) if args.speaker_names else None,
        clip_start=args.clip_start,
        clip_end=args.clip_end,
        back_url=args.back_url,
        back_label=args.back_label,
        allow_missing_english=args.allow_missing_english,
        allow_unembeddable=args.allow_unembeddable,
    )
    print(json.dumps(info, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
