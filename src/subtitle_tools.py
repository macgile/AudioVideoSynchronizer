"""Subtitle I/O, dialogue selection and preview checkpoints."""
from __future__ import annotations

import json
import re
from pathlib import Path

from dialogue_matching import normalize_dialogue
from language_policy import normalize_language_code, is_language_auto
from safe_files import atomic_file

# Optionally reuse subtitles from the source video.
# Only text subtitles work: PGS and DVD streams would require
# OCR, which the standalone application does not provide.
CODECS_SUBTITLES_TEXT = {
    "subrip", "srt", "mov_text", "ass", "ssa", "webvtt", "text",
}


SUBTITLES_EMBEDDED_MIN = 20       # minimum lines required to adopt the track
SUBTITLES_WINDOW = 60.0          # seconds per validation window
SUBTITLES_OFFSETS = (-4.0, -2.0, 0.0, 2.0, 4.0)
SUBTITLES_SIMILARITY_MIN = 0.30   # minimum text/audio similarity
SUBTITLES_WINDOWS_REQUIRED = 2   # across three windows


# Choose checkpoints based on actual speech and continuity,
# not word count. A central clip might otherwise contain
# only screaming or music.
DENSITY_WINDOW = 60.0       # preview duration in seconds
DENSITY_INTERVAL = 10.0           # scan step in seconds
DENSITY_MARGIN = 2.0          # padding around detected range in seconds
DENSITY_WORDS_MIN = 2         # shorter lines are shouts or interjections
DENSITY_DURATION_MIN = 0.7      # shorter lines are not spoken dialogue
DENSITY_ANCHORING = 3.0        # padding before first and after last line
DENSITY_SPEECH_MIN = 12.0    # minimum speech in an accepted window
DENSITY_SCORE_RELATIVE = 0.35  # minimum relative score versus the best window
DENSITY_PENALTY_SILENCE = 0.5
DENSITY_REPETITION_WINDOW = 60.0  # seconds between two identical short utterances
DENSITY_WORDS_REPETITION = 3        # beyond this interval the repetition may be real dialogue


# Generic cleanup thresholds for delivered subtitles.
# Repetition alone is not evidence of an artifact; a name can recur often.
# Three words spread over more than eight seconds do not count as speech.
SRT_WORDS_MAX = 3
SRT_DURATION_SUSPICIOUS = 4.0
SRT_DURATION_IMPOSSIBLE = 8.0
REPORT_SUSPICIOUS_MAX = 40
WATERMARK_SRT = re.compile(
    r"\b(sous[- ]?titrage|sous[- ]?titres?|subtitles?|st\s*['’]?\s*\d+|mfp)\b",
    flags=re.IGNORECASE,
)


# Silence can cause Whisper hallucinations even with the filters above.
# Exclude them from delivered subtitles and preview selection.
HALLUCINATION_SRT = re.compile(
    r"\b(transcribed by|transcription\s+(?:faite|realisee)\s+par|amara)\b",
    flags=re.IGNORECASE,
)


NON_SPOKEN = {
    "applause", "cheering", "choir", "choir sings", "choir singing",
    "crowd cheering", "inaudible", "instrumental", "laugh", "laughing",
    "laughter", "music", "music playing", "noise", "silence", "singing",
    "sings", "song", "whispering",
}


EXCLAMATIONS = {
    "ah", "aah", "aaa", "oh", "ohh", "ooh", "eh", "hem", "hein", "hey",
    "no", "non", "yes", "oui", "help", "aide", "mon", "dieu", "god",
    "maman", "papa", "aie", "aie", "ouch", "shh", "chut", "stop",
    "bon", "merde", "putain", "wow", "haha", "hihi",
}


def _words_dialogue(message_text: str) -> list[str]:
    'Extract the words spoken in a line, ignoring punctuation.'
    return re.findall(r"\w+", str(message_text or ""), flags=re.UNICODE)


