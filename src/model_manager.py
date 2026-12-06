'Manage local translation models using English as the pivot language. Validate the catalog, install or associate models on demand, and never delete external resources.'
from __future__ import annotations

import argparse
from i18n import tr
from manifest_schema import read_manifest
from safe_files import atomic_write_text, read_dictionary
from language_policy import PIVOT_LANGUAGE, LEGACY_ROOT_MODEL_LANGUAGE, is_translation_language
import hashlib
import json
import os
import queue
import re
import shutil
import ssl
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

from runtime_paths import (APP_ROOT, BOOTSTRAP, RESOURCE_DIR, STATE_DIR,
                           PATHS_FILE, ARCHIVE_HASHES, TRANSLATION_DIR)
MANIFEST_DIR = BOOTSTRAP / "manifests"
CACHE = BOOTSTRAP / "cache"
TEMP = BOOTSTRAP / "temp"
STATUS_INFO = STATE_DIR
FILE_PATHS = PATHS_FILE
HASHES = ARCHIVE_HASHES
MODEL_CATALOG_PATH = MANIFEST_DIR / "TRANSLATION_MODELS.json"
DESTINATION = TRANSLATION_DIR
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)

NAMES_LANGUAGES = {
    "fr": "Français", "de": "Allemand", "es": "Espagnol", "it": "Italien",
    "pt": "Portugais", "nl": "Néerlandais", "ru": "Russe", "pl": "Polonais",
    "ja": "Japonais", "zh": "Chinois", "ko": "Coréen", "ar": "Arabe",
    "en": "Anglais",
}
FILES_MODEL = ("config.json", "model.bin")
TOKENIZERS = ("source.spm", "target.spm")
CODES_BPE = ("source.bpe", "target.bpe")
VOCABULARIES = ("vocab.json", "shared_vocabulary.json", "source_vocabulary.json",
                "target_vocabulary.json")
WHEELS_CONVERSION = (
    ("ctranslate2-", "ctranslate2"),
    ("numpy-", "numpy"),
    ("PyYAML-", "PyYAML"),
    ("sentencepiece-", "sentencepiece"),
)

from ui_theme import COLORS, FONTS, apply_palette, styles_shared, dialogs
messagebox = dialogs


class ModelError(Exception):
    'A fatal model error with a message suitable for display.'


class Cancelled(Exception):
    'The user cancelled a model operation.'


def _read_json(file_path: Path, fallback=None):
    return read_dictionary(file_path, fallback)


def _write_json(file_path: Path, file_contents: object) -> None:
    file_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(file_path, json.dumps(file_contents, ensure_ascii=False, indent=2) + "\n")


def readable_size(byte_count: int) -> str:
    stored_value = float(byte_count)
    for unit in ("octets", "ko", "Mo", "Go"):
        if stored_value < 1024 or unit == "Go":
            return f"{int(stored_value)} {unit}" if unit == "octets" else f"{stored_value:.1f} {unit}"
        stored_value /= 1024
    return f"{byte_count} octets"


def _sanitized(message_text: object) -> str:
    outcome = str(message_text).replace(str(APP_ROOT), "<application>")
    for variable in ("USERPROFILE", "LOCALAPPDATA", "APPDATA"):
        stored_value = os.environ.get(variable)
        if stored_value:
            outcome = outcome.replace(stored_value, "<hote>")
    return outcome


def prepare_environment() -> None:
    'Make isolated dependencies available without changing the system.'
    target_value = str(APP_ROOT / "env" / "site-packages")
    if target_value not in sys.path:
        sys.path.insert(0, target_value)
    cuda = RESOURCE_DIR / "cuda"
    if cuda.is_dir():
        path = os.environ.get("PATH", "")
        if str(cuda) not in path.split(os.pathsep):
            os.environ["PATH"] = str(cuda) + os.pathsep + path


# ---------------------------------------------------------------------------
# Model catalog and status
# ---------------------------------------------------------------------------

def catalog() -> dict:
    try:
        return read_manifest(MODEL_CATALOG_PATH)
    except (OSError, ValueError) as exc:
        raise ModelError(f"Catalogue des langues illisible : {exc}.") from exc


def models() -> list[dict]:
    'Return the twelve language-to-English pairs in the catalog.'
    outcome = []
    for model in catalog().get("modeles_traduction", []):
        source = str(model.get("source", ""))
        if (source not in NAMES_LANGUAGES or not is_translation_language(source)
                or model.get("cible") != PIVOT_LANGUAGE):
            continue
        if not model.get("affichable", True):
            continue
        outcome.append(model)
    outcome.sort(key=lambda m: list(NAMES_LANGUAGES).index(m["source"]))
    return outcome


def path_external(code: str) -> Path | None:
    models_external = _read_json(FILE_PATHS).get("modeles", {})
    stored_value = models_external.get(code) if isinstance(models_external, dict) else None
    return Path(stored_value) if isinstance(stored_value, str) and stored_value else None


def save_path_external(code: str, directory_path: Path) -> None:
    if not is_translation_language(code):
        raise ModelError(f"No translation model can be associated with language {code!r}.")
    if not is_valid_model(directory_path):
        raise ModelError(
            "Ce dossier ne contient pas un modèle CTranslate2 complet "
            "(config.json, model.bin, deux .spm et un vocabulaire)."
        )
    payload = _read_json(FILE_PATHS)
    if not isinstance(payload.get("modeles"), dict):
        payload["modeles"] = {}
    payload["modeles"][code] = str(directory_path.resolve())
    _write_json(FILE_PATHS, payload)


def is_valid_model(directory_path: Path) -> bool:
    'Validate a usable CTranslate2 model with SentencePiece or rebuilt Moses BPE.'
    directory_path = Path(directory_path)
    def is_nonempty(item_name):
        source_file = directory_path / item_name
        return source_file.is_file() and source_file.stat().st_size > 0
    try:
        return (directory_path.is_dir()
                and all(is_nonempty(item_name) for item_name in FILES_MODEL)
                and any(is_nonempty(item_name) for item_name in VOCABULARIES)
                and (all(is_nonempty(item_name) for item_name in TOKENIZERS)
                     or all(is_nonempty(item_name) for item_name in CODES_BPE)))
    except OSError:
        return False


