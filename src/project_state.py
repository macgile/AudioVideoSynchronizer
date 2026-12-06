"""Project settings, persisted fingerprints and cache validation."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from language_policy import (DEFAULT_AUDIO_LANGUAGE, CONFIDENCE_LANGUAGE_MIN,
                             SPEECH_LANGUAGE_MIN_PCT, METHOD_DETECTION_LANGUAGES,
                             is_resolved_language, normalize_audio_language,
                             normalize_language_code, is_language_auto, identifier_comparison)
from safe_files import read_dictionary

NAMES_CLIPS = (
    "extrait_debut_film.mp4", "extrait_milieu_film.mp4", "extrait_fin_film.mp4",
)


# Artifacts produced in the work directory.
# Invalidate these when an input video is replaced.
FILES_GENERATED = [
    "courbe_derive.csv", "courbe_derive_lisse.csv",
    "segments_ref.json", "segments_src.json", "mots_ref.json", "mots_src.json",
    "sous-titres_ref.srt", "sous-titres_src.srt",
    "sous-titres_integres_reference.srt", "sous-titres_integres_source.srt",
    "segments_src_traduits.json", "sous-titres_src_traduits.srt",
    "segments_ref_traduits.json", "sous-titres_ref_traduits.srt",
    "ancres_dialogues.csv", "parametres.json", "courbe_finale.csv",
    "audio_corrige.m4a", "sous-titres_alignes.srt", "segments_alignes.json",
    "RAPPORT.txt", "residus.csv", "langues_detectees.json",
    "extrait_debut_film.mp4", "extrait_milieu_film.mp4", "extrait_fin_film.mp4",
    "sortie_validee.json",
]


def output_path(file_path: str | Path) -> Path:
    'Resolve the output path and add .mp4 when no extension is given.'
    output = Path(file_path).resolve()
    if not output.suffix:
        output = output.with_name(output.name + ".mp4")
    return output


SUBTITLE_FILES = {"source": "sous-titres_alignes.srt", "reference": "sous-titres_ref.srt"}
SUBTITLE_MODES = ("none", "integrated", "burned")


def subtitle_selection(mode, roles=(), available=None, preferred=None):
    """Normalize export-only selection; never allow two burned tracks."""
    if mode not in SUBTITLE_MODES or mode == "none":
        return "none", ()
    allowed = tuple(role for role in SUBTITLE_FILES if available is None or role in available)
    selected = tuple(role for role in allowed if role in roles)
    if not allowed:
        return "none", ()
    if mode == "integrated":
        return mode, selected or allowed
    return mode, (preferred if preferred in selected else (selected or allowed)[0],)


def available_subtitle_roles(work_directory):
    """Only usable, nonempty original-language SRT files may be exported."""
    from subtitle_tools import read_srt
    return tuple(role for role, name in SUBTITLE_FILES.items()
                 if read_srt(Path(work_directory) / name))


@dataclass
class SyncConfig:
    'Settings for one run. Normalize paths and language codes once so fingerprints, MP4 tracks and reports use the same values in the GUI and CLI.'

    video_ref: Path
    video_src: Path
    output: Path
    start_pos_film: float = 0.0
    fin_film: float | None = None
    language_ref: str = DEFAULT_AUDIO_LANGUAGE
    language_src: str = DEFAULT_AUDIO_LANGUAGE
    model_whisper: Path | None = None
    dll_cuda: Path | None = None
    work_directory: Path | None = None
    check_picture: bool = False
    burn_in_subtitles: bool = False
    normalize_volume: bool = False
    use_subtitles_embedded: bool = False
    # These thresholds apply independently of the film.
    # Tune them for unusual video pairs without changing the algorithm.
    confidence_min: float = 0.20
    margin_min: float = 0.03
    gain_discontinuity: float = 8.0
    points_discontinuity: int = 20
    tolerance_residual: float = 0.30
    confidence_language_min: float = CONFIDENCE_LANGUAGE_MIN
    speech_language_min_pct: float = SPEECH_LANGUAGE_MIN_PCT
    subtitle_mode: str | None = None
    subtitle_roles: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        'Normalize file paths, language codes and the work directory.'
        self.video_ref = Path(self.video_ref).resolve()
        self.video_src = Path(self.video_src).resolve()
        self.output = output_path(self.output)
        self.check_destination()
        self.language_ref = normalize_audio_language(self.language_ref)
        self.language_src = normalize_audio_language(self.language_src)
        # Preserve the explicit legacy burn-in request, not the old automatic mux.
        mode = self.subtitle_mode if self.subtitle_mode is not None else ("burned" if self.burn_in_subtitles else "none")
        self.subtitle_mode, self.subtitle_roles = subtitle_selection(mode, self.subtitle_roles)
        self.burn_in_subtitles = self.subtitle_mode == "burned"
        if self.model_whisper is not None:
            self.model_whisper = Path(self.model_whisper).resolve()
        if self.dll_cuda is not None:
            self.dll_cuda = Path(self.dll_cuda).resolve()
        if self.work_directory is None:
            self.work_directory = self.output.parent / (self.output.stem + "_travail")
        self.work_directory = Path(self.work_directory).resolve()


    def check_destination(self) -> None:
        'Reject output paths that alias either input, including links.'
        for input_entry in (self.video_ref, self.video_src):
            unchanged = self.output == input_entry
            if not unchanged and self.output.exists() and input_entry.exists():
                unchanged = self.output.samefile(input_entry)
            if unchanged:
                raise ValueError("Le fichier de destination ne doit pas être une vidéo source ou de référence.")


def fingerprint_file(file_path: Path) -> dict:
    'Identify an input by its size and modification time.'
    status_info = file_path.stat()
    modification = getattr(status_info, "st_mtime_ns", int(status_info.st_mtime * 1_000_000_000))
    return {"taille": status_info.st_size, "modification": modification}


def read_json_dictionary(file_path: Path) -> dict:
    'Read a small JSON object, returning an empty dictionary on failure.'
    return read_dictionary(file_path)


def effective_language(
    cfg: SyncConfig,
    role: str,
    detection: dict | None = None,
    inputs: dict | None = None,
) -> str:
    'Resolve the language used for a track, including auto-detection.'
    if role not in ("ref", "src"):
        raise ValueError(f"Unknown audio track: {role}")
    demand = cfg.language_ref if role == "ref" else cfg.language_src
    code = normalize_audio_language(demand)
    if not is_language_auto(code):
        return code
    # A previous fingerprint alone is not evidence of automatic detection.
    # Old versions could store guessed EN/FR defaults in that file.
    # Keep the optional inputs argument for compatibility with callers.
    record = (detection or {}).get(role)
    if isinstance(record, dict):
        detected = normalize_language_code(record.get("code", ""))
        try:
            confidence = float(record.get("probabilite", 0.0))
        except (ValueError, TypeError):
            confidence = 0.0
        if (is_resolved_language(detected)
                and record.get("methode") == METHOD_DETECTION_LANGUAGES
                and cfg.confidence_language_min <= confidence <= 1.0):
            return detected
    return DEFAULT_AUDIO_LANGUAGE


def fingerprint_inputs(
    cfg: SyncConfig,
    detection: dict | None = None,
    inputs: dict | None = None,
) -> dict:
    'Fingerprint the inputs and their effective languages.'
    language_ref = effective_language(cfg, "ref", detection, inputs)
    language_src = effective_language(cfg, "src", detection, inputs)
    return {
        "reference": fingerprint_file(cfg.video_ref),
        "source": fingerprint_file(cfg.video_src),
        "chemin_reference": str(cfg.video_ref),
        "chemin_source": str(cfg.video_src),
        "sortie": str(output_path(cfg.output)),
        "langue_ref": language_ref,
        "langue_src": language_src,
        "sous_titres_integres": bool(cfg.use_subtitles_embedded),
        # Stable marker: do not reuse caches produced by another engine.
        "moteur_traduction": identifier_comparison(language_ref, language_src),
    }


def is_current_fingerprint(
    cfg: SyncConfig,
    old: dict,
    detection: dict | None = None,
    inputs: dict | None = None,
    *, require_resolved: bool = True,
) -> bool:
    """Match a cache without assuming missing audio-language metadata."""
    compared = dict(old)
    if not all(key in compared for key in ("langue_ref", "langue_src")):
        return False
    current = fingerprint_inputs(cfg, detection, inputs)
    if require_resolved and not all(is_resolved_language(current[key])
                                    for key in ("langue_ref", "langue_src")):
        return False
    compared.setdefault("sortie", str(cfg.output))
    # Preserve caches created before automatic extension handling.
    try:
        compared["sortie"] = str(output_path(compared["sortie"]))
    except (ValueError, TypeError, OSError):
        return False
    compared.setdefault("sous_titres_integres", False)
    return compared == current


def are_valid_previews(cfg: SyncConfig) -> bool:
    'Check that all three preview clips match the current inputs.'
    work_dir = cfg.work_directory
    if not all(
        (work_dir / item_name).is_file() and (work_dir / item_name).stat().st_size > 0
        for item_name in NAMES_CLIPS
    ):
        return False
    if not (work_dir / "audio_corrige.m4a").is_file() or (work_dir / "audio_corrige.m4a").stat().st_size == 0:
        return False
    if not (work_dir / "sous-titres_alignes.srt").is_file() or not read_json_dictionary(work_dir / "parametres.json"):
        return False
    inputs = read_json_dictionary(work_dir / "entrees.json")
    if not inputs:
        return False
    detection = read_json_dictionary(work_dir / "langues_detectees.json")
    return is_current_fingerprint(cfg, inputs, detection, inputs)


def _evidence_export(cfg: SyncConfig) -> dict:
    work_dir = cfg.work_directory
    files = {}
    for item_name in ("audio_corrige.m4a", "sous-titres_alignes.srt", "sous-titres_ref.srt"):
        file_path = work_dir / item_name
        files[item_name] = fingerprint_file(file_path) if file_path.is_file() else None
    return {"entrees": fingerprint_inputs(cfg, read_json_dictionary(work_dir / "langues_detectees.json"),
                                         read_json_dictionary(work_dir / "entrees.json")),
            "sortie": fingerprint_file(cfg.output), "fichiers": files,
            "normalisation": bool(cfg.normalize_volume),
            "subtitle_mode": cfg.subtitle_mode, "subtitle_roles": list(cfg.subtitle_roles)}


def is_valid_export(cfg: SyncConfig) -> bool:
    'Recognize only a completed export matching the current inputs and options.'
    try:
        if not cfg.output.is_file() or cfg.output.stat().st_size == 0:
            return False
        inputs = read_json_dictionary(cfg.work_directory / "entrees.json")
        detection = read_json_dictionary(cfg.work_directory / "langues_detectees.json")
        if not inputs or not is_current_fingerprint(cfg, inputs, detection, inputs):
            return False
        evidence = read_json_dictionary(cfg.work_directory / "sortie_validee.json")
        return bool(evidence) and evidence == _evidence_export(cfg)
    except (OSError, ValueError, TypeError):
        return False


def language_artifacts(work: Path, role: str) -> list[str]:
    """Identify existing artifacts affected by changing one track's language."""
    preserved = {
        "courbe_derive.csv", "courbe_derive_lisse.csv",
        "langues_detectees.json", "entrees.json",
    }
    if role == "ref":
        preserved.update({
            "segments_src.json", "mots_src.json", "sous-titres_src.srt",
            "sous-titres_integres_source.srt",
        })
    else:
        preserved.update({
            "segments_ref.json", "mots_ref.json", "sous-titres_ref.srt",
            "sous-titres_integres_reference.srt",
        })
    old_entries = [
        item_name for item_name in FILES_GENERATED
        if item_name not in preserved and (work / item_name).exists()
    ]
    return old_entries


def discard_artifacts(work: Path, names) -> None:
    """Remove only explicitly selected generated files, never the work directory."""
    for name in names:
        (work / name).unlink(missing_ok=True)


def invalidate_from(work: Path, first: str) -> None:
    """Discard downstream artifacts but retain confirmed language detection."""
    discard_artifacts(work, (name for name in FILES_GENERATED[FILES_GENERATED.index(first):]
                             if name != "langues_detectees.json"))


def transcription_complete(work: Path, role: str) -> bool:
    'A transcription cache is valid only when all three related files exist.'
    try:
        for item_name, fields in ((f"segments_{role}.json", ("start", "end", "text")),
                            (f"mots_{role}.json", ("start", "end", "word"))):
            payload = json.loads((work / item_name).read_text(encoding="utf-8"))
            if not isinstance(payload, list) or not all(
                isinstance(x, dict) and all(c in x for c in fields) for x in payload
            ):
                return False
        return (work / f"sous-titres_{role}.srt").is_file()
    except (OSError, ValueError):
        return False
