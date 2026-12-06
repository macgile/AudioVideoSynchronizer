"""Index chronologically ordered dialogue candidates without changing matching rules."""
import re
import unicodedata
from difflib import SequenceMatcher

from bisect import bisect_left, bisect_right
from math import isfinite

from language_policy import PIVOT_LANGUAGE
from timing import np


def prepare_source_times(segments):
    """Return a searchable index, or None for data requiring the legacy scan."""
    times = [segment.get("start") for segment in segments]
    if not all(type(t) in (int, float) and isfinite(t) for t in times):
        return None
    if any(a > b for a, b in zip(times, times[1:])):
        return None
    return times


def candidate_indices(segments, times, lower, upper):
    """Yield the original candidate order, including both window boundaries."""
    if times is not None and isfinite(lower) and isfinite(upper):
        yield from range(bisect_left(times, lower), bisect_right(times, upper))
        return
    # Preserve the old behavior for non-monotonic or unusual timestamps.
    for index, segment in enumerate(segments):
        if segment["start"] < lower:
            continue
        if segment["start"] > upper:
            break
        yield index


def normalize_dialogue(message_text: str) -> str:
    'Remove accents and punctuation for dialogue comparison.'
    message_text = unicodedata.normalize("NFKD", message_text.lower())
    message_text = "".join(c for c in message_text if not unicodedata.combining(c))
    message_text = re.sub(r"[^a-z0-9 ]+", " ", message_text)
    return " ".join(message_text.split())


def normalize_direct(message_text: str) -> str:
    'Normalize Unicode for same-language dialogue comparison.'
    message_text = unicodedata.normalize("NFKD", message_text.lower())
    return " ".join("".join(c if c.isalnum() else " " for c in message_text
                           if not unicodedata.combining(c)).split())


def similarity(a: str, b: str) -> float:
    'Score similarity from zero to one; require at least two words.'
    if len(a.split()) < 2 or len(b.split()) < 2:
        return 0.0
    ratio = SequenceMatcher(None, a, b).ratio()
    words_a, words_b = set(a.split()), set(b.split())
    overlap = len(words_a & words_b) / max(1, min(len(words_a), len(words_b)))
    return 0.6 * ratio + 0.4 * overlap


def match_dialogues(ref, src, translated, curve, language_ref, language_src, report_progress):
    """Find reciprocal best dialogue matches in the original five-second window."""
    normalization = normalize_direct if language_ref == language_src and language_ref != PIVOT_LANGUAGE else normalize_dialogue
    messages_ref = [normalization(s["text"]) for s in ref]
    messages_translated = [normalization(s["text"]) for s in translated]
    best_ref: list[tuple[float, int]] = [(-1.0, -1) for _ in ref]
    best_src: list[tuple[float, int]] = [(-1.0, -1) for _ in translated]
    source_times = prepare_source_times(translated) if ref else None
    # Convert the curve once, retaining NumPy's original interpolation.
    for i, seg in enumerate(ref):
        report_progress(percentage=65 + 7 * (i + 1) / max(1, len(ref)))
        if i == 0:
            if not curve:
                raise RuntimeError("Courbe de dérive vide : relancez l'analyse audio.")
            curve_times = np.asarray([float(p["temps"]) for p in curve], dtype=np.float64)
            curve_delays = np.asarray([float(p["retard"]) for p in curve], dtype=np.float64)
        expected = seg["start"] + float(np.interp(seg["start"], curve_times, curve_delays))
        for j in candidate_indices(translated, source_times, expected - 2.5, expected + 2.5):
            score = similarity(messages_ref[i], messages_translated[j])
            if score > best_ref[i][0]:
                best_ref[i] = (score, j)
            if score > best_src[j][0]:
                best_src[j] = (score, i)
    pairs = []
    for i, (score, j) in enumerate(best_ref):
        if j < 0 or score < 0.45 or best_src[j][1] != i or j >= len(src):
            continue
        pairs.append({
            "temps_ref": round(ref[i]["start"], 3),
            "temps_src": round(src[j]["start"], 3),
            "delta": round(src[j]["start"] - ref[i]["start"], 3),
            "score": round(score, 3),
            "texte_ref": ref[i]["text"].strip(),
            "texte_src": src[j]["text"].strip(),
        })
    return pairs