def model_directory(code: str) -> Path | None:
    'Locate a managed or external model without downloading anything.'
    if not is_translation_language(code):
        return None
    internal = DESTINATION / f"{code}_{PIVOT_LANGUAGE}"
    if is_valid_model(internal):
        return internal
    # Compatibility: the original French model may be in the model root.
    if code == LEGACY_ROOT_MODEL_LANGUAGE and is_valid_model(DESTINATION):
        return DESTINATION
    external = path_external(code)
    if external is not None and is_valid_model(external):
        return external
    return None


def model_size_bytes(code: str) -> int:
    directory_path = model_directory(code)
    if directory_path is None:
        return 0
    try:
        return sum(p.stat().st_size for p in directory_path.iterdir() if p.is_file())
    except OSError:
        return 0


def is_external(code: str) -> bool:
    external = path_external(code)
    directory_path = model_directory(code)
    if external is None or directory_path is None:
        return False
    try:
        return directory_path.resolve() == external.resolve()
    except (OSError, RuntimeError):
        return directory_path == external


def model_language_status() -> list[dict]:
    outcome = []
    for model in models():
        code = model["source"]
        directory_path = model_directory(code)
        artifact = model.get("artefact_ct2") or {}
        if directory_path is not None:
            if is_external(code):
                status_info = "externe"
            elif code == LEGACY_ROOT_MODEL_LANGUAGE and directory_path == DESTINATION:
                status_info = "référence locale"
            else:
                status_info = "installé"
        else:
            status_info = "à installer" if (model.get("statut_verification") == "validé" and model.get("url_archive") and model.get("taille_archive") and model.get("etag_s3_md5")) else "non validé"
        outcome.append({
            "code": code,
            "nom": NAMES_LANGUAGES[code],
            "etat": status_info,
            "taille": model_size_bytes(code),
            "taille_archive": int(model.get("taille_archive", 0)),
            "chemin": str(directory_path) if directory_path else "",
            "etag": str(model.get("etag_s3_md5") or artifact.get("etag_s3_md5") or ""),
            "url": str(model.get("url_archive", "")),
            "reference": bool(directory_path == DESTINATION),
        })
    return outcome


# ---------------------------------------------------------------------------
# Verified Marian archive download
# ---------------------------------------------------------------------------

def _sha256(file_path: Path) -> str:
    sha = hashlib.sha256()
    with file_path.open("rb") as input_stream:
        for block in iter(lambda: input_stream.read(1024 * 1024), b""):
            sha.update(block)
    return sha.hexdigest()


def _etag_compliant(etag: str, advertised: str) -> bool:
    if not advertised:
        return True
    received = advertised.strip().strip('"').split("-")[0].lower()
    return received == etag.lower()


def _tls_context() -> ssl.SSLContext:
    'Use certifi when available without changing the system certificate store.'
    try:
        prepare_environment()
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _etag_from_file(file_path: Path) -> str:
    try:
        message_text = file_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    located = re.findall(r"^ETag:[ \t]*(.+)$", message_text, re.IGNORECASE | re.MULTILINE)
    return located[-1].strip() if located else ""


def _download_curl(url: str, language_code: str, partial: Path, already_present: int, byte_size: int,
                      progress_callback=None, cancellation=None) -> str:
    'Fall back to curl.exe using HTTPS and validated system certificates.'
    curl = shutil.which("curl.exe") or shutil.which("curl")
    if not curl:
        raise ModelError("curl.exe introuvable pour le téléchargement de " + language_code + ".")
    column_headers = partial.with_name(partial.name + ".entetes")
    column_headers.unlink(missing_ok=True)
    cmdline = [
        curl, "--location", "--fail", "--silent", "--show-error",
        "--connect-timeout", "30", "--max-time", "3600", "--retry", "3",
        "--dump-header", str(column_headers), "--output", str(partial),
    ]
    if already_present:
        cmdline.extend(["--continue-at", str(already_present)])
    cmdline.append(url)
    process_handle = subprocess.Popen(
        cmdline, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        text=True, creationflags=FLAGS,
    )
    try:
        while True:
            if cancellation is not None and cancellation.is_set():
                raise Cancelled()
            if process_handle.poll() is not None:
                break
            try:
                received = partial.stat().st_size if partial.is_file() else 0
            except OSError:
                received = 0
            if progress_callback:
                progress_callback("Téléchargement — archive " + language_code, received, byte_size, False)
            time.sleep(0.4)
        _, failure = process_handle.communicate()
    finally:
        if process_handle.poll() is None:
            process_handle.terminate()
            try:
                process_handle.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process_handle.kill()
    if cancellation is not None and cancellation.is_set():
        raise Cancelled()
    etag = _etag_from_file(column_headers)
    column_headers.unlink(missing_ok=True)
    if process_handle.returncode != 0:
        raise ModelError("Téléchargement impossible pour " + language_code + " ("
                           + _sanitized((failure or "").strip()) + ").")
    return etag


