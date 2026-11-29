#!/usr/bin/env python3
"""Native-audio paralinguistic, non-lexical reaction, speech-act, and tone extractor.

Slices a video's soundtrack into overlapping mono MP3 windows paired with anchored
transcript turns, optional prosody hints, and optional diarized vocal_pulses, and sends
each audio slice to a native-audio LLM (default: OpenAI gpt-audio-1.5 via plain HTTPS).

Outputs two files compatible with scripts/export_overlap_page.py:
- audio_tracks.json   (--tracks): per-turn Non-lexical reactions, Speech act & discourse,
                                  and Tone, register & irony tracks.
- audio_overlaps.json (--overlaps): original acoustic_overlaps plus labeled vocal_pulses
                                    and newly detected standalone non-lexical reactions.
"""
from __future__ import annotations

import argparse
import base64
import json
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from yt_archive import llm, paths, settings

OPENAI_CHAT_URL = "https://api.openai.com/v1/chat/completions"

LANG_HINTS: dict[str, str] = {
    "es": (
        "Spanish paralinguistic cues to listen closely for: breathy 'uf' / 'uff' (relief, awe, exasperation), "
        "'pff' / 'bah' (scoff, dismissal), 'buah' (amazement), 'uy' / 'ay', dental click 'tsk', ingressive 'sí' "
        "(spoken while inhaling), stretched discourse hedges ('buenooo', 'yaaa', 'hombre…', 'a veeer'), "
        "warm chuckles, smile-voice, deadpan irony, and informal vs mock-formal register shifts."
    ),
    "en": (
        "English paralinguistic cues to listen closely for: sighs, dry chuckles, wheeze/suppressed laughs, "
        "scoffs, gasps, sharp pre-turn inhales, groans, dental click 'tsk', throat-clears, smile-voice, "
        "flat deadpan sarcasm, mock-earnestness, hedging pauses ('uhhh', 'sooo…'), and register shifts."
    ),
    "ja": (
        "Japanese paralinguistic cues to listen closely for: breathy sighs ('はぁ' haa), impressed 'へぇ' (hee), "
        "ingressive hesitation hiss ('すぅ' suuu), scoff ('ふっ'), thinking groan ('うーん' uun), "
        "aizuchi backchannels ('うんうん', 'あぁ', 'なるほど'), soft chuckles, smile-voice, "
        "polite-keigo vs casual/kansai register flips, and dry understatement."
    ),
    "zh": (
        "Mandarin / Taiwanese Mandarin paralinguistic cues to listen closely for: exasperated sighs ('唉' ai), "
        "shocked '蛤?!' (ha?!), dental click '嘖' (tsk), scoff ('哼' heng), whining/pleading drawls ('吼', '啦~', '欸~'), "
        "melodramatic soap-opera voice shifts, mocking falsetto, deadpan drops, breathy chuckles, "
        "and polite customer-service vs exasperated register switches."
    ),
    "de": (
        "German paralinguistic cues to listen closely for: sighs, 'boah' / 'uff' / 'puh', 'tja' / 'naja' resigned exhales, "
        "scoffs ('pff'), chuckles, smile-voice, deadpan dry irony, and modal-particle vocal emphasis."
    ),
    "fr": (
        "French paralinguistic cues to listen closely for: Gallic 'pff' / 'bof' / 'oh là là' exhales, 'bah' / 'euh', "
        "breathy sighs, amused chuckles, tongue clicks, dry irony, and colloquial vs mock-formal register shifts."
    ),
    "ru": (
        "Russian paralinguistic cues to listen closely for: dry deadpan irony, breathy sighs ('эх', 'фух', 'ой'), "
        "scoffs ('пфф'), chuckles, exasperated groans, playful sarcasm, and rapid co-op vocal reactions."
    ),
}