def _is_dialogue(start_pos: float, end_pos: float, message_text: str, word_list: list[str]) -> bool:
    'Skip shouts, sound effects and repeated exclamations.'
    if end_pos - start_pos < DENSITY_DURATION_MIN or len(word_list) < DENSITY_WORDS_MIN:
        return False
    bottom_edge = [single_word.lower() for single_word in word_list]
    if len(set(bottom_edge)) == 1:
        return False
    if WATERMARK_SRT.search(normalize_dialogue(message_text)) or HALLUCINATION_SRT.search(normalize_dialogue(message_text)):
        return False
    chunks = [
        re.sub(r"\s+", " ", fragment).strip().lower()
        for fragment in re.split(r"[!?.]+", str(message_text or ""))
        if fragment.strip()
    ]
    if len(chunks) >= 2 and len(set(chunks)) == 1:
        return False
    if len(bottom_edge) <= 4 and all(single_word in EXCLAMATIONS for single_word in bottom_edge):
        return False
    return True


def short_repetitions(segments: list[dict] | None) -> set[str]:
    'Find short dialogue lines repeated in succession.'
    short: dict[str, list[float]] = {}
    for seg in (segments or []):
        if not isinstance(seg, dict):
            continue
        try:
            start_pos = float(seg.get("start", 0.0))
        except (TypeError, ValueError):
            continue
        message_text = normalize_dialogue(str(seg.get("text", "")))
        if 0 < len(message_text.split()) <= DENSITY_WORDS_REPETITION:
            short.setdefault(message_text, []).append(start_pos)
    return {
        message_text for message_text, timestamps in short.items()
        if any(
            timestamps[j] - timestamps[i] <= DENSITY_REPETITION_WINDOW
            for i in range(len(timestamps))
            for j in range(i + 1, len(timestamps))
        )
    }


def _duration_segment(seg: dict) -> float:
    try:
        return max(0.0, float(seg.get("end", 0.0)) - float(seg.get("start", 0.0)))
    except (TypeError, ValueError):
        return 0.0


def _is_non_spoken(message_text: str, stripped: str) -> bool:
    "Recognize Whisper's non-speech markers."
    if re.search(r"[\[\]♪]", str(message_text or "")):
        return True
    word_list = stripped.split()
    if not word_list or len(word_list) > 4:
        return False
    return bool(set(word_list) & NON_SPOKEN) or stripped in NON_SPOKEN


def is_usable_subtitle(seg: dict, a_avoid: set[str] | None = None) -> bool:
    'Decide whether a subtitle line is suitable for the delivered SRT.'
    if not isinstance(seg, dict):
        return False
    message_text = str(seg.get("text", "") or "").strip()
    stripped = normalize_dialogue(message_text)
    if not stripped or (a_avoid and stripped in a_avoid):
        return False
    if (
        WATERMARK_SRT.search(stripped)
        or HALLUCINATION_SRT.search(stripped)
        or _is_non_spoken(message_text, stripped)
    ):
        return False
    if len(stripped.split()) <= SRT_WORDS_MAX and _duration_segment(seg) > SRT_DURATION_IMPOSSIBLE:
        return False
    return True


def usable_subtitles(
    segments: list[dict] | None, exclude_repetitions: bool = False
) -> list[dict]:
    'Select lines for the SRT without modifying the alignment JSON.'
    a_avoid = short_repetitions(segments) if exclude_repetitions else set()
    return [s for s in (segments or []) if is_usable_subtitle(s, a_avoid)]


def suspicious_duration(segments: list[dict] | None) -> list[dict]:
    'Keep unusually long short lines and flag them in the report.'
    suspicious = []
    for seg in (segments or []):
        if not isinstance(seg, dict):
            continue
        stripped = normalize_dialogue(str(seg.get("text", "")))
        duration_seconds = _duration_segment(seg)
        if 0 < len(stripped.split()) <= SRT_WORDS_MAX and (
                SRT_DURATION_SUSPICIOUS < duration_seconds <= SRT_DURATION_IMPOSSIBLE):
            suspicious.append({
                "start": float(seg.get("start", 0.0)),
                "duree": duration_seconds,
                "text": str(seg.get("text", "")).strip(),
            })
    return suspicious