def download_archive(language_code: str, progress_callback=None, cancellation=None) -> Path:
    'Download the pinned Marian archive with resume and integrity verification.'
    entry = next((e for e in model_language_status() if e["code"] == language_code), None)
    if entry is None or entry["etat"] == "non validé" or not entry["url"]:
        raise ModelError("Aucune archive publique vérifiée pour " + language_code + ".")
    byte_size = entry["taille_archive"]
    if byte_size <= 0:
        raise ModelError("Taille d'archive inconnue pour " + language_code + ".")
    name_file = entry["url"].rsplit("/", 1)[-1]
    target_value = CACHE / f"opus-mt-{language_code}-{PIVOT_LANGUAGE}-{name_file}"
    partial = target_value.with_name(target_value.name + ".part")
    CACHE.mkdir(parents=True, exist_ok=True)
    fingerprints = _read_json(HASHES)
    known = str(fingerprints.get(target_value.name, ""))
    if re.fullmatch(r"[0-9a-fA-F]{64}", known) is None:
        known = ""

    if target_value.is_file() and target_value.stat().st_size == byte_size:
        sha = known or _sha256(target_value)
        if known and sha.lower() != known.lower():
            target_value.unlink(missing_ok=True)
        else:
            if not known:
                fingerprints[target_value.name] = sha
                _write_json(HASHES, fingerprints)
            if progress_callback:
                progress_callback("Archive " + language_code + " (cache)", byte_size, byte_size, True)
            return target_value

    already_present = partial.stat().st_size if partial.is_file() else 0
    if already_present >= byte_size:
        partial.unlink(missing_ok=True)
        already_present = 0
    network_request = urllib.request.Request(entry["url"], headers={
        "User-Agent": "SynchronisationAudio-Modeles/1.0", "Accept": "*/*",
    })
    if already_present:
        network_request.add_header("Range", f"bytes={already_present}-")
    try:
        with urllib.request.urlopen(network_request, timeout=60, context=_tls_context()) as response:
            etag = str(response.headers.get("ETag", ""))
            if not _etag_compliant(entry["etag"], etag):
                partial.unlink(missing_ok=True)
                raise ModelError("ETag d'archive non conforme pour " + language_code + ".")
            status_code = getattr(response, "status", 200)
            mode = "ab" if already_present and status_code == 206 else "wb"
            if mode == "wb":
                already_present = 0
            total = already_present
            with partial.open(mode) as output:
                while True:
                    if cancellation is not None and cancellation.is_set():
                        raise Cancelled()
                    block = response.read(65536)
                    if not block:
                        break
                    output.write(block)
                    total += len(block)
                    if progress_callback:
                        progress_callback("Téléchargement — archive " + language_code, total, byte_size, False)
    except Cancelled:
        raise
    except ModelError:
        raise
    except (urllib.error.URLError, OSError) as exc:
        cause = exc.reason if isinstance(exc, urllib.error.URLError) else exc
        if not isinstance(cause, (ssl.SSLCertVerificationError, ssl.CertificateError)):
            raise ModelError(
                "Téléchargement impossible pour " + language_code + " (" + _sanitized(exc) + ")."
            ) from exc
        try:
            etag = _download_curl(entry["url"], language_code, partial, already_present, byte_size,
                                     progress_callback, cancellation)
        except Cancelled:
            raise
        except ModelError as exc_curl:
            raise ModelError(
                "Téléchargement impossible pour " + language_code + " (" + str(exc_curl) + ")."
            ) from exc_curl
        if not _etag_compliant(entry["etag"], etag):
            partial.unlink(missing_ok=True)
            raise ModelError("ETag d'archive non conforme pour " + language_code + ".")

    if partial.stat().st_size != byte_size:
        raise ModelError("Archive incomplète pour " + language_code + " ; reprise possible.")
    sha = _sha256(partial)
    if known and sha.lower() != known.lower():
        partial.unlink(missing_ok=True)
        raise ModelError("Empreinte d'archive refusée pour " + language_code + ".")
    fingerprints[target_value.name] = sha
    _write_json(HASHES, fingerprints)
    os.replace(partial, target_value)
    if progress_callback:
        progress_callback("Archive " + language_code + " vérifiée", byte_size, byte_size, False)
    return target_value


# ---------------------------------------------------------------------------
# OPUS-MT conversion to CTranslate2 in a disposable environment
# ---------------------------------------------------------------------------

def _load_setup_runtime():
    """Use the bootstrap module from this installation."""
    if str(BOOTSTRAP) not in sys.path:
        sys.path.insert(0, str(BOOTSTRAP))
    import setup_runtime
    return setup_runtime


def _interpreter() -> dict:
    interpreter = _load_setup_runtime().choose_interpreter()
    if interpreter is None:
        raise ModelError(
            "Aucun Python compatible détecté. Lancez d'abord l'application pour "
            "préparer l'environnement."
        )
    return interpreter


def _wheels_conversion(cancellation=None, progress_callback=None) -> list[Path]:
    outcomes = []
    try:
        setup_runtime = _load_setup_runtime()
        components = setup_runtime.load_dependencies()
    except Exception:
        components = {}
    for name_prefix, item_name in WHEELS_CONVERSION:
        candidate_windows = sorted(CACHE.glob(name_prefix + "*.whl"))
        if candidate_windows:
            outcomes.append(candidate_windows[-1])
            continue
        component = components.get(item_name)
        if not component:
            raise ModelError("Roue manquante pour la conversion : " + name_prefix + "*.")
        CACHE.mkdir(parents=True, exist_ok=True)
        destination = CACHE / component["fichier"]
        if progress_callback:
            progress_callback("Téléchargement — " + component["fichier"], 0, component["taille"], False)

        def _cb(display_name, byte_count, total, reused, c=component):
            if progress_callback:
                progress_callback("Téléchargement — " + display_name, byte_count, total, reused)

        try:
            setup_runtime.download(
                component["url"], destination, component["taille"],
                component["sha256"], cancellation or threading.Event(), _cb,
                component["fichier"],
            )
        except setup_runtime.Cancelled as exc:
            raise Cancelled() from exc
        except Exception as exc:
            raise ModelError("Roue manquante pour la conversion : " + name_prefix + "* (" + _sanitized(exc) + ")") from exc
        candidate_windows = sorted(CACHE.glob(name_prefix + "*.whl"))
        if not candidate_windows:
            raise ModelError("Roue manquante pour la conversion : " + name_prefix + "*.")
        outcomes.append(candidate_windows[-1])
    return outcomes


def _extract_archive(archive: Path, directory_path: Path) -> Path:
    if directory_path.exists():
        shutil.rmtree(directory_path, ignore_errors=True)
    directory_path.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(archive) as package:
            for member in package.infolist():
                file_path = Path(member.filename)
                if file_path.is_absolute() or ".." in file_path.parts:
                    raise ModelError("Archive contenant un chemin non autorisé.")
                if member.is_dir():
                    continue
                if not file_path.name.endswith((".npz", ".yml", ".spm", ".json", ".bpe")):
                    continue
                target_value = directory_path / file_path.name
                with package.open(member) as source, target_value.open("wb") as output:
                    shutil.copyfileobj(source, output)
    except (OSError, zipfile.BadZipFile) as exc:
        raise ModelError("Archive illisible : " + _sanitized(exc)) from exc
    return directory_path


