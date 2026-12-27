"""Read what the source already says about itself before asking for media: where to look, and why.

Captions, chapters and the times written in the description say, for free, where each
topic happens in the video. Here that becomes candidate windows scored against the
user's query: standard library only, no network and nothing written.
"""

# pylint: disable=use-maxsplit-arg,too-many-locals
# Legacy: occurrences that already existed (body identical to the code before 2.6.0).

import re
import unicodedata

# Caption window: joins neighboring lines up to this many seconds.
MAX_SUBTITLE_WINDOW_S = 12.0
# Largest gap between two lines for them to count as the same window.
MAX_CUE_GAP_S = 1.5
# With no known end (open chapter, time written in the description), use this.
DEFAULT_WINDOW_S = 12.0

_TIME_RE = re.compile(r"(?:(?P<h>\d{1,3}):)?(?P<m>\d{1,2}):(?P<s>\d{2})(?:[.,](?P<ms>\d{1,3}))?")
_CUE_RE = re.compile(
    r"^(?P<start>(?:\d{1,3}:)?\d{1,2}:\d{2}[.,]\d{1,3})\s*-->\s*"
    r"(?P<end>(?:\d{1,3}:)?\d{1,2}:\d{2}[.,]\d{1,3})"
)
_TAG_RE = re.compile(r"<[^>]*>")
# "00:10 dust arrives" / "1:05 — orange sky": a time at the start of the line.
_DESCRIPTION_RE = re.compile(r"^\s*\[?((?:\d{1,3}:)?\d{1,2}:\d{2})\]?\s*[-–—:.)]?\s*(?P<text>.+)$")


def _without_tags(line):
    # After the last ">" no tag closes: a "<" there would search the rest of the line for nothing.
    end = line.rfind(">") + 1
    return _TAG_RE.sub("", line[:end]) + line[end:]


def _seconds(stamp):
    match = _TIME_RE.fullmatch(stamp.strip())
    if not match:
        return None
    hours = int(match.group("h") or 0)
    ms = (match.group("ms") or "0").ljust(3, "0")
    return hours * 3600 + int(match.group("m")) * 60 + int(match.group("s")) + int(ms) / 1000


def parse_vtt(text):
    """Cues `{start_s, end_s, text}` of a WebVTT; garbage becomes an empty list, not an exception."""
    cues = []
    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    index = 0
    while index < len(lines):
        match = _CUE_RE.match(lines[index].strip())
        index += 1
        if not match:
            continue
        start = _seconds(match.group("start"))
        end = _seconds(match.group("end"))
        body = []
        # Only a truly empty line closes the block: YouTube's automatic captions open and
        # close the cues with a line of a single space, and treating that as the end of
        # the block swallowed the first words of the whole video.
        while index < len(lines) and lines[index] != "":
            body.append(_without_tags(lines[index]).strip())
            index += 1
        spoken = " ".join(part for part in body if part).strip()
        if start is None or end is None or end <= start or not spoken:
            continue
        # Rolling automatic captions: the next cue opens again with the whole previous line
        # and only then adds the new words. Repeating that would fill the window with the
        # same words and inflate the `score` without the video saying anything more.
        if cues:
            previous = cues[-1]["text"]
            if spoken == previous:
                cues[-1]["end_s"] = end
                continue
            if spoken.startswith(previous + " "):
                # `spoken` is stripped, so what follows the repeated line is never empty.
                spoken = spoken[len(previous) + 1 :].strip()
        cues.append({"start_s": start, "end_s": end, "text": spoken})
    return cues


# Optional WebVTT header: `Language: pt-BR` right after `WEBVTT`.
_VTT_LANGUAGE_RE = re.compile(r"^\s*Language\s*:\s*([A-Za-z]{2,3}(?:[-_][A-Za-z0-9]+)*)\s*$", re.MULTILINE)

# Short words that exist in only one of the two languages. This is not a language detector:
# it is enough to notice that the person's sentence and the captions do not match.
_PT_MARKERS = frozenset(
    [
        "de",
        "da",
        "do",
        "das",
        "dos",
        "que",
        "nao",
        "para",
        "com",
        "uma",
        "como",
        "quando",
        "onde",
        "porque",
        "isso",
        "essa",
        "esse",
        "pelo",
        "pela",
        "num",
        "numa",
        "mas",
        "ele",
        "ela",
        "eles",
        "elas",
        "voce",
        "nos",
        "entao",
        "ja",
        "tambem",
        "sobre",
        "ate",
        "sem",
        "muito",
        "ser",
        "esta",
        "estao",
        "foi",
        "sao",
        "tem",
    ]
)
_EN_MARKERS = frozenset(
    [
        "the",
        "of",
        "and",
        "to",
        "in",
        "that",
        "for",
        "with",
        "this",
        "these",
        "those",
        "from",
        "have",
        "has",
        "was",
        "were",
        "are",
        "is",
        "it",
        "its",
        "you",
        "we",
        "they",
        "there",
        "here",
        "about",
        "when",
        "where",
        "because",
        "but",
        "also",
        "into",
        "over",
    ]
)


