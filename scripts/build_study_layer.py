#!/usr/bin/env python3
"""Build a multi-layer English study JSON for a non-English archived video.

Generates both English target layers required by scripts/export_overlap_page.py:
- Word-by-word English: per-word literal glosses aligned to spoken timestamps,
  linked to a deduplicated vocabulary table with grammar role and connotation notes.
- Translated English: natural, conventional English translation of each turn.

Optional extra layers:
- Pronunciation readings / ruby pairs (auto-enabled for Japanese and Mandarin, or --ruby).
- Neutral standard-language rewrite (auto-enabled for regional dialects such as --dialect ar,
  or --standard-rewrite).

Usage:
    .venv/bin/python scripts/build_study_layer.py <video_id> [--context "..."] [--out path/to/study.json]
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import re
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from yt_archive import llm, settings
from yt_archive.paths import (
    condensed_dir,
    default_data_dir,
    parse_video_id,
    transcript_json_path,
)

DEFAULT_CHUNK_SIZE = 22
CONTEXT_BEFORE = 3

_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\u3005]")
_EDGE_PUNCT_RE = re.compile(r"^[「『（(\[\"'¿¡\s]+|[、。？！?!.,…;:「」『』（）()\]\"'\s]+$")
_TRAIL_PUNCT_RE = re.compile(r"^([^、。？！?!.,…;:「」『』（）()\]\"'\s]+)(.*)$")

_LANG_NAMES = {
    "es": "Spanish",
    "ja": "Japanese",
    "zh": "Mandarin Chinese",
    "fr": "French",
    "de": "German",
    "ko": "Korean",
    "pt": "Portuguese",
    "it": "Italian",
    "ru": "Russian",
    "vi": "Vietnamese",
    "ar": "Arabic",
}

_DIFF_RANK = {
    "basic": 0,
    "n3": 1,
    "b1": 1,
    "n2": 2,
    "b2": 2,
    "n1": 3,
    "c1": 3,
    "slang": 4,
    "econ": 4,
    "domain": 5,
    "mtg": 5,
    "ar": 5,
}


def _base_lang(lang: str) -> str:
    return (lang or "").strip().lower().split("-")[0]


def is_english_language(lang: str) -> bool:
    return _base_lang(lang) == "en"


def is_cjk_language(lang: str) -> bool:
    return _base_lang(lang) in ("ja", "zh")


def _norm_key(text: str) -> str:
    return "".join(ch for ch in (text or "").lower() if ch.isalnum())


def _to_hiragana(text: str) -> str:
    return "".join(
        chr(ord(ch) - 0x60) if 0x30A1 <= ord(ch) <= 0x30F6 else ch
        for ch in (text or "")
    )


def _is_kana(ch: str) -> bool:
    o = ord(ch)
    return (0x3041 <= o <= 0x3096) or (0x30A1 <= o <= 0x30F6) or ch == "ー"


def build_ruby_pairs(surface: str, reading: str, lang: str) -> list[list[str]]:
    """Split a surface token and reading into [[text, ruby], ...] pairs without external dicts."""
    surf = (surface or "").strip()
    read = (reading or "").strip()
    if not surf or not read:
        return []
    base = _base_lang(lang)
    if base == "ja":
        has_kanji = bool(_CJK_CHAR_RE.search(surf))
        has_latin = any(ch.isascii() and ch.isalnum() for ch in surf)
        if not has_kanji and not has_latin:
            return []
        # Peel leading/trailing punctuation first so trailing punctuation does not block okurigana matching.
        p_lead = 0
        while p_lead < len(surf) and not surf[p_lead].isalnum() and not _is_kana(surf[p_lead]):
            p_lead += 1
        p_tail = len(surf)
        while p_tail > p_lead and not surf[p_tail - 1].isalnum() and not _is_kana(surf[p_tail - 1]):
            p_tail -= 1
        inner = surf[p_lead:p_tail]
        if not inner:
            return []
        read_hira = _EDGE_PUNCT_RE.sub("", _to_hiragana(read))
        inner_hira = _to_hiragana(inner)
        if not read_hira or inner_hira == read_hira:
            return []
        lead = 0
        while (
            lead < len(inner)
            and lead < len(read_hira)
            and inner_hira[lead] == read_hira[lead]
            and _is_kana(inner[lead])
        ):
            lead += 1
        trail_s = len(inner)
        trail_r = len(read_hira)
        while (
            trail_s > lead
            and trail_r > lead
            and inner_hira[trail_s - 1] == read_hira[trail_r - 1]
            and _is_kana(inner[trail_s - 1])
        ):
            trail_s -= 1
            trail_r -= 1
        core_surf = inner[lead:trail_s]
        core_read = read_hira[lead:trail_r]
        if not core_surf or not core_read:
            return []
        pairs: list[list[str]] = []
        prefix = surf[:p_lead] + inner[:lead]
        if prefix:
            pairs.append([prefix, ""])
        pairs.append([core_surf, core_read])
        suffix = inner[trail_s:] + surf[p_tail:]
        if suffix:
            pairs.append([suffix, ""])
        return pairs

    # Mandarin pinyin or generic reading ruby: place reading over core characters, leave trailing punctuation bare.
    m = _TRAIL_PUNCT_RE.match(surf)
    if m and m.group(2):
        return [[m.group(1), read], [m.group(2), ""]]
    return [[surf, read]]


def _segment_words(seg: dict) -> list[dict]:
    """Return timed words for a segment, falling back to proportional split if words are absent."""
    raw_words = [w for w in (seg.get("words") or []) if str(w.get("word") or "").strip()]
    if raw_words:
        return [
            {
                "word": str(w["word"]).strip(),
                "start": float(w["start"] if w.get("start") is not None else seg.get("start") or 0.0),
                "end": float(w["end"] if w.get("end") is not None else w.get("start") or seg.get("end") or 0.0),
            }
            for w in raw_words
        ]
    parts = [p for p in str(seg.get("text") or "").strip().split() if p]
    if not parts:
        return []
    t0 = float(seg.get("start") or 0.0)
    t1 = max(float(seg.get("end") or t0), t0 + 0.1)
    weights = [max(1, len(_norm_key(p))) for p in parts]
    total = sum(weights) or 1
    out = []
    acc = 0
    for part, wt in zip(parts, weights):
        s = t0 + (t1 - t0) * (acc / total)
        acc += wt
        e = t0 + (t1 - t0) * (acc / total)
        out.append({"word": part, "start": s, "end": max(s + 0.04, e)})
    return out


def _align_token_times(seg: dict, tokens: list[dict]) -> list[dict]:
    """Assign [s, e] timestamps to LLM-segmented tokens using raw word timings when available."""
    raw_words = seg.get("words") or []
    t0 = float(seg.get("start") or 0.0)
    t1 = max(float(seg.get("end") or t0), t0 + 0.1)
    if not tokens:
        return []
    char_times: list[tuple[float, float]] = []
    for w in raw_words:
        txt = re.sub(r"\s+", "", str(w.get("word") or ""))
        if not txt:
            continue
        ws = float(w.get("start") if w.get("start") is not None else t0)
        we = max(float(w.get("end") if w.get("end") is not None else ws), ws + 0.02)
        n = len(txt)
        for k in range(n):
            char_times.append((ws + (we - ws) * (k / n), ws + (we - ws) * ((k + 1) / n)))

    weights = [max(1, len(_norm_key(str(tok.get("w") or "")))) for tok in tokens]
    total_w = sum(weights) or 1
    out = []
    acc = 0
    n_chars = len(char_times)
    for tok, wt in zip(tokens, weights):
        f0 = acc / total_w
        acc += wt
        f1 = acc / total_w
        if n_chars >= 2:
            i0 = min(n_chars - 1, int(round(f0 * (n_chars - 1))))
            i1 = min(n_chars - 1, max(i0, int(round(f1 * (n_chars - 1)))))
            s = char_times[i0][0]
            e = char_times[i1][1]
        else:
            s = t0 + f0 * (t1 - t0)
            e = t0 + f1 * (t1 - t0)
        s = max(t0, min(t1, s))
        e = max(s + 0.04, min(t1 + 0.05, e))
        out.append({**tok, "s": round(s, 2), "e": round(e, 2)})
    return out


def _diff_tiers(lang: str, dialect: str, use_ruby: bool) -> list[str]:
    base = _base_lang(lang)
    if use_ruby:
        return ["basic", "n3", "n2", "n1", "slang", "domain"]
    if base == "es" and dialect.strip().lower() == "ar":
        return ["basic", "b1", "b2", "c1", "ar", "econ"]
    return ["basic", "b1", "b2", "c1", "slang", "domain"]


def _word_mode_schema(include_std: bool, diff_enum: list[str]) -> dict:
    seg_props: dict = {
        "i": {"type": "integer"},
        "en": {"type": "string"},
        "glosses": {"type": "array", "items": {"type": "string"}},
    }
    seg_req = ["i", "en", "glosses"]
    if include_std:
        seg_props["std"] = {"type": "string"}
        seg_req.append("std")

    vocab_props: dict = {
        "base": {"type": "string"},
        "diff": {"type": "string", "enum": diff_enum},
        "gloss": {"type": "string"},
        "role": {"type": "string"},
        "note": {"type": "string"},
        "seg_indices": {"type": "array", "items": {"type": "integer"}},
    }
    vocab_req = ["base", "diff", "gloss", "role", "note", "seg_indices"]
    if include_std:
        vocab_props["neutral"] = {"type": "string"}
        vocab_req.append("neutral")

    return {
        "type": "object",
        "properties": {
            "segments": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": seg_props,
                    "required": seg_req,
                    "additionalProperties": False,
                },
            },
            "vocab": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": vocab_props,
                    "required": vocab_req,
                    "additionalProperties": False,
                },
            },
        },
        "required": ["segments", "vocab"],
        "additionalProperties": False,
    }


def _ruby_mode_schema(include_std: bool, diff_enum: list[str]) -> dict:
    seg_props: dict = {
        "i": {"type": "integer"},
        "text": {"type": "string"},
        "en": {"type": "string"},
        "tokens": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "w": {"type": "string"},
                    "reading": {"type": "string"},
                    "g": {"type": "string"},
                    "base": {"type": "string"},
                    "base_reading": {"type": "string"},
                    "role": {"type": "string"},
                    "diff": {"type": "string", "enum": diff_enum},
                    "note": {"type": "string"},
                },
                "required": ["w", "reading", "g", "base", "base_reading", "role", "diff", "note"],
                "additionalProperties": False,
            },
        },
    }
    seg_req = ["i", "text", "en", "tokens"]
    if include_std:
        seg_props["std"] = {"type": "string"}
        seg_req.append("std")

    return {
        "type": "object",
        "properties": {
            "segments": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": seg_props,
                    "required": seg_req,
                    "additionalProperties": False,
                },
            },
        },
        "required": ["segments"],
        "additionalProperties": False,
    }


def _word_mode_prompt(lang: str, dialect: str, context: str, include_std: bool, diff_enum: list[str]) -> str:
    base = _base_lang(lang)
    lang_label = _LANG_NAMES.get(base, lang)
    if dialect:
        lang_label = f"{lang_label} (regional dialect: {dialect})"
    ctx_line = f"Context: {context.strip()}\n\n" if context.strip() else ""
    std_rule = ""
    neutral_rule = ""
    if include_std:
        std_rule = (
            '2. "std": Rewrite into neutral standard wording, changing ONLY regional/dialect '
            "conjugations, idioms, or local shorthand while preserving the exact meaning.\n"
        )
        neutral_rule = '   - "neutral": neutral standard equivalent (or "" if already standard)\n'
    return (
        f"You are an expert {lang_label}-to-English linguist preparing an interactive English-learner "
        "study transcript.\n"
        f"{ctx_line}"
        "For EACH target segment {i, speaker, words: [w0, w1, ...], text} (NEVER output context-only lines):\n"
        '1. "en": Natural, conventional, fluent English translation preserving tone, humor, register, and meaning.\n'
        f"{std_rule}"
        '3. "glosses": Array of SHORT (1-3 word) raw/literal English glosses with the EXACT SAME LENGTH as '
        '"words" (glosses[k] literally translates words[k] in context; keep punctuation stripped; '
        'for short function words use crisp glosses like "the", "to", "that", "of", "for", "me", "it").\n'
        '4. "vocab": Extract notable colloquialisms/idioms, domain terms, expressive discourse markers, '
        "and intermediate/advanced vocabulary from this chunk (skip trivial basic function words unless "
        "used idiomatically). For each vocab item:\n"
        '   - "base": surface or citation form as spoken\n'
        f"{neutral_rule}"
        f'   - "diff": one of {", ".join(diff_enum)}\n'
        '   - "gloss": concise English meaning\n'
        '   - "role": brief English grammar or register tag (e.g. "discourse marker", "slang", '
        '"idiom", "colloquial", "verb, subjunctive", "voseo verb", "filler / hedge", "domain term")\n'
        '   - "note": 1 concise English sentence explaining connotation, register, or pragmatic nuance\n'
        '   - "seg_indices": list of segment indices i in this chunk where it appears.\n\n'
        "Return EVERY target segment index i in strict JSON matching the schema."
    )


def _ruby_mode_prompt(lang: str, dialect: str, context: str, include_std: bool, diff_enum: list[str]) -> str:
    base = _base_lang(lang)
    lang_label = _LANG_NAMES.get(base, lang)
    if dialect:
        lang_label = f"{lang_label} (dialect: {dialect})"
    ctx_line = f"Context: {context.strip()}\n\n" if context.strip() else ""
    if base == "ja":
        reading_desc = (
            "Context-accurate HIRAGANA reading whenever the token contains kanji, numerals, or letters "
            '(matching written okurigana; "" for pure kana or punctuation).'
        )
    elif base == "zh":
        reading_desc = 'Tone-marked Pinyin reading (e.g. "nǐ hǎo") for characters ("" for punctuation).'
    else:
        reading_desc = 'Pronunciation guide for the token ("" for punctuation).'
    std_rule = (
        '2. "std": Neutral standard wording rewrite preserving exact meaning.\n'
        if include_std
        else ""
    )
    return (
        f"You are an expert {lang_label}-to-English linguist preparing an interactive English-learner "
        "study transcript.\n"
        f"{ctx_line}"
        "For EACH target segment [i] (NEVER output context-only lines):\n"
        '1. "text": Clean source-language text of what was spoken (keep casual tone, fillers, contractions).\n'
        f"{std_rule}"
        '3. "en": Natural, conventional, fluent English translation preserving tone, hedging, and register.\n'
        '4. "tokens": Ordered word/chunk tokens whose "w" strings concatenate to "text" (ignoring spaces):\n'
        '   - "w": token surface text\n'
        f'   - "reading": {reading_desc}\n'
        '   - "g": SHORT (1-4 word) raw/literal English gloss in context ("" only for pure punctuation)\n'
        '   - "base": citation/dictionary form ("" for punctuation)\n'
        '   - "base_reading": reading of "base" (or "" when unnecessary)\n'
        '   - "role": brief English grammar/register tag (e.g. "noun", "verb, passive", "particle: topic", '
        '"discourse marker", "slang", "humble", "polite", "domain term")\n'
        f'   - "diff": one of {", ".join(diff_enum)}\n'
        '   - "note": short English explanation (<= 140 chars) of connotation/register/nuance when helpful, else ""\n\n'
        "Return EVERY target segment index i in strict JSON matching the schema."
    )


def _call_word_chunk(
    llm_cfg: dict,
    sys_prompt: str,
    schema: dict,
    all_segs: list[dict],
    indices: list[int],
    *,
    ask_fn,
    repair_note: str = "",
) -> dict:
    first_pos = indices[0]
    ctx = [
        {"i": s["index"], "speaker": s.get("speaker") or "", "text": s.get("text") or ""}
        for s in all_segs[max(0, first_pos - CONTEXT_BEFORE) : first_pos]
        if s["index"] not in {all_segs[p]["index"] for p in indices}
    ]
    targets = []
    for pos in indices:
        s = all_segs[pos]
        words = [w["word"] for w in _segment_words(s)]
        targets.append(
            {
                "i": s["index"],
                "speaker": s.get("speaker") or "",
                "words": words,
                "word_count": len(words),
                "text": s.get("text") or "",
            }
        )
    parts = []
    if repair_note:
        parts.append(repair_note)
    if ctx:
        parts.append("Preceding context (reference only, DO NOT output):\n" + json.dumps(ctx, ensure_ascii=False))
    parts.append(
        "Target segments (output every index i with non-empty en and glosses of exact length word_count):\n"
        + json.dumps(targets, ensure_ascii=False)
    )
    ans = ask_fn(llm_cfg, sys_prompt, "\n\n".join(parts), schema)
    return ans.data


def _call_ruby_chunk(
    llm_cfg: dict,
    sys_prompt: str,
    schema: dict,
    all_segs: list[dict],
    indices: list[int],
    *,
    ask_fn,
    repair_note: str = "",
) -> dict:
    first_pos = indices[0]
    ctx_lines = [
        f"[{s['index']}] ({s.get('speaker') or ''}) {s.get('text') or ''}"
        for s in all_segs[max(0, first_pos - CONTEXT_BEFORE) : first_pos]
        if s["index"] not in {all_segs[p]["index"] for p in indices}
    ]
    target_lines = [
        f"[{all_segs[p]['index']}] ({all_segs[p].get('speaker') or ''}) {all_segs[p].get('text') or ''}"
        for p in indices
    ]
    parts = []
    if repair_note:
        parts.append(repair_note)
    if ctx_lines:
        parts.append("Preceding context (reference only, DO NOT output):\n" + "\n".join(ctx_lines))
    parts.append("Target segments (output every index i with non-empty en and tokens):\n" + "\n".join(target_lines))
    ans = ask_fn(llm_cfg, sys_prompt, "\n\n".join(parts), schema)
    return ans.data


def _needs_word_repair(seg: dict, enr: dict | None, include_std: bool) -> bool:
    if not str(seg.get("text") or "").strip():
        return False
    if not enr:
        return True
    if not str(enr.get("en") or "").strip():
        return True
    if include_std and not str(enr.get("std") or "").strip():
        return True
    words = _segment_words(seg)
    glosses = enr.get("glosses") or []
    if words and (len(glosses) != len(words) or not any(str(g or "").strip() for g in glosses)):
        return True
    return False


def _needs_ruby_repair(seg: dict, enr: dict | None, include_std: bool) -> bool:
    if not str(seg.get("text") or "").strip():
        return False
    if not enr:
        return True
    if not str(enr.get("en") or "").strip():
        return True
    if include_std and not str(enr.get("std") or "").strip():
        return True
    toks = enr.get("tokens") or []
    if not toks or not any(str(t.get("g") or "").strip() for t in toks):
        return True
    return False


def build_study_doc(
    transcript_doc: dict,
    llm_cfg: dict,
    *,
    language: str = "",
    dialect: str = "",
    context: str = "",
    standard_rewrite: bool | None = None,
    ruby: bool | None = None,
    overlaps_doc: dict | None = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    concurrency: int | None = None,
    ask_fn=llm.ask_json,
    progress_cb=None,
) -> dict:
    """Build a validated study JSON document with Word-by-word English and Translated English."""
    lang = (language or transcript_doc.get("language") or "").strip().lower()
    if not lang:
        raise ValueError(
            "Transcript has no 'language' field; pass --language (e.g. --language es, ja, zh)."
        )
    if is_english_language(lang):
        raise ValueError(
            f"Refusing to build non-English study layer for English transcript (language={lang!r})."
        )
    segs = list(transcript_doc.get("segments") or [])
    if not segs:
        raise ValueError("Transcript has no segments.")
    if chunk_size < 1:
        raise ValueError(f"chunk_size must be >= 1, got {chunk_size}")

    # Normalize missing segment indices cleanly.
    norm_segs = []
    for pos, seg in enumerate(segs):
        copy = dict(seg)
        copy["index"] = int(seg.get("index", pos))
        norm_segs.append(copy)

    use_ruby = is_cjk_language(lang) if ruby is None else bool(ruby)
    use_std = (dialect.strip().lower() == "ar") if standard_rewrite is None else bool(standard_rewrite)
    diff_enum = _diff_tiers(lang, dialect, use_ruby)

    chunks = [
        list(range(i, min(len(norm_segs), i + chunk_size)))
        for i in range(0, len(norm_segs), chunk_size)
    ]
    req_conc = concurrency if concurrency is not None else int(llm_cfg.get("concurrency") or 6)
    workers = 1 if llm_cfg.get("provider") == "ollama" else max(1, min(len(chunks), req_conc))

    if use_ruby:
        schema = _ruby_mode_schema(use_std, diff_enum)
        sys_prompt = _ruby_mode_prompt(lang, dialect, context, use_std, diff_enum)
        caller = _call_ruby_chunk
    else:
        schema = _word_mode_schema(use_std, diff_enum)
        sys_prompt = _word_mode_prompt(lang, dialect, context, use_std, diff_enum)
        caller = _call_word_chunk

    raw_results: list[dict] = [{} for _ in chunks]
    if workers == 1:
        for ci, idxs in enumerate(chunks):
            raw_results[ci] = caller(llm_cfg, sys_prompt, schema, norm_segs, idxs, ask_fn=ask_fn)
            if progress_cb:
                progress_cb(ci + 1, len(chunks), len(idxs))
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {
                pool.submit(caller, llm_cfg, sys_prompt, schema, norm_segs, idxs, ask_fn=ask_fn): (ci, len(idxs))
                for ci, idxs in enumerate(chunks)
            }
            done = 0
            for fut in as_completed(futs):
                ci, sz = futs[fut]
                raw_results[ci] = fut.result()
                done += 1
                if progress_cb:
                    progress_cb(done, len(chunks), sz)

    by_i: dict[int, dict] = {}
    vocab_raw: list[dict] = []
    for res in raw_results:
        for s in res.get("segments") or []:
            by_i[int(s["i"])] = s
        for v in res.get("vocab") or []:
            vocab_raw.append(v)

    # Single repair pass for any missing/incomplete segments.
    repair_positions = [
        pos
        for pos, seg in enumerate(norm_segs)
        if (
            _needs_ruby_repair(seg, by_i.get(seg["index"]), use_std)
            if use_ruby
            else _needs_word_repair(seg, by_i.get(seg["index"]), use_std)
        )
    ]
    if repair_positions:
        repair_note = (
            "REPAIR PASS: The previous response omitted or returned incomplete English/glosses for these "
            "segments. Output EVERY listed segment with non-empty 'en' and complete word glosses."
        )
        for start in range(0, len(repair_positions), chunk_size):
            batch = repair_positions[start : start + chunk_size]
            rep = caller(
                llm_cfg, sys_prompt, schema, norm_segs, batch, ask_fn=ask_fn, repair_note=repair_note
            )
            for s in rep.get("segments") or []:
                by_i[int(s["i"])] = s
            for v in rep.get("vocab") or []:
                vocab_raw.append(v)

    if use_ruby:
        study_segs, vocab_list = _assemble_ruby_study(norm_segs, by_i, lang, use_std)
    else:
        study_segs, vocab_list = _assemble_word_study(norm_segs, by_i, vocab_raw, lang, use_std)

    out_doc: dict = {
        "version": 1,
        "language": lang,
        "segments": study_segs,
        "vocab": vocab_list,
    }
    if dialect.strip():
        out_doc["dialect"] = dialect.strip().lower()
    if overlaps_doc:
        if overlaps_doc.get("acoustic_overlaps"):
            out_doc["acoustic_overlaps"] = overlaps_doc["acoustic_overlaps"]
        if overlaps_doc.get("vocal_pulses"):
            out_doc["vocal_pulses"] = overlaps_doc["vocal_pulses"]
    return out_doc


def _assemble_word_study(
    segs: list[dict],
    by_i: dict[int, dict],
    vocab_raw: list[dict],
    lang: str,
    use_std: bool,
) -> tuple[list[dict], list[dict]]:
    seg_by_i = {s["index"]: s for s in segs}
    vocab_map: dict[str, dict] = {}
    for v in vocab_raw:
        base = str(v.get("base") or "").strip()
        k = _norm_key(base)
        if not base or not k:
            continue
        times = []
        for si in v.get("seg_indices") or []:
            ref = seg_by_i.get(int(si))
            if ref:
                times.append(round(float(ref.get("start") or 0.0), 1))
        diff = str(v.get("diff") or "b2").strip()
        gloss = str(v.get("gloss") or "").strip()
        role = str(v.get("role") or "").strip()
        note = str(v.get("note") or "").strip()
        neutral = str(v.get("neutral") or "").strip()
        if k not in vocab_map:
            vocab_map[k] = {
                "base": base,
                "kana": neutral,
                "diff": diff,
                "gloss": gloss,
                "role": role,
                "note": note,
                "times": times,
            }
        else:
            cur = vocab_map[k]
            cur["times"].extend(times)
            if _DIFF_RANK.get(diff, 0) > _DIFF_RANK.get(cur["diff"], 0):
                cur["diff"] = diff
            if len(note) > len(cur["note"]):
                cur["note"] = note
            if not cur["kana"] and neutral:
                cur["kana"] = neutral
            if not cur["gloss"] and gloss:
                cur["gloss"] = gloss

    vocab_list: list[dict] = []
    key_to_vid: dict[str, int] = {}
    for vid_idx, (k, v) in enumerate(
        sorted(vocab_map.items(), key=lambda kv: (min(kv[1]["times"]) if kv[1]["times"] else 999999.0, kv[0]))
    ):
        uniq_times = sorted(set(v["times"]))
        vocab_list.append(
            {
                "id": vid_idx,
                "base": v["base"],
                "ruby": "",
                "kana": v["kana"],
                "romaji": "",
                "diff": v["diff"],
                "gloss": v["gloss"],
                "role": v["role"],
                "note": v["note"],
                "count": max(1, len(uniq_times)),
                "times": uniq_times,
            }
        )
        key_to_vid[k] = vid_idx
        for part in v["base"].split():
            pk = _norm_key(part)
            if len(pk) >= 5 and pk not in key_to_vid:
                key_to_vid[pk] = vid_idx

    study_segs: list[dict] = []
    missing_en: list[int] = []
    missing_gloss: list[int] = []
    missing_std: list[int] = []
    text_key = "es" if _base_lang(lang) == "es" else "text"

    for seg in segs:
        idx = seg["index"]
        raw_txt = str(seg.get("text") or "").strip()
        enr = by_i.get(idx) or {}
        en_txt = str(enr.get("en") or "").strip()
        std_txt = str(enr.get("std") or "").strip()
        words = _segment_words(seg)
        glosses = enr.get("glosses") or []
        tokens = []
        for wi, w in enumerate(words):
            w_txt = w["word"]
            g_txt = str(glosses[wi]).strip() if wi < len(glosses) else ""
            wk = _norm_key(w_txt)
            tokens.append(
                {
                    "s": round(w["start"], 2),
                    "e": round(w["end"], 2),
                    "w": w_txt,
                    "g": g_txt,
                    "v": key_to_vid.get(wk, -1),
                }
            )
        if raw_txt:
            if not en_txt:
                missing_en.append(idx)
            if words and not any(t["g"] for t in tokens):
                missing_gloss.append(idx)
            if use_std and not std_txt:
                missing_std.append(idx)
        entry: dict = {
            "i": idx,
            text_key: raw_txt,
            "en": en_txt,
            "tokens": tokens,
        }
        if use_std:
            entry["std"] = std_txt
        study_segs.append(entry)

    if missing_en or missing_gloss or missing_std:
        problems = []
        if missing_en:
            problems.append(f"missing Translated English on segments {missing_en[:10]}")
        if missing_gloss:
            problems.append(f"missing Word-by-word English glosses on segments {missing_gloss[:10]}")
        if missing_std:
            problems.append(f"missing standard rewrite on segments {missing_std[:10]}")
        raise RuntimeError("Study generation incomplete after repair: " + "; ".join(problems))
    return study_segs, vocab_list


def _assemble_ruby_study(
    segs: list[dict],
    by_i: dict[int, dict],
    lang: str,
    use_std: bool,
) -> tuple[list[dict], list[dict]]:
    base_lang = _base_lang(lang)
    vocab_by_key: dict[tuple[str, str], dict] = {}
    vocab_list: list[dict] = []

    def intern_vocab(tok: dict, start_t: float) -> int:
        raw_base = str(tok.get("base") or "").strip() or str(tok.get("w") or "").strip()
        clean_base = _EDGE_PUNCT_RE.sub("", raw_base)
        if not clean_base:
            return -1
        read_raw = str(tok.get("base_reading") or "").strip() or str(tok.get("reading") or "").strip()
        if base_lang == "ja":
            read_norm = _to_hiragana(read_raw)
        else:
            read_norm = read_raw
        role = str(tok.get("role") or "").strip()
        gloss = str(tok.get("g") or "").strip()
        diff = str(tok.get("diff") or "basic").strip()
        note = str(tok.get("note") or "").strip()
        key = (clean_base, read_norm or clean_base)
        if key not in vocab_by_key:
            ruby_pairs = build_ruby_pairs(clean_base, read_norm, lang)
            is_latin_read = bool(read_norm) and all(ord(c) < 0x0370 or c in "āáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜü" for c in read_norm)
            entry = {
                "id": len(vocab_list),
                "base": clean_base,
                "ruby": ruby_pairs if any(r for _, r in ruby_pairs) else "",
                "kana": read_norm if (read_norm and read_norm != clean_base and not is_latin_read) else "",
                "romaji": read_norm if is_latin_read else "",
                "diff": diff,
                "gloss": gloss,
                "role": role,
                "note": note,
                "count": 0,
                "times": [],
            }
            vocab_by_key[key] = entry
            vocab_list.append(entry)
        entry = vocab_by_key[key]
        entry["count"] += 1
        t_r = round(float(start_t), 1)
        if not entry["times"] or t_r - entry["times"][-1] >= 4.0:
            entry["times"].append(t_r)
        if _DIFF_RANK.get(diff, 0) > _DIFF_RANK.get(entry["diff"], 0):
            entry["diff"] = diff
        if len(note) > len(entry["note"]):
            entry["note"] = note
        if not entry["gloss"] and gloss:
            entry["gloss"] = gloss
        return entry["id"]

    study_segs: list[dict] = []
    missing_en: list[int] = []
    missing_gloss: list[int] = []
    missing_std: list[int] = []
    text_key = "ja" if base_lang == "ja" else "text"

    for seg in segs:
        idx = seg["index"]
        raw_txt = str(seg.get("text") or "").strip()
        enr = by_i.get(idx) or {}
        en_txt = str(enr.get("en") or "").strip()
        std_txt = str(enr.get("std") or "").strip()
        clean_txt = str(enr.get("text") or raw_txt).strip()
        timed_toks = _align_token_times(seg, enr.get("tokens") or [])
        out_toks = []
        for tok in timed_toks:
            w_txt = str(tok.get("w") or "").strip()
            if not w_txt:
                continue
            read_txt = str(tok.get("reading") or "").strip()
            ruby_pairs = build_ruby_pairs(w_txt, read_txt, lang)
            vid = intern_vocab(tok, tok["s"])
            out_toks.append(
                {
                    "s": tok["s"],
                    "e": tok["e"],
                    "w": w_txt,
                    "ruby": ruby_pairs if any(r for _, r in ruby_pairs) else "",
                    "g": str(tok.get("g") or "").strip(),
                    "v": vid,
                }
            )
        if raw_txt:
            if not en_txt:
                missing_en.append(idx)
            if not any(t["g"] for t in out_toks):
                missing_gloss.append(idx)
            if use_std and not std_txt:
                missing_std.append(idx)
        entry: dict = {
            "i": idx,
            text_key: clean_txt,
            "en": en_txt,
            "tokens": out_toks,
        }
        if use_std:
            entry["std"] = std_txt
        study_segs.append(entry)

    if missing_en or missing_gloss or missing_std:
        problems = []
        if missing_en:
            problems.append(f"missing Translated English on segments {missing_en[:10]}")
        if missing_gloss:
            problems.append(f"missing Word-by-word English glosses on segments {missing_gloss[:10]}")
        if missing_std:
            problems.append(f"missing standard rewrite on segments {missing_std[:10]}")
        raise RuntimeError("Study generation incomplete after repair: " + "; ".join(problems))
    return study_segs, vocab_list


def build_study_file(
    data_dir: Path,
    video_id: str,
    *,
    out_path: Path | None = None,
    language: str = "",
    dialect: str = "",
    context: str = "",
    standard_rewrite: bool | None = None,
    ruby: bool | None = None,
    overlaps: Path | None = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    concurrency: int | None = None,
    settings_path: Path | None = None,
    ask_fn=llm.ask_json,
    check_llm: bool = True,
) -> dict:
    """Load an archived transcript, generate study JSON via configured LLM, and write it."""
    vid = parse_video_id(video_id)
    tpath = transcript_json_path(data_dir, vid)
    if not tpath.is_file():
        raise FileNotFoundError(f"missing transcript: {tpath}")
    tr_doc = json.loads(tpath.read_text(encoding="utf-8"))
    cfg = settings.load_settings(settings_path)["english"]
    if check_llm:
        llm.check_configured(cfg)
    ov_doc = json.loads(overlaps.read_text(encoding="utf-8")) if overlaps is not None else None

    t0 = time.monotonic()

    def _log(done: int, total: int, seg_count: int) -> None:
        print(f"  [{vid}] chunk {done:02d}/{total:02d} ({seg_count} segs)", file=sys.stderr, flush=True)

    study_doc = build_study_doc(
        tr_doc,
        cfg,
        language=language,
        dialect=dialect,
        context=context,
        standard_rewrite=standard_rewrite,
        ruby=ruby,
        overlaps_doc=ov_doc,
        chunk_size=chunk_size,
        concurrency=concurrency,
        ask_fn=ask_fn,
        progress_cb=_log,
    )
    target = out_path if out_path is not None else (condensed_dir(data_dir, vid) / "study.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(study_doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return {
        "video_id": vid,
        "language": study_doc["language"],
        "dialect": study_doc.get("dialect", ""),
        "segments": len(study_doc["segments"]),
        "vocab": len(study_doc["vocab"]),
        "seconds": round(time.monotonic() - t0, 1),
        "out_path": str(target),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("target", help="YouTube URL or archived video id")
    ap.add_argument("--data", type=Path, default=default_data_dir())
    ap.add_argument("--out", type=Path, default=None, help="Output study JSON (default: data/<id>/_condensed/study.json)")
    ap.add_argument("--language", default="", help="Override transcript language code (e.g. es, ja, zh, fr)")
    ap.add_argument("--dialect", default="", help="Optional regional dialect code (e.g. ar, es, tw)")
    ap.add_argument("--context", default="", help="Short English topic/domain description for better translations")
    ap.add_argument("--standard-rewrite", dest="standard_rewrite", action="store_true", default=None,
                    help="Also generate a neutral standard-language rewrite row")
    ap.add_argument("--no-standard-rewrite", dest="standard_rewrite", action="store_false")
    ap.add_argument("--ruby", dest="ruby", action="store_true", default=None,
                    help="Also generate pronunciation readings / ruby pairs (auto for ja/zh)")
    ap.add_argument("--no-ruby", dest="ruby", action="store_false")
    ap.add_argument("--overlaps", type=Path, default=None, help="Optional overlaps JSON to attach acoustic_overlaps/vocal_pulses")
    ap.add_argument("--chunk-size", type=int, default=DEFAULT_CHUNK_SIZE)
    ap.add_argument("--concurrency", type=int, default=None)
    args = ap.parse_args(argv)

    summary = build_study_file(
        args.data.expanduser().resolve(),
        args.target,
        out_path=args.out.expanduser().resolve() if args.out else None,
        language=args.language,
        dialect=args.dialect,
        context=args.context,
        standard_rewrite=args.standard_rewrite,
        ruby=args.ruby,
        overlaps=args.overlaps.expanduser().resolve() if args.overlaps else None,
        chunk_size=args.chunk_size,
        concurrency=args.concurrency,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