def _install_conversion(interpreter: dict, directory_path: Path, cancellation, progress_callback=None) -> Path:
    site = directory_path / "site-packages"
    site.mkdir(parents=True, exist_ok=True)
    wheels = _wheels_conversion(cancellation, progress_callback)
    cmdline = [
        interpreter["python"], "-B", "-m", "pip", "install",
        "--no-deps", "--no-index", "--disable-pip-version-check",
        "--isolated", "--no-cache-dir", "--ignore-installed",
        "--target", str(site), *[str(w) for w in wheels],
    ]
    environment = os.environ.copy()
    environment.update({
        "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
        "PIP_CONFIG_FILE": os.devnull, "TEMP": str(directory_path), "TMP": str(directory_path),
    })
    environment.pop("PYTHONPATH", None)
    process_handle = run_cancellable(cmdline, environment, cancellation, 1800)
    if process_handle.returncode != 0:
        file_lines = (process_handle.stderr or process_handle.stdout).splitlines()
        raise ModelError("Environnement de conversion refusé : " + _sanitized(" | ".join(file_lines[-5:])))
    return site


def run_cancellable(cmdline, environment, cancellation, timeout):
    'Wait for conversion while supporting cancellation and cleaning up the process.'
    if cancellation is not None and cancellation.is_set():
        raise Cancelled()
    start_pos = time.monotonic()
    with subprocess.Popen(cmdline, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, errors="replace", creationflags=FLAGS,
                          env=environment) as process_handle:
        try:
            while True:
                if cancellation is not None and cancellation.is_set():
                    raise Cancelled()
                if time.monotonic() - start_pos >= timeout:
                    raise ModelError("Temps maximal de préparation du modèle dépassé.")
                try:
                    stdout, stderr = process_handle.communicate(timeout=0.2)
                    return subprocess.CompletedProcess(cmdline, process_handle.returncode, stdout, stderr)
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if process_handle.poll() is None:
                process_handle.kill()
                process_handle.communicate()


