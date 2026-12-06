"""Coordinate audio/video synchronization. Use through the CLI or app_ui.py."""
from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
import threading
import tempfile
from pathlib import Path
from typing import Callable

from safe_files import atomic_write_text, atomic_write_json, read_csv, write_csv
from language_policy import DEFAULT_AUDIO_LANGUAGE, PIVOT_LANGUAGE, LEGACY_ROOT_MODEL_LANGUAGE, is_resolved_language, is_translation_language
from dialogue_matching import (candidate_indices, prepare_source_times, normalize_dialogue,
                               normalize_direct, similarity, match_dialogues)
from language_policy import (
    ENGINE_TRANSLATION_FALLBACK, AUTO_LANGUAGE, NUMBER_WINDOWS_DETECTION,
    DURATION_WINDOW_DETECTION, NUMBER_CANDIDATES_DETECTION, FRACTIONS_DETECTION,
    SPEECH_LANGUAGE_MIN_PCT, SPEECH_LANGUAGE_PRIORITY_PCT, METHOD_DETECTION_LANGUAGES,
    CONFIDENCE_LANGUAGE_MIN, CONFIDENCE_LANGUAGE_CHECK, VAD_DETECTION, NO_SPEECH_THRESHOLD,
    LANGUAGES, ALIAS_LANGUAGES, language_identity, is_language_auto, normalize_language_code,
    normalize_audio_language, supported_languages, models_required, identifier_comparison,
    detection_positions, ratio_speech_detection, _sample_bin_detection,
    select_detection_windows, select_adaptive_windows,
)
from media_resources import (
    ROOTS_SEARCH, APP_ROOT_PATH, RESOURCE_DIR, _file_paths_saved, _deduplicate,
    is_valid_whisper_model, find_whisper_model, find_cuda_dll, find_binary, find_vlc,
    find_translation_model,
)
from project_state import (
    NAMES_CLIPS, FILES_GENERATED, output_path, SyncConfig, fingerprint_file,
    read_json_dictionary, effective_language, fingerprint_inputs, is_current_fingerprint,
    are_valid_previews, _evidence_export, is_valid_export, language_artifacts,
    discard_artifacts, invalidate_from, transcription_complete, SUBTITLE_FILES, available_subtitle_roles,
)
from subtitle_tools import (
    CODECS_SUBTITLES_TEXT, SUBTITLES_EMBEDDED_MIN, SUBTITLES_WINDOW, SUBTITLES_OFFSETS,
    SUBTITLES_SIMILARITY_MIN, SUBTITLES_WINDOWS_REQUIRED, DENSITY_WINDOW, DENSITY_INTERVAL,
    DENSITY_MARGIN, DENSITY_WORDS_MIN, DENSITY_DURATION_MIN, DENSITY_ANCHORING,
    DENSITY_SPEECH_MIN, DENSITY_SCORE_RELATIVE, DENSITY_PENALTY_SILENCE,
    DENSITY_REPETITION_WINDOW, DENSITY_WORDS_REPETITION, SRT_WORDS_MAX,
    SRT_DURATION_SUSPICIOUS, SRT_DURATION_IMPOSSIBLE, REPORT_SUSPICIOUS_MAX, WATERMARK_SRT,
    HALLUCINATION_SRT, NON_SPOKEN, EXCLAMATIONS, _words_dialogue, _is_dialogue,
    short_repetitions, _duration_segment, _is_non_spoken, is_usable_subtitle, usable_subtitles,
    suspicious_duration, utterances_dialogue, windows_dialogue, threshold_density,
    _window_is_dense, _rank_window, range_span_dialogue, read_segments_aligned, checkpoints, preview_bounds,
    write_srt, read_srt, shift_segments, choose_track_subtitles, align_subtitles,
)
from timing import (
    _LazyNumpy, np, ANALYSIS_SAMPLE_RATE, INTERVAL, DIALOG_WINDOW, JUMP, OFFSET_MAX,
    MARGIN_DRIFT, MAX_ANCHOR_DEVIATION, DRIFT_GAP_MAX, CHECK_WINDOW, CHECK_SEARCH,
    CHECK_WINDOW_LONG, CHECK_SEARCH_LONG, CHECK_CONFIDENCE_FALLBACK, offset_max_frames,
    interpolated_delay, find_discontinuities, speed_from_slope, source_time, fit_drift,
    blend_anchors, fit_timing_segments, correlate_audio,
)

__version__ = "1.7.0"

# CLI logging is opt-in via --verbose.
# The GUI supplies its own callback instead.
LOG_MESSAGE_CLI = logging.getLogger("aligner.cli")

# With pythonw.exe there is no launcher console.
# Otherwise Windows creates one for every FFmpeg or FFprobe subprocess.
# CREATE_NO_WINDOW hides it without interfering with stdout or stderr.
SUBPROCESS_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Cancelled(Exception):
    'The user cancelled synchronization.'


class UndeterminedLanguage(Exception):
    "A track's language detection is not reliable enough to use."

    def __init__(
        self, role: str, code: str, probability: float, cutoff: float
    ) -> None:
        self.role = role
        self.code = str(code or "?")
        self.probability = float(probability or 0.0)
        self.cutoff = float(cutoff)
        self.threshold_vad_pct: float | None = None
        self.fallback_vad = False
        item_name = "de la vidéo de référence" if role == "ref" else "de l'audio source"
        super().__init__(
            f"Langue {item_name} indéterminée : meilleur candidat {self.code} "
            f"avec une confiance de {self.probability:.2f} "
            f"(seuil {self.cutoff:.2f}). Choisissez la langue dans la liste "
            "déroulante, puis relancez l'étape 1."
        )


# Target for optional single-pass EBU R128 normalization.
NORMALIZATION_AUDIO = "loudnorm=I=-16:TP=-2.0:LRA=11"