def utterances_dialogue(segments: list[dict] | None) -> list[dict]:
    'Return lines that can establish the presence of speech.'
    valid_segments = [seg for seg in (segments or []) if isinstance(seg, dict)]
    a_avoid = short_repetitions(valid_segments)
    usable: list[dict] = []
    for seg in valid_segments:
        try:
            start_pos = float(seg.get("start", 0.0))
            end_pos = float(seg.get("end", start_pos))
        except (TypeError, ValueError):
            continue
        message_text = str(seg.get("text", ""))
        clean = normalize_dialogue(message_text)
        if clean in a_avoid:
            continue
        word_list = _words_dialogue(message_text)
        if _is_dialogue(start_pos, end_pos, message_text, word_list):
            usable.append({"debut": start_pos, "fin": end_pos, "mots": len(word_list)})
    usable.sort(key=lambda line: line["debut"])
    return usable


def windows_dialogue(
    segments: list[dict] | None, start_pos: float, end_pos: float, movie: float
) -> list[dict]:
    'Measure speech and continuity in 60-second windows every 10 seconds.'
    movie = max(0.0, float(movie))
    end_pos = max(0.0, min(float(end_pos), movie))
    start_pos = max(0.0, min(float(start_pos), end_pos))
    if end_pos - start_pos <= 0:
        return []
    window_duration = min(DENSITY_WINDOW, end_pos - start_pos)
    utterances = utterances_dialogue(segments)
    positions: list[float] = []
    position = start_pos
    while position + window_duration <= end_pos + 1e-6:
        positions.append(position)
        position += DENSITY_INTERVAL
    # Ensure the final window covers the end, even when the duration
    # is not an exact multiple of the step.
    last_position = max(start_pos, end_pos - window_duration)
    if not positions or last_position - positions[-1] > 1e-6:
        positions.append(last_position)
    windows: list[dict] = []
    for pos in positions:
        boundary = pos + window_duration
        inside = [r for r in utterances if r["debut"] < boundary and r["fin"] > pos]
        speech = sum(min(r["fin"], boundary) - max(r["debut"], pos) for r in inside)
        if inside:
            start_times = sorted(r["debut"] for r in inside)
            end_points = sorted(min(r["fin"], boundary) for r in inside)
            silences = ([start_times[0] - pos]
                        + [start_times[i + 1] - end_points[i] for i in range(len(start_times) - 1)]
                        + [boundary - end_points[-1]])
            gap_max = max(0.0, max(silences))
            first_entry, last = start_times[0], end_points[-1]
        else:
            gap_max, first_entry, last = window_duration, None, None
        windows.append({
            "debut": round(pos, 3),
            "fin": round(boundary, 3),
            "parole": round(speech, 3),
            "trou_max": round(gap_max, 3),
            "premiere": first_entry,
            "derniere": last,
            "mots": sum(r["mots"] for r in inside),
            "repliques": len(inside),
            "score": round(max(0.0, speech - DENSITY_PENALTY_SILENCE * gap_max), 3),
        })
    return windows


def threshold_density(windows: list[dict]) -> float:
    'Apply absolute and relative thresholds to rule out non-dialogue windows.'
    if not windows:
        return 0.0
    return max(DENSITY_SPEECH_MIN,
               DENSITY_SCORE_RELATIVE * max(f["score"] for f in windows))


def _window_is_dense(dialog_window: dict, cutoff: float) -> bool:
    return (dialog_window["premiere"] is not None
            and dialog_window["parole"] >= DENSITY_SPEECH_MIN
            and dialog_window["score"] >= cutoff)


def _rank_window(dialog_window: dict) -> tuple[float, float, int]:
    return (dialog_window["score"], -dialog_window["trou_max"], dialog_window["mots"])