def parse_vtt_language(text):
    """Language declared in the `Language:` header of the WebVTT, or None when there is none."""
    match = _VTT_LANGUAGE_RE.search(str(text or "")[:2000])
    return match.group(1).replace("_", "-") if match else None


def base_language(code):
    """`pt-BR` → `pt`; `und`, empty and garbage → None."""
    head = str(code or "").strip().replace("_", "-").split("-")[0].lower()
    return head if head and head.isalpha() and head not in ("und", "zxx", "mul") else None


def guess_language(text):
    """`pt`, `en` or None: a heuristic on function words, with no new dependency."""
    words = set(tokens(text))
    if not words:
        return None
    pt, en = len(words & _PT_MARKERS), len(words & _EN_MARKERS)
    if pt == en:
        return None
    return "pt" if pt > en else "en"


def source_language(probe):
    """**Spoken** language of the source, never the one of an automatic translation.

    YouTube makes translated tracks on demand, and `pt` often comes first on a source
    in English. Reading that track turned the warning around: the right query, in
    English, was accused of not being in the source's language. The order is one of trust:
    what yt-dlp marked as original, the `<code>-orig` track, and only then the single
    track that is left, which then has nothing to be confused with.
    """
    declared = base_language(probe.get("original_lang"))
    if declared:
        return declared
    listed = [str(code) for code in (probe.get("subtitle_langs") or [])]
    for code in listed:
        if code.endswith("-orig"):
            return base_language(code[: -len("-orig")])
    bases = [base for base in (base_language(code) for code in listed) if base]
    # Two tracks and nothing saying which one is the speech: one of them is a translation, and
    # there is no way to know which. Better to give no warning than to warn the opposite.
    return bases[0] if len(set(bases)) == 1 and bases else None


def language_mismatch(probe, query):
    """(language of the source, language of the query) when both are known and different.

    Searching for a line in Portuguese inside captions in English scores zero in every
    window, and the result looks like "the source does not talk about this" when the only
    problem is the language of the query.
    """
    asked = guess_language(query)
    spoken = source_language(probe)
    if not asked or not spoken or spoken == asked:
        return None
    return (spoken, asked)


def tokens(text):
    """Normalized words: no accents, no case, no punctuation."""
    flat = unicodedata.normalize("NFKD", str(text or ""))
    flat = "".join(ch for ch in flat if not unicodedata.combining(ch)).lower()
    return [word for word in re.split(r"[^0-9a-z]+", flat) if word]


# Words that almost every sentence has, in English and in Portuguese: they do not say what a text is about.
# `s` is what is left of `rocket's`.
FUNCTION_WORDS = frozenset(
    tokens(
        "a an and are as at be but by for from he her his i in into is it its my of on or our s she that the their "
        "these they this those to was we were which with you your "
        "ao aos com da das de do dos e ela elas ele eles em essa esse esta este eu foi isso mas na nas no nos num numa "
        "o os ou para pela pelas pelo pelos por que se seu sua um uma umas uns"
    )
)


def topic_words(words):
    """The words of a query that say what it is about; all of them when it has no other."""
    return words - FUNCTION_WORDS or words


def score(query, text):
    """Fraction of the topic words of the user's query that appear in the window (0 without a query)."""
    wanted = topic_words(set(tokens(query)))
    if not wanted:
        return 0.0
    found = wanted & set(tokens(text))
    return round(len(found) / len(wanted), 4)


def description_timestamps(description):
    """`mm:ss` marks written in the description, with the text that goes with them."""
    marks = []
    for line in str(description or "").splitlines():
        match = _DESCRIPTION_RE.match(line)
        if not match:
            continue
        start = _seconds(match.group(1))
        text = match.group("text").strip()
        if start is None or not text:
            continue
        marks.append({"start_s": start, "text": text})
    return marks


def _subtitle_windows(cues):
    windows = []
    for cue in cues:
        if (
            windows
            and cue["start_s"] - windows[-1]["end_s"] <= MAX_CUE_GAP_S
            and cue["end_s"] - windows[-1]["start_s"] <= MAX_SUBTITLE_WINDOW_S
        ):
            windows[-1]["end_s"] = cue["end_s"]
            windows[-1]["text"] += " " + cue["text"]
            continue
        windows.append(dict(cue))
    return windows


