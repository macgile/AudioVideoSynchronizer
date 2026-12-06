"""Shared audio-language policy, independent of the interface locale."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

DEFAULT_AUDIO_LANGUAGE = "auto"
PIVOT_LANGUAGE = "en"

# The historical model root contained only the French-to-English model.
# This is a storage compatibility rule, never an audio-language default.
LEGACY_ROOT_MODEL_LANGUAGE = "fr"


def is_resolved_language(code: str) -> bool:
    """Accept short language codes, excluding undefined/non-language tags."""
    return (isinstance(code, str)
            and re.fullmatch(r"[a-z]{2,3}", code) is not None
            and code not in {"und", "mul", "zxx", "mis", "unk"})


def is_translation_language(code: str) -> bool:
    """Return whether a resolved language can require a model to the pivot."""
    return is_resolved_language(code) and code != PIVOT_LANGUAGE


# CTranslate2 is the only translation engine; no Transformers fallback.
ENGINE_TRANSLATION_FALLBACK = "ct2"


# Auto tells Whisper to detect the language from audio.
AUTO_LANGUAGE = DEFAULT_AUDIO_LANGUAGE  # Compatibility alias for existing callers.


# VAD rejects windows without speech before querying Whisper.
# Sample positions are deterministic and independent of file names
# and embedded subtitles.
NUMBER_WINDOWS_DETECTION = 3
DURATION_WINDOW_DETECTION = 30.0
NUMBER_CANDIDATES_DETECTION = 15
FRACTIONS_DETECTION = (
    0.2, 0.5, 0.8,
    0.10, 0.90, 0.30, 0.70, 0.40, 0.60,
    0.05, 0.95, 0.15, 0.85, 0.25, 0.75,
)


# Minimum acceptable speech percentage in a fallback window.
SPEECH_LANGUAGE_MIN_PCT = 10.0


# First look for three windows with at least 30 percent speech,
# then use the fallback threshold without repeating VAD.
SPEECH_LANGUAGE_PRIORITY_PCT = 30.0


# Version marker written to langues_detectees.json.
# Prevent fixed-threshold detections from bypassing the adaptive strategy.
METHOD_DETECTION_LANGUAGES = "vad-adaptatif-30-10-v1"
CONFIDENCE_LANGUAGE_MIN = 0.60


# Advisory only: confidence below 0.80 does not reject a language.
CONFIDENCE_LANGUAGE_CHECK = 0.80


# The bundled faster-whisper Silero VAD needs no additional download.
# These settings were validated comparatively.
VAD_DETECTION = {
    "threshold": 0.50,
    "min_speech_duration_ms": 0,
    "min_silence_duration_ms": 2000,
    "speech_pad_ms": 0,
}


# Whisper can hallucinate transcription credits in silence.
# Such credits occur in its training data. Never reuse previous context,
# and handle silence more strictly than the faster-whisper default (0.6)
# without changing the model.
NO_SPEECH_THRESHOLD = 0.50


# The GUI accepts ISO 639-1 language codes.
# Convert them to ISO 639-2 for the output container.
LANGUAGES = {
    "fr": ("fra", "Français"), "fra": ("fra", "Français"),
    "en": ("eng", "English"), "eng": ("eng", "English"),
    "de": ("deu", "Allemand"), "deu": ("deu", "Allemand"),
    "es": ("spa", "Espagnol"), "spa": ("spa", "Espagnol"),
    "it": ("ita", "Italien"), "ita": ("ita", "Italien"),
    "ja": ("jpn", "Japonais"), "jpn": ("jpn", "Japonais"),
    "zh": ("zho", "Chinois"), "zho": ("zho", "Chinois"),
    "ko": ("kor", "Coréen"), "kor": ("kor", "Coréen"),
    "ru": ("rus", "Russe"), "rus": ("rus", "Russe"),
    "pt": ("por", "Portugais"), "por": ("por", "Portugais"),
    "ar": ("ara", "Arabe"), "ara": ("ara", "Arabe"),
    "nl": ("nld", "Néerlandais"), "nld": ("nld", "Néerlandais"),
    "pl": ("pol", "Polonais"), "pol": ("pol", "Polonais"),
    "sv": ("swe", "Suédois"), "swe": ("swe", "Suédois"),
    "tr": ("tur", "Turc"), "tur": ("tur", "Turc"),
    "hi": ("hin", "Hindi"), "hin": ("hin", "Hindi"),
}


# Some containers identify French as fre instead of fra.
ALIAS_LANGUAGES = {"fre": "fr"}


def language_identity(code: str) -> tuple[str, str]:
    'Return the FFmpeg ISO 639-2 code and display name.'
    return LANGUAGES.get(str(code).strip().lower(), (str(code).strip(), str(code).strip()))


def is_language_auto(code: str) -> bool:
    'Return whether Whisper must detect the language.'
    return str(code or "").strip().lower() == AUTO_LANGUAGE


def normalize_language_code(code: str | None) -> str:
    'Normalize ISO 639-2 to a short code without changing Auto.'
    stored_value = str(code or "").strip().lower()
    if not stored_value:
        return ""
    stored_value = ALIAS_LANGUAGES.get(stored_value, stored_value)
    if is_language_auto(stored_value):
        return AUTO_LANGUAGE
    for short_code, (long, _) in LANGUAGES.items():
        if len(short_code) == 2 and long == stored_value:
            return short_code
    return stored_value


def normalize_audio_language(code: str | None) -> str:
    """Keep a resolved selection or use automatic detection; never guess a language."""
    normalized = normalize_language_code(code)
    return normalized if is_resolved_language(normalized) else DEFAULT_AUDIO_LANGUAGE


def supported_languages() -> list[str]:
    'Return supported language codes, with Auto first.'
    codes = sorted(code for code in LANGUAGES if len(code) == 2)
    return [AUTO_LANGUAGE] + codes


def models_required(language_ref: str, language_src: str) -> tuple[str, ...]:
    'Determine which languages must be translated into English.'
    ref, src = normalize_language_code(language_ref), normalize_language_code(language_src)
    if not all(is_resolved_language(code) for code in (ref, src)) or ref == src:
        return ()
    return tuple(dict.fromkeys(code for code in (ref, src) if is_translation_language(code)))


def identifier_comparison(ref: str, src: str) -> str:
    'Keep previously translated caches separate from direct comparisons.'
    ref, src = normalize_language_code(ref), normalize_language_code(src)
    return "direct-v1" if ref == src and is_translation_language(ref) else ENGINE_TRANSLATION_FALLBACK


def detection_positions(duration_seconds: float) -> list[float]:
    'Return primary and fallback sample positions without duplicates.'
    if duration_seconds <= DURATION_WINDOW_DETECTION:
        return [0.0]
    outcome: list[float] = []
    for fraction in FRACTIONS_DETECTION:
        position = min(
            max(0.0, fraction * duration_seconds - DURATION_WINDOW_DETECTION / 2),
            duration_seconds - DURATION_WINDOW_DETECTION,
        )
        if all(abs(position - p) >= DURATION_WINDOW_DETECTION for p in outcome):
            outcome.append(position)
        if len(outcome) >= NUMBER_CANDIDATES_DETECTION:
            break
    return outcome


def ratio_speech_detection(pcm: np.ndarray, start_pos: float) -> float:
    'Measure the percentage of speech in a window using the local VAD.'
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    clip = pcm[
        int(start_pos * 16000):int((start_pos + DURATION_WINDOW_DETECTION) * 16000)
    ]
    if len(clip) < 16000:
        return 0.0
    segments = get_speech_timestamps(
        clip, vad_options=VadOptions(**VAD_DETECTION), sampling_rate=16000
    )
    seconds_elapsed = sum((s["end"] - s["start"]) / 16000 for s in segments)
    return 100.0 * seconds_elapsed / DURATION_WINDOW_DETECTION


def _sample_bin_detection(start_pos: float, duration_seconds: float) -> int:
    'Assign a time to one of five bins to distribute sample positions.'
    fraction = (start_pos + DURATION_WINDOW_DETECTION / 2) / max(duration_seconds, 1.0)
    return min(4, max(0, int(fraction * 5)))


def select_detection_windows(
    candidate_windows: list[dict], duration_seconds: float, speech_min_pct: float
) -> list[dict]:
    'Keep non-overlapping speech windows distributed across the timeline.'
    eligible = [
        dialog_window for dialog_window in candidate_windows
        if dialog_window["parole_pct"] >= speech_min_pct
    ]
    eligible.sort(key=lambda dialog_window: dialog_window["parole_pct"], reverse=True)
    selected_windows: list[dict] = []
    bins: set[int] = set()
    for dialog_window in eligible:
        if len(selected_windows) >= NUMBER_WINDOWS_DETECTION:
            break
        sample_bin = _sample_bin_detection(dialog_window["debut"], duration_seconds)
        if sample_bin in bins:
            continue
        if any(
            abs(dialog_window["debut"] - other_item["debut"]) < DURATION_WINDOW_DETECTION
            for other_item in selected_windows
        ):
            continue
        selected_windows.append(dialog_window)
        bins.add(sample_bin)
    # Strict distribution may leave fewer than three windows.
    # Fill the gaps with the best remaining useful windows.
    for dialog_window in eligible:
        if len(selected_windows) >= NUMBER_WINDOWS_DETECTION:
            break
        if dialog_window in selected_windows:
            continue
        if any(
            abs(dialog_window["debut"] - other_item["debut"]) < DURATION_WINDOW_DETECTION
            for other_item in selected_windows
        ):
            continue
        selected_windows.append(dialog_window)
    return selected_windows


def select_adaptive_windows(
    candidate_windows: list[dict], duration_seconds: float, threshold_fallback_pct: float
) -> tuple[list[dict], float, bool]:
    'Look for three windows at 30 percent speech, then use the fallback threshold.'
    selected_windows = select_detection_windows(
        candidate_windows, duration_seconds, SPEECH_LANGUAGE_PRIORITY_PCT
    )
    if len(selected_windows) >= NUMBER_WINDOWS_DETECTION:
        return selected_windows, SPEECH_LANGUAGE_PRIORITY_PCT, False
    return (
        select_detection_windows(candidate_windows, duration_seconds, threshold_fallback_pct),
        threshold_fallback_pct,
        True,
    )