class Pipeline:
    'Restartable end-to-end synchronization pipeline. Disk caches are tied to the input fingerprint. Callbacks report progress to the caller; the pipeline never owns the UI.'

    def __init__(
        self,
        config: SyncConfig,
        log_message: Callable[[str], None] | None = None,
        progress_callback: Callable[[str, float | None], None] | None = None,
        cancel: threading.Event | None = None,
        detection: Callable[[str, str, float], None] | None = None,
        confirmation: Callable[[list[dict]], bool] | None = None,
        model_required: Callable[[list[dict]], bool] | None = None,
    ):
        self.cfg = config
        self.log_message = log_message or (lambda message: print(message, flush=True))
        self.progress_callback = progress_callback
        self.cancel = cancel or threading.Event()
        self.detection = detection
        self.confirmation = confirmation
        self.model_required = model_required
        self.detections: dict[str, dict] = {}
        self._languages_ready = False
        self._model_whisper_instance = None
        self.work = config.work_directory
        # Even a manually selected work directory must not allow
        # a cache write to overwrite an input or the output.
        for item_name in [*FILES_GENERATED, "entrees.json"]:
            generated = self.work / item_name
            for protected_paths in (config.video_ref, config.video_src, config.output):
                if generated.resolve() == protected_paths or (generated.exists() and protected_paths.exists()
                                                   and generated.samefile(protected_paths)):
                    raise ValueError(f"Le fichier {protected_paths.name} est en conflit avec le dossier de travail.")
        self.work.mkdir(parents=True, exist_ok=True)
        self.model = (config.model_whisper if is_valid_whisper_model(config.model_whisper)
                       else find_whisper_model())
        self.dll_cuda = config.dll_cuda or find_cuda_dll()
        self.ffmpeg = find_binary("ffmpeg")
        self.ffprobe = find_binary("ffprobe")
        # Add local binaries and CUDA libraries to PATH for dynamically
        # loaded dependencies such as CTranslate2.
        for directory_path in (self.dll_cuda, Path(self.ffmpeg).parent if Path(self.ffmpeg).is_absolute() else None):
            if directory_path is not None and str(directory_path) not in os.environ.get("PATH", ""):
                os.environ["PATH"] = str(directory_path) + os.pathsep + os.environ.get("PATH", "")

    def emit_message(self, message: str) -> None:
        self.log_message(message)

    def report_progress(self, message_text: str = "", percentage: float | None = None) -> None:
        'Report progress or raise if the user requested cancellation.'
        if self.cancel.is_set():
            raise Cancelled("Traitement annulé par l'utilisateur.")
        if message_text:
            self.emit_message(message_text)
        if self.progress_callback is not None:
            self.progress_callback(message_text, percentage)

    @staticmethod
    def _text_error(payload: bytes | str) -> list[str]:
        if isinstance(payload, bytes):
            payload = payload.decode("utf-8", "replace")
        return [text_line.strip() for text_line in payload.splitlines() if text_line.strip()]

    def _run(
        self, cmdline: list[str], binary: bool = False, check: bool = True
    ) -> subprocess.CompletedProcess:
        'Run a subprocess while responding promptly to cancellation.'
        if self.cancel.is_set():
            raise Cancelled("Traitement annulé par l'utilisateur.")
        process_handle = subprocess.Popen(
            cmdline,
            cwd=self.work,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=not binary,
            creationflags=SUBPROCESS_FLAGS,
        )
        while True:
            try:
                output, error_messages = process_handle.communicate(timeout=0.2)
                break
            except subprocess.TimeoutExpired:
                if self.cancel.is_set():
                    process_handle.kill()
                    process_handle.communicate()
                    raise Cancelled("Traitement annulé par l'utilisateur.")
        outcome = subprocess.CompletedProcess(
            cmdline, process_handle.returncode, output, error_messages
        )
        if check and outcome.returncode != 0:
            raise subprocess.CalledProcessError(
                outcome.returncode, cmdline, output, error_messages
            )
        return outcome

    def launch(self, cmdline: list[str], binary: bool = False):
        return self._run(cmdline, binary).stdout

    def _publish_media(self, cmdline: list[str], destination: Path, *, verify_resource=None) -> None:
        'Write on the destination volume and publish only after FFmpeg succeeds.'
        fd, item_name = tempfile.mkstemp(prefix=".export-", suffix=destination.suffix,
                                   dir=destination.parent)
        os.close(fd)
        temporary = Path(item_name)
        try:
            self.launch([*cmdline, str(temporary)])
            if self.cancel.is_set():
                raise Cancelled("Traitement annulé par l'utilisateur.")
            if temporary.stat().st_size == 0:
                raise RuntimeError("Le fichier exporté est vide.")
            if verify_resource is not None:
                verify_resource()
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)

    def duration_seconds(self, file_path: Path) -> float:
        output = self.launch(
            [self.ffprobe, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(file_path)]
        )
        return float(str(output).strip())

    def decode_audio_window(
        self, file_path: Path, start_pos: float, duration_seconds: float, freq: int = ANALYSIS_SAMPLE_RATE
    ) -> np.ndarray:
        'Decode a short audio fragment without loading the entire film.'
        cmdline = [
            self.ffmpeg, "-v", "error", "-ss", f"{start_pos:.3f}", "-i", str(file_path),
            "-t", f"{duration_seconds:.3f}", "-vn", "-ac", "1", "-ar", str(freq),
            "-f", "s16le", "-",
        ]
        outcome = self._run(cmdline, binary=True)
        return np.frombuffer(outcome.stdout, dtype="<i2").astype(np.float32) / 32768.0

    def decode_audio(self, file_path: Path, freq: int = ANALYSIS_SAMPLE_RATE) -> np.ndarray:
        cmdline = [
            self.ffmpeg, "-v", "error", "-i", str(file_path), "-vn", "-ac", "1",
            "-ar", str(freq), "-f", "s16le", "-",
        ]
        outcome = self._run(cmdline, binary=True)
        error_messages = self._text_error(outcome.stderr)
        if error_messages:
            raise RuntimeError(
                f"Lecture audio impossible pour {file_path.name} : " + " | ".join(error_messages[:3])
            )
        return np.frombuffer(outcome.stdout, dtype="<i2").astype(np.float32) / 32768.0

    def decode_verified_audio(self, file_path: Path, freq: int = ANALYSIS_SAMPLE_RATE) -> np.ndarray:
        'Decode audio and reject a track that ends prematurely.'
        pcm = self.decode_audio(file_path, freq)
        try:
            announced = self.duration_seconds(file_path)
        except Cancelled:
            raise
        except Exception:
            return pcm
        actual = len(pcm) / float(freq)
        if announced - actual > max(5.0, 0.01 * announced):
            raise RuntimeError(
                f"{file_path.name} semble tronqué : l'audio s'arrête à "
                f"{actual / 60:.1f} min alors que le fichier annonce "
                f"{announced / 60:.1f} min. Utilisez une copie complète."
            )
        return pcm

    def check_picture(self) -> None:
        'Optionally verify the complete video track by decoding it.'
        self.report_progress(
            "Vérification de l'image (peut prendre quelques minutes)...", 2
        )
        for file_path, role in (
            (self.cfg.video_ref, "référence"),
            (self.cfg.video_src, "source"),
        ):
            input_stream = self.launch([
                self.ffprobe, "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=index", "-of", "csv=p=0", str(file_path),
            ])
            if not str(input_stream).strip():
                self.emit_message(f"  pas d'image dans la {role}, contrôle ignoré.")
                continue
            outcome = self._run(
                [self.ffmpeg, "-v", "error", "-i", str(file_path), "-map", "0:v:0",
                 "-f", "null", "-"],
                check=False,
            )
            error_messages = self._text_error(outcome.stderr)
            if outcome.returncode != 0 and not error_messages:
                error_messages = [f"ffmpeg a interrompu la lecture (code {outcome.returncode})"]
            if error_messages:
                raise RuntimeError(
                    f"Image {role} endommagée dans {file_path.name} : "
                    + " | ".join(error_messages[:3])
                )
        self.emit_message("  image lisible jusqu'à la fin.")

    @staticmethod
    def envelope(pcm: np.ndarray) -> np.ndarray:
        n = len(pcm) // INTERVAL * INTERVAL
        blocks = pcm[:n].reshape(-1, INTERVAL)
        return np.sqrt(np.mean(blocks * blocks, axis=1))

    # 1. Audio drift curve
    def analyze(self) -> None:
        'Measure audio drift by correlation and smooth the resulting curve.'
        target_value = self.work / "courbe_derive_lisse.csv"
        if target_value.is_file():
            try:
                if read_csv(target_value):
                    self.report_progress("Analyse audio : déjà faite.", 20)
                    return
            except Exception:
                pass
            self.emit_message("  courbe lissée vide ou illisible : analyse audio relancée.")
        self.report_progress("Analyse de la dérive audio...", 5)
        a = self.envelope(self.decode_verified_audio(self.cfg.video_ref))
        b = self.envelope(self.decode_verified_audio(self.cfg.video_src))
        self.report_progress("  fichiers audio complets et lisibles.", 7)
        if len(a) < DIALOG_WINDOW or len(b) < DIALOG_WINDOW:
            raise RuntimeError(
                "Analyse impossible : une piste audio dure moins de 60 s "
                "(fenêtre de corrélation minimale)."
            )
        duration_ref = len(a) * INTERVAL / ANALYSIS_SAMPLE_RATE
        duration_src = len(b) * INTERVAL / ANALYSIS_SAMPLE_RATE
        max_frames = offset_max_frames(duration_ref, duration_src)
        self.emit_message(
            f"  recherche de dérive : +/- {max_frames * INTERVAL / ANALYSIS_SAMPLE_RATE:.0f} s "
            f"(écart de durée {abs(duration_ref - duration_src):.0f} s)."
        )

        points = correlate_audio(a, b, max_frames, self.report_progress)
        if not points:
            raise RuntimeError(
                "Analyse impossible : aucune fenêtre exploitable "
                "(audio silencieux ou trop court)."
            )
        write_csv(self.work / "courbe_derive.csv",
                   ["temps", "retard", "confiance", "marge"], points)
        reliable = [
            p for p in points
            if p["confiance"] > self.cfg.confidence_min and p["marge"] > self.cfg.margin_min
        ]
        if not reliable:
            raise RuntimeError(
                "Analyse impossible : aucune corrélation fiable "
                "(confiance ou marge trop faible)."
            )
        smoothed = []
        for i, p in enumerate(reliable):
            neighbors = [q["retard"] for q in reliable[max(0, i - 2):i + 3]]
            smoothed.append({
                "temps": p["temps"],
                "retard": round(float(np.median(neighbors)), 3),
                "confiance": p["confiance"],
            })
        write_csv(target_value, ["temps", "retard", "confiance"], smoothed)
        self.report_progress(
            f"Analyse : {len(points)} points, {len(smoothed)} fiables "
            f"({points[0]['retard']:+.2f} s -> {points[-1]['retard']:+.2f} s).", 20
        )

    # 2. Transcription
    def _languages_detected(self) -> dict:
        'Read languages detected by the most recent transcription.'
        return read_json_dictionary(self.work / "langues_detectees.json")

    def _inputs(self) -> dict:
        'Read the existing input fingerprint without recreating it.'
        return read_json_dictionary(self.work / "entrees.json")

    def _write_inputs(self, inputs: dict) -> None:
        atomic_write_json(self.work / "entrees.json", inputs, indent=2)

    def _record_language_detected(
        self, role: str, code: str, probability: float,
        windows: list[dict] | None = None,
        threshold_vad_pct: float | None = None, fallback_vad: bool = False,
    ) -> None:
        'Save a detected language and keep the input fingerprint consistent.'
        code = normalize_language_code(code)
        if not is_resolved_language(code):
            return
        payload = self._languages_detected()
        payload[role] = {
            "code": code,
            "probabilite": round(float(probability or 0.0), 3),
            "methode": METHOD_DETECTION_LANGUAGES,
        }
        if threshold_vad_pct is not None:
            payload[role]['threshold_vad_pct'] = float(threshold_vad_pct)
            payload[role]["repli_vad"] = bool(fallback_vad)
        if windows:
            payload[role]["fenetres"] = windows
        atomic_write_json(self.work / "langues_detectees.json", payload, ensure_ascii=False, indent=2)
        # An initial fingerprint can contain the Auto marker.
        # Replace it with the effective language after detection.
        inputs = self._inputs()
        if inputs:
            lookup_key = "langue_ref" if role == "ref" else "langue_src"
            inputs[lookup_key] = code
            # If the mode changes, invalidate only dependent artifacts.
            fresh_mode = identifier_comparison(inputs.get("langue_ref", ""),
                                                     inputs.get("langue_src", ""))
            if inputs.get("moteur_traduction") != fresh_mode:
                self._invalidate_outputs_comparison()
            inputs["moteur_traduction"] = fresh_mode
            self._write_inputs(inputs)

    def _notify_detection(self, role: str, code: str, confidence: float) -> None:
        'Report the detected language and confidence without touching the UI.'
        if self.detection is not None:
            self.detection(role, code, confidence)

    def _forget_language_detected(self, role: str) -> None:
        'Invalidate a previous detection when the user explicitly selects a language.'
        payload = self._languages_detected()
        if role not in payload:
            return
        del payload[role]
        atomic_write_json(self.work / "langues_detectees.json", payload, ensure_ascii=False, indent=2)

    def _invalidate_cache_language(self, role: str) -> None:
        "Invalidate this track's transcription and dependent comparison artifacts."
        old_entries = language_artifacts(self.work, role)
        if not old_entries:
            return
        self.emit_message(
            f"Langue {role} modifiée : transcription et résultats dépendants "
            "écartés (analyse audio et autre piste conservées)."
        )
        discard_artifacts(self.work, old_entries)

    def _invalidate_outputs_comparison(self) -> None:
        'Invalidate comparison outputs while retaining transcriptions and audio curves.'
        invalidate_from(self.work, "segments_src_traduits.json")

    def _language_effective(self, role: str) -> str:
        'Resolve the language used for a track, including detection.'
        code = effective_language(self.cfg, role, self._languages_detected(), self._inputs())
        if not is_resolved_language(code):
            raise UndeterminedLanguage(role, "", 0.0, self.cfg.confidence_language_min)
        return code

    def _detect_language_windows(
        self, model, pcm: np.ndarray, role: str
    ) -> tuple[str, float, list[dict], float, bool]:
        'Apply one VAD, adaptive sampling and the existing majority vote.'
        duration_seconds = len(pcm) / 16000.0
        candidate_windows = [
            {"debut": start_pos, "parole_pct": ratio_speech_detection(pcm, start_pos)}
            for start_pos in detection_positions(duration_seconds)
        ]
        windows, threshold_used, secondary_option = select_adaptive_windows(
            candidate_windows, duration_seconds, self.cfg.speech_language_min_pct
        )
        if not windows:
            failure = UndeterminedLanguage(
                role, "", 0.0, self.cfg.confidence_language_min
            )
            failure.threshold_vad_pct = threshold_used
            failure.fallback_vad = secondary_option
            raise failure
        valid: list[dict] = []
        for dialog_window in windows:
            start_pos = dialog_window["debut"]
            clip = pcm[
                int(start_pos * 16000):int((start_pos + DURATION_WINDOW_DETECTION) * 16000)
            ]
            if len(clip) < 16000:
                continue
            _, info = model.transcribe(
                clip, language=None, task="transcribe", beam_size=5
            )
            code = normalize_language_code(getattr(info, "language", "") or "")
            probability = max(
                0.0, min(1.0, float(getattr(info, "language_probability", 0.0) or 0.0))
            )
            if is_resolved_language(code):
                valid.append({
                    "code": code,
                    "probabilite": round(probability, 3),
                    "debut": round(start_pos, 1),
                    "parole_pct": round(dialog_window["parole_pct"], 1),
                })
        if not valid:
            failure = UndeterminedLanguage(
                role, "", 0.0, self.cfg.confidence_language_min
            )
            failure.threshold_vad_pct = threshold_used
            failure.fallback_vad = secondary_option
            raise failure
        voice: dict[str, int] = {}
        weight_value: dict[str, float] = {}
        for dialog_window in valid:
            voice[dialog_window["code"]] = voice.get(dialog_window["code"], 0) + 1
            weight_value[dialog_window["code"]] = weight_value.get(dialog_window["code"], 0.0) + dialog_window["probabilite"]
        winner = max(weight_value, key=lambda code: (voice[code], weight_value[code]))
        probabilities = [f["probabilite"] for f in valid if f["code"] == winner]
        confidence = sum(probabilities) / len(probabilities)
        return winner, confidence, valid, threshold_used, secondary_option

    def _subtitles_embedded(
        self, file_path: Path, language_code: str, item_name: str, model, base: int
    ) -> tuple[list[dict], str, float] | None:
        'Extract an embedded text track after validating it against the audio.'
        if not self.cfg.use_subtitles_embedded:
            return None
        role = "référence" if item_name == "ref" else "source"
        self.report_progress(f"Recherche de sous-titres intégrés dans la {role}...", base)
        try:
            output = self.launch([
                self.ffprobe, "-v", "error", "-of", "json",
                "-show_streams", str(file_path),
            ])
            payload = json.loads(output)
        except Exception as failure:
            self.emit_message(f"  {role} : sondage des sous-titres impossible : {failure}")
            return None
        streams = payload.get("streams", []) if isinstance(payload, dict) else []
        choice = choose_track_subtitles(streams, language_code)
        if choice is None:
            self.emit_message(
                f"  {role} : aucune piste de texte exploitable : transcription Whisper."
            )
            return None
        index, tag = choice
        indexes = [
            int(s["index"]) for s in streams
            if isinstance(s, dict)
            and str(s.get("codec_type", "")).lower() == "subtitle"
        ]
        if index not in indexes:
            return None
        clip = (
            "sous-titres_integres_reference.srt" if item_name == "ref"
            else "sous-titres_integres_source.srt"
        )
        target_value = self.work / clip
        try:
            self.launch([
                self.ffmpeg, "-y", "-v", "error", "-i", str(file_path),
                "-map", f"0:s:{indexes.index(index)}", "-c:s", "srt", str(target_value),
            ])
            segments = read_srt(target_value)
        except Exception as failure:
            self.emit_message(
                f"  {role} : extraction des sous-titres intégrés impossible : {failure}"
            )
            return None
        if len(segments) < SUBTITLES_EMBEDDED_MIN:
            self.emit_message(
                f"  {role} : piste intégrée trop pauvre ({len(segments)} répliques) : "
                "transcription Whisper."
            )
            return None
        verified_language = normalize_language_code(tag) if tag else normalize_language_code(language_code)
        try:
            duration_seconds = self.duration_seconds(file_path)
        except Exception:
            duration_seconds = max(float(s["end"]) for s in segments) + SUBTITLES_WINDOW
        limit_value = max(0.0, duration_seconds - SUBTITLES_WINDOW)
        successes: list[tuple[float, float]] = []
        for rank in range(3):
            self.report_progress(percentage=base + 1 + 2 * (rank + 1))
            cluster = segments[rank * len(segments) // 3:(rank + 1) * len(segments) // 3]
            if not cluster:
                continue
            middle = float(cluster[len(cluster) // 2]["start"])
            start_pos = max(0.0, min(middle - SUBTITLES_WINDOW / 2, limit_value))
            try:
                pcm = self.decode_audio_window(
                    file_path, start_pos, SUBTITLES_WINDOW, 16000
                )
                generator, _ = model.transcribe(
                    pcm, language=verified_language, task="transcribe", beam_size=5,
                    condition_on_previous_text=False, word_timestamps=False,
                    no_speech_threshold=NO_SPEECH_THRESHOLD,
                )
                text_audio = normalize_dialogue(
                    " ".join(str(getattr(seg, "text", "")) for seg in generator)
                )
            except Exception as failure:
                self.emit_message(f"  {role} : contrôle {rank + 1}/3 impossible : {failure}")
                continue
            best = (0.0, 0.0)
            # Resolve a tie using the smallest absolute offset,
            # not the first entry in the list.
            for offset in sorted(SUBTITLES_OFFSETS, key=abs):
                chunks = [
                    s["text"] for s in segments
                    if start_pos <= float(s["start"]) + offset < start_pos + SUBTITLES_WINDOW
                ]
                score = similarity(text_audio, normalize_dialogue(" ".join(chunks)))
                if score > best[0]:
                    best = (score, offset)
            if best[0] >= SUBTITLES_SIMILARITY_MIN:
                successes.append(best)
        if len(successes) < SUBTITLES_WINDOWS_REQUIRED:
            self.emit_message(
                f"  {role} : sous-titres intégrés écartés : seulement "
                f"{len(successes)}/3 fenêtre(s) concordantes ; transcription Whisper."
            )
            return None
        offset = float(np.median([d for _, d in successes]))
        segments = shift_segments(segments, offset)
        self.emit_message(
            f"  {role} : sous-titres intégrés retenus : piste #{index} ({verified_language}), "
            f"{len(segments)} répliques, décalage {offset:+.1f} s, "
            f"{len(successes)}/3 fenêtres concordantes."
        )
        return segments, verified_language, offset

    def _subtitles_embedded_source(self, language_code: str, model):
        'Compatibility alias for callers targeting only the source track.'
        return self._subtitles_embedded(
            self.cfg.video_src, language_code, "src", model, 38
        )

    def _load_model_whisper(self):
        'Load Whisper once from a local model and fall back to CPU if required.'
        if self._model_whisper_instance is None:
            if not is_valid_whisper_model(self.model):
                self.model = find_whisper_model()
            if not is_valid_whisper_model(self.model):
                raise RuntimeError(
                    "Modèle Whisper local absent ou incomplet. Ouvrez Paramètres → Configuration des dépendances "
                    "et sélectionnez le dossier du modèle existant ou restaurez-le."
                )
            if (self.dll_cuda is not None
                    and os.environ.get("SYNCHRO_ACCELERATION", "gpu") != "cpu"):
                os.environ["PATH"] = str(self.dll_cuda) + os.pathsep + os.environ["PATH"]
            self.report_progress(f"Transcription Whisper avec {self.model}...", 20)
            from faster_whisper import WhisperModel

            if os.environ.get("SYNCHRO_ACCELERATION", "gpu") != "cpu":
                try:
                    self._model_whisper_instance = WhisperModel(
                        str(self.model), device="cuda", compute_type="float16")
                    return self._model_whisper_instance
                except Exception as failure:
                    if not is_valid_whisper_model(self.model):
                        raise RuntimeError(f"Modèle Whisper absent ou incomplet : {self.model}") from failure
                    self.report_progress(f"Échec du chargement Whisper sur CUDA : {failure}. Essai sur CPU.", 21)
            else:
                self.report_progress("Transcription sur CPU (mode configuré).", 21)
            self._model_whisper_instance = WhisperModel(
                str(self.model), device="cpu", compute_type="int8")
        return self._model_whisper_instance

    def detect_languages(self) -> None:
        'Resolve automatic track languages before full transcription.'
        if self._languages_ready:
            return
        self.detections.clear()
        # Segment presence alone does not make the detection current.
        # Redo automatic detections made at the old fixed 10 percent threshold.
        # Explicit languages and current caches require no decoding
        # or renewed Whisper inference in the loop below.
        model = None
        a_confirm: list[dict] = []
        for file_path, language_code, role in (
            (self.cfg.video_ref, self.cfg.language_ref, "ref"),
            (self.cfg.video_src, self.cfg.language_src, "src"),
        ):
            if not is_language_auto(language_code):
                self._forget_language_detected(role)
                self.detections[role] = {
                    "code": normalize_language_code(language_code), "confiance": 1.0, "fenetres": []
                }
                continue
            detected_languages = self._languages_detected().get(role, {})
            if not isinstance(detected_languages, dict):
                detected_languages = {}
            code_cache = normalize_language_code(str(detected_languages.get("code", "")))
            try:
                confidence_cache = float(detected_languages.get("probabilite", 0.0) or 0.0)
            except (TypeError, ValueError):
                confidence_cache = 0.0
            cache_compatible = (detected_languages.get("methode") == METHOD_DETECTION_LANGUAGES
                                and self.cfg.confidence_language_min <= confidence_cache <= 1.0)
            if (
                cache_compatible
                and (self.work / f"segments_{role}.json").is_file()
                and is_resolved_language(code_cache)
            ):
                self.detections[role] = {
                    "code": code_cache,
                    "confiance": confidence_cache,
                    "fenetres": detected_languages.get("fenetres", []),
                }
                self._notify_detection(role, code_cache, confidence_cache)
                self.emit_message(
                    f"  {role} : détection en cache : "
                    f"{language_identity(code_cache)[1]} ({code_cache}), "
                    f"confiance {confidence_cache:.2f}."
                )
                a_confirm.append({"role": role, "code": code_cache, "confiance": confidence_cache})
                continue
            if model is None:
                model = self._load_model_whisper()
            self.report_progress(f"  détection {role} (passages parlés)...")
            pcm = self.decode_verified_audio(file_path, 16000)
            try:
                try:
                    code, confidence, windows, threshold_used, secondary_option = \
                        self._detect_language_windows(model, pcm, role)
                except UndeterminedLanguage as failure:
                    threshold_error = getattr(failure, 'threshold_vad_pct', None)
                    if threshold_error is not None:
                        self.emit_message(
                            f"  {role} : VAD : aucune fenêtre exploitable — "
                            f"seuil de présence vocale {threshold_error:.0f} %"
                            f"{', après repli' if failure.fallback_vad else ''}."
                        )
                    raise
            finally:
                del pcm
            if secondary_option:
                self.emit_message(
                    f"  {role} : VAD : parole insuffisante au seuil de "
                    f"{SPEECH_LANGUAGE_PRIORITY_PCT:.0f} %, "
                    f"repli à {self.cfg.speech_language_min_pct:.0f} %."
                )
            self.emit_message(
                f"  {role} : VAD : {len(windows)} fenêtre(s) retenue(s) — "
                f"seuil de présence vocale {threshold_used:.0f} %."
            )
            if not is_resolved_language(code) or not self.cfg.confidence_language_min <= confidence <= 1.0:
                raise UndeterminedLanguage(
                    role, code, confidence, self.cfg.confidence_language_min
                )
            if code != code_cache and (self.work / f"segments_{role}.json").exists():
                self._invalidate_cache_language(role)
            self.detections[role] = {
                "code": code, "confiance": confidence, "fenetres": windows
            }
            self._record_language_detected(
                role, code, confidence, windows, threshold_used, secondary_option
            )
            self._notify_detection(role, code, confidence)
            name_language = language_identity(code)[1]
            self.emit_message(
                f"  {role} : langue détectée : {name_language} ({code}), "
                f"confiance {confidence:.2f}."
            )
            a_confirm.append({"role": role, "code": code, "confiance": confidence})
        uncertain = [
            detection for detection in a_confirm
            if detection["confiance"] < CONFIDENCE_LANGUAGE_CHECK
        ]
        if uncertain:
            if self.confirmation is None:
                self.emit_message(
                    "  langues à vérifier (60–80 %) : confirmation impossible en "
                    "ligne de commande, le traitement continue avec la langue détectée."
                )
            elif not self.confirmation(uncertain):
                raise Cancelled(
                    "Détection à vérifier : choisissez la langue dans la liste, "
                    "puis relancez l'analyse."
                )
        # Once both languages are known, verify the required translation models
        # before starting full transcription.
        # Otherwise that work could be wasted.
        requirements: list[dict] = []
        languages = models_required(self.detections["ref"]["code"], self.detections["src"]["code"])
        for role in ("ref", "src"):
            detected = self.detections.get(role)
            if not detected:
                continue
            code = normalize_language_code(str(detected.get("code", "")))
            if code in languages and find_translation_model(code) is None:
                requirements.append({
                    "role": role,
                    "code": code,
                    "confiance": float(detected.get("confiance", 0.0) or 0.0),
                })
        if requirements:
            languages_required = ", ".join(sorted({entry["code"] for entry in requirements}))
            if self.model_required is None:
                raise RuntimeError("Modèle(s) manquant(s) : " + languages_required
                                   + f"→{PIVOT_LANGUAGE}. Installez-les avant la transcription.")
            elif not self.model_required(requirements):
                raise Cancelled("Modèle de traduction non installé.")
            else:
                missing_items = sorted({
                    entry["code"] for entry in requirements
                    if find_translation_model(entry["code"]) is None
                })
                if missing_items:
                    raise RuntimeError(
                        "Le modèle "
                        + ", ".join(f"{code}→{PIVOT_LANGUAGE}" for code in missing_items)
                        + " reste indisponible. Ouvrez « Gestionnaire des modèles "
                        "de traduction… » puis relancez l'analyse."
                    )

        self._languages_ready = True

    def _transcription_complete(self, role: str) -> bool:
        return transcription_complete(self.work, role)

    def transcribe_tracks(self) -> None:
        'Transcribe both videos with local Whisper and preserve word timestamps.'
        self.detect_languages()
        for role in ("ref", "src"):
            target_value = self.work / f"segments_{role}.json"
            associated = (target_value, self.work / f"mots_{role}.json", self.work / f"sous-titres_{role}.srt",
                        self.work / f"segments_{role}_traduits.json", self.work / "ancres_dialogues.csv",
                        self.work / "audio_corrige.m4a")
            if any(f.exists() for f in associated) and not self._transcription_complete(role):
                self._invalidate_cache_language(role)
                if target_value.exists():
                    raise RuntimeError(f"Impossible d'écarter la transcription incomplète {role}.")
        if (self.work / "segments_src.json").exists() and (self.work / "segments_ref.json").exists():
            self.report_progress("Transcription : déjà faite.", 55)
            return
        model = self._load_model_whisper()
        for rank, (file_path, language_code, item_name) in enumerate([
            (self.cfg.video_ref, self.cfg.language_ref, "ref"),
            (self.cfg.video_src, self.cfg.language_src, "src"),
        ]):
            base = 21 + 17 * rank
            target_value = self.work / f"segments_{item_name}.json"
            if target_value.exists():
                continue
            detection = self.detections.get(item_name, {})
            language_track = detection.get("code") or normalize_language_code(language_code)
            embedded = self._subtitles_embedded(file_path, language_track, item_name, model, base)
            if embedded is not None:
                segments, verified_language, _ = embedded
                atomic_write_text(self.work / f"mots_{item_name}.json", "[]", encoding="utf-8")
                write_srt(
                    self.work / f"sous-titres_{item_name}.srt", usable_subtitles(segments)
                )
                atomic_write_json(target_value, segments, ensure_ascii=False, indent=1)
                # Keep the confirmed audio-language record when using embedded subtitles.
                self.emit_message(
                    f"  {item_name} : {len(segments)} répliques issues de la piste intégrée, "
                    f"langue {verified_language}, transcription complète évitée."
                )
                continue
            auto = is_language_auto(language_code)
            display = "détection automatique" if auto else language_code
            self.report_progress(f"  transcription {item_name} ({display})...", base)
            pcm = self.decode_verified_audio(file_path, 16000)
            duration_pcm = max(1.0, len(pcm) / 16000.0)
            chosen_language = detection.get("code") or normalize_language_code(language_code)
            confidence = detection.get("confiance", 1.0)
            if not is_resolved_language(chosen_language):
                raise UndeterminedLanguage(item_name, "", 0.0, self.cfg.confidence_language_min)
            if auto:
                if confidence < self.cfg.confidence_language_min:
                    raise UndeterminedLanguage(
                        item_name, chosen_language, confidence, self.cfg.confidence_language_min
                    )
            generator, _ = model.transcribe(
                pcm, language=chosen_language, task="transcribe", beam_size=5,
                condition_on_previous_text=False, word_timestamps=True,
                no_speech_threshold=NO_SPEECH_THRESHOLD,
            )
            segments: list[dict] = []
            word_list: list[dict] = []
            for seg in generator:
                self.report_progress(
                    percentage=base + 15 * min(1.0, float(seg.end or 0.0) / duration_pcm)
                )
                speech_lines = list(seg.words or [])
                start_pos = speech_lines[0].start if speech_lines else seg.start
                end_pos = speech_lines[-1].end if speech_lines else seg.end
                segments.append({
                    "start": round(float(start_pos), 3),
                    "end": round(float(end_pos), 3),
                    "text": seg.text.strip(),
                })
                for single_word in speech_lines:
                    if single_word.start is not None and single_word.end is not None:
                        word_list.append({
                            "start": round(float(single_word.start), 3),
                            "end": round(float(single_word.end), 3),
                            "word": single_word.word,
                        })
            atomic_write_json(self.work / f"mots_{item_name}.json", word_list, ensure_ascii=False, indent=1)
            write_srt(self.work / f"sous-titres_{item_name}.srt", usable_subtitles(segments))
            atomic_write_json(target_value, segments, ensure_ascii=False, indent=1)
            # Whisper was explicitly given the confirmed language above. Retain
            # that decision and its original VAD evidence rather than relabeling
            # the track from a later inference response.
            selected_candidate = chosen_language
            name_language = language_identity(selected_candidate)[1]
            detail = f", confiance {confidence:.2f}" if auto else ""
            self.emit_message(
                f"  {item_name} : {len(segments)} répliques, {len(word_list)} mots, "
                f"langue {name_language} ({selected_candidate}){detail}."
            )
            del pcm

    # 3. Translation
    def translate(self) -> None:
        'Prepare dialogue lines for comparison.'
        detection = read_json_dictionary(self.work / "langues_detectees.json")
        inputs = read_json_dictionary(self.work / "entrees.json")
        languages = {role: effective_language(self.cfg, role, detection, inputs)
                   for role in ("ref", "src")}
        for role, code in languages.items():
            if not is_resolved_language(code):
                raise UndeterminedLanguage(role, "", 0.0, self.cfg.confidence_language_min)
        mode = identifier_comparison(languages["ref"], languages["src"])
        if inputs and inputs.get("moteur_traduction") != mode:
            self._invalidate_outputs_comparison()
            inputs["moteur_traduction"] = mode
            self._write_inputs(inputs)
        requirements = models_required(languages["ref"], languages["src"])
        for role, language_code in languages.items():
            self._translate_track(role, language_code, direct=language_code not in requirements)

    def _translate_track(self, role: str, language_code: str, direct: bool = False) -> None:
        "Prepare one track's dialogue using English as the pivot language."
        source = self.work / f"segments_{role}.json"
        target_value = self.work / f"segments_{role}_traduits.json"
        srt = self.work / f"sous-titres_{role}_traduits.srt"
        segments = json.loads(source.read_text(encoding="utf-8"))
        if target_value.exists() and srt.exists():
            try:
                cache = json.loads(target_value.read_text(encoding="utf-8"))
                if (isinstance(cache, list) and len(cache) == len(segments)
                        and all(isinstance(x, dict) and isinstance(x.get("text"), str)
                                and x.get("start") == seg["start"] and x.get("end") == seg["end"]
                                for x, seg in zip(cache, segments))):
                    self.report_progress(f"Traduction {role} : déjà faite.", 65)
                    return
            except (OSError, ValueError, TypeError, KeyError):
                pass
        # Missing or partial translation caches invalidate anchors,
        # correction outputs and previews that depend on them.
        target_value.unlink(missing_ok=True)
        srt.unlink(missing_ok=True)
        invalidate_from(self.work, "ancres_dialogues.csv")
        if direct or language_code == PIVOT_LANGUAGE:
            translated_items = [
                {"start": s["start"], "end": s["end"], "text": s["text"]}
                for s in segments
            ]
            self.report_progress(
                f"Comparaison {role} : texte original ({language_code}), aucun modèle requis.", 65
            )
        else:
            from ct2_translation import CT2Translator

            local = find_translation_model(language_code)
            if local is None:
                raise RuntimeError(
                    f"Le modèle de traduction {language_code}→{PIVOT_LANGUAGE} n'est pas installé. "
                    "Cliquez sur « Gestionnaire des modèles de traduction… », "
                    f"installez la langue « {language_code} », puis relancez l'analyse."
                )
            self.report_progress(f"Traduction {role} ({language_code}→{PIVOT_LANGUAGE}) avec {local.name}...", 55)
            translator = CT2Translator(local)
            translated_items = []
            for i in range(0, len(segments), 32):
                self.report_progress(
                    percentage=55 + 10 * (i + 1) / max(1, len(segments))
                )
                batch = segments[i:i + 32]
                messages = translator.translate([s["text"] for s in batch])
                for seg, message_text in zip(batch, messages):
                    translated_items.append({
                        "start": seg["start"], "end": seg["end"], "text": message_text.strip()
                    })
        atomic_write_json(target_value, translated_items, ensure_ascii=False, indent=1)
        write_srt(srt, usable_subtitles(translated_items))
        self.report_progress(f"Comparaison {role} : {len(translated_items)} répliques ({language_code if direct else PIVOT_LANGUAGE}).", 65)

    # 4. Dialogue anchors
    def anchors(self) -> None:
        'Match original and translated lines using reciprocal best matches.'
        target_value = self.work / "ancres_dialogues.csv"
        if target_value.exists():
            self.report_progress("Appariement : déjà fait.", 72)
            return
        self.report_progress("Appariement des répliques...", 65)
        ref = json.loads((self.work / "segments_ref.json").read_text(encoding="utf-8"))
        src = json.loads((self.work / "segments_src.json").read_text(encoding="utf-8"))
        # Compare the original text for matching languages and pivot to English
        # otherwise. Do not change the delivered subtitle text.
        ref_pivot = self.work / "segments_ref_traduits.json"
        if ref_pivot.is_file():
            ref_pivot_txt = json.loads(ref_pivot.read_text(encoding="utf-8"))
            ref = [
                {**original, "text": translation.get("text", original["text"])}
                for original, translation in zip(ref, ref_pivot_txt)
            ]
        translated = json.loads((self.work / "segments_src_traduits.json").read_text(encoding="utf-8"))
        curve = read_csv(self.work / "courbe_derive_lisse.csv")
        # Read raw JSON instead of applying the delivered SRT filter.
        # Short, well-timed lines may still identify cuts.
        # Reject false pairs using the +/- 2.5 s window, reciprocal matching,
        # and the maximum anchor offset.
        language_ref, language_src = self._language_effective("ref"), self._language_effective("src")
        pairs = match_dialogues(
            ref, src, translated, curve, language_ref, language_src, self.report_progress
        )
        write_csv(target_value, ["temps_ref", "temps_src", "delta", "score", "texte_ref", "texte_src"], pairs)
        self.report_progress(f"Appariement : {len(pairs)} ancres retenues.", 72)

    # 5. Drift correction
    def _reuse_correction(self, target_value: Path, audio: Path, srt: Path, old_entries: dict) -> bool:
        """Reuse a complete correction, rebuilding only outputs that need it."""
        # Existing settings without a volume flag represent unnormalized audio.
        # Treating them that way avoids re-encoding an already validated result
        # when the user simply restarts.
        norm_previous = bool(old_entries.get("normalisation", False))
        norm_demand = bool(self.cfg.normalize_volume)
        if old_entries and isinstance(old_entries.get("segments"), list) and old_entries["segments"] and audio.is_file() and audio.stat().st_size > 0:
            if norm_previous != norm_demand:
                # If only volume normalization changed, rewrite the audio
                # from cached segments without repeating analysis or transcription,
                # then refresh the subtitles and report.
                self._check_consistency_inputs()
                self.report_progress(
                    "Réécriture de l'audio (normalisation "
                    + ("activée" if norm_demand else "désactivée") + ")...",
                    72,
                )
                parameters = dict(old_entries)
                parameters["normalisation"] = norm_demand
                # Invalidate previous checks before publishing new audio.
                discard_artifacts(self.work, (*NAMES_CLIPS, "sortie_validee.json", "parametres.json"))
                self._write_audio(parameters["segments"], float(parameters["duree_video"]))
                atomic_write_json(target_value, parameters, ensure_ascii=False, indent=2)
                self.report_progress(percentage=86)
                self._recompute_subtitles(parameters["segments"], parameters)
                self.report_progress("Audio réécrit avec la normalisation demandée.", 92)
                return True
            if srt.exists():
                self.report_progress("Correction : déjà faite.", 92)
                # An interruption after residual measurement can leave the report missing.
                # Recreate it without touching the validated audio
                # or subtitles.
                if not (self.work / "RAPPORT.txt").is_file():
                    self.report_progress("Régénération du rapport manquant...", 90)
                    try:
                        self._report_from_cache(dict(old_entries))
                    except (KeyError, OSError, TypeError, ValueError) as failure:
                        self.emit_message(f"  rapport non régénéré : {failure}")
                return True
            # Keep the validated audio and rebuild subtitles only,
            # using the same time transformation, for example after
            # a subtitle timestamp correction.
            self._check_consistency_inputs()
            self.report_progress("Régénération des sous-titres (audio conservé)...", 72)
            parameters = dict(old_entries)
            self._recompute_subtitles(parameters["segments"], parameters)
            self.report_progress("Sous-titres recalés régénérés.", 92)
            return True
        return False

    def correct(self) -> None:
        'Apply the affine transformation to audio and subtitles and measure the residual.'
        target_value = self.work / "parametres.json"
        audio = self.work / "audio_corrige.m4a"
        srt = self.work / "sous-titres_alignes.srt"
        old_entries = read_json_dictionary(target_value)
        if self._reuse_correction(target_value, audio, srt, old_entries):
            return
        self.report_progress("Calcul et application de la correction...", 72)
        curve = read_csv(self.work / "courbe_derive_lisse.csv")
        time_point, delays = blend_anchors(
            curve, read_csv(self.work / "ancres_dialogues.csv"), self.emit_message
        )
        movie = self.duration_seconds(self.cfg.video_ref)
        source = self.duration_seconds(self.cfg.video_src)

        segments, discontinuities, points_rejected = fit_timing_segments(
            time_point, delays, movie,
            self.cfg.points_discontinuity, self.cfg.gain_discontinuity,
        )

        first = segments[0]
        origin = first["retard_initial"]
        slope = first["pente"]
        speed = first["vitesse"]
        corrected_duration = speed * (source - origin)
        end_padding = max(0.0, movie - corrected_duration)
        parameters = {
            "retard_initial": origin,
            "pente": slope,
            "vitesse": speed,
            "duree_video": round(movie, 3),
            "duree_source": round(source, 3),
            "duree_corrigee": round(float(corrected_duration), 3),
            "bourrage": round(float(end_padding), 3),
            "ruptures": [round(r, 3) for r in discontinuities],
            "normalisation": bool(self.cfg.normalize_volume),
            "segments": segments,
        }
        discard_artifacts(self.work, (*NAMES_CLIPS, "sortie_validee.json", "audio_corrige.m4a", "sous-titres_alignes.srt"))
        atomic_write_json(target_value, parameters, ensure_ascii=False, indent=2)

        model = []
        for t, d in zip(time_point, delays):
            seg = next(
                (s for s in segments if s["debut_ref"] <= t <= s["fin_ref"]),
                segments[-1],
            )
            model.append({
                "temps": round(float(t), 2),
                "retard_mesure": round(float(d), 3),
                "retard_modele": round(seg["retard_initial"] + seg["pente"] * float(t), 3),
            })
        write_csv(
            self.work / "courbe_finale.csv",
            ["temps", "retard_mesure", "retard_modele"],
            model,
        )
        if discontinuities:
            self.emit_message("  ruptures détectées : " + ", ".join(f"{r / 60:.1f} min" for r in discontinuities))
        if points_rejected:
            self.emit_message(
                f"  {points_rejected} point(s) aberrant(s) écarté(s) de l'ajustement "
                f"(tolérance {DRIFT_GAP_MAX:g} s)."
            )
        self.emit_message(f"  {len(segments)} segment(s), décalage initial {origin:.3f} s, "
                  f"vitesse x{speed:.8f}, silence de fin {end_padding:.3f} s.")

        self._write_audio(segments, movie)
        self._recompute_subtitles(segments, parameters)
        self.report_progress("Audio corrigé et sous-titres recalés générés.", 92)

    def _write_audio(self, segments: list[dict], movie: float) -> None:
        'Write audio_corrige.m4a with a single filter chain for any segment count.'
        n = max(1, len(segments))
        inputs = "".join(f"[a{i}]" for i in range(n))
        sections = []
        for i, s in enumerate(segments[:n]):
            filter_section = (
                f"[a{i}]atrim=start={s['debut_src_effectif']:.4f}:end={s['fin_src']:.4f},"
                "asetpts=PTS-STARTPTS,"
                f"atempo={1.0 / s['vitesse']:.8f},"
                "asetpts=PTS-STARTPTS"
            )
            if s["pre_silence"] > 0.01:
                filter_section += f",adelay=all=1:delays={int(round(s['pre_silence'] * 1000))}"
            sections.append(filter_section + f"[s{i}]")
        outputs = "".join(f"[s{i}]" for i in range(n))
        filter_expression = (
            f"[0:a]asplit={n}{inputs};"
            + ";".join(sections)
            + f";{outputs}concat=n={n}:v=0:a=1,"
            + f"apad,atrim=duration={movie:.4f},asetpts=N/SR/TB"
        )
        # Apply loudnorm at the end of the audio chain.
        # It changes level, not timestamps,
        # so subtitle synchronization is unaffected.
        if self.cfg.normalize_volume:
            filter_expression += "," + NORMALIZATION_AUDIO
        filter_expression += "[a]"
        self.report_progress("  écriture de la piste audio corrigée...", 80)
        self._publish_media([
            self.ffmpeg, "-y", "-v", "error", "-i", str(self.cfg.video_src), "-vn",
            "-filter_complex", filter_expression, "-map", "[a]",
            "-c:a", "aac", "-b:a", "192k", "-ar", "44100",
        ], self.work / "audio_corrige.m4a")

    def _recompute_subtitles(
        self, segments: list[dict], parameters: dict
    ) -> None:
        'Apply the exact audio time transformation to the subtitles.'
        segments_src = json.loads((self.work / "segments_src.json").read_text(encoding="utf-8"))
        deliverables = align_subtitles(segments_src, segments)
        write_srt(self.work / "sous-titres_alignes.srt", deliverables)
        atomic_write_json(self.work / "segments_alignes.json", deliverables, ensure_ascii=False, indent=1)
        self._refresh_report(parameters)

    def _report_from_cache(self, parameters: dict) -> None:
        'Rebuild the report from measured residuals without rerunning FFmpeg.'
        try:
            residuals = []
            for text_line in read_csv(self.work / "residus.csv"):
                try:
                    residuals.append({
                        "temps": float(text_line["temps"]),
                        "residu": str(text_line.get("residu", "")),
                        "confiance": text_line.get("confiance", ""),
                        "remarque": text_line.get("remarque", ""),
                    })
                except (KeyError, TypeError, ValueError):
                    continue
        except (OSError, ValueError):
            residuals = []
        try:
            count_anchors = len(read_csv(self.work / "ancres_dialogues.csv"))
        except (OSError, ValueError):
            count_anchors = 0
        self.write_report(parameters, count_anchors, residuals)

    def _refresh_report(self, parameters: dict) -> None:
        'Recompute the residuals and report using the current checkpoints.'
        try:
            residuals = self.inspect()
        except Exception as failure:
            self.emit_message(f"  contrôle de résidu indisponible : {failure}")
            residuals = []
        measurements = [abs(float(r["residu"])) for r in residuals if r["residu"] != ""]
        if measurements:
            verdict = (
                "OK" if max(measurements) <= self.cfg.tolerance_residual
                else "à vérifier à l'écoute"
            )
            self.emit_message("  résidus : " + ", ".join(f"{v:+.2f} s" for v in (
                float(r["residu"]) for r in residuals if r["residu"] != ""
            )) + f" ({verdict})")
        try:
            count_anchors = len(read_csv(self.work / "ancres_dialogues.csv"))
        except (OSError, ValueError):
            count_anchors = 0
        self.write_report(parameters, count_anchors, residuals)

    def _measure_residual(
        self, time_point: float, audio: Path, dialog_window: int, search_span: int
    ) -> tuple[float | str, float, str]:
        'Correlate reference audio and corrected audio around a local time window.'
        duration_seconds = (
            dialog_window + 2 * search_span
        ) * INTERVAL / ANALYSIS_SAMPLE_RATE + 6.0
        start_pos = max(0.0, time_point - duration_seconds / 2.0)
        ref = self.envelope(self.decode_audio_window(self.cfg.video_ref, start_pos, duration_seconds))
        cor = self.envelope(self.decode_audio_window(audio, start_pos, duration_seconds))
        if (len(ref) < 10 + dialog_window or len(cor) < 10 + dialog_window + search_span):
            return "", 0.0, "fenêtre trop courte"
        x = ref[10:10 + dialog_window].astype(np.float32, copy=True)
        x -= x.mean()
        vector_norm = float(np.linalg.norm(x))
        if vector_norm == 0:
            return "", 0.0, "silence de référence"
        x /= vector_norm
        blocks = np.lib.stride_tricks.sliding_window_view(cor, dialog_window).astype(np.float32)
        blocks -= blocks.mean(axis=1, keepdims=True)
        blocks /= np.maximum(np.linalg.norm(blocks, axis=1, keepdims=True), 1e-12)
        indexes = [
            i for i in range(10 - search_span, 10 + search_span + 1)
            if 0 <= i < len(blocks)
        ]
        scores = np.array([float(blocks[i] @ x) for i in indexes])
        if scores.size == 0:
            return "", 0.0, "aucune fenêtre comparable"
        best = int(np.argmax(scores))
        confidence = float(scores[best])
        residual = (indexes[best] - 10) * INTERVAL / ANALYSIS_SAMPLE_RATE
        if confidence < self.cfg.confidence_min:
            return "", confidence, "mesure peu fiable"
        return round(residual, 2), confidence, ""

    def _preview_bounds(self, movie: float) -> tuple[float, float]:
        """Use full-duration checks, respecting explicit CLI bounds."""
        return preview_bounds(movie, self.cfg.start_pos_film, self.cfg.fin_film)

    def inspect(self) -> list[dict]:
        'Measure the remaining offset, falling back to a wider window if necessary.'
        audio = self.work / "audio_corrige.m4a"
        if not audio.is_file() or audio.stat().st_size == 0:
            return []
        movie = self.duration_seconds(self.cfg.video_ref)
        start_pos, end_pos = self._preview_bounds(movie)
        segments = read_segments_aligned(self.work)
        outcomes: list[dict] = []
        for time_point in checkpoints(start_pos, end_pos, movie, segments):
            residual, confidence, note = self._measure_residual(
                time_point, audio, CHECK_WINDOW, CHECK_SEARCH
            )
            if confidence < CHECK_CONFIDENCE_FALLBACK:
                long_residual, long_confidence, long_note = self._measure_residual(
                    time_point, audio, CHECK_WINDOW_LONG, CHECK_SEARCH_LONG
                )
                if long_confidence > confidence:
                    residual, confidence, note = long_residual, long_confidence, long_note
            outcomes.append({
                "temps": round(time_point, 3),
                "residu": residual,
                "confiance": round(confidence, 3),
                "remarque": note,
            })
        write_csv(
            self.work / "residus.csv",
            ["temps", "residu", "confiance", "remarque"],
            outcomes,
        )
        return outcomes

    def write_report(
        self, parameters: dict, count_anchors: int, residuals: list[dict] | None = None
    ) -> None:
        file_lines = [
            "Rapport de synchronisation", "===========================", "",
            f"Vidéo de référence : {self.cfg.video_ref.name}",
            f"Vidéo source audio : {self.cfg.video_src.name}", "",
        ]
        segments = parameters.get("segments", [])
        if len(segments) > 1:
            file_lines.append("Correction par segments :")
            for i, s in enumerate(segments, 1):
                file_lines.append(
                    f"  {i}. {s['debut_ref'] / 60:.1f} - {s['fin_ref'] / 60:.1f} min : "
                    f"décalage {s['retard_initial']:.2f} s, "
                    f"vitesse x{s['vitesse']:.6f}"
                )
            file_lines.append("")
        else:
            file_lines += [
                "Correction globale :",
                f"  décalage initial : {parameters['retard_initial']} s",
                f"  pente : {parameters['pente']}",
                f"  vitesse : x{parameters['vitesse']}",
                f"  durée corrigée : {parameters['duree_corrigee']} s",
                f"  silence final ajouté : {parameters['bourrage']} s", "",
            ]
        file_lines += [f"  ancres de dialogue : {count_anchors}", ""]
        if residuals:
            file_lines.append("Contrôle après correction (audio corrigé / référence) :")
            for r in residuals:
                if r["residu"] == "":
                    file_lines.append(
                        f"  {r['temps'] / 60:.1f} min : non mesurable "
                        f"({r.get('remarque', 'signal faible')})"
                    )
                else:
                    file_lines.append(
                        f"  {r['temps'] / 60:.1f} min : résidu {float(r['residu']):+.2f} s "
                        f"(confiance {r['confiance']})"
                    )
            measurements = [abs(float(r["residu"])) for r in residuals if r["residu"] != ""]
            if measurements:
                file_lines.append(
                    "  verdict : " + (
                        "OK" if max(measurements) <= self.cfg.tolerance_residual
                        else "à vérifier à l'écoute"
                    )
                    + f" (tolérance {self.cfg.tolerance_residual:.2f} s)"
                )
            file_lines.append("")
        suspicious = suspicious_duration(read_segments_aligned(self.work))
        if suspicious:
            file_lines.append(
                "Répliques courtes conservées (4-8 s) : à vérifier à la lecture,"
            )
            file_lines.append("  une répétition peut être un vrai dialogue ; rien n'est retiré ici.")
            for s in suspicious[:REPORT_SUSPICIOUS_MAX]:
                file_lines.append(
                    f"  {s['start'] / 60:.1f} min ({s['duree']:.1f} s) : {s['text']}"
                )
            if len(suspicious) > REPORT_SUSPICIOUS_MAX:
                file_lines.append(
                    f"  ... et {len(suspicious) - REPORT_SUSPICIOUS_MAX} autre(s)."
                )
            file_lines.append("")
        file_lines += [
            "Fichiers utiles :",
            "  courbe_derive.csv / courbe_derive_lisse.csv",
            "  ancres_dialogues.csv / courbe_finale.csv",
            "  residus.csv / audio_corrige.m4a / sous-titres_alignes.srt", "",
        ]
        movie = self.duration_seconds(self.cfg.video_ref)
        dialogue_start, dialogue_end = range_span_dialogue(read_segments_aligned(self.work), movie)
        file_lines.append(
            f"Plage de dialogue détectée : {dialogue_start / 60:.1f} - {dialogue_end / 60:.1f} min "
            "(indicative, sans restriction des extraits)."
        )
        start_pos, end_pos = self._preview_bounds(movie)
        file_lines.append(f"Plage de contrôle : {start_pos / 60:.1f} - {end_pos / 60:.1f} min.")
        if self.cfg.start_pos_film > 0 or self.cfg.fin_film is not None:
            file_lines.append("  (bornes forcées par --debut / --fin)")
        atomic_write_text(self.work / "RAPPORT.txt", "\n".join(file_lines), encoding="utf-8")

    # 6. Preview clips
    def clips(self) -> None:
        """Produce three previews of up to 60 seconds at the shared checkpoints."""
        self.report_progress("Génération des trois extraits de contrôle...", 92)
        movie = self.duration_seconds(self.cfg.video_ref)
        start_pos, end_pos = self._preview_bounds(movie)
        clip_duration = min(60.0, (end_pos - start_pos) / 3.0)
        if clip_duration <= 0:
            raise ValueError("Invalid preview time range.")
        points = checkpoints(start_pos, end_pos, movie, read_segments_aligned(self.work))
        self.emit_message(f"  plage de contrôle : {start_pos / 60:.1f} - {end_pos / 60:.1f} min.")
        self.emit_message("  extraits à " + ", ".join(f"{t / 60:.1f} min" for t in points) + ".")
        names = ["debut_film", "milieu_film", "fin_film"]
        audio = self.work / "audio_corrige.m4a"
        # FFmpeg runs in the work directory. A relative subtitle path
        # avoids escaping spaces and drive-letter colons in the filter.
        srt_rel = "sous-titres_alignes.srt"
        # Do not present an interrupted set as complete by accidentally
        # including previews from a previous run.
        for item_name in names:
            (self.work / f"extrait_{item_name}.mp4").unlink(missing_ok=True)
        for rank, (item_name, start_pos_clip) in enumerate(zip(names, points)):
            self.report_progress(percentage=92 + 8 * rank / len(names))
            clip_end = min(start_pos_clip + clip_duration, end_pos, movie)
            # Using -ss alone resets timestamps, so the subtitle filter
            # would only see 0 to 60 seconds and miss the intended lines.
            # Keep the absolute PTS with -copyts during subtitle rendering.
            # Trim and reset the preview afterwards.
            filter_expression = (
                f"subtitles={srt_rel}:"
                "force_style='FontName=Arial,FontSize=20,Outline=2',"
                f"trim=start={start_pos_clip:.3f}:end={clip_end:.3f},"
                "setpts=PTS-STARTPTS,scale=960:-2"
            )
            self._publish_media([
                self.ffmpeg, "-y", "-v", "error", "-copyts",
                "-ss", f"{start_pos_clip:.3f}", "-i", str(self.cfg.video_ref),
                "-ss", f"{start_pos_clip:.3f}", "-i", str(audio),
                "-filter_complex",
                f"[0:v]{filter_expression}[v];"
                f"[1:a]atrim=start={start_pos_clip:.3f}:end={clip_end:.3f},"
                "asetpts=PTS-STARTPTS[a]",
                "-map", "[v]", "-map", "[a]",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
                "-c:a", "aac", "-b:a", "192k",
            ], self.work / f"extrait_{item_name}.mp4")
            self.report_progress(
                f"  extrait_{item_name}.mp4 ({start_pos_clip/60:.1f} min)",
                92 + 8 * (rank + 1) / len(names),
            )
        # Dialogue detection may have moved the preview points.
        # The residual table and report must refer to the same points,
        # even when the remaining results came from cache.
        try:
            parameters = json.loads(
                (self.work / "parametres.json").read_text(encoding="utf-8")
            )
            self._refresh_report(parameters)
        except Exception:
            pass

    # 7. Final output
    def _current_fingerprint(self) -> dict:
        return fingerprint_inputs(
            self.cfg, self._languages_detected(), self._inputs()
        )

    def _is_current_fingerprint(self, old: dict) -> bool:
        """Compare input fingerprints with resolved audio languages."""
        return is_current_fingerprint(
            self.cfg, old, self._languages_detected(), self._inputs()
        )

    def _check_inputs(self) -> None:
        'Discard analysis artifacts generated for different input videos.'
        target_value = self.work / "entrees.json"
        if target_value.is_file():
            try:
                old = json.loads(target_value.read_text(encoding="utf-8"))
                # Incomplete analyses may retain their unresolved Auto marker;
                # previews and export still require both confirmed languages.
                if is_current_fingerprint(self.cfg, old, self._languages_detected(),
                                          self._inputs(), require_resolved=False):
                    return
            except Exception:
                pass
        old_entries = [item_name for item_name in FILES_GENERATED if (self.work / item_name).exists()]
        if old_entries:
            self.emit_message(
                "Entrées modifiées (vidéos, sortie, langues ou sous-titres intégrés) : "
                "anciens résultats écartés."
            )
            discard_artifacts(self.work, old_entries)
        # Recompute after discarding the old detection file. Never carry the
        # old video's language into the new project's initial fingerprint.
        self._write_inputs(self._current_fingerprint())

    def _check_consistency_inputs(self) -> None:
        'Prevent remuxing an audio track generated for different inputs.'
        target_value = self.work / "entrees.json"
        old = read_json_dictionary(target_value)
        if not old or not self._is_current_fingerprint(old):
            raise RuntimeError(
                "Les vidéos, la sortie ou les langues ont changé depuis l'analyse. "
                "Relancez l'étape 1 avant de produire le fichier final."
            )

    def export_video(self) -> None:
        'After validation, remux the final MP4 without re-encoding the picture by default.'
        self.cfg.check_destination()
        self._check_consistency_inputs()
        parameters = read_json_dictionary(self.work / "parametres.json")
        if not parameters or bool(parameters.get("normalisation", False)) != bool(self.cfg.normalize_volume):
            raise RuntimeError("Les paramètres audio ne correspondent plus à l'analyse. Relancez l'étape 1.")
        self.report_progress("Création du fichier final...", 10)
        audio = str(self.work / "audio_corrige.m4a")
        code_src, name_src = language_identity(self._language_effective("src"))
        code_ref, name_ref = language_identity(self._language_effective("ref"))
        mode = self.cfg.subtitle_mode
        roles = self.cfg.subtitle_roles
        if mode != "none":
            available = available_subtitle_roles(self.work)
            if any(role not in available for role in roles):
                raise RuntimeError("Sous-titres sélectionnés indisponibles. Modifiez le choix des sous-titres.")
        identities = {"source": (code_src, name_src), "reference": (code_ref, name_ref)}
        tracks = [(self.work / SUBTITLE_FILES[role], *identities[role], role)
                  for role in roles] if mode == "integrated" else []
        cmdline = [self.ffmpeg, "-y", "-v", "error",
                   "-i", str(self.cfg.video_ref), "-i", audio]
        for srt, _, _, _ in tracks:
            cmdline += ["-i", str(srt)]

        if mode == "burned":
            self.report_progress("Création du fichier final (sous-titres incrustés)...", 10)
            self.emit_message("  incrustation demandée : l'image est réencodée (plus long).")
            # Known relative filenames avoid drive letters and filter escaping.
            cmdline += ["-filter_complex",
                        f"[0:v]subtitles={SUBTITLE_FILES[roles[0]]}:"
                        "force_style='FontName=Arial,FontSize=20,Outline=2'[v]",
                        "-map", "[v]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                        "-pix_fmt", "yuv420p"]
        else:
            cmdline += ["-map", "0:v:0", "-c:v", "copy"]
        cmdline += ["-map", "1:a:0", "-map_chapters", "-1",
                    "-c:a", "copy", "-metadata:s:a:0", f"language={code_src}"]
        for ordinal, (_, code, name, role) in enumerate(tracks):
            title = f"{name} ({role})"
            cmdline += ["-map", f"{ordinal + 2}:s:0", "-c:s", "mov_text",
                        f"-metadata:s:s:{ordinal}", f"language={code}",
                        f"-metadata:s:s:{ordinal}", f"title={title}",
                        f"-metadata:s:s:{ordinal}", f"handler_name={title}"]
        def verify_resource():
            self.cfg.check_destination()
            self._check_consistency_inputs()
        self._publish_media(cmdline, self.cfg.output, verify_resource=verify_resource)
        atomic_write_json(self.work / "sortie_validee.json",
                          _evidence_export(self.cfg), ensure_ascii=False, indent=2)
        self.report_progress(f"Terminé : {self.cfg.output}", 100)

    def all_items(self, include_previews: bool = True) -> None:
        'Run analysis through preview generation; final remuxing remains separate.'
        self.report_progress(percentage=0)
        self._check_inputs()
        if self.cfg.check_picture:
            self.report_progress("Vérification de l'image...", 1)
            self.check_picture()
        self.analyze()
        self.transcribe_tracks()
        self.translate()
        self.anchors()
        self.correct()
        if include_previews:
            self.clips()


# Command line

def minutes_to_seconds(stored_value: str | None) -> float | None:
    'Convert a CLI time bound in minutes or HH:MM:SS to seconds.'
    if stored_value is None or str(stored_value).strip() == "":
        return None
    message_text = str(stored_value).strip().replace(",", ".")
    if ":" in message_text:
        sections = [float(p) for p in message_text.split(":")]
        seconds_elapsed = 0.0
        for p in sections:
            seconds_elapsed = seconds_elapsed * 60 + p
        return seconds_elapsed
    return float(message_text) * 60


def main(argv: list[str] | None = None) -> int:
    'Run a pipeline stage from the command line and return zero on success.'
    parser = argparse.ArgumentParser(
        description="Replace reference-video audio with a synchronized source track."
    )
    parser.add_argument("--version", action="version",
                        version=f"%(prog)s {__version__}",
                        help="show version and exit")
    parser.add_argument("-v", "--verbose", "--verbeux", dest='verbose', action="store_true",
                        help="log pipeline steps and diagnostics (default: off)")
    parser.add_argument('step_name', type=lambda value: {"all": "tout", "previews": "extraits", "finalize": "finaliser"}.get(value, value),
                        choices=["tout", "extraits", "finaliser"], metavar="{all,previews,finalize}",
                        help="all = analyze and create previews; previews = regenerate previews; finalize = export MP4")
    parser.add_argument("--reference", required=True, help="video whose picture is retained")
    parser.add_argument("--source", required=True, help="video providing the replacement audio")
    parser.add_argument("--output", "--sortie", dest='output', required=True, help="output MP4 file")
    parser.add_argument("--start", "--debut", dest='start_pos', default="0",
                        help="explicit preview range boundary, minutes or HH:MM:SS")
    parser.add_argument("--end", "--fin", dest='end_pos', default="",
                        help="explicit preview range boundary, minutes or HH:MM:SS")
    parser.add_argument("--whisper-model", "--modele-whisper", dest='model_whisper', default="", help="local model directory (optional)")
    parser.add_argument("--dll-cuda", default="", help="directory containing cublas64_12.dll (optional)")
    parser.add_argument("--work-directory", "--dossier-travail", dest='work_directory', default="", help="working directory for intermediate files")
    parser.add_argument(
        "--check-picture", "--verifier-image", dest='check_picture', action="store_true",
        help="also verify the picture by decoding the entire video (slower)",
    )
    subtitle_mode = parser.add_mutually_exclusive_group()
    subtitle_mode.add_argument("--subtitle-mode", choices=("none", "integrated", "burned"),
                               help="Final MP4 subtitle mode (default: none)")
    subtitle_mode.add_argument("--incruster-sous-titres", dest="burn_in_subtitles", action="store_true",
                               help="Legacy option: burn source subtitles")
    parser.add_argument("--subtitle-tracks", choices=("reference", "source", "both"),
                        help="Select final subtitle tracks; both is valid only for integrated mode")
    parser.add_argument(
        "--normalize-volume", "--normaliser-volume", dest='normalize_volume', action="store_true",
        help="normalize corrected audio volume (FFmpeg loudnorm)",
    )
    parser.add_argument(
        "--reuse-embedded-subtitles", "--utiliser-sous-titres-integres", dest='use_subtitles_embedded', action="store_true",
        help="reuse reliable embedded text subtitles for analysis",
    )
    parser.add_argument("--reference-language", "--langue-ref", dest="language_ref",
                        default=DEFAULT_AUDIO_LANGUAGE, help="Reference audio language (default: auto)")
    parser.add_argument("--source-language", "--langue-src", dest="language_src",
                        default=DEFAULT_AUDIO_LANGUAGE, help="Source audio language (default: auto)")
    parser.add_argument("--min-confidence", "--confiance-min", dest='confidence_min', type=float, default=0.20,
                        help="minimum correlation confidence (default: 0.20)")
    parser.add_argument("--min-margin", "--marge-min", dest='margin_min', type=float, default=0.03,
                        help="minimum gap between correlations (default: 0.03)")
    parser.add_argument("--cut-drift-jump", "--gain-rupture", dest='gain_discontinuity', type=float, default=8.0,
                        help="minimum drift jump for an internal cut, seconds (default: 8)")
    parser.add_argument("--cut-points", "--points-rupture", dest='points_discontinuity', type=int, default=20,
                        help="points on each side of an internal cut (default: 20)")
    parser.add_argument("--residual-tolerance", "--tolerance-residu", dest='tolerance_residual', type=float, default=0.30,
                        help="final residual tolerance, seconds (default: 0.30)")
    parser.add_argument("--language-confidence", "--confiance-langue", dest='confidence_language', type=float, default=CONFIDENCE_LANGUAGE_MIN,
                        help="minimum confidence to accept a detected language "
                             f"(default:  {CONFIDENCE_LANGUAGE_MIN:.2f})")
    parser.add_argument("--min-language-speech", "--parole-langue-min", dest='speech_language_min', type=float, default=SPEECH_LANGUAGE_MIN_PCT,
                        help="fallback speech threshold in a detection window, percent "
                             f"(default:  {SPEECH_LANGUAGE_MIN_PCT:.0f} ; "
                             f"priority threshold: {SPEECH_LANGUAGE_PRIORITY_PCT:.0f} %%)")
    args = parser.parse_args(argv)
    selected_mode = args.subtitle_mode or ("burned" if args.burn_in_subtitles else "none")
    if args.subtitle_tracks and (selected_mode == "none" or
                                (selected_mode == "burned" and args.subtitle_tracks == "both")):
        parser.error("--subtitle-tracks requires integrated mode or one track in burned mode")

    config = SyncConfig(
        video_ref=Path(args.reference),
        video_src=Path(args.source),
        output=Path(args.output),
        language_ref=args.language_ref,
        language_src=args.language_src,
        start_pos_film=minutes_to_seconds(args.start_pos) or 0.0,
        fin_film=minutes_to_seconds(args.end_pos),
        model_whisper=Path(args.model_whisper) if args.model_whisper else None,
        dll_cuda=Path(args.dll_cuda) if args.dll_cuda else None,
        work_directory=Path(args.work_directory) if args.work_directory else None,
        check_picture=args.check_picture,
        burn_in_subtitles=args.burn_in_subtitles,
        subtitle_mode=args.subtitle_mode,
        subtitle_roles=(("source", "reference") if args.subtitle_tracks == "both"
                        else (args.subtitle_tracks,) if args.subtitle_tracks else ()),
        normalize_volume=args.normalize_volume,
        use_subtitles_embedded=args.use_subtitles_embedded,
        confidence_min=args.confidence_min,
        margin_min=args.margin_min,
        gain_discontinuity=args.gain_discontinuity,
        points_discontinuity=args.points_discontinuity,
        tolerance_residual=args.tolerance_residual,
        confidence_language_min=args.confidence_language,
        speech_language_min_pct=args.speech_language_min,
    )
    if args.verbose:
        logging.basicConfig(level=logging.INFO,
                            format="%(asctime)s %(levelname)s %(message)s")
        LOG_MESSAGE_CLI.setLevel(logging.INFO)
        LOG_MESSAGE_CLI.info("Début de l'étape %s (version %s)", args.step_name, __version__)
    # Without --verbose the pipeline keeps its default print callback.
    # Existing callers, including the GUI, are unaffected.
    pipeline = Pipeline(config, log_message=LOG_MESSAGE_CLI.info if args.verbose else None)
    try:
        if args.step_name == "tout":
            pipeline.all_items()
            pipeline.emit_message("Extraits prêts. Écoutez-les avant de lancer 'finaliser'.")
        elif args.step_name == "extraits":
            pipeline.clips()
        else:
            pipeline.export_video()
    finally:
        if args.verbose:
            LOG_MESSAGE_CLI.info("Fin de l'étape %s", args.step_name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