def candidate_windows(probe, query=None, max_windows=3):
    """Ranges worth looking at, from the most similar to the query to the least.

    `probe` is what `social.probe_remote` returns. Without a query, nothing is scored: the order
    becomes chronological. Nothing here makes up a range past the known duration, and windows
    with the same times and source (the same range in two languages) count only once.
    """
    duration = probe.get("duration_s")
    raw = []
    # Dictionary order = order of the languages asked for. When two languages repeat the
    # same times (translated automatic captions), the first one stays: the deduplication
    # by (start, end, source) drops the second.
    for entry in (probe.get("subtitles") or {}).values():
        cues = (entry or {}).get("cues") or []
        raw.extend({**window, "source": "subtitle"} for window in _subtitle_windows(cues))
    for chapter in probe.get("chapters") or []:
        start = chapter.get("start_s")
        end = chapter.get("end_s")
        if start is None:
            continue
        raw.append(
            {
                "start_s": float(start),
                "end_s": float(end if end is not None else start + DEFAULT_WINDOW_S),
                "text": chapter.get("title") or "",
                "source": "chapter",
            }
        )
    marks = description_timestamps(probe.get("description"))
    for position, mark in enumerate(marks):
        following = marks[position + 1]["start_s"] if position + 1 < len(marks) else None
        end = min(x for x in (following, mark["start_s"] + DEFAULT_WINDOW_S) if x is not None)
        raw.append(
            {
                "start_s": mark["start_s"],
                "end_s": end,
                "text": mark["text"],
                "source": "description_timestamp",
            }
        )
    windows = []
    seen = set()
    for window in raw:
        start = max(0.0, float(window["start_s"]))
        end = float(window["end_s"])
        if duration:
            start = min(start, float(duration))
            end = min(end, float(duration))
        if end <= start or not (window.get("text") or "").strip():
            continue
        key = (round(start, 3), round(end, 3), window["source"])
        if key in seen:
            continue
        seen.add(key)
        windows.append(
            {
                "start_s": round(start, 3),
                "end_s": round(end, 3),
                "text": window["text"].strip(),
                "source": window["source"],
                "score": score(query, window["text"]),
            }
        )
    windows.sort(key=lambda w: (-w["score"], w["start_s"]))
    limit = max(1, int(max_windows or 1))
    if not windows:
        # No named window: returning `[]` leaves the agent with nothing to look at and
        # pushes it to guess. A rough map of the video is always better than nothing.
        windows = fallback_windows(probe, limit)
    return windows[:limit]


def fallback_windows(probe, max_windows=3):
    """Rough map of the video when nothing matched: chapters, else captions, else the clock.

    It always comes with `score: 0` and `source` filled in, so nobody mistakes it for
    a range that the user's query found.
    """
    limit = max(1, int(max_windows or 1))
    duration = probe.get("duration_s")
    out = []
    for chapter in probe.get("chapters") or []:
        start = chapter.get("start_s")
        if start is None:
            continue
        end = chapter.get("end_s")
        out.append(
            {
                "start_s": round(max(0.0, float(start)), 3),
                "end_s": round(float(end if end is not None else float(start) + DEFAULT_WINDOW_S), 3),
                "text": (chapter.get("title") or "").strip() or "Untitled chapter",
                "source": "chapter",
                "score": 0.0,
            }
        )
    if not out:
        cues = []
        for entry in (probe.get("subtitles") or {}).values():
            cues = (entry or {}).get("cues") or []
            if cues:
                break
        out.extend(
            {
                "start_s": round(float(cue["start_s"]), 3),
                "end_s": round(float(cue["end_s"]), 3),
                "text": cue["text"],
                "source": "subtitle",
                "score": 0.0,
            }
            for cue in _evenly(cues, limit)
        )
    if not out and duration:
        # With no chapters and no captions, only the clock is left: evenly spaced points,
        # so the person has somewhere to start looking.
        total = float(duration)
        step = total / (limit + 1)
        for position in range(1, limit + 1):
            start = min(max(0.0, step * position), max(0.0, total - 0.5))
            out.append(
                {
                    "start_s": round(start, 3),
                    "end_s": round(min(total, start + DEFAULT_WINDOW_S), 3),
                    "text": "",
                    "source": "even_spacing",
                    "score": 0.0,
                }
            )
    return [w for w in out if w["end_s"] > w["start_s"]][:limit]


def _evenly(items, count):
    """`count` items spread along the list, without repeating or reordering."""
    if not items:
        return []
    if len(items) <= count:
        return list(items)
    step = len(items) / count
    picked = []
    for position in range(count):
        item = items[int(position * step)]
        if item not in picked:
            picked.append(item)
    return picked