TRACK_DEFS = [
    {
        "id": "nonlexical",
        "label": "Non-lexical reactions",
        "short": "Reactions",
        "type": "tag",
        "color": "#ff85a2",
        "defaultOn": True,
    },
    {
        "id": "speech_act",
        "label": "Speech act & discourse",
        "short": "Discourse",
        "type": "tag",
        "color": "#66e3d8",
        "defaultOn": False,
    },
    {
        "id": "tone",
        "label": "Tone, register & irony",
        "short": "Tone",
        "type": "tag",
        "color": "#ffd240",
        "defaultOn": False,
    },
]


def _extract_audio_chunk_mp3(soundtrack: Path, start: float, duration: float, tmp_dir: Path, tag: str) -> bytes:
    out_mp3 = tmp_dir / f"chunk_{tag}.mp3"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-ss",
            f"{max(0.0, start):.3f}",
            "-t",
            f"{max(0.5, duration):.3f}",
            "-i",
            str(soundtrack),
            "-ac",
            "1",
            "-ar",
            "16000",
            "-b:a",
            "48k",
            str(out_mp3),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    data = out_mp3.read_bytes()
    out_mp3.unlink(missing_ok=True)
    return data


def _ask_openai_audio(
    api_key: str,
    model: str,
    sys_prompt: str,
    user_text: str,
    mp3_bytes: bytes,
    timeout: int = 180,
) -> tuple[dict, int, int, int]:
    b64 = base64.b64encode(mp3_bytes).decode("ascii")
    payload = {
        "model": model,
        "modalities": ["text"],
        "messages": [
            {"role": "system", "content": sys_prompt},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": user_text},
                    {"type": "input_audio", "input_audio": {"data": b64, "format": "mp3"}},
                ],
            },
        ],
    }
    req = urllib.request.Request(
        OPENAI_CHAT_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise llm.LLMError(f"audio HTTP {exc.code}: {llm._scrub(body)}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise llm.LLMError(f"audio request failed: {llm._scrub(exc)}") from exc

    body = json.loads(raw)
    content = ((body.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    parsed = llm._parse_json_object(content, f"openai-audio({model})")
    usage = body.get("usage") or {}
    audio_tok = int((usage.get("prompt_tokens_details") or {}).get("audio_tokens") or 0)
    in_tok = int(usage.get("prompt_tokens") or 0)
    out_tok = int(usage.get("completion_tokens") or 0)
    return parsed, audio_tok, in_tok, out_tok


def plan_chunks(
    segments: list[dict],
    pulses: list[dict],
    *,
    chunk_sec: float = 50.0,
    clip_start: float | None = None,
    clip_end: float | None = None,
) -> list[dict]:
    """Group segments into contiguous audio windows (<= chunk_sec) without splitting turns."""
    filtered = []
    for s in segments:
        st = float(s["start"])
        en = float(s["end"])
        if clip_start is not None and en < clip_start:
            continue
        if clip_end is not None and st > clip_end:
            continue
        filtered.append(s)
    if not filtered:
        return []

    indexed_pulses = []
    for pid, p in enumerate(pulses):
        ps = float(p["start"])
        pe = float(p["end"])
        if clip_start is not None and pe < clip_start:
            continue
        if clip_end is not None and ps > clip_end:
            continue
        indexed_pulses.append((pid, p))

    chunks: list[dict] = []
    cur: list[dict] = []
    win_start = float(filtered[0]["start"])

    def flush() -> None:
        if not cur:
            return
        t0 = max(0.0, float(cur[0]["start"]) - 0.8)
        t1 = float(cur[-1]["end"]) + 0.8
        # Assign pulses whose midpoint falls inside this chunk's core span
        c_start = float(cur[0]["start"]) - 0.4
        c_end = float(cur[-1]["end"]) + 0.4
        c_pulses = [
            (pid, p)
            for pid, p in indexed_pulses
            if c_start <= 0.5 * (float(p["start"]) + float(p["end"])) <= c_end
        ]
        chunks.append({"t0": round(t0, 2), "t1": round(t1, 2), "segments": list(cur), "pulses": c_pulses})
        cur.clear()

    for s in filtered:
        st = float(s["start"])
        en = float(s["end"])
        if cur and (en - win_start > chunk_sec or len(cur) >= 28):
            flush()
            win_start = st
        if not cur:
            win_start = st
        cur.append(s)
    flush()
    return chunks


def _build_prompts(
    lang: str,
    speakers: list[str],
    context: str,
    chunk: dict,
    prosody_by_i: dict[int, dict],
) -> tuple[str, str]:
    lang_hint = LANG_HINTS.get(lang, "Listen closely for sighs, chuckles, scoffs, gasps, inhales, groans, smile-voice, and irony.")
    t0 = chunk["t0"]
    dur = round(chunk["t1"] - t0, 1)

    sys_prompt = f"""You are an expert phonetician, conversation analyst, and sociolinguist listening directly to the provided audio clip.
{lang_hint}

Output ONLY a single raw JSON object (no markdown fences, no commentary) with this exact structure:
{{
  "turns": [
    {{
      "i": <int matching input turn index>,
      "nonlexical": "<1-5 words ONLY when you actually hear a non-lexical reaction, paralinguistic sound, or marked vocal gesture in or right next to this turn; otherwise empty string ''>",
      "speech_act": "<2-5 words naming the pragmatic/discourse move, e.g. 'informing', 'gentle correction', 'hedged disagreement', 'teasing', 'ratifying', 'self-deprecation', 'softening criticism', 'mock-formal setup', 'thinking aloud', 'face-saving repair', 'escalating bit', 'urgent warning'>",
      "tone": "<2-5 words naming vocal attitude, register, emotion, or irony/sarcasm grounded in how the voice actually sounds, e.g. 'deadpan sarcasm', 'warm playful irony', 'exasperated but fond', 'colloquial street', 'earnest analysis', 'dry understatement', 'skeptical', 'mock-serious'>"
    }}
  ],
  "pulses": [
    {{
      "p": <int matching input pulse id>,
      "label": "<1-3 words for the heard non-lexical reaction, e.g. 'breathy sigh (uf)', 'soft chuckle', 'scoff (pff)', 'sharp inhale', 'mmm-hmm', 'gasp', 'groan', or '' if mere noise/bleed>",
      "note": "<short pragmatic gloss of what that sound conveys, or ''>"
    }}
  ],
  "extra_reactions": [
    {{
      "t_offset": <seconds from start of audio clip>,
      "dur": <duration in seconds, 0.2..2.5>,
      "speaker": "<exact speaker name from list>",
      "label": "<1-3 words, e.g. 'breathy sigh (uf)', 'dry chuckle', 'scoff (pff)', 'sharp inhale', 'tsk click'>",
      "note": "<short pragmatic gloss>"
    }}
  ]
}}

Strict accuracy rules:
- Emit EVERY input turn index i in "turns" (exact integer match).
- For "nonlexical": be selective and honest. Leave "" on plain neutral delivery so real sighs, chuckles, scoffs, gasps, tsks, smile-voice, and vocal gestures stand out cleanly.
- For "speech_act" and "tone": be specific and non-generic; never write vague filler like "speaking" or "talking". Distinguish sincere informing from teasing, hedging, mock-formality, or deadpan sarcasm based on what you actually HEAR.
- For "pulses": emit an entry for every input pulse p=<id>. Use "" when no real human reaction is audible at that offset.
- For "extra_reactions": include at most 4 clearly audible standalone non-lexical reactions in gaps NOT already listed in "pulses". Leave [] if none."""

    lines = [
        f"Language: {lang}",
        f"Speakers: {', '.join(speakers)}",
        f"Clip length: {dur:.1f}s (all offsets below are seconds from start of THIS clip).",
    ]
    if context.strip():
        lines.append(f"Context: {context.strip()}")
    lines.append("\nANCHORED TURNS:")
    for s in chunk["segments"]:
        i = int(s["index"])
        a = max(0.0, float(s["start"]) - t0)
        b = max(a, float(s["end"]) - t0)
        pr = prosody_by_i.get(i) or {}
        tags = ",".join(pr.get("tg") or [])
        meta = f" {{{tags}}}" if tags else ""
        lines.append(f"  i={i} [{a:4.1f}s-{b:4.1f}s] {s.get('speaker') or ''}{meta}: {s.get('text') or ''}")
    if chunk["pulses"]:
        lines.append("\nPRE-DETECTED SHORT VOCAL PULSES (label if real reaction, '' if bleed/noise):")
        for pid, p in chunk["pulses"]:
            a = max(0.0, float(p["start"]) - t0)
            b = max(a, float(p["end"]) - t0)
            lines.append(f"  p={pid} [{a:4.1f}s-{b:4.1f}s] {p.get('speaker') or ''}")
    return sys_prompt, "\n".join(lines)


def build_audio_pragmatics(
    transcript_doc: dict,
    soundtrack_path: Path,
    *,
    api_key: str,
    model: str = "gpt-audio-1.5",
    context: str = "",
    overlaps_doc: dict | None = None,
    prosody_doc: dict | None = None,
    chunk_sec: float = 50.0,
    concurrency: int = 8,
    clip_start: float | None = None,
    clip_end: float | None = None,
    default_on: set[str] | None = None,
    ask_fn: Callable[[str, str, str, str, bytes], tuple[dict, int, int, int]] | None = None,
    extract_fn: Callable[[Path, float, float, Path, str], bytes] | None = None,
) -> tuple[dict, dict, dict]:
    """Run native-audio pragmatics & non-lexical reaction analysis across all chunks."""
    t_start = time.monotonic()
    vid = str(transcript_doc.get("video_id") or "")
    lang = str(transcript_doc.get("language") or "en").lower().split("-")[0]
    segments = transcript_doc.get("segments") or []
    speakers = list(dict.fromkeys(
        (transcript_doc.get("speakers") or [])
        + [str(s.get("speaker") or "").strip() for s in segments if str(s.get("speaker") or "").strip()]
    ))
    valid_speakers = set(speakers)
    ov_in = overlaps_doc or {}
    raw_pulses = list(ov_in.get("vocal_pulses") or [])
    prosody_by_i = {int(s["i"]): s for s in (prosody_doc or {}).get("segments", [])}

    chunks = plan_chunks(segments, raw_pulses, chunk_sec=chunk_sec, clip_start=clip_start, clip_end=clip_end)
    if not chunks:
        raise ValueError(f"No segments in selected range for {vid}")

    caller = ask_fn or _ask_openai_audio
    extractor = extract_fn or _extract_audio_chunk_mp3

    seg_fields: dict[str, dict[str, str]] = {}
    pulse_labels: dict[int, tuple[str, str]] = {}
    extra_pulses: list[dict] = []
    totals = {"audio_tokens": 0, "input_tokens": 0, "output_tokens": 0, "chunks": len(chunks)}

    with tempfile.TemporaryDirectory(prefix="yt_audio_prag_") as tmp_str:
        tmp_dir = Path(tmp_str)

        def run_chunk(ci: int, ch: dict) -> tuple[int, dict, dict, int, int, int]:
            mp3_bytes = extractor(soundtrack_path, ch["t0"], ch["t1"] - ch["t0"], tmp_dir, f"{ci:04d}")
            sys_p, usr_p = _build_prompts(lang, speakers, context, ch, prosody_by_i)
            parsed, a_tok, i_tok, o_tok = caller(api_key, model, sys_p, usr_p, mp3_bytes)
            return ci, ch, parsed, a_tok, i_tok, o_tok

        with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
            futs = [pool.submit(run_chunk, ci, ch) for ci, ch in enumerate(chunks)]
            done_cnt = 0
            for fut in as_completed(futs):
                ci, ch, parsed, a_tok, i_tok, o_tok = fut.result()
                done_cnt += 1
                totals["audio_tokens"] += a_tok
                totals["input_tokens"] += i_tok
                totals["output_tokens"] += o_tok
                print(
                    f"  [{vid}] audio chunk {done_cnt:02d}/{len(chunks):02d} "
                    f"({ch['t0']:.0f}-{ch['t1']:.0f}s, {len(ch['segments'])} turns, {a_tok} audio_tok)",
                    flush=True,
                )
                expected_ids = {int(s["index"]) for s in ch["segments"]}
                got_turns = parsed.get("turns")
                if not isinstance(got_turns, list):
                    raise ValueError(f"[{vid}] chunk {ci}: missing 'turns' list in audio response")
                matched = 0
                for item in got_turns:
                    if not isinstance(item, dict) or "i" not in item:
                        continue
                    idx = int(item["i"])
                    if idx not in expected_ids:
                        continue
                    matched += 1
                    nl = str(item.get("nonlexical") or "").strip()
                    sa = str(item.get("speech_act") or "").strip()
                    tn = str(item.get("tone") or "").strip()
                    entry: dict[str, str] = {}
                    if nl:
                        entry["nonlexical"] = nl
                    if sa:
                        entry["speech_act"] = sa
                    if tn:
                        entry["tone"] = tn
                    if entry:
                        seg_fields[str(idx)] = entry
                if expected_ids and matched < max(1, int(len(expected_ids) * 0.75)):
                    raise ValueError(
                        f"[{vid}] chunk {ci}: audio model returned only {matched}/{len(expected_ids)} anchored turns"
                    )

                for pitem in (parsed.get("pulses") or []):
                    if not isinstance(pitem, dict) or "p" not in pitem:
                        continue
                    pid = int(pitem["p"])
                    lbl = str(pitem.get("label") or "").strip()
                    note = str(pitem.get("note") or "").strip()
                    pulse_labels[pid] = (lbl, note)

                t0 = ch["t0"]
                c_dur = ch["t1"] - t0
                for ex in (parsed.get("extra_reactions") or [])[:4]:
                    if not isinstance(ex, dict):
                        continue
                    lbl = str(ex.get("label") or "").strip()
                    spk = str(ex.get("speaker") or "").strip()
                    if not lbl:
                        continue
                    if spk not in valid_speakers:
                        spk = speakers[0] if len(speakers) == 1 else ""
                    if not spk:
                        continue
                    off = float(ex.get("t_offset") or 0.0)
                    if off < -0.5 or off > c_dur + 0.5:
                        continue
                    dur_ex = max(0.2, min(2.5, float(ex.get("dur") or 0.5)))
                    s_abs = round(max(0.0, t0 + off), 2)
                    e_abs = round(s_abs + dur_ex, 2)
                    note = str(ex.get("note") or "").strip()
                    extra_pulses.append({"start": s_abs, "end": e_abs, "speaker": spk, "label": lbl, "note": note})

    on_set = default_on if default_on is not None else ({"nonlexical", "tone"} if lang == "en" else {"nonlexical"})
    tracks_meta = [{**t, "defaultOn": t["id"] in on_set} for t in TRACK_DEFS]
    tracks_doc = {
        "version": 1,
        "video_id": vid,
        "language": lang,
        "model": model,
        "tracks": tracks_meta,
        "segments": dict(sorted(seg_fields.items(), key=lambda kv: int(kv[0]))),
    }

    # Build enriched overlaps_doc: keep existing pulses (with labels where heard) + non-colliding extra_reactions
    merged_pulses: list[dict] = []
    for pid, p in enumerate(raw_pulses):
        out_p = {
            "start": round(float(p["start"]), 2),
            "end": round(float(p["end"]), 2),
            "speaker": p["speaker"],
        }
        lbl, note = pulse_labels.get(pid, ("", ""))
        if lbl:
            out_p["label"] = lbl
        if note:
            out_p["note"] = note
        merged_pulses.append(out_p)
    for ex in extra_pulses:
        collides = any(
            mp["speaker"] == ex["speaker"] and abs(mp["start"] - ex["start"]) < 0.75
            for mp in merged_pulses
        )
        if not collides:
            merged_pulses.append(ex)
    merged_pulses.sort(key=lambda x: (x["start"], x["end"]))

    overlaps_out = {
        "acoustic_overlaps": list(ov_in.get("acoustic_overlaps") or []),
        "vocal_pulses": merged_pulses,
    }

    nonlex_turns = sum(1 for v in seg_fields.values() if v.get("nonlexical"))
    labeled_pulses = sum(1 for p in merged_pulses if p.get("label"))
    stats = {
        "video_id": vid,
        "language": lang,
        "model": model,
        "chunks": totals["chunks"],
        "segments_annotated": len(seg_fields),
        "turns_with_nonlexical": nonlex_turns,
        "pulses_total": len(merged_pulses),
        "pulses_labeled": labeled_pulses,
        "extra_reactions_added": len(merged_pulses) - len(raw_pulses),
        "audio_tokens": totals["audio_tokens"],
        "input_tokens": totals["input_tokens"],
        "output_tokens": totals["output_tokens"],
        "seconds": round(time.monotonic() - t_start, 1),
    }
    return tracks_doc, overlaps_out, stats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("target", help="YouTube URL or archived video id")
    ap.add_argument("--data", type=Path, default=paths.default_data_dir())
    ap.add_argument("--model", default="gpt-audio-1.5")
    ap.add_argument("--context", default="")
    ap.add_argument("--overlaps", type=Path, default=None)
    ap.add_argument("--prosody", type=Path, default=None)
    ap.add_argument("--chunk-sec", type=float, default=50.0)
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--clip-start", type=float, default=None)
    ap.add_argument("--clip-end", type=float, default=None)
    ap.add_argument(
        "--default-on",
        default="",
        help="Comma-separated track IDs to enable by default (e.g. nonlexical,speech_act,tone)",
    )
    ap.add_argument("--out-tracks", type=Path, default=None)
    ap.add_argument("--out-overlaps", type=Path, default=None)
    args = ap.parse_args(argv)

    data_dir = args.data.expanduser().resolve()
    vid = paths.parse_video_id(args.target)
    tpath = paths.transcript_json_path(data_dir, vid)
    spath = paths.soundtrack_path(data_dir, vid)
    if not tpath.is_file():
        raise FileNotFoundError(f"missing transcript: {tpath}")
    if not spath.is_file():
        raise FileNotFoundError(f"missing soundtrack: {spath}")

    cfg = settings.load_settings()["english"]
    api_key = (cfg.get("api_key") or "").strip()
    if cfg.get("provider") != "openai" or not api_key:
        raise llm.LLMError("settings.json: english.provider='openai' with a non-empty api_key is required for gpt-audio")

    tr_doc = json.loads(tpath.read_text(encoding="utf-8"))
    ov_doc = json.loads(args.overlaps.read_text(encoding="utf-8")) if args.overlaps else None
    pr_path = args.prosody or (paths.condensed_dir(data_dir, vid) / "prosody.json")
    pr_doc = json.loads(pr_path.read_text(encoding="utf-8")) if pr_path.is_file() else None
    default_on = {x.strip() for x in args.default_on.split(",") if x.strip()} if args.default_on.strip() else None

    tracks_doc, overlaps_out, stats = build_audio_pragmatics(
        tr_doc,
        spath,
        api_key=api_key,
        model=args.model,
        context=args.context,
        overlaps_doc=ov_doc,
        prosody_doc=pr_doc,
        chunk_sec=args.chunk_sec,
        concurrency=args.concurrency,
        clip_start=args.clip_start,
        clip_end=args.clip_end,
        default_on=default_on,
    )

    out_tracks = args.out_tracks or (paths.condensed_dir(data_dir, vid) / "audio_tracks.json")
    out_overlaps = args.out_overlaps or (paths.condensed_dir(data_dir, vid) / "audio_overlaps.json")
    out_tracks.parent.mkdir(parents=True, exist_ok=True)
    out_tracks.write_text(json.dumps(tracks_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    out_overlaps.write_text(json.dumps(overlaps_out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    stats["out_tracks"] = str(out_tracks)
    stats["out_overlaps"] = str(out_overlaps)
    print(json.dumps(stats, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