def range_span_dialogue(
    segments: list[dict] | None,
    movie: float,
    start_pos: float | None = None,
    end_pos: float | None = None,
) -> tuple[float, float]:
    'Find the dialogue range, excluding the opening and closing credits.'
    movie = max(0.0, float(movie))
    utterances = utterances_dialogue(segments)
    windows = windows_dialogue(segments, 0.0, movie, movie)
    cutoff = threshold_density(windows)
    dense_windows = [f for f in windows if _window_is_dense(f, cutoff)]
    if dense_windows:
        detected_start_pos = max(0.0, dense_windows[0]["premiere"] - DENSITY_MARGIN)
        detected_end = min(movie, dense_windows[-1]["derniere"] + DENSITY_MARGIN)
    elif utterances:
        # With sparse dialogue, retain at least the usable lines.
        detected_start_pos = max(0.0, utterances[0]["debut"] - DENSITY_MARGIN)
        detected_end = min(movie, utterances[-1]["fin"] + DENSITY_MARGIN)
    else:
        # For silent films or missing subtitles, retain the whole duration.
        detected_start_pos, detected_end = 0.0, movie
    selected_start = detected_start_pos if start_pos is None or start_pos <= 0 else float(start_pos)
    selected_end = detected_end if end_pos is None else float(end_pos)
    selected_start = max(0.0, min(selected_start, movie))
    selected_end = max(selected_start, min(selected_end, movie))
    return round(selected_start, 3), round(selected_end, 3)


def read_segments_aligned(work: Path) -> list[dict]:
    'Read aligned subtitles in reference-video time.'
    file_path = work / "segments_alignes.json"
    try:
        payload = json.loads(file_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(payload, list):
        return []
    return [seg for seg in payload if isinstance(seg, dict)]


def preview_bounds(movie: float, start: float = 0.0, end: float | None = None) -> tuple[float, float]:
    """Use the whole film unless the caller explicitly limits the control range."""
    movie = max(0.0, float(movie))
    start = max(0.0, min(float(start), movie))
    end = movie if end is None else max(start, min(float(end), movie))
    return start, end


def checkpoints(
    start_pos: float, end_pos: float, movie: float, segments: list[dict] | None = None
) -> list[float]:
    """Choose one preview in each third, even when dialogue is scarce."""
    start_pos, end_pos = preview_bounds(movie, start_pos, end_pos)
    span = end_pos - start_pos
    if span <= 0:
        return [start_pos] * 3
    boundaries = [start_pos + span * i / 3 for i in range(4)]
    points = []
    for index, (lower, upper) in enumerate(zip(boundaries, boundaries[1:])):
        width = min(DENSITY_WINDOW, upper - lower)
        center = (lower + upper - width) / 2
        windows = windows_dialogue(segments, lower, upper, movie)
        candidates = [window for window in windows if window["premiere"] is not None]
        if candidates:
            cutoff = threshold_density(windows)
            dense = [window for window in candidates if _window_is_dense(window, cutoff)]
            chosen = max(dense or candidates, key=lambda window: (
                *_rank_window(window), -abs(window["debut"] - center)))
            if index == 0:
                target = chosen["premiere"] - DENSITY_ANCHORING
            elif index == 2:
                target = chosen["derniere"] + DENSITY_ANCHORING - width
            else:
                target = (chosen["premiere"] + chosen["derniere"] - width) / 2
        else:
            # Keep the control in its own third when speech is unavailable.
            target = center
        points.append(round(max(lower, min(target, upper - width)), 3))
    return points


def write_srt(file_path: Path, segments: list[dict]) -> None:
    'Write SRT entries with HH:MM:SS,mmm timestamps.'
    def timestamp(stored_value: float) -> str:
        ms = max(0, int(round(stored_value * 1000)))
        h, ms = divmod(ms, 3_600_000)
        m, ms = divmod(ms, 60_000)
        s, ms = divmod(ms, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    with atomic_file(file_path) as input_stream:
        for i, seg in enumerate(segments, 1):
            input_stream.write(
                f"{i}\n{timestamp(seg['start'])} --> {timestamp(seg['end'])}\n"
                f"{seg['text'].strip()}\n\n"
            )


def read_srt(file_path: Path) -> list[dict]:
    'Read an SRT into start, end and text fields without external dependencies.'
    try:
        raw = file_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        try:
            raw = file_path.read_text(encoding="latin-1")
        except OSError:
            return []
    patterns = re.compile(
        r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*"
        r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})"
    )
    segments: list[dict] = []
    for block in re.split(r"\r?\n\r?\n+", raw.strip()):
        file_lines = [text_line.strip() for text_line in block.splitlines() if text_line.strip()]
        if len(file_lines) < 2:
            continue
        timestamp = next((l for l in file_lines if "-->" in l), None)
        if not timestamp:
            continue
        located = patterns.search(timestamp)
        if not located:
            continue
        v = [int(x) for x in located.groups()]
        start_pos = v[0] * 3600 + v[1] * 60 + v[2] + v[3] / (10 ** len(located.group(4)))
        end_pos = v[4] * 3600 + v[5] * 60 + v[6] + v[7] / (10 ** len(located.group(8)))
        position = file_lines.index(timestamp)
        message_text = " ".join(file_lines[position + 1:]).strip()
        if not message_text or end_pos <= start_pos:
            continue
        segments.append({
            "start": round(start_pos, 3), "end": round(end_pos, 3), "text": message_text,
        })
    segments.sort(key=lambda seg: seg["start"])
    return segments