def convert_model(language_code: str, archive: Path, progress_callback=None, cancellation=None) -> Path:
    'Convert a Marian archive to an int8 CTranslate2 model and clean up temporary files.'
    interpreter = _interpreter()
    dir_temp = TEMP / f"conversion-{language_code}"
    if dir_temp.exists():
        shutil.rmtree(dir_temp, ignore_errors=True)
    dir_temp.mkdir(parents=True, exist_ok=True)
    try:
        if progress_callback:
            progress_callback("Préparation de la conversion — " + language_code, 0, 100, False)
        source = _extract_archive(archive, dir_temp / "source")
        site = _install_conversion(interpreter, dir_temp, cancellation, progress_callback)
        output = dir_temp / "modele_ct2"
        environment = os.environ.copy()
        environment.update({
            "PYTHONPATH": str(site), "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        })
        cmdline = [
            interpreter["python"], "-B", "-m", "ctranslate2.converters.opus_mt",
            "--model_dir", str(source), "--output_dir", str(output),
            "--quantization", "int8",
        ]
        if progress_callback:
            progress_callback("Conversion CT2 — " + language_code, 40, 100, False)
        process_handle = run_cancellable(cmdline, environment, cancellation, 1800)
        if cancellation is not None and cancellation.is_set():
            raise Cancelled()
        if process_handle.returncode != 0:
            raise ModelError(
                "Conversion refusée pour " + language_code + " : "
                + _sanitized((process_handle.stderr or process_handle.stdout)[-1200:])
            )
        # Moses-preprocessed OPUS-MT archives provide .bpe files
        # without .spm files. Keep those codes and reconstruct the tokenizers
        # from the Marian vocabulary without using the network.
        for item_name in TOKENIZERS + CODES_BPE:
            candidate_windows = list(source.glob("*" + item_name))
            if candidate_windows:
                shutil.copy2(candidate_windows[0], output / item_name)
        if (
            all((output / item_name).is_file() for item_name in CODES_BPE)
            and not all((output / item_name).is_file() for item_name in TOKENIZERS)
        ):
            from ct2_translation import rebuild_tokenizers

            rebuild_tokenizers(output)
        if not is_valid_model(output):
            raise ModelError("Modèle converti incomplet pour " + language_code + ".")
        verify_resource(output)
        expected = next((str((e.get("artefact_ct2") or {}).get("sha256") or "")
                        for e in models() if e.get("source") == language_code), "")
        if re.fullmatch(r"[0-9a-fA-F]{64}", expected):
            if _sha256(output / "model.bin").lower() != expected.lower():
                raise ModelError("Empreinte du modèle converti non conforme pour " + language_code + ".")
        if cancellation is not None and cancellation.is_set():
            raise Cancelled()
        if progress_callback:
            progress_callback("Vérification du modèle — " + language_code, 90, 100, False)
        destination = DESTINATION / f"{language_code}_{PIVOT_LANGUAGE}"
        if destination.exists():
            shutil.rmtree(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(output), str(destination))
        # Only remove obsolete French model files in the original root
        # after conversion succeeds so a failure cannot lose the previous model.
        if language_code == LEGACY_ROOT_MODEL_LANGUAGE and DESTINATION != destination and is_valid_model(DESTINATION):
            for item_name in ("config.json", "model.bin", "shared_vocabulary.json",
                        "source.spm", "target.spm", "source_vocabulary.json",
                        "target_vocabulary.json", "tokenizer_config.json",
                        "vocab.json", "source.bpe", "target.bpe"):
                (DESTINATION / item_name).unlink(missing_ok=True)
        return destination
    finally:
        shutil.rmtree(dir_temp, ignore_errors=True)


def verify_resource(directory_path: Path) -> None:
    'Validate tokenization and CTranslate2 compatibility.'
    prepare_environment()
    if not is_valid_model(directory_path):
        raise ModelError("Fichiers de modèle incomplets : " + _sanitized(directory_path) + ".")
    try:
        from ct2_translation import validate_model
        validate_model(Path(directory_path))
    except ModelError:
        raise
    except Exception as exc:
        raise ModelError(
            "Modèle incompatible avec CTranslate2 4.7.1 : " + _sanitized(exc)
        ) from exc


def install(language_code: str, progress_callback=None, cancellation=None, remove_archive: bool = True) -> Path:
    'Install a language on demand without touching external resources.'
    if not is_translation_language(language_code) or language_code not in NAMES_LANGUAGES:
        raise ModelError("Langue inconnue : " + language_code + ".")
    if model_directory(language_code) is not None:
        return model_directory(language_code)
    archive = download_archive(language_code, progress_callback, cancellation)
    destination = convert_model(language_code, archive, progress_callback, cancellation)
    if remove_archive:
        archive.unlink(missing_ok=True)
    return destination


def _dir_local_removable(code: str, directory_path: Path | None) -> bool:
    'Restrict deletion to managed paths without following links.'
    if directory_path is None or code not in NAMES_LANGUAGES or code == PIVOT_LANGUAGE:
        return False
    if directory_path != DESTINATION / f"{code}_{PIVOT_LANGUAGE}" and not (code == LEGACY_ROOT_MODEL_LANGUAGE and directory_path == DESTINATION):
        return False
    try:
        return (DESTINATION.resolve() == DESTINATION.absolute()
                and directory_path.resolve() == directory_path.absolute()
                and not directory_path.is_symlink()
                and not getattr(directory_path, "is_junction", lambda: False)())
    except (OSError, RuntimeError):
        return False


def action_removal(code: str | None) -> str | None:
    'Share removal eligibility between the UI and command.'
    if not code or code not in NAMES_LANGUAGES or code == PIVOT_LANGUAGE:
        return None
    directory_path = model_directory(code)
    if is_external(code) or (directory_path is None and path_external(code) is not None):
        return "dissocier"
    if _dir_local_removable(code, directory_path):
        return "supprimer"
    return None


def detach_external_model(code: str) -> bool:
    'Forget the saved path only; leave external files intact.'
    if action_removal(code) != "dissocier":
        return False
    payload = _read_json(FILE_PATHS)
    associations = payload.get("modeles", {})
    if not isinstance(associations, dict) or code not in associations:
        return False
    del associations[code]
    _write_json(FILE_PATHS, payload)
    return True


def remove(language_code: str) -> bool:
    'Remove only files belonging to a managed, local model.'
    if is_external(language_code):
        raise ModelError(
            "Le modèle sélectionné est externe : il n'est ni modifié ni supprimé."
        )
    directory_path = model_directory(language_code)
    if not _dir_local_removable(language_code, directory_path):
        return False
    # Never remove an external association belonging to another language.
    associations = _read_json(FILE_PATHS).get("modeles", {})
    if isinstance(associations, dict):
        for code, file_path in associations.items():
            if code == language_code or not isinstance(file_path, str) or not file_path:
                continue
            try:
                external = Path(file_path).resolve()
                # For the legacy root, remove only known model files.
                conflict = (external == directory_path.resolve() if directory_path == DESTINATION
                           else external.is_relative_to(directory_path.resolve()))
            except (OSError, RuntimeError, ValueError):
                continue
            if conflict:
                raise ModelError("Ce modèle est également associé à une autre langue. Dissociez-la avant la suppression.")
    if directory_path == DESTINATION:
        # Never remove the other language directories in the legacy French model root.
        for item_name in (*FILES_MODEL, *TOKENIZERS, *CODES_BPE, *VOCABULARIES,
                    "tokenizer_config.json"):
            source_file = directory_path / item_name
            if source_file.is_file() or source_file.is_symlink():
                source_file.unlink()
    else:
        shutil.rmtree(directory_path)
    return True


def initial_model_directory(code: str | None = None) -> Path:
    "Do not reuse the video or preview file picker's most recent directory."
    if code:
        located = model_directory(code)
        if located is not None:
            return located.resolve()
    for directory_path in (DESTINATION, DESTINATION.parent, APP_ROOT):
        if directory_path.is_dir():
            return directory_path.resolve()
    return APP_ROOT.resolve()


def browse_dir(parent=None, code: str | None = None) -> Path | None:
    directory_path = filedialog.askdirectory(
        parent=parent, title=tr("ui.existing_ct2_model_folder_language_english"),
        initialdir=str(initial_model_directory(code)), mustexist=True,
    )
    return Path(directory_path) if directory_path else None


def open_model_directory(code: str) -> Path:
    'Open the directory of the active CTranslate2 model without modifying it.'
    directory_path = model_directory(code)
    if directory_path is None:
        raise ModelError("Le dossier du modèle sélectionné n'est plus disponible.")
    directory_path = directory_path.resolve()
    if os.name == "nt":
        os.startfile(str(directory_path))
    else:
        subprocess.Popen(["xdg-open", str(directory_path)])
    return directory_path


# ---------------------------------------------------------------------------
# Model management UI
# ---------------------------------------------------------------------------

class ModelManager:
    def __init__(self, parent=None, on_close=None, *, embedded=None, on_change=None):
        self.file: queue.Queue = queue.Queue()
        self.cancellation = threading.Event()
        self.parent = parent
        self.busy = False
        self._id_file = None
        self.on_close = on_close
        self.embedded = embedded is not None
        self.on_change = on_change
        if not self.embedded:
            apply_palette()
        self.root = embedded if self.embedded else (tk.Toplevel(parent) if parent else tk.Tk())
        if not self.embedded:
            self.root.title(tr("ui.translation_models_english_pivot"))
            self.root.configure(bg=COLORS['background'])
            if parent:
                self.root.transient(parent.winfo_toplevel())
        self._styles()
        self._build()
        if not self.embedded:
            self._arrange()
        self._refresh()
        self._id_file = self.root.after(80, self._process_file)

    def _arrange(self) -> None:
        'Center the window on its parent or monitor without clipping its bottom.'
        self.root.update_idletasks()
        screen_l = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        width_px = max(820, min(940, screen_l - 60))
        height_px = max(560, min(760, screen_h - 80))
        self.root.minsize(min(780, width_px), min(540, height_px))
        if self.parent is not None and self.parent.winfo_exists():
            host = self.parent.winfo_toplevel()
            host.update_idletasks()
            # geometry() expects client coordinates. winfo_rootx/y include
            # the window decorations and would shift the window slightly.
            x = host.winfo_x() + (host.winfo_width() - width_px) // 2
            y = host.winfo_y() + (host.winfo_height() - height_px) // 2
        else:
            offset_x = self.root.winfo_rootx() - self.root.winfo_x()
            offset_y = self.root.winfo_rooty() - self.root.winfo_y()
            x = (screen_l - width_px) // 2 - offset_x
            y = (screen_h - height_px) // 2 - offset_y
        x = min(max(0, x), max(0, screen_l - width_px))
        y = min(max(0, y), max(0, screen_h - height_px))
        self.root.geometry(f"{width_px}x{height_px}+{x}+{y}")

    def _styles(self) -> None:
        style = ttk.Style(self.root) if self.embedded else styles_shared(self.root)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        if not self.embedded:
            style.configure("Fond.TFrame", background=COLORS['background'])
            style.configure("Blanc.TFrame", background=COLORS['panel'])
        style.configure("ModelesTitre.TLabel", background=COLORS['header'],
                        foreground=COLORS['text'], font=FONTS['title'])
        style.configure("ModelesSousTitre.TLabel", background=COLORS['header'],
                        foreground=COLORS['muted'], font=FONTS['subtitle'])
        style.configure("ModelesSection.TLabel", background=COLORS['panel'],
                        foreground=COLORS['text'], font=FONTS["section"])
        style.configure("ModelesInfo.TLabel", background=COLORS['panel'],
                        foreground=COLORS['muted'], font=FONTS["info"])
        style.configure("ModelesBouton.TButton", font=FONTS['button'],
                        background=COLORS['primary'], foreground="#FFFFFF")

    def _build(self) -> None:
        header = tk.Frame(self.root, bg=COLORS['header'], height=92)
        header.pack(fill="x", side="top")
        header.pack_propagate(False)
        ttk.Label(header, text=tr("ui.translation_models"), style="ModelesTitre.TLabel", font=FONTS['title']).pack(
            anchor="w", padx=20, pady=(10, 0))
        ttk.Label(header, text=(
            tr("Langues différentes : comparaison en anglais. Même langue : comparaison directe.\n"
            "Les sous-titres et l’audio conservent leur langue d’origine.")), style="ModelesSousTitre.TLabel").pack(
            anchor="w", padx=20, pady=(4, 0))

        body = tk.Frame(self.root, bg=COLORS['background'])
        body.pack(fill="both", expand=True, padx=16, pady=12)

        filters = ttk.Frame(body, style="Fond.TFrame")
        filters.pack(fill="x")
        self.search_span = tk.StringVar()
        self.installed_only = tk.BooleanVar(value=False)
        ttk.Label(filters, text=tr("ui.search")).pack(side="left")
        ttk.Entry(filters, textvariable=self.search_span, width=25).pack(side="left", padx=8)
        ttk.Checkbutton(filters, text=tr("ui.locally_available_models"), variable=self.installed_only,
                        command=self._refresh).pack(side="left")
        self.summary_label = ttk.Label(filters, text="", style="ModelesInfo.TLabel")
        self.summary_label.pack(side="right")
        self.search_span.trace_add("write", lambda *_: self._refresh())

        frame_widget_items_list = ttk.LabelFrame(body, text=tr("ui.available_languages"),
                                     style="Section.TLabelframe", padding=8)
        column_names = ("langue", "etat", "taille", "archive", "chemin")
        self.tree = ttk.Treeview(frame_widget_items_list, columns=column_names, show="headings", height=12, selectmode="browse")
        for lookup_key, title_text, width_px in (("langue", "Langue", 150), ("etat", "État", 110),
                                    ("taille", "Taille installée", 105),
                                    ("archive", "Taille archive", 105),
                                    ("chemin", "Emplacement", 220)):
            self.tree.heading(lookup_key, text=tr(title_text))
            self.tree.column(lookup_key, width=width_px, minwidth=80, anchor="w")
        horizontal = ttk.Scrollbar(frame_widget_items_list, orient="horizontal", command=self.tree.xview)
        horizontal.pack(side="bottom", fill="x")
        self.tree.configure(xscrollcommand=horizontal.set)
        self.tree.pack(fill="both", expand=True, side="left")
        progress_bar = ttk.Scrollbar(frame_widget_items_list, orient="vertical", command=self.tree.yview)
        progress_bar.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=progress_bar.set)
        self._update_table_colors()

        actions = tk.Frame(body, bg=COLORS['background'])
        line_dir = tk.Frame(actions, bg=COLORS['background'])
        line_dir.pack(side="bottom", fill="x", pady=(6, 0))
        self.button_widget_open_in = ttk.Button(line_dir, text=tr("ui.open_model_folder"),
                                        command=self._open_in_dir, state="disabled")
        self.button_widget_open_in.pack(side="left")
        self.button_widget_install = ttk.Button(
            actions, text=tr("ui.download"),
            command=self._install, style="ModelesBouton.TButton")
        self.button_widget_install.pack(side="left", padx=(0, 8))
        self.button_widget_browse = ttk.Button(
            actions, text=tr("ui.existing_model"), command=self._browse,
            state="disabled")
        self.button_widget_remove = ttk.Button(actions, text=tr("ui.remove_local"), command=self._remove)
        self.button_widget_remove.pack(side="left", padx=(0,8))
        self.button_widget_browse.pack(side="left", padx=(0, 8))
        if not self.embedded:
            ttk.Button(actions, text=tr("ui.close"), command=self._dismiss).pack(side="left", padx=(0, 8))
        self.button_widget_cancel = ttk.Button(
            actions, text=tr("ui.cancel"), command=self._cancel_interruption)
        self.button_widget_cancel.pack(side="left", padx=(0, 8))
        self.button_widget_cancel.configure(state="disabled")

        frame_widget_tracking = ttk.LabelFrame(body, text=tr("ui.progress"), style="Section.TLabelframe", padding=8)
        frame_widget_tracking.pack(side="bottom", fill="x", pady=(10, 0))
        self.in_progress = ttk.Label(frame_widget_tracking, text=tr("ui.current_component_none"),
                                  style="ModelesSection.TLabel")
        self.in_progress.pack(anchor="w")
        self.progress_callback = ttk.Progressbar(frame_widget_tracking, mode="determinate", maximum=100)
        self.progress_callback.pack(fill="x", pady=(6, 3))
        self.detail = ttk.Label(frame_widget_tracking, text=tr("ui.data_0_bytes"), style="ModelesInfo.TLabel")
        self.detail.pack(anchor="w")
        self.log_message = scrolledtext.ScrolledText(
            frame_widget_tracking, height=3, bg=COLORS['log_background'],
            fg=COLORS['muted'], font=("Consolas", 9), relief="flat")
        self.log_message.pack(fill="x", pady=(6, 0))
        self.log_message.configure(state="disabled")
        # Keep controls above the status section and let the list expand
        # so the progress bar is not clipped.
        actions.pack(side="bottom", fill="x", pady=(10, 0))
        frame_widget_items_list.pack(fill="both", expand=True, pady=(12, 0))
        self.tree.bind("<<TreeviewSelect>>", self._update_selection)
        self.tree.bind("<Double-1>", self._open_in_location)
        if not self.embedded:
            self.root.protocol("WM_DELETE_WINDOW", self._dismiss)

    def _update_table_colors(self):
        for tag, color in (("ok", COLORS['success']), ("externe", COLORS['muted']),
                             ("manquant", COLORS['warning'])):
            self.tree.tag_configure(tag, foreground=color)

    def _stop_tracking(self):
        if self._id_file is not None:
            self.root.after_cancel(self._id_file)
            self._id_file = None

    def _dismiss(self) -> None:
        'Close the manager, cancel active work and refresh the caller.'
        if self.busy:
            self._cancel_interruption()
            return
        self.cancellation.set()
        if self._id_file is not None:
            self.root.after_cancel(self._id_file)
        if self.on_close is not None:
            try:
                self.on_close()
            except Exception:
                pass
        self.root.destroy()

    def _cancel_interruption(self) -> None:
        self.cancellation.set()
        self.in_progress.configure(text=tr("ui.cancellation_requested"))
        self.button_widget_cancel.configure(state="disabled")

    def _refresh(self) -> None:
        previous = self._selection()
        for text_line in self.tree.get_children():
            self.tree.delete(text_line)
        model_entries = model_language_status()
        available_models = [e for e in model_entries if e["etat"] in ("installé", "référence locale", "externe")]
        self.summary_label.configure(text=tr(f"{len(available_models)}/{len(model_entries)} disponibles"))
        filter_expression = self.search_span.get().strip().casefold()
        for entry in model_entries:
            if self.installed_only.get() and entry not in available_models:
                continue
            if filter_expression and filter_expression not in (entry["code"] + " " + entry["nom"] + " " + tr(entry["nom"])).casefold():
                continue
            tag = ("ok" if entry["etat"] in ("installé", "référence locale")
                   else "externe" if entry["etat"] == "externe" else "manquant")
            self.tree.insert("", "end", values=(
                tr(f"{entry['nom']} → anglais"), tr("Téléchargeable" if entry["etat"] == "à installer" else entry["etat"]),
                tr(readable_size(entry["taille"])) if entry["taille"] else "—",
                tr(readable_size(entry["taille_archive"])) if entry["taille_archive"] else tr("ui.local"),
                entry["chemin"] or "—",
            ), tags=(tag,), iid=entry["code"])
        if previous and self.tree.exists(previous):
            self.tree.selection_set(previous)
        self._update_selection()
        if self.on_change is not None:
            self.on_change()

    def _selection(self) -> str | None:
        choice = self.tree.selection()
        return str(choice[0]) if choice else None

    def _update_selection(self, _ui_event=None) -> None:
        'Allow an external directory selection only when a language is selected.'
        code = self._selection()
        selection = next((e for e in model_language_status() if e["code"] == code), {}) if code else {}
        self.button_widget_browse.configure(state="normal" if code and not self.busy else "disabled")
        self.button_widget_install.configure(state="normal" if not self.busy and selection.get("etat") == "à installer" else "disabled")
        removal = action_removal(code) if not self.busy else None
        self.button_widget_remove.configure(
            text=tr("Dissocier le modèle externe" if removal == "dissocier" else "Supprimer local"),
            state="normal" if removal else "disabled")
        self.button_widget_open_in.configure(state="normal" if selection.get("chemin") and not self.busy else "disabled")

    def _open_in_location(self, ui_event):
        if self.tree.identify_column(ui_event.x) == "#5" and self.tree.identify_region(ui_event.x, ui_event.y) == "cell":
            text_line = self.tree.identify_row(ui_event.y)
            if text_line:
                self.tree.selection_set(text_line)
                self._open_in_dir()

    def _open_in_dir(self):
        code = self._selection()
        if not code or self.busy:
            return
        try:
            open_model_directory(code)
        except (OSError, ModelError) as failure:
            messagebox.showerror("Modèles de traduction", str(failure), parent=self.root)

    def _write(self, message_text: str) -> None:
        self.log_message.configure(state="normal")
        self.log_message.insert("end", tr(_sanitized(message_text)) + "\n")
        self.log_message.see("end")
        self.log_message.configure(state="disabled")

    def _file(self, ui_event: str, *arguments) -> None:
        self.file.put((ui_event, arguments))

    def _process_file(self) -> None:
        while True:
            try:
                ui_event, arguments = self.file.get_nowait()
            except queue.Empty:
                break
            if ui_event == "progression":
                display_name, byte_count, total, reused = arguments
                self.in_progress.configure(text=tr("Composant en cours : " + display_name))
                self.progress_callback["value"] = min(100.0, 100.0 * byte_count / max(1, total))
                self.detail.configure(text=(
                    tr("ui.data_0", tr(readable_size(byte_count)) + " / " + tr(readable_size(total))
                    + (" — " + tr("ui.cache_reused") if reused else ""))))
            elif ui_event == "texte":
                self._write(arguments[0])
                if arguments[0] == "Opération annulée.":
                    self.busy = False
                    self.button_widget_cancel.configure(state="disabled")
                    self._refresh()
            elif ui_event == "erreur":
                self._write("Erreur : " + arguments[0])
                messagebox.showerror("Modèles de traduction", arguments[0], parent=self.root)
                self.busy = False
                self.button_widget_cancel.configure(state="disabled")
                self._refresh()
            elif ui_event == "termine":
                self.progress_callback["value"] = 100
                self.in_progress.configure(text=tr("ui.operation_completed"))
                self.busy = False
                self.button_widget_cancel.configure(state="disabled")
                self._refresh()
        self._id_file = self.root.after(80, self._process_file)

    def _run_worker(self, code: str) -> None:
        try:
            progress_callback = lambda display_name, byte_count, total, reused: self._file(
                "progression", display_name, byte_count, total, reused)
            target_value = install(code, progress_callback, self.cancellation)
            self._file("texte", "Modèle prêt : " + str(target_value))
            self._file("termine")
        except Cancelled:
            self._file("texte", "Opération annulée.")
        except Exception as exc:
            self._file("erreur", str(exc))

    def _install(self) -> None:
        if self.busy:
            return
        code = self._selection()
        if code is None:
            messagebox.showinfo("Modèles de traduction", "Sélectionnez une langue.",
                                parent=self.root)
            return
        if next((e["etat"] for e in model_language_status() if e["code"] == code), "non validé") == "non validé":
            messagebox.showwarning("Modèles de traduction", "Ce modèle n'est pas validé pour le téléchargement.", parent=self.root)
            return
        if model_directory(code) is not None:
            messagebox.showinfo("Modèles de traduction", "Ce modèle est déjà disponible.",
                                parent=self.root)
            return
        self.cancellation.clear()
        self.busy = True
        if self.on_change is not None:
            self.on_change()
        self.progress_callback["value"] = 0
        self._update_selection()
        self.button_widget_cancel.configure(state="normal")
        thread = threading.Thread(target=self._run_worker, args=(code,), daemon=True)
        thread.start()

    def _remove(self) -> None:
        if self.busy:
            return
        code = self._selection()
        action = action_removal(code)
        if action is None:
            messagebox.showinfo("Modèles de traduction",
                                "Aucun modèle local supprimable pour cette langue.",
                                parent=self.root)
            self._refresh()
            return
        if action == "dissocier":
            question = "Dissocier le modèle externe de cette langue ? Aucun fichier ne sera supprimé."
        else:
            question = (f"Supprimer le modèle local {NAMES_LANGUAGES[code]}→anglais ? "
                        "Le modèle externe éventuel ne sera pas touché.")
        if not messagebox.askyesno("Modèles de traduction", question, parent=self.root):
            return
        try:
            # Recheck after confirmation, without switching to a different removal action.
            if action_removal(code) != action:
                raise ModelError("Le dossier du modèle sélectionné n'est plus disponible.")
            if action == "dissocier":
                if detach_external_model(code):
                    self._write("Modèle externe dissocié. Aucun fichier supprimé.")
            elif remove(code):
                self._write("Modèle local supprimé : " + NAMES_LANGUAGES[code] + ".")
        except (ModelError, OSError) as exc:
            messagebox.showerror("Modèles de traduction", str(exc), parent=self.root)
        finally:
            self._refresh()

    def _browse(self) -> None:
        if self.busy:
            return
        code = self._selection()
        if code is None:
            messagebox.showinfo("Modèles de traduction", "Sélectionnez une langue.",
                                parent=self.root)
            return
        directory_path = browse_dir(self.root.winfo_toplevel(), code)
        if directory_path is None:
            return
        if not messagebox.askyesno("Confirmer la paire", f"Ce modèle traduit-il bien {code} vers anglais ?", parent=self.root):
            return
        self.cancellation.clear()
        self.busy = True
        if self.on_change is not None:
            self.on_change()
        self._update_selection()
        self.button_widget_cancel.configure(state="normal")
        self.in_progress.configure(text=tr("ui.checking_external_model"))
        def work_dir():
            try:
                verify_resource(directory_path)
                if self.cancellation.is_set():
                    raise Cancelled()
                save_path_external(code,directory_path)
                self._file("texte", "Modèle externe enregistré pour " + NAMES_LANGUAGES[code] + ".")
                self._file("termine")
            except Cancelled:
                self._file("texte", "Opération annulée.")
            except Exception as exc:
                self._file("erreur",str(exc))
        threading.Thread(target=work_dir,daemon=True).start()

    def loop(self) -> None:
        self.root.mainloop()


def launch_ui(parent=None, on_close=None):
    manager = ModelManager(parent, on_close)
    # A parent window already has a Tk event loop.
    # A second mainloop() would block after closing the manager.
    if parent is None:
        manager.loop()
    return manager


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    argument_parser = argparse.ArgumentParser(description="Manage local translation models.")
    argument_parser.add_argument("--list", "--liste", dest='items_list', action="store_true", help="list languages and their status")
    argument_parser.add_argument("--install", "--installer", dest='install', metavar="CODE", help="install a language on demand")
    argument_parser.add_argument("--remove", "--supprimer", dest='remove', metavar="CODE", help="remove a local model")
    argument_parser.add_argument("--verify", "--verifier", dest='verify_resource', metavar="CODE", help="verify an installed model")
    argument_parser.add_argument("--gui", "--graphique", dest='chart', action="store_true", help="open the model manager window")
    arguments = argument_parser.parse_args(argv)
    try:
        if arguments.items_list:
            print(json.dumps(model_language_status(), ensure_ascii=False, indent=2))
        if arguments.verify_resource:
            directory_path = model_directory(arguments.verify_resource)
            if directory_path is None:
                raise ModelError("Modèle non installé pour " + arguments.verify_resource + ".")
            verify_resource(directory_path)
            print("Modèle valide : " + str(directory_path))
        if arguments.install:
            print("Modèle installé : " + str(install(arguments.install)))
        if arguments.remove:
            print("Supprimé : " + str(remove(arguments.remove)))
        if arguments.chart:
            launch_ui()
    except (ModelError, OSError) as exc:
        print("Erreur : " + str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