def shift_segments(segments: list[dict], offset: float) -> list[dict]:
    'Shift embedded subtitle timestamps without changing their durations.'
    if abs(offset) < 0.001:
        return [dict(seg) for seg in segments]
    shifted = []
    for seg in segments:
        duration_seconds = max(0.0, float(seg["end"]) - float(seg["start"]))
        start_pos = max(0.0, round(float(seg["start"]) + offset, 3))
        end_pos = round(start_pos + duration_seconds, 3)
        if duration_seconds <= 0:
            continue
        shifted.append({
            "start": start_pos, "end": end_pos, "text": str(seg.get("text", "")),
        })
    return shifted


def choose_track_subtitles(
    streams: list[dict], language_code: str
) -> tuple[int, str] | None:
    'Return the FFprobe index and language of the first usable text track.'
    demand = normalize_language_code(language_code)
    # With Auto, the track language cannot be guaranteed.
    # Let Whisper detect it from the audio instead.
    if not demand or is_language_auto(demand):
        return None
    indexes: list[int] = []
    candidate_windows: list[tuple[int, int, str]] = []
    for stream in streams:
        if not isinstance(stream, dict):
            continue
        if str(stream.get("codec_type", "")).lower() != "subtitle":
            continue
        if str(stream.get("codec_name", "")).lower() not in CODECS_SUBTITLES_TEXT:
            continue
        raw = str((stream.get("tags") or {}).get("language", ""))
        tag = normalize_language_code(raw)
        if is_language_auto(tag):
            tag = ""
        # Without a language tag the subtitle language cannot be verified.
        # Reject the track rather than risking a false match.
        if not tag or tag != demand:
            continue
        try:
            index = int(stream["index"])
        except (KeyError, TypeError, ValueError):
            continue
        indexes.append(index)
        rank = 2 if tag and tag == demand else (1 if tag else 0)
        candidate_windows.append((rank, index, tag))
    if not candidate_windows:
        return None
    candidate_windows.sort(reverse=True)
    _, index, tag = candidate_windows[0]
    return index, tag


def align_subtitles(segments_src: list[dict], segments: list[dict]) -> list[dict]:
    """Apply the same audio time transformation and existing subtitle filters."""
    realigned = []
    for seg in segments_src:
        for segment in segments:
            if segment["debut_src"] <= seg["start"] < segment["fin_src"] or (
                    segment is segments[0] and seg["start"] < segment["debut_src"]):
                origin = segment["debut_ref"] + segment["pre_silence"]
                resolved = segment["debut_src_effectif"]
                start_pos = origin + segment["vitesse"] * (seg["start"] - resolved)
                source_end = min(seg["end"], segment["fin_src"])
                end_pos = origin + segment["vitesse"] * (source_end - resolved)
                start_pos = max(start_pos, segment["debut_ref"])
                end_pos = min(end_pos, segment["fin_ref"])
                if end_pos > start_pos:
                    realigned.append({
                        "start": round(float(start_pos), 3),
                        "end": round(float(end_pos), 3),
                        "text": seg["text"],
                    })
                break
    deliverables = usable_subtitles(realigned)
    return deliverables
