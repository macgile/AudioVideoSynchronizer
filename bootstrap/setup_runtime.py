'Set up the lightweight distribution. Launch.vbs calls this module with pythonw.exe. Reuse an existing complete environment, or prepare only missing components before opening app_ui.py.'

from __future__ import annotations

import time
_START_POS_STARTUP = time.perf_counter()

import argparse
import ctypes
import uuid
import hashlib
import json
import os
import queue
import re
import shutil
import ssl
import struct
import subprocess
import sys
import tarfile
import threading
import tkinter as tk
import urllib.parse
import urllib.error
import urllib.request
import zipfile
from itertools import chain
from contextlib import contextmanager
from pathlib import Path
from tkinter import filedialog, font as tkfont, messagebox, scrolledtext, ttk

SOURCE_DIR = Path(__file__).resolve().parent.parent / "src"
if str(SOURCE_DIR) in sys.path:
    sys.path.remove(str(SOURCE_DIR))
sys.path.insert(0, str(SOURCE_DIR))
from runtime_paths import (APP_ROOT, BOOTSTRAP, RESOURCE_DIR, STATE_DIR, READY_FILE,
                           HOST_PYTHON_FILE, SETUP_LOG, EVIDENCE_FILE, PATHS_FILE, DOWNLOAD_HASHES)
MANIFEST_DIR = BOOTSTRAP / "manifests"
STATUS_INFO = STATE_DIR
CACHE = BOOTSTRAP / "cache"
TEMP = BOOTSTRAP / "temp"
ENV_TARGET = APP_ROOT / "env" / "site-packages"
PATH_HOST = HOST_PYTHON_FILE
LOG_MESSAGE = SETUP_LOG
UI_STARTUP_LOG = STATUS_INFO / "interface_startup.log"
READY = READY_FILE
VALIDATION_RECORDS = EVIDENCE_FILE
FILE_PATHS = PATHS_FILE
PREFERENCES = STATUS_INFO / "preferences.json"
HASHES_LIGHTWEIGHT = DOWNLOAD_HASHES

VERSION_EXPECTED = "3.12.9"
VERSION_CT2 = "4.7.1"
NUMBER_DISTRIBUTIONS = 27
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MEASUREMENTS_STARTUP: list[tuple[str, float]] = []


@contextmanager
def timed(item_name: str):
    'Record setup duration locally without writes or extra dependencies.'
    start_pos = time.perf_counter()
    try:
        yield
    finally:
        MEASUREMENTS_STARTUP.append((item_name, (time.perf_counter() - start_pos) * 1000.0))

FILES_WHISPER = (
    "config.json", "model.bin", "preprocessor_config.json",
    "tokenizer.json", "vocabulary.json",
)
FILES_CT2 = (
    "config.json", "model.bin", "shared_vocabulary.json", "source.spm",
    "target.spm", "tokenizer_config.json", "vocab.json",
)
DLL_FFPROBE = (
    "avcodec-60.dll", "avdevice-60.dll", "avfilter-9.dll", "avformat-60.dll",
    "avutil-58.dll", "postproc-57.dll", "swresample-4.dll", "swscale-7.dll",
)
DLL_CUDA = ("cublas64_12.dll", "cublasLt64_12.dll")
SCRIPTS = ("aligner.py", "app_ui.py", "ct2_translation.py",
           "model_manager.py", "ui_theme.py", "safe_files.py", "i18n.py", "language_policy.py", "dialogue_matching.py",
           "media_resources.py", "project_state.py", "subtitle_tools.py", "timing.py", "manifest_schema.py", "runtime_paths.py")

LANGUAGES_CATALOG = (
    ("fr", "Français"), ("de", "Allemand"), ("es", "Espagnol"),
    ("it", "Italien"), ("pt", "Portugais"), ("nl", "Néerlandais"),
    ("ru", "Russe"), ("pl", "Polonais"), ("ja", "Japonais"),
    ("zh", "Chinois"), ("ko", "Coréen"), ("ar", "Arabe"),
)


def detect_gpu() -> dict:
    'Detect a compatible NVIDIA GPU without modifying the system.'
    outcome = {"compatible": False, "nom": "", "pilote": "", "methode": "nvidia-smi"}
    try:
        output = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=12, creationflags=FLAGS,
        )
        if output.returncode == 0:
            first_entry = next((l.strip() for l in output.stdout.splitlines() if l.strip()), "")
            if first_entry:
                sections = [p.strip() for p in first_entry.split(",")]
                outcome.update({
                    "compatible": True,
                    "nom": sections[0],
                    "pilote": sections[1] if len(sections) > 1 else "",
                })
                return outcome
    except (OSError, subprocess.SubprocessError):
        pass
    outcome["methode"] = "absent"
    return outcome


def file_paths_saved() -> dict:
    return read_paths(FILE_PATHS)


def save_path(lookup_key: str, stored_value: Path) -> None:
    payload = _read_json_lenient(FILE_PATHS)
    payload[lookup_key] = str(stored_value.resolve())
    _write_json(FILE_PATHS, payload)


def save_acceleration(stored_value: str) -> None:
    if stored_value not in ("gpu", "cpu"):
        return
    payload = _read_json_lenient(PREFERENCES)
    payload["acceleration"] = stored_value
    _write_json(PREFERENCES, payload)


CODE_PROBE = """
import json, os, platform, struct, sys
r = {'version': platform.python_version(), 'bits': struct.calcsize('P') * 8,
     'pythonw': False, 'tkinter': False, 'tcltk': '', 'pip': False, 'venv': False,
     'executable': sys.executable}
try:
    r['pythonw'] = os.path.isfile(os.path.join(os.path.dirname(sys.executable), 'pythonw.exe'))
except Exception:
    pass
try:
    import tkinter as tk
    inter = tk.Tcl()
    r['tkinter'] = True
    r['tcltk'] = str(inter.call('info', 'patchlevel'))
except Exception:
    pass
for module in ('pip', 'venv'):
    try:
        __import__(module)
        r[module] = True
    except Exception:
        pass
print('__RESULTAT__' + json.dumps(r))
"""

CODE_PACKAGES = """
import importlib.metadata as md, importlib.util as iu, json, os
attendus = json.loads(os.environ['AMORCAGE_ATTENDUS'])
resultat = {}
modules = {'PyYAML': 'yaml', 'protobuf': 'google.protobuf',
           'Pillow': 'PIL', 'scikit-learn': 'sklearn'}
for nom, version in attendus.items():
    try:
        installee = md.version(nom)
    except Exception:
        installee = None
    try:
        present = iu.find_spec(modules.get(nom, nom.replace('-', '_'))) is not None
    except Exception:
        present = False
    resultat[nom] = {'installee': installee, 'present': present,
                     'ok': bool(present) and installee == version}
print('__RESULTAT__' + json.dumps(resultat))
"""

CODE_IMPORTS = """
import json, traceback
mods = ('numpy', 'av', 'ctranslate2', 'onnxruntime', 'sentencepiece',
        'tokenizers', 'faster_whisper', 'huggingface_hub',
        'runtime_paths', 'safe_files', 'language_policy', 'i18n', 'ui_theme', 'dialogue_matching',
        'media_resources', 'project_state', 'subtitle_tools', 'timing', 'manifest_schema', 'aligner', 'ct2_translation',
        'model_manager', 'app_ui')
resultat = {}
for nom in mods:
    try:
        module = __import__(nom)
        resultat[nom] = {'ok': True, 'version': getattr(module, '__version__', '')}
    except Exception as exc:
        resultat[nom] = {'ok': False, 'erreur': type(exc).__name__,
                         'traceback': traceback.format_exc()}
print('__RESULTAT__' + json.dumps(resultat))
"""

from safe_files import atomic_write_text, read_dictionary, read_paths
from manifest_schema import read_manifest
from language_policy import PIVOT_LANGUAGE, is_translation_language
from i18n import tr
from ui_theme import COLORS, FONTS, apply_palette, styles_shared, dialogs
messagebox = dialogs


class BootstrapError(Exception):
    'A fatal startup error with a message suitable for display.'


class Cancelled(Exception):
    'The user explicitly cancelled setup.'


# ---------------------------------------------------------------------------
# Shared utilities
# ---------------------------------------------------------------------------

def _read_json(file_path: Path) -> object:
    try:
        return read_manifest(file_path)
    except (OSError, ValueError) as exc:
        raise BootstrapError(f"Manifeste illisible : {file_path.name} ({exc}).") from exc


def _read_json_lenient(file_path: Path, fallback=None):
    return read_dictionary(file_path, fallback)


def _write_json(file_path: Path, file_contents: object) -> None:
    file_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(file_path, json.dumps(file_contents, ensure_ascii=False, indent=2) + "\n")


def _sanitized(message_text: str) -> str:
    'Remove personal paths from startup logs and messages.'
    outcome = str(message_text).replace(str(APP_ROOT), "<application>")
    for variable in ("USERPROFILE", "LOCALAPPDATA", "APPDATA"):
        stored_value = os.environ.get(variable)
        if stored_value:
            outcome = outcome.replace(stored_value, "<hote>")
    return outcome


def log_message(message_text: str) -> None:
    'Append to the local log without retaining personal paths.'
    try:
        STATUS_INFO.mkdir(parents=True, exist_ok=True)
        text_line = time.strftime("%H:%M:%S") + " | " + _sanitized(message_text)
        with LOG_MESSAGE.open("a", encoding="utf-8") as input_stream:
            input_stream.write(text_line + "\n")
    except OSError:
        pass


def readable_size(byte_count: int) -> str:
    stored_value = float(byte_count)
    for unit in ("octets", "ko", "Mo", "Go"):
        if stored_value < 1024 or unit == "Go":
            if unit == "octets":
                return f"{int(stored_value)} {unit}"
            return f"{stored_value:.1f} {unit}"
        stored_value /= 1024
    return f"{byte_count} octets"


def architecture_pe(file_path: Path) -> str:
    "Inspect a PE header's architecture without loading the binary."
    try:
        with file_path.open("rb") as input_stream:
            buffer = input_stream.read(4096)
        if len(buffer) < 0x40:
            return "inconnue"
        offset = struct.unpack_from("<i", buffer, 0x3C)[0]
        if offset < 0 or offset + 6 > len(buffer):
            return "inconnue"
        if buffer[offset:offset + 2] != b"PE":
            return "inconnue"
        machine = struct.unpack_from("<H", buffer, offset + 4)[0]
        return {0x014C: "x86", 0x8664: "AMD64", 0xAA64: "ARM64"}.get(
            machine, f"machine-0x{machine:04X}"
        )
    except (OSError, struct.error):
        return "inconnue"


def isolated_environment() -> dict[str, str]:
    'Build a process-local environment without touching system variables.'
    environment = os.environ.copy()
    tempdir = str(TEMP)
    environment.update({
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
        "PIP_CONFIG_FILE": os.devnull,
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "PYTHONUSERBASE": str(TEMP / "pythonuserbase"),
        "TEMP": tempdir,
        "TMP": tempdir,
    })
    environment.pop("PYTHONHOME", None)
    return environment


def environment_with_target(environment: dict[str, str] | None = None) -> dict[str, str]:
    outcome = environment or isolated_environment()
    acceleration = str(_read_json_lenient(PREFERENCES).get("acceleration", "gpu"))
    outcome["SYNCHRO_ACCELERATION"] = "cpu" if acceleration == "cpu" else "gpu"
    if ENV_TARGET.is_dir():
        existing = outcome.get("PYTHONPATH", "")
        sections = [str(ENV_TARGET)]
        if existing:
            sections.append(existing)
        outcome["PYTHONPATH"] = os.pathsep.join(sections)
    return outcome


def probe_python(executable: Path) -> dict | None:
    'Probe a Python interpreter in read-only mode.'
    if not executable.is_file():
        return None
    try:
        outcome = subprocess.run(
            [str(executable), "-B", "-c", CODE_PROBE],
            capture_output=True, text=True, timeout=25,
            creationflags=FLAGS, env=isolated_environment(),
        )
        text_line = next(
            (l for l in outcome.stdout.splitlines() if l.startswith("__RESULTAT__")),
            None,
        )
        if not text_line:
            return None
        payload = json.loads(text_line[len("__RESULTAT__"):])
    except (OSError, ValueError, subprocess.SubprocessError):
        return None

    pythonw = Path(payload.get("executable", str(executable))).parent / "pythonw.exe"
    if not pythonw.is_file():
        pythonw = executable.parent / "pythonw.exe"
    if not pythonw.is_file():
        return None
    return {
        "python": str(executable.resolve()),
        "pythonw": str(pythonw.resolve()),
        "version": str(payload.get("version", "")),
        "bits": int(payload.get("bits", 0)),
        "machine": architecture_pe(executable),
        "tkinter": bool(payload.get("tkinter")),
        "tcltk": str(payload.get("tcltk", "")),
        "pip": bool(payload.get("pip")),
        "venv": bool(payload.get("venv")),
    }


def interpreter_compliant(info: dict | None, exact: bool = False) -> bool:
    if not info:
        return False
    version = info.get("version", "")
    compliant = (
        re.fullmatch(r"3\.12\.\d+", version) is not None
        and info.get("bits") == 64
        and info.get("machine") == "AMD64"
        and info.get("tkinter")
        and info.get("pip")
        and bool(info.get("tcltk"))
    )
    return compliant and (not exact or version == VERSION_EXPECTED)


def choose_interpreter(force_local: bool = False) -> dict | None:
    'Prefer bundled Python, then a compatible 64-bit Python 3.12 installation.'
    with timed("sonde_python_local"):
        local = probe_python(APP_ROOT / "python" / "python.exe")
    if interpreter_compliant(local, exact=True):
        return {**local, "mode": "local", "origine": "Python intégré"}

    if not force_local and PATH_HOST.is_file():
        with timed("sonde_python_hote"):
            try:
                pythonw = Path(PATH_HOST.read_text(encoding="utf-8").strip())
                host = probe_python(pythonw.parent / "python.exe")
                if not host:
                    host = probe_python(pythonw)
                if interpreter_compliant(host):
                    return {**host, "mode": "optimise", "origine": "Python hôte"}
            except (OSError, ValueError):
                pass

    if not force_local:
        current_item = Path(sys.executable)
        if current_item.name.startswith("pythonw"):
            current_item = current_item.parent / "python.exe"
        with timed("sonde_interpreteur_courant"):
            stripped = probe_python(current_item)
        if interpreter_compliant(stripped):
            return {**stripped, "mode": "optimise", "origine": "interpréteur courant"}
    return None


# ---------------------------------------------------------------------------
# Manifests and verification
# ---------------------------------------------------------------------------

def load_dependencies() -> dict[str, dict]:
    raw = _read_json(MANIFEST_DIR / "DEPENDENCIES.json")
    components: dict[str, dict] = {}
    for entry in raw.get("composants", []):
        if entry.get("categorie") != "distribution-python":
            continue
        item_name = str(entry.get("nom", ""))
        version = str(entry.get("version", ""))
        source_file = str(entry.get("methode_installation", {}).get("fichier", ""))
        url = str(entry.get("url", ""))
        sha = str(entry.get("sha256", ""))
        byte_size = entry.get("taille_telechargement")
        patterns = (
            re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", item_name),
            re.fullmatch(r"[0-9A-Za-z.!+_-]+", version),
            re.fullmatch(r"[^\\/]+\.whl", source_file),
            url.startswith("https://files.pythonhosted.org/"),
            re.fullmatch(r"[0-9a-fA-F]{64}", sha),
            isinstance(byte_size, int) and byte_size > 0,
            entry.get("statut_verification") == "validé",
        )
        if not all(patterns):
            raise BootstrapError(
                f"Composant non validé ou champ invalide dans le manifeste : {item_name or '<sans nom>'}."
            )
        if item_name in components:
            raise BootstrapError(f"Composant dupliqué dans le manifeste : {item_name}.")
        components[item_name] = {
            "nom": item_name,
            "version": version,
            "fichier": source_file,
            "url": url,
            "sha256": sha.lower(),
            "taille": int(byte_size),
        }
    if len(components) != NUMBER_DISTRIBUTIONS:
        raise BootstrapError(
            f"Le manifeste ne fournit pas {NUMBER_DISTRIBUTIONS} composants validés "
            f"(trouvé : {len(components)})."
        )

    lock: dict[str, str] = {}
    try:
        file_lines = (APP_ROOT / "requirements.lock").read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise BootstrapError("requirements.lock est introuvable.") from exc
    for text_line in file_lines:
        stripped = text_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        stripped = stripped.split("--hash", 1)[0].split(";", 1)[0].strip()
        match_info = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9._-]*)\s*===?\s*(\S+)", stripped)
        if not match_info:
            raise BootstrapError(f"Exigence non conforme dans requirements.lock : {stripped}.")
        lock[match_info.group(1)] = match_info.group(2)
    if len(lock) != NUMBER_DISTRIBUTIONS:
        raise BootstrapError(
            f"requirements.lock ne contient pas {NUMBER_DISTRIBUTIONS} exigences."
        )
    for item_name, component in components.items():
        if lock.get(item_name) != component["version"]:
            raise BootstrapError(
                f"Divergence manifeste/requirements.lock pour {item_name} : "
                f"{component['version']} attendu, {lock.get(item_name)} verrouillé."
            )
    return components


def load_distributions() -> list[dict]:
    raw = _read_json(MANIFEST_DIR / "PYTHON_DISTRIBUTIONS.json")
    outcome = []
    for entry in raw.get("distributions", []):
        if entry.get("statut_verification") != "validé":
            continue
        if not re.fullmatch(r"[0-9a-fA-F]{64}", str(entry.get("sha256", ""))):
            continue
        if not isinstance(entry.get("taille_telechargement"), int):
            continue
        if not str(entry.get("url", "")).startswith("https://github.com/"):
            continue
        if entry.get("methode_extraction") not in ("tar.gz", "zip"):
            continue
        outcome.append(entry)
    outcome.sort(key=lambda d: int(d.get("priorite", 99)))
    if not outcome:
        raise BootstrapError("Aucune distribution Python validée dans le manifeste.")
    return outcome


def automatic_translation_languages() -> list[str]:
    'List on-demand translation languages without downloading at startup.'
    raw = _read_json(MANIFEST_DIR / "TRANSLATION_MODELS.json")
    outcome = []
    for model in raw.get("modeles_traduction", []):
        source = str(model.get("source", ""))
        if (not is_translation_language(source) or model.get("cible") != PIVOT_LANGUAGE
                or model.get("statut_verification") != "validé"):
            continue
        if not model.get("affichable", True) or source not in dict(LANGUAGES_CATALOG):
            continue
        if not str(model.get("url_archive", "")).startswith("https://"):
            continue
        artifact = model.get("artefact_ct2")
        if isinstance(artifact, dict) and artifact.get("etat") == "reference-locale":
            continue
        if isinstance(model.get("taille_archive"), int) and model["taille_archive"] > 0:
            outcome.append(source)
    return outcome


def components_resources() -> dict[str, dict]:
    'Read verified resources and installation methods from the manifest.'
    raw = _read_json(MANIFEST_DIR / "DEPENDENCIES.json")
    outcome = {}
    for entry in raw.get("composants", []):
        identifier = str(entry.get("id", ""))
        if identifier not in ("binaire-ffmpeg", "binaire-ffprobe", "cuda-cublas-12-4-5"):
            continue
        if entry.get("statut_verification") != "validé":
            continue
        if not re.fullmatch(r"[0-9a-fA-F]{64}", str(entry.get("sha256", ""))):
            continue
        if not isinstance(entry.get("taille_telechargement"), int):
            continue
        outcome[identifier] = entry
    return outcome


def data_whisper() -> dict:
    catalog = _read_json(MANIFEST_DIR / "TRANSLATION_MODELS.json")
    return next((m for m in catalog.get("modeles_whisper", [])
                 if m.get("id") == "whisper-large-v3-turbo-ct2"), {})


# ---------------------------------------------------------------------------
# Dependency checks
# ---------------------------------------------------------------------------

def check_packages(interpreter: dict, components: dict[str, dict]) -> dict[str, dict]:
    'Verify all 27 pinned dependency versions using one subprocess.'
    expected_items = {item_name: c["version"] for item_name, c in components.items()}
    environment = environment_with_target()
    environment["AMORCAGE_ATTENDUS"] = json.dumps(expected_items)
    try:
        outcome = subprocess.run(
            [interpreter["python"], "-B", "-c", CODE_PACKAGES],
            capture_output=True, text=True, timeout=60,
            creationflags=FLAGS, env=environment,
        )
        text_line = next(
            (l for l in outcome.stdout.splitlines() if l.startswith("__RESULTAT__")), None
        )
        if not text_line:
            raise ValueError(outcome.stderr.strip() or "sonde sans résultat")
        statuses = json.loads(text_line[len("__RESULTAT__"):])
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise BootstrapError(f"Vérification des paquets impossible : {_sanitized(exc)}.") from exc
    return statuses


def _evidence() -> dict:
    try:
        return json.loads(VALIDATION_RECORDS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _fingerprint_file(file_path: Path, byte_size: int, sha_expected: str, validation_records: dict) -> tuple[bool, str]:
    'Verify byte count and the pinned SHA-256 if available.'
    try:
        actual = file_path.stat().st_size
    except OSError:
        return False, "fichier absent"
    if actual != byte_size:
        return False, f"taille {actual} au lieu de {byte_size}"
    lookup_key = file_path.relative_to(APP_ROOT).as_posix()
    evidence = validation_records.get(lookup_key)
    if evidence and evidence.get("taille") == byte_size and re.fullmatch(r"[0-9a-fA-F]{64}", str(evidence.get("sha256", ""))):
        sha = evidence["sha256"].lower()
        if sha_expected and sha != sha_expected.lower():
            return False, "empreinte enregistrée différente du manifeste"
        return True, "taille et empreinte vérifiées"
    if sha_expected:
        sha = hashlib.sha256(file_path.read_bytes()).hexdigest()
        if sha.lower() != sha_expected.lower():
            return False, "SHA-256 différent du manifeste"
        validation_records[lookup_key] = {"taille": byte_size, "sha256": sha, "controle": time.strftime("%Y-%m-%dT%H:%M:%S")}
        return True, "taille et empreinte vérifiées"
    return True, "taille conforme"


def _path_readable(file_path: Path) -> str:
    try:
        return Path(file_path).resolve().relative_to(APP_ROOT.resolve()).as_posix()
    except (OSError, ValueError):
        return str(file_path)


def _dir_hf_candidates() -> list[Path]:
    'Find generic Hugging Face cache locations without hard-coded personal paths.'
    roots = []
    if os.environ.get("HF_HOME"):
        roots.append(Path(os.environ["HF_HOME"]) / "hub")
    roots.append(Path.home() / ".cache" / "huggingface" / "hub")
    candidate_windows = []
    for root in roots:
        try:
            candidate_windows.extend(sorted(root.glob("models--*faster-whisper*/snapshots/*")))
        except OSError:
            continue
    return candidate_windows


def check_resources(gpu: dict | None = None) -> list[dict]:
    'Verify local resources quickly, with no downloads.'
    gpu = gpu or detect_gpu()
    file_paths = file_paths_saved()
    items: list[dict] = []

    def append_entry(identifier: str, display_name: str, status_info: str, detail: str,
                blocking: bool, file_path: Path | None = None, manifest: str = "") -> None:
        items.append({
            "id": identifier, "libelle": display_name, "etat": status_info, "detail": detail,
            "bloquant": blocking, "chemin": _path_readable(file_path) if file_path else "",
            "manifeste": manifest,
        })

    # Prefer local Whisper, a manually selected path, or a Hugging Face snapshot.
    payload = data_whisper()
    sizes = payload.get("tailles_octets", {})
    hashes = payload.get("sha256", {})
    locals_ = [RESOURCE_DIR / "whisper"]
    if file_paths.get("whisper"):
        locals_.append(Path(file_paths["whisper"]))
    # Scan the Hugging Face cache only after higher-priority paths fail.
    def candidates_hf():
        yield from _dir_hf_candidates()
    whisper_located = None
    for directory_path in chain(locals_, candidates_hf()):
        if not all((directory_path / item_name).is_file() for item_name in FILES_WHISPER):
            continue
        model_bin = directory_path / "model.bin"
        expected = int(sizes.get("model.bin", 0))
        if expected and model_bin.stat().st_size != expected:
            continue
        whisper_located = directory_path
        break
    if whisper_located:
        external = whisper_located != RESOURCE_DIR / "whisper"
        append_entry("whisper", "Modèle Whisper large-v3-turbo",
                "externe" if external else "disponible",
                "externe, non modifié" if external else "cinq fichiers vérifiés",
                True, whisper_located, "whisper")
    else:
        append_entry("whisper", "Modèle Whisper large-v3-turbo", "manquant",
                "absent", True, manifest="whisper")

    # Find FFmpeg and FFprobe locally, via a manual path, or on PATH.
    for role, item_name in (("ffmpeg", "ffmpeg.exe"), ("ffprobe", "ffprobe.exe")):
        dest = RESOURCE_DIR / "bin" / item_name
        candidate_windows = [dest]
        if file_paths.get(role):
            candidate_windows.append(Path(file_paths[role]))
        if not dest.is_file():
            located = shutil.which(item_name)
            if located:
                candidate_windows.append(Path(located))
        selected = next((c for c in candidate_windows if c.is_file()), None)
        if selected and architecture_pe(selected) != "AMD64":
            append_entry(role, "Binaire " + item_name, "invalide", "architecture incompatible",
                    True, selected, "binaire-ffmpeg")
            continue
        if selected:
            directory_path = selected.parent
            dll_missing = [d for d in DLL_FFPROBE if not (directory_path / d).is_file()]
            external = selected != dest
            if dll_missing:
                append_entry(role, "Binaire " + item_name, "invalide",
                        "DLL manquantes : " + ", ".join(dll_missing[:3]),
                        True, selected, "binaire-ffmpeg")
            else:
                append_entry(role, "Binaire " + item_name,
                        "externe" if external else "disponible",
                        "externe, non modifié" if external else "binaire et DLL présents",
                        True, selected, "binaire-ffmpeg")
        else:
            append_entry(role, "Binaire " + item_name, "manquant", "absent", True,
                    manifest="binaire-ffmpeg")

    # Require CUDA only when using a compatible NVIDIA GPU.
    cuda_local = RESOURCE_DIR / "cuda"
    cuda_directories = [cuda_local]
    if file_paths.get("cuda"):
        cuda_directories.append(Path(file_paths["cuda"]))
    cuda_located = next((d for d in cuda_directories
                        if all((d / n).is_file() for n in DLL_CUDA)), None)
    if gpu.get("compatible"):
        if cuda_located:
            external = cuda_located != cuda_local
            append_entry("cuda", "DLL CUDA cuBLAS",
                    "externe" if external else "disponible",
                    "externe, non modifié" if external else "deux DLL présentes",
                    True, cuda_located, "cuda")
        else:
            append_entry("cuda", "DLL CUDA cuBLAS", "manquant",
                    "GPU détecté : " + gpu.get("nom", "NVIDIA"), True,
                    manifest="cuda")
    else:
        if cuda_located:
            append_entry("cuda", "DLL CUDA cuBLAS", "disponible",
                    "présentes, repli CPU disponible", False, cuda_located, "cuda")
        else:
            append_entry("cuda", "DLL CUDA cuBLAS", "non requis",
                    "mode CPU : CUDA non requis", False, manifest="cuda")

    # Application sources are local and small.
    for item_name in SCRIPTS:
        file_path = SOURCE_DIR / item_name
        append_entry("source-" + item_name, "Source applicative — " + item_name,
                "disponible" if file_path.is_file() else "invalide",
                "présente" if file_path.is_file() else "absente",
                True, file_path)

    return items


def _extract_members(archive: Path, destination: Path,
                      members: dict[str, str], name_prefix: str = "") -> None:
    'Extract only manifest-listed files and reject parent-path traversal.'
    destination.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(archive) as package:
            for internal, output in members.items():
                member = package.getinfo(name_prefix + internal)
                target_value = destination / output
                if target_value.parent != destination:
                    raise BootstrapError("Destination d'extraction non autorisée.")
                with package.open(member) as source, target_value.open("wb") as input_stream:
                    shutil.copyfileobj(source, input_stream)
    except (OSError, KeyError, zipfile.BadZipFile) as exc:
        raise BootstrapError("Extraction refusée : " + _sanitized(exc)) from exc


def install_resource(identifier: str, cancellation: threading.Event, progress_callback=None) -> None:
    'Prepare a missing resource within the application folder.'
    manifest = components_resources()
    payload = data_whisper()

    def advance(display_name: str, byte_count: int, total: int, reused: bool) -> None:
        if progress_callback:
            progress_callback(display_name + (" (cache)" if reused else ""), byte_count, total, reused)

    if identifier == "whisper":
        destination = RESOURCE_DIR / "whisper"
        destination.mkdir(parents=True, exist_ok=True)
        sizes = payload.get("tailles_octets", {})
        hashes = payload.get("sha256", {})
        pinned = _read_json_lenient(HASHES_LIGHTWEIGHT)
        revision = str(payload.get("revision", ""))
        repository = str(payload.get("source_officielle", ""))
        for item_name in FILES_WHISPER:
            target_value = destination / item_name
            byte_size = int(sizes.get(item_name, 0))
            sha = str(hashes.get(item_name, "") or pinned.get(item_name, ""))
            if target_value.is_file() and target_value.stat().st_size == byte_size:
                advance("Whisper — " + item_name, byte_size, byte_size, True)
                continue
            if not byte_size or not repository or not revision:
                raise BootstrapError("Métadonnées Whisper incomplètes dans le catalogue.")
            url = f"https://huggingface.co/{repository}/resolve/{revision}/{item_name}?download=true"
            source_file, _ = download(url, CACHE / ("whisper-" + item_name), byte_size, sha,
                                     cancellation, advance, "Whisper — " + item_name)
            if not sha:
                pinned[item_name] = _hash_file(source_file)
                _write_json(HASHES_LIGHTWEIGHT, pinned)
            shutil.copy2(source_file, target_value)
        return

    if identifier in ("ffmpeg", "ffprobe", "binaire-ffmpeg"):
        component = manifest["binaire-ffmpeg"]
        url = str(component["url"])
        byte_size = int(component["taille_telechargement"])
        sha = str(component["sha256"])
        name_archive = str(component["methode_installation"]["archive"])
        archive, _ = download(url, CACHE / name_archive, byte_size, sha,
                                cancellation, advance, "FFmpeg / FFprobe")
        method = component["methode_installation"]
        name_prefix = str(method["racine_interne"])
        members = {f: f for f in method["fichiers_extraits"]}
        _extract_members(archive, RESOURCE_DIR / "bin", members, name_prefix)
        return

    if identifier == "cuda":
        component = manifest["cuda-cublas-12-4-5"]
        name_archive = str(component["methode_installation"]["archive"])
        archive, _ = download(
            str(component["url"]), CACHE / name_archive,
            int(component["taille_telechargement"]), str(component["sha256"]),
            cancellation, advance, "DLL CUDA cuBLAS",
        )
        members = {}
        for internal in component["methode_installation"]["fichiers_extraits"]:
            output = Path(internal).name
            if output == "License.txt":
                output = "LICENCE_NVIDIA.txt"
            members[internal] = output
        _extract_members(archive, RESOURCE_DIR / "cuda", members)
        return

    raise BootstrapError("Ressource inconnue : " + identifier)


def install_resources(status_info_initial: dict, cancellation: threading.Event,
                         progress_callback=None, status_callback=None) -> list[dict]:
    'Install only missing resources that block startup.'
    processed: set[str] = set()
    for resource in status_info_initial.get("ressources", []):
        if cancellation.is_set():
            raise Cancelled()
        if not resource.get("bloquant"):
            continue
        if resource["etat"] in ("disponible", "externe", "non requis"):
            continue
        identifier = resource["id"]
        if identifier in ("ffmpeg", "ffprobe"):
            identifier = "binaire-ffmpeg"
        if identifier in processed:
            continue
        processed.add(identifier)
        install_resource(identifier, cancellation, progress_callback)
        if status_callback:
            status_callback({"ressources": check_resources(status_info_initial.get("gpu"))})
    return check_resources(status_info_initial.get("gpu"))


def _gpu_for_startup(fast: bool) -> tuple[dict, bool]:
    'Skip GPU detection when CUDA libraries exist or CPU mode is selected.'
    cpu = _read_json_lenient(PREFERENCES).get("acceleration") == "cpu"
    if fast:
        if cpu:
            return {"compatible": False, "nom": "", "pilote": "", "methode": "cpu-configure"}, True
        file_paths = file_paths_saved()
        directory_list = [RESOURCE_DIR / "cuda"]
        if file_paths.get("cuda"):
            directory_list.append(Path(file_paths["cuda"]))
        if any(all((d / n).is_file() for n in DLL_CUDA) for d in directory_list):
            # The presence of both DLLs must not block launch, regardless of hardware.
            # Do not report a real GPU until it is detected.
            return {"compatible": True, "nom": "", "pilote": "", "methode": "dll-presence-seule"}, True
    return detect_gpu(), False


def inspect_runtime(interpreter: dict | None, components: dict[str, dict],
                  check_imports_complete: bool = False, *, startup_fast: bool = False) -> dict:
    'Build the complete dependency plan without changing files.'
    if interpreter:
        with timed("verification_paquets"):
            statuses_packages = check_packages(interpreter, components)
    else:
        statuses_packages = {}
    missing_items = list(components) if not interpreter else [
        item_name for item_name, status_info in statuses_packages.items()
        if not status_info.get("ok")
    ]
    def resources_blocking(items):
        return [r for r in items if r["bloquant"] and r["etat"] not in ("disponible", "externe", "non requis")]
    with timed("sonde_gpu"):
        gpu, delayed = _gpu_for_startup(startup_fast and not check_imports_complete)
    with timed("verification_ressources"):
        gpu_resolved = dict(gpu)
        if _read_json_lenient(PREFERENCES).get("acceleration") == "cpu":
            gpu_resolved["compatible"] = False
        resources = check_resources(gpu_resolved)
        resources_missing = resources_blocking(resources)
    # If setup is necessary, refresh hardware details before showing choices.
    # Do not repeat the dependency probe.
    if delayed and (not interpreter or missing_items or resources_missing or not components
                     or not (SOURCE_DIR / "app_ui.py").is_file() or not (APP_ROOT / "version.json").is_file()):
        with timed("sonde_gpu_configuration"):
            gpu = detect_gpu()
        gpu_resolved = dict(gpu)
        if _read_json_lenient(PREFERENCES).get("acceleration") == "cpu":
            gpu_resolved["compatible"] = False
        with timed("ressources_configuration"):
            resources = check_resources(gpu_resolved)
            resources_missing = resources_blocking(resources)
    with timed("catalogue_langues"):
        languages = automatic_translation_languages()
    failures_imports: list[str] = []
    if check_imports_complete and interpreter:
        with timed("imports_reels"):
            failures_imports = verify_imports(interpreter)
    ready = bool(
        interpreter
        and not missing_items
        and not failures_imports
        and not resources_missing
        and components
        and (SOURCE_DIR / "app_ui.py").is_file()
        and (APP_ROOT / "version.json").is_file()
    )
    return {
        "pret": ready,
        "python": interpreter,
        "paquets": statuses_packages,
        "paquets_manquants": missing_items,
        "ressources": resources,
        "ressources_manquantes": resources_missing,
        "gpu": gpu_resolved,
        "gpu_detecte": gpu,
        "echecs_imports": failures_imports,
        "imports_verifies": bool(check_imports_complete and not failures_imports),
        "langues_auto": languages,
    }


# ---------------------------------------------------------------------------
# Verified downloads and resume support
# ---------------------------------------------------------------------------

def _hash_file(file_path: Path) -> str:
    sha = hashlib.sha256()
    with file_path.open("rb") as input_stream:
        for block in iter(lambda: input_stream.read(1024 * 1024), b""):
            sha.update(block)
    return sha.hexdigest()


def _tls_context() -> ssl.SSLContext:
    'Use certifi from isolated dependencies or fall back to system certificates.'
    try:
        if ENV_TARGET.is_dir():
            sys.path.insert(0, str(ENV_TARGET))
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _file_valid(file_path: Path, byte_size: int, sha: str) -> bool:
    'Check byte count and validate the SHA-256 where provided.'
    try:
        if not file_path.is_file() or file_path.stat().st_size != byte_size:
            return False
        if not re.fullmatch(r"[0-9a-fA-F]{64}", str(sha)):
            return True
        return _hash_file(file_path) == sha.lower()
    except OSError:
        return False


def download(url: str, target_value: Path, byte_size: int, sha: str,
                cancellation: threading.Event | None,
                progress_callback=None, display_name: str = "") -> tuple[Path, bool]:
    'Download a pinned resource with HTTP resume and integrity checks.'
    target_value.parent.mkdir(parents=True, exist_ok=True)
    if _file_valid(target_value, byte_size, sha):
        if progress_callback:
            progress_callback(display_name, byte_size, byte_size, True)
        return target_value, True

    partial = target_value.with_name(target_value.name + ".part")
    already_present = partial.stat().st_size if partial.is_file() else 0
    if already_present >= byte_size:
        partial.unlink(missing_ok=True)
        already_present = 0

    network_request = urllib.request.Request(url, headers={
        "User-Agent": "SynchronisationAudio-Amorcage/3.12.9",
        "Accept": "*/*",
    })
    if already_present:
        network_request.add_header("Range", f"bytes={already_present}-")

    try:
        with urllib.request.urlopen(network_request, timeout=60, context=_tls_context()) as response:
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
                        progress_callback(display_name, total, byte_size, False)
    except Cancelled:
        raise
    except (urllib.error.URLError, OSError) as exc:
        raise BootstrapError(
            f"Téléchargement impossible pour {target_value.name} ({_sanitized(exc)})."
        ) from exc

    if cancellation is not None and cancellation.is_set():
        raise Cancelled()
    if not _file_valid(partial, byte_size, sha):
        partial.unlink(missing_ok=True)
        raise BootstrapError(
            f"Intégrité refusée pour {target_value.name} : taille ou SHA-256 incorrect."
        )
    os.replace(partial, target_value)
    if progress_callback:
        progress_callback(display_name, byte_size, byte_size, False)
    return target_value, False


def install_wheel(interpreter: dict, wheel: Path, cancellation: threading.Event) -> None:
    'Install a wheel into env/site-packages, not the global environment.'
    ENV_TARGET.mkdir(parents=True, exist_ok=True)
    cmdline = [
        interpreter["pythonw"], "-m", "pip", "install",
        "--no-deps", "--no-index", "--disable-pip-version-check",
        "--isolated", "--no-cache-dir", "--ignore-installed",
        "--target", str(ENV_TARGET), str(wheel),
    ]
    process_handle = subprocess.Popen(
        cmdline, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, creationflags=FLAGS, env=isolated_environment(),
    )
    file_lines: list[str] = []
    try:
        while True:
            if cancellation.is_set():
                process_handle.terminate()
                raise Cancelled()
            text_line = process_handle.stdout.readline() if process_handle.stdout else ""
            if text_line:
                file_lines.append(text_line.rstrip())
            elif process_handle.poll() is not None:
                break
            else:
                time.sleep(0.2)
    finally:
        if process_handle.poll() is None:
            process_handle.terminate()
            try:
                process_handle.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process_handle.kill()
    if process_handle.returncode != 0:
        raise BootstrapError(
            "Installation refusée pour " + wheel.name + " : "
            + _sanitized(" | ".join(file_lines[-6:]))
        )


def extract_python(distribution: dict, archive: Path) -> Path:
    'Extract the validated portable distribution inside the application folder.'
    directory_path = TEMP / ("portable-" + str(distribution["id"]))
    if directory_path.exists():
        shutil.rmtree(directory_path, ignore_errors=True)
    directory_path.mkdir(parents=True, exist_ok=True)

    if distribution["methode_extraction"] == "tar.gz":
        try:
            with tarfile.open(archive, "r:gz") as tar:
                try:
                    tar.extractall(directory_path, filter="data")
                except TypeError:
                    tar.extractall(directory_path)
        except (OSError, tarfile.TarError) as exc:
            raise BootstrapError(f"Extraction refusée : {_sanitized(exc)}.") from exc
    else:
        try:
            with zipfile.ZipFile(archive) as package:
                for member in package.infolist():
                    file_path = Path(member.filename)
                    if file_path.is_absolute() or ".." in file_path.parts:
                        raise BootstrapError("Archive contenant un chemin non autorisé.")
                package.extractall(directory_path)
        except (OSError, zipfile.BadZipFile) as exc:
            raise BootstrapError(f"Extraction refusée : {_sanitized(exc)}.") from exc

    source = directory_path / str(distribution["dossier_racine_archive"])
    if not (source / "pythonw.exe").is_file():
        raise BootstrapError("Python portable incomplet : pythonw.exe absent.")
    for relative in distribution.get("fichiers_requis", []):
        if not (source / relative).exists():
            raise BootstrapError(f"Python portable incomplet : {relative} absent.")

    destination = APP_ROOT / "python"
    if destination.exists():
        previous = TEMP / ("python-precedent-" + time.strftime("%Y%m%d%H%M%S"))
        shutil.move(str(destination), str(previous))
        log_message("Ancien dossier Python expérimental déplacé dans bootstrap/temp.")
    shutil.move(str(source), str(destination))
    return destination


def install_python_portable(cancellation: threading.Event, progress_callback=None) -> dict:
    'Prepare validated portable Python with no MSI or Setup.exe.'
    distributions = load_distributions()
    error_messages = []
    for distribution in distributions:
        if cancellation.is_set():
            raise Cancelled()
        item_name = urllib.parse.unquote(str(distribution["url"]).rsplit("/", 1)[-1])
        try:
            archive, _ = download(
                str(distribution["url"]), CACHE / item_name,
                int(distribution["taille_telechargement"]), str(distribution["sha256"]),
                cancellation, progress_callback, str(distribution["nom"]),
            )
            extract_python(distribution, archive)
            interpreter = probe_python(APP_ROOT / "python" / "python.exe")
            if not interpreter_compliant(interpreter, exact=True):
                raise BootstrapError("Python extrait non conforme à 3.12.9 x64.")
            PATH_HOST.parent.mkdir(parents=True, exist_ok=True)
            PATH_HOST.write_text(interpreter["pythonw"] + "\n", encoding="utf-8")
            log_message(f"Python portable prêt : {interpreter['version']}, 64 bits, Tkinter "
                    f"{interpreter['tcltk']}, pip disponible.")
            return interpreter | {"mode": "local", "origine": "Python portable local"}
        except (BootstrapError, OSError) as exc:
            error_messages.append(str(distribution.get("nom", "distribution")) + " : " + str(exc))
            log_message("Distribution écartée : " + _sanitized(str(exc)))
    raise BootstrapError("Aucune distribution Python validée n'a pu être installée. "
                         + " | ".join(error_messages))


def verify_imports(interpreter: dict) -> list[str]:
    'Verify actual imports once after installation.'
    try:
        outcome = subprocess.run(
            [interpreter["python"], "-B", "-c", CODE_IMPORTS],
            capture_output=True, text=True, timeout=90, cwd=str(SOURCE_DIR),
            creationflags=FLAGS, env=environment_with_target(),
        )
        text_line = next((l for l in outcome.stdout.splitlines() if l.startswith("__RESULTAT__")), None)
        if not text_line:
            log_message("Import probe failed: " + (outcome.stderr or outcome.stdout or str(outcome.returncode)))
            return ["sonde d'import sans résultat"]
        statuses = json.loads(text_line[len("__RESULTAT__"):])
        for name, result in statuses.items():
            if not result.get("ok"):
                log_message("Import failed: " + name + "\n" + str(result.get("traceback", result.get("erreur", ""))))
        return [item_name for item_name, status_info in statuses.items() if not status_info.get("ok")]
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return [_sanitized(exc)]


# ---------------------------------------------------------------------------
# Configure the runtime
# ---------------------------------------------------------------------------

def clean_archives_installed() -> None:
    'Remove completed archives but retain partial downloads.'
    if not CACHE.is_dir():
        return
    for file_path in CACHE.iterdir():
        if not file_path.is_file() or file_path.name.endswith(".part"):
            continue
        # Keep wheel files because on-demand CTranslate2 conversion may
        # need them after the initial setup.
        if file_path.suffix.lower() == ".whl":
            continue
        try:
            file_path.unlink()
        except OSError:
            pass
    dir_temp = TEMP
    if dir_temp.is_dir():
        for file_path in dir_temp.iterdir():
            if file_path.is_file():
                try:
                    file_path.unlink()
                except OSError:
                    pass


def save_status_info_valid(status_info: dict, *, clean_archives: bool = True) -> None:
    'Write the ready marker only after a complete functional verification.'
    _write_json(READY, {
        "version_application": json.loads((APP_ROOT / "version.json").read_text(encoding="utf-8")).get("version"),
        "version_python": status_info["python"]["version"],
        "mode": status_info["python"].get("mode", ""),
        "date": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "composants": len(status_info["composants"]),
        "ressources_controlees": len(status_info["ressources"]),
        "imports_verifies": bool(status_info.get("imports_verifies")),
        "marqueur_indicatif": True,
    })
    validation_records = _evidence()
    for entry in status_info["ressources"]:
        if entry["etat"] == "disponible" and entry.get("chemin"):
            file_path = APP_ROOT / entry["chemin"]
            try:
                validation_records[file_path.relative_to(APP_ROOT).as_posix()] = {
                    "taille": file_path.stat().st_size,
                    "controle": time.strftime("%Y-%m-%dT%H:%M:%S"),
                }
            except OSError:
                pass
    _write_json(VALIDATION_RECORDS, validation_records)
    if clean_archives:
        clean_archives_installed()


def configure_runtime(mode: str, components: dict[str, dict], status_info_initial: dict,
               cancellation: threading.Event, progress_callback=None, status_callback=None) -> dict:
    'Prepare only missing components and validate the resulting environment.'
    if cancellation.is_set():
        raise Cancelled()
    interpreter = status_info_initial.get("python")

    if mode == "optimise":
        if not interpreter or interpreter.get("mode") == "local":
            raise BootstrapError("Aucun Python hôte compatible pour le mode optimisé.")
    elif not interpreter or interpreter.get("mode") != "local":
        interpreter = install_python_portable(cancellation, progress_callback)

    statuses = check_packages(interpreter, components)
    missing_items = [item_name for item_name, stored_value in statuses.items() if not stored_value.get("ok")]
    for item_name in missing_items:
        log_message("Composant requis : " + item_name + " " + components[item_name]["version"] + ".")
    if progress_callback:
        progress_callback("Vérification des paquets", 0, max(1, len(components)), False)
    total_byte_count = sum(components[item_name]["taille"] for item_name in missing_items)
    already_performed = 0
    if missing_items and progress_callback:
        progress_callback("Préparation des composants manquants", 0, max(1, total_byte_count), False)

    for item_name in missing_items:
        if cancellation.is_set():
            raise Cancelled()
        component = components[item_name]

        def advance(display_name: str, byte_count: int, total: int, reused: bool,
                    base: int = already_performed, global_total: int = total_byte_count) -> None:
            if progress_callback:
                progress_callback(display_name + (" (cache)" if reused else ""),
                            base + byte_count, max(1, global_total), reused)

        def callback(display_name: str, byte_count: int, total: int, reused: bool) -> None:
            advance("Téléchargement — " + display_name, byte_count, total, reused)

        wheel, _ = download(
            component["url"], CACHE / component["fichier"],
            component["taille"], component["sha256"], cancellation, callback,
            component["fichier"],
        )
        already_performed += component["taille"]
        if progress_callback:
            progress_callback("Installation — " + item_name, already_performed, max(1, total_byte_count), False)
        log_message("Installation isolée de " + item_name + " dans env/site-packages.")
        install_wheel(interpreter, wheel, cancellation)

    if progress_callback:
        progress_callback("Vérification finale", total_byte_count, max(1, total_byte_count), False)

    statuses = check_packages(interpreter, components)
    missing_items = [item_name for item_name, stored_value in statuses.items() if not stored_value.get("ok")]
    if missing_items:
        raise BootstrapError("Versions non conformes après installation : " + ", ".join(missing_items))

    if status_callback:
        status_callback({"python": interpreter, "paquets": statuses, "paquets_manquants": []})
    resources = install_resources(status_info_initial, cancellation, progress_callback, status_callback)
    blocking_resources = [r for r in resources if r["bloquant"] and r["etat"] not in ("disponible", "externe", "non requis")]
    if blocking_resources:
        labels = ", ".join(r["libelle"] + " (" + r["detail"] + ")" for r in blocking_resources[:6])
        raise BootstrapError(
            "Composant indispensable non validé ou absent : " + labels + "."
        )

    failures = verify_imports(interpreter)
    if failures:
        raise BootstrapError("Imports de contrôle en échec : " + ", ".join(failures))

    status_info_final = {
        "python": interpreter,
        "composants": components,
        "ressources": resources,
        "paquets": statuses,
        "imports_verifies": True,
        "pret": True,
    }
    save_status_info_valid(status_info_final)
    if status_callback:
        status_callback(status_info_final)
    log_message("Environnement prêt : ouverture automatique de l'interface.")
    return status_info_final


def open_ui(interpreter: dict, after_event_configuration: bool = False, parent_interface: int = 0, handoff: Path | None = None) -> subprocess.Popen:
    environment = environment_with_target()
    environment.pop("SYNCHRO_APRES_CONFIGURATION", None)
    environment.pop("SYNCHRO_PARENT_INTERFACE", None)
    environment.pop("SYNCHRO_RELAIS_FENETRE", None)
    if handoff is not None:
        environment["SYNCHRO_RELAIS_FENETRE"] = str(handoff)
    if after_event_configuration:
        environment["SYNCHRO_APRES_CONFIGURATION"] = "1"
        if parent_interface > 0 and handoff is None:
            environment["SYNCHRO_PARENT_INTERFACE"] = str(parent_interface)
    # Setup may inherit a hidden state from the VBS launcher.
    # Start the final process with its own visible state.
    options = {}
    if os.name == "nt":
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = 1  # SW_SHOWNORMAL
        options["startupinfo"] = startup
    environment["SYNCHRO_CREATION_INTERFACE"] = str(time.perf_counter())
    # Local timing diagnostics only; no personal data or network traffic.
    launcher_ms = os.environ.get("SYNCHRO_LANCEUR_MS", "")
    environment["SYNCHRO_MESURES_AMORCAGE"] = (
        (f"Lanceur avant Python : {launcher_ms} ms ; " if launcher_ms.isdigit() else "")
        + f"Amorçage jusqu’au lancement graphique : {(time.perf_counter() - _START_POS_STARTUP) * 1000:.1f} ms")
    STATUS_INFO.mkdir(parents=True, exist_ok=True)
    environment["PYTHONIOENCODING"] = "utf-8"
    with UI_STARTUP_LOG.open("w", encoding="utf-8") as diagnostics:
        return subprocess.Popen(
            [interpreter["pythonw"], str(SOURCE_DIR / "app_ui.py")],
            cwd=str(APP_ROOT), env=environment,
            stdout=diagnostics, stderr=subprocess.STDOUT, **options,
        )


# ---------------------------------------------------------------------------
# Setup window
# ---------------------------------------------------------------------------

class SetupWindow:
    def __init__(self, status_info: dict, components: dict[str, dict], auto_begin: str | None = None):
        self.status_info = status_info
        self.components = components
        self.file: queue.Queue = queue.Queue()
        self.cancellation = threading.Event()
        self.outcome: str | None = None
        self.handoff_performed = False
        self.failure = ""
        self.auto_begin = auto_begin
        self.mode_selected: str | None = None
        self._progression_previous: tuple[float, int] | None = None

        apply_palette()
        self.root = tk.Tk()
        self.choice_gpu = tk.StringVar(value=(
            "gpu" if status_info.get("gpu", {}).get("compatible") else "cpu"))
        python_status_info = status_info.get("python") or {}
        # Bundled portable Python is not a host installation.
        # Optimized mode requires a system interpreter.
        self.mode_chosen = tk.StringVar(value=auto_begin or (
            "optimise" if python_status_info and python_status_info.get("mode") != "local"
            else "autonome"))
        self.root.title(tr("ui.audio_synchronization_setup"))
        width_px = min(900, max(700, self.root.winfo_screenwidth()-60))
        height_px = min(760, max(520, self.root.winfo_screenheight()-90))
        self.root.geometry(f"{width_px}x{height_px}+{max(0,(self.root.winfo_screenwidth()-width_px)//2)}+{max(0,(self.root.winfo_screenheight()-height_px)//2)}")
        self.root.minsize(min(720,width_px), min(560,height_px))
        self.root.resizable(True, True)
        self.root.configure(bg=COLORS['background'])
        self._styles()
        self._build()
        self._poll_id = self.root.after(80, self._process_queue)
        if auto_begin:
            self.root.after(120, lambda: self.begin(auto_begin))

    def _styles(self) -> None:
        style = styles_shared(self.root)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("Fond.TFrame", background=COLORS['background'])
        style.configure("Blanc.TFrame", background=COLORS['panel'])
        style.configure("Titre.TLabel", background=COLORS['header'],
                        foreground=COLORS['text'], font=FONTS['title'])
        style.configure("SousTitre.TLabel", background=COLORS['header'],
                        foreground=COLORS['muted'], font=FONTS['subtitle'])
        style.configure("Section.TLabel", background=COLORS['panel'],
                        foreground=COLORS['text'], font=FONTS["section"])
        style.configure("Info.TLabel", background=COLORS['panel'],
                        foreground=COLORS['muted'], font=FONTS["info"])
        style.configure("Estimate.TLabel", background=COLORS['background'],
                        foreground=COLORS['muted'], font=FONTS["info"])
        panel = COLORS['panel']
        muted = COLORS['muted']
        style.configure("Setup.TRadiobutton", background=panel,
                        foreground=COLORS['text'], indicatorbackground=panel,
                        indicatorforeground=COLORS['text'], bordercolor=COLORS['border'],
                        focuscolor=COLORS['primary'])
        style.map("Setup.TRadiobutton",
                  background=[("disabled", panel), ("active", panel), ("!disabled", panel)],
                  foreground=[("disabled", muted), ("!disabled", COLORS['text'])],
                  indicatorbackground=[("disabled", panel), ("pressed", panel), ("!disabled", panel)],
                  indicatorforeground=[("disabled", muted), ("!disabled", COLORS['text'])])
        style.configure("TButton", lightcolor=COLORS['secondary_background'], darkcolor=COLORS['secondary_background'])
        style.map("TButton", foreground=[("disabled", muted), ("!disabled", COLORS['text'])],
                  background=[("disabled", COLORS['disabled']), ("active", COLORS['secondary_hover']), ("!disabled", COLORS['secondary_background'])])
        style.configure("Bouton.TButton", font=FONTS['button'],
                        background=COLORS['primary'], foreground="#FFFFFF")
        style.map("Bouton.TButton", background=[("disabled", COLORS['disabled']),
                  ("pressed", COLORS['primary_pressed']), ("active", COLORS['primary_hover']),
                  ("!disabled", COLORS['primary'])], foreground=[("disabled", muted), ("!disabled", "#FFFFFF")])
        style.configure("Horizontal.TProgressbar", background=COLORS['primary'],
                        troughcolor=COLORS['light_blue'], bordercolor=COLORS['border'])

    def _build(self) -> None:
        header = tk.Frame(self.root, bg=COLORS['header'], height=78)
        header.pack(fill="x", side="top")
        header.pack_propagate(False)
        ttk.Label(header, text=tr("ui.environment_setup"),
                  style="Titre.TLabel", font=FONTS['title']).pack(anchor="w", padx=22, pady=(12, 0))
        ttk.Label(header,
                  text=tr("ui.missing_components_will_be_prepared_in_the"),
                  style="SousTitre.TLabel").pack(anchor="w", padx=22, pady=(4, 0))

        body = tk.Frame(self.root, bg=COLORS['background'])
        body.pack(fill="both", expand=True, padx=18, pady=10)

        frame_widget_mode = ttk.LabelFrame(body, text=tr("ui.setup_mode"), style="Section.TLabelframe",
                                    padding=8)
        frame_widget_mode.pack(fill="x", pady=(10, 0))
        frame_widget_accel = ttk.LabelFrame(body, text=tr("ui.acceleration"), style="Section.TLabelframe", padding=8)
        frame_widget_accel.pack(fill="x", pady=(10, 0))
        self.radio_gpu = ttk.Radiobutton(frame_widget_accel, text=tr("ui.compatible_nvidia_gpu"), variable=self.choice_gpu,
                        value="gpu", style="Setup.TRadiobutton", command=self._update_acceleration)
        self.radio_gpu.pack(side="left")
        self.radio_cpu = ttk.Radiobutton(frame_widget_accel, text=tr("CPU"), variable=self.choice_gpu,
                        value="cpu", style="Setup.TRadiobutton", command=self._update_acceleration)
        self.radio_cpu.pack(side="left", padx=(12, 0))
        gpu = self.status_info.get("gpu_detecte", self.status_info.get("gpu")) or {}
        if not gpu.get("compatible"):
            self.radio_gpu.configure(state="disabled")
        ttk.Label(frame_widget_accel, style="Info.TLabel",
                  text=tr(("Détecté : " + gpu.get("nom", "aucun")) if gpu.get("compatible")
                  else "Aucun GPU NVIDIA compatible détecté")).pack(side="left", padx=(12, 0))

        self.option_optimized = ttk.Radiobutton(
            frame_widget_mode, text=tr("ui.optimized_recommended_reuse_a_compatible_host_python"),
            variable=self.mode_chosen, value="optimise", style="Setup.TRadiobutton")
        self.option_optimized.pack(anchor="w")
        self.option_standalone = ttk.Radiobutton(
            frame_widget_mode, text=tr("ui.standalone_portable_python_3_12_9_in"),
            variable=self.mode_chosen, value="autonome", style="Setup.TRadiobutton")
        self.option_standalone.pack(anchor="w", pady=(4, 0))
        python_status_info = self.status_info.get("python") or {}
        if not python_status_info or python_status_info.get("mode") == "local":
            self.option_optimized.configure(state="disabled")
        self.mode_label = ttk.Label(frame_widget_mode, style="Info.TLabel",
                                    text=tr(self._text_mode()))
        self.mode_label.pack(anchor="w", pady=(6, 0))

        frame_widget_items_list = ttk.LabelFrame(body, text=tr("ui.required_components"), style="Section.TLabelframe",
                                     padding=6)
        column_names = ("composant", "etat", "detail")
        self.tree = ttk.Treeview(frame_widget_items_list, columns=column_names, show="headings", height=6)
        self.tree.heading("composant", text=tr("ui.component"))
        self.tree.heading("etat", text=tr("ui.status"))
        self.tree.heading("detail", text=tr("ui.details"))
        self.tree.column("composant", width=270, minwidth=210, anchor="w")
        self.tree.column("etat", width=120, minwidth=100, anchor="w")
        self.tree.column("detail", width=450, minwidth=370, anchor="w")
        self.tree.grid(row=0, column=0, sticky="nsew")
        vertical_scroll = ttk.Scrollbar(frame_widget_items_list, orient="vertical", command=self.tree.yview)
        vertical_scroll.grid(row=0, column=1, sticky="ns")
        horizontal_scroll = ttk.Scrollbar(frame_widget_items_list, orient="horizontal", command=self.tree.xview)
        horizontal_scroll.grid(row=1, column=0, sticky="ew")
        self.tree.configure(yscrollcommand=vertical_scroll.set, xscrollcommand=horizontal_scroll.set)
        frame_widget_items_list.columnconfigure(0, weight=1)
        frame_widget_items_list.rowconfigure(0, weight=1)
        self.tree.tag_configure("ok", foreground=COLORS['success'])
        self.tree.tag_configure("manquant", foreground=COLORS['warning'])
        self.tree.tag_configure("invalide", foreground=COLORS['error'])
        self.tree.tag_configure("autorise", foreground=COLORS['muted'])

        self.resources_by_iid: dict[str, dict] = {}
        self._populate_tree()

        def select_mode():
            self.mode_label.configure(text=tr(self._text_mode()))
            self.estimation.configure(text=tr(self._text_estimation()))
        self.option_optimized.configure(command=select_mode)
        self.option_standalone.configure(command=select_mode)

        frame_widget_file_paths = tk.Frame(body, bg=COLORS['background'])
        self.button_widget_browse = ttk.Button(frame_widget_file_paths, text=tr("ui.browse_2"), command=self._browse)
        self.button_widget_browse.pack(side="left")
        ttk.Button(frame_widget_file_paths, text=tr("ui.python_details"), command=self._detail_packages).pack(side="left", padx=(6,0))
        self.estimation = ttk.Label(frame_widget_file_paths, style="Estimate.TLabel",
                                    text=tr(self._text_estimation()))
        self.estimation.pack(side="left", padx=(12, 0))

        frame_widget_tracking = ttk.LabelFrame(body, text=tr("ui.progress"), style="Section.TLabelframe", padding=8)
        self.in_progress = ttk.Label(frame_widget_tracking, text=tr("ui.current_component_none"),
                                  style="Section.TLabel")
        self.in_progress.pack(anchor="w")
        self.progress_callback = ttk.Progressbar(frame_widget_tracking, mode="determinate", maximum=100)
        self.progress_callback.pack(fill="x", pady=(8, 4))
        self.amount = ttk.Label(frame_widget_tracking, text=tr("ui.downloaded_0_bytes"),
                                  style="Info.TLabel")
        self.amount.pack(anchor="w")
        self.error_messages = scrolledtext.ScrolledText(
            frame_widget_tracking, height=2, bg=COLORS['log_background'],
            fg=COLORS['muted'], font=("Consolas", 9), relief="flat")
        self.error_messages.pack(fill="x", pady=(8, 0))
        self.error_messages.configure(state="disabled")

        bottom_edge = tk.Frame(body, bg=COLORS['background'])
        bottom_edge.pack(side="bottom", fill="x", pady=(8, 0))
        self.configure_button = ttk.Button(bottom_edge, text=tr("ui.configure"), style="Bouton.TButton",
                                            command=self.begin)
        self.configure_button.pack(side="right")
        ttk.Button(bottom_edge, text=tr("ui.cancel"), command=self.cancel).pack(side="right", padx=(0, 8))
        frame_widget_tracking.pack(side="bottom", fill="x", pady=(6,0))
        frame_widget_file_paths.pack(side="bottom", fill="x", pady=(6,0))
        frame_widget_items_list.pack(fill="both", expand=True, pady=(8,0))

        self.root.protocol("WM_DELETE_WINDOW", self.cancel)

    def _populate_tree(self) -> None:
        'Rebuild the resource list after manually choosing a path.'
        previous_selection = self.tree.selection()
        selected = self.resources_by_iid.get(previous_selection[0], {}).get("id") if previous_selection else None
        previous_view = self.tree.yview()[0]
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        self.resources_by_iid.clear()

        def append_entry(display_name, status_info, detail, resource=None):
            tag = {"disponible": "ok", "autorisé": "autorise", "externe": "ok",
                   "non requis": "autorise", "différé": "autorise",
                   "manquant": "manquant", "invalide": "invalide"}.get(status_info, "manquant")
            iid = self.tree.insert("", "end", values=(tr(display_name), tr(status_info), tr(detail)), tags=(tag,))
            if resource:
                self.resources_by_iid[iid] = resource

        if self.status_info.get("python"):
            python = self.status_info["python"]
            append_entry("Python " + python["version"] + " (" + python["mode"] + ")",
                    "disponible", "Tkinter " + python["tcltk"] + ", pip disponible")
        else:
            append_entry("Python 3.12.9 portable", "manquant", "aucun hôte compatible détecté")
        packages = self.status_info.get("paquets", {})
        total = len(self.components)
        present_count = sum(bool(packages.get(item_name, {}).get("ok")) for item_name in self.components)
        append_entry("Bibliothèques Python", "disponible" if present_count == total else "manquant",
                f"{present_count}/{total} disponibles")
        for resource in self.status_info.get("ressources", []):
            if resource["id"].startswith("source-") and resource["etat"] == "disponible":
                continue
            append_entry(resource["libelle"], resource["etat"], resource["detail"], resource)
        # Size the detail column to its actual text, so the horizontal
        # scrollbar can expose complete diagnostics rather than clipped cells.
        font = tkfont.Font(root=self.root, font=FONTS["label"])
        detail_width = max([450] + [font.measure(str(self.tree.set(iid, "detail"))) + 24
                                   for iid in self.tree.get_children()])
        self.tree.column("detail", width=detail_width, minwidth=detail_width)
        self.tree.yview_moveto(previous_view)
        for iid, resource in self.resources_by_iid.items():
            if selected and resource["id"] == selected:
                self.tree.selection_set(iid)
                break

    def _detail_packages(self) -> None:
        dialog_window = tk.Toplevel(self.root)
        dialog_window.title(tr("ui.isolated_python_libraries"))
        dialog_window.transient(self.root)
        dialog_window.grab_set()
        frame_widget = ttk.Frame(dialog_window, padding=12)
        frame_widget.pack(fill="both", expand=True)
        tree = ttk.Treeview(frame_widget, columns=("nom", "version", "etat"), show="headings", height=13)
        for col, title_text, width_px in (("nom","Bibliothèque",220),("version","Version attendue",130),("etat","État",130)):
            tree.heading(col,text=tr(title_text))
            tree.column(col,width=width_px,anchor="w")
        statuses = self.status_info.get("paquets", {})
        for item_name, component in self.components.items():
            tree.insert("","end",values=(item_name,component.get("version","—"),tr("Disponible" if statuses.get(item_name,{}).get("ok") else "À installer")))
        progress_bar = ttk.Scrollbar(frame_widget,orient="vertical",command=tree.yview)
        tree.configure(yscrollcommand=progress_bar.set)
        progress_bar.pack(side="right",fill="y")
        tree.pack(fill="both",expand=True)
        ttk.Button(frame_widget,text=tr("ui.close"),command=dialog_window.destroy).pack(anchor="e",pady=(8,0))

    def _update_acceleration(self) -> None:
        gpu = dict(self.status_info.get("gpu_detecte", self.status_info.get("gpu")) or {})
        gpu["compatible"] = bool(gpu.get("compatible") and self.choice_gpu.get() == "gpu")
        self.status_info["gpu"] = gpu
        self.status_info["ressources"] = check_resources(gpu)
        self.status_info["ressources_manquantes"] = [r for r in self.status_info["ressources"] if r["bloquant"] and r["etat"] not in ("disponible", "externe", "non requis")]
        self._populate_tree()
        self.estimation.configure(text=tr(self._text_estimation()))

    def _text_mode(self) -> str:
        if self.mode_chosen.get() == "optimise":
            python = self.status_info.get("python") or {}
            return ("Python hôte " + str(python.get("version", "3.12")) +
                    " réutilisé ; bibliothèques isolées dans env/site-packages.")
        return "Python portable dans python/ ; bibliothèques isolées dans env/site-packages."

    def _text_estimation(self) -> str:
        byte_count = 0
        for item_name in self.status_info.get("paquets_manquants", []):
            component = self.components.get(item_name, {})
            byte_count += int(component.get("taille", 0))
        python = self.status_info.get("python") or {}
        if not python or (self.mode_chosen.get() == "autonome" and python.get("mode") != "local"):
            byte_count += 41_934_980
        seen = set()
        for resource in self.status_info.get("ressources_manquantes", []):
            identifier = resource["id"]
            if identifier in ("ffmpeg", "ffprobe"):
                identifier = "binaire-ffmpeg"
            if identifier == "cuda":
                identifier = "cuda-cublas-12-4-5"
            if identifier in seen:
                continue
            seen.add(identifier)
            manifest = components_resources().get(identifier)
            if manifest:
                byte_count += int(manifest.get("taille_telechargement", 0))
            elif identifier == "whisper":
                byte_count += sum(int(v) for v in data_whisper().get("tailles_octets", {}).values())
        return "Taille estimée des téléchargements : " + readable_size(byte_count)

    def _browse(self) -> None:
        choice = self.tree.selection()
        if not choice:
            messagebox.showinfo("Configuration", "Sélectionnez une ressource dans la liste.",
                                parent=self.root)
            return
        resource = self.resources_by_iid.get(str(choice[0]))
        if not resource:
            messagebox.showinfo("Configuration",
                                "Cette entrée ne correspond pas à une ressource parcourable.",
                                parent=self.root)
            return
        identifier = resource["id"]
        if identifier not in ("whisper", "cuda", "ffmpeg", "ffprobe"):
            messagebox.showinfo("Configuration", "Cette entrée ne peut pas être remplacée manuellement.", parent=self.root)
            return
        if self.configure_button.instate(["disabled"]):
            return
        # Windows file pickers may remember the preview directory.
        # Start instead at the selected resource or application directory.
        path_current = APP_ROOT / resource["chemin"] if resource.get("chemin") else None
        if path_current is not None and path_current.is_file():
            path_current = path_current.parent
        if path_current is None or not path_current.is_dir():
            path_current = RESOURCE_DIR / (identifier if identifier in ("whisper", "cuda") else "bin")
        if not path_current.is_dir():
            path_current = RESOURCE_DIR
        if not path_current.is_dir():
            path_current = APP_ROOT
        if identifier in ("whisper", "cuda"):
            directory_path = filedialog.askdirectory(parent=self.root,
                                              initialdir=str(path_current), mustexist=True,
                                              title=tr("ui.existing_resource_folder"))
            if not directory_path:
                return
            file_path = Path(directory_path)
        else:
            source_file = filedialog.askopenfilename(
                parent=self.root, title=tr("ui.existing_binary_location"),
                initialdir=str(path_current), filetypes=((tr("ui.executable"), "*.exe"), (tr("ui.all"), "*.*")))
            if not source_file:
                return
            file_path = Path(source_file)

        # Use the exact same criteria as the resource checks.
        # Never mark an incomplete directory as a valid external resource.
        issue = ""
        if identifier == "whisper":
            missing = [item_name for item_name in FILES_WHISPER if not (file_path / item_name).is_file()]
            if missing:
                issue = "Fichiers Whisper absents : " + ", ".join(missing[:3])
            else:
                expected = int(data_whisper().get("tailles_octets", {}).get("model.bin", 0))
                actual = (file_path / "model.bin").stat().st_size
                if expected and actual != expected:
                    issue = "model.bin : taille " + str(actual) + " au lieu de " + str(expected)
        elif identifier == "cuda":
            missing = [item_name for item_name in DLL_CUDA if not (file_path / item_name).is_file()]
            if missing:
                issue = "DLL absentes : " + ", ".join(missing)
        elif file_path.name not in ("ffmpeg.exe", "ffprobe.exe"):
            issue = "Sélectionnez ffmpeg.exe ou ffprobe.exe."
        elif architecture_pe(file_path) != "AMD64":
            issue = "Architecture du binaire incompatible (AMD64 requis)."
        else:
            missing = [item_name for item_name in DLL_FFPROBE if not (file_path.parent / item_name).is_file()]
            if missing:
                issue = "DLL absentes à côté du binaire : " + ", ".join(missing[:3])

        if issue:
            messagebox.showerror("Configuration", issue, parent=self.root)
            return
        save_path(identifier, file_path)
        self.status_info = inspect_runtime(self.status_info.get("python"), self.components)
        self._update_acceleration()

    def _file(self, ui_event: str, *args) -> None:
        self.file.put((ui_event, args))

    def _process_queue(self) -> None:
        self._poll_id = None
        while True:
            try:
                ui_event, arguments = self.file.get_nowait()
            except queue.Empty:
                break
            if ui_event == "progression":
                display_name, byte_count, total, reused = arguments
                self.in_progress.configure(text=tr("Composant en cours : " + display_name))
                percentage = 100.0 * byte_count / max(1, total)
                self.progress_callback["value"] = min(100.0, percentage)
                now = time.monotonic()
                speed = ""
                if not reused and self._progression_previous:
                    prior_t, prior_o = self._progression_previous
                    delta = now - prior_t
                    if delta >= 0.5 and byte_count > prior_o:
                        speed = f" — {tr(readable_size(int((byte_count - prior_o) / delta)))}/s"
                if not reused:
                    self._progression_previous = (now, byte_count)
                self.amount.configure(
                    text=tr("ui.data_0", tr(readable_size(byte_count)) + " / " + tr(readable_size(total))
                    + speed + (" — " + tr("ui.cache_reused") if reused else "")))
            elif ui_event == "status":
                self.status_info.update(arguments[0])
                self.status_info["ressources_manquantes"] = [
                    r for r in self.status_info.get("ressources", [])
                    if r["bloquant"] and r["etat"] not in ("disponible", "externe", "non requis")]
                self._populate_tree()
                self.mode_label.configure(text=tr(self._text_mode()))
                self.estimation.configure(text=tr(self._text_estimation()))
            elif ui_event == "erreur":
                self.error_messages.configure(state="normal")
                self.error_messages.insert("end", tr(_sanitized(arguments[0])) + "\n")
                self.error_messages.see("end")
                self.error_messages.configure(state="disabled")
                self.configure_button.configure(state="normal")
                self.button_widget_browse.configure(state="normal")
                self.radio_cpu.configure(state="normal")
                if (self.status_info.get("gpu_detecte", self.status_info.get("gpu")) or {}).get("compatible"):
                    self.radio_gpu.configure(state="normal")
                self.option_standalone.configure(state="normal")
                python_info = self.status_info.get("python") or {}
                host_available = bool(python_info and python_info.get("mode") != "local")
                self.option_optimized.configure(state="normal" if host_available else "disabled")
            elif ui_event == "succes":
                self.outcome = "ok"
                self.progress_callback["value"] = 100
                self.in_progress.configure(text=tr("ui.setup_complete_opening_interface"))
                self.root.after(50, self._open_in_interface_visible)
                return
            elif ui_event == "annule":
                self.outcome = "annule"
                self._close_window()
                return
        self._poll_id = self.root.after(80, self._process_queue)

    def _open_in_interface_visible(self) -> None:
        'Transfer foreground focus before closing the active window.'
        handoff = STATUS_INFO / ("handoff-" + uuid.uuid4().hex + ".json")
        try:
            interpreter = choose_interpreter(force_local=self.mode_selected == "autonome")
            if not interpreter:
                raise BootstrapError("Interpréteur final introuvable.")
            process_handle = open_ui(interpreter, after_event_configuration=True, handoff=handoff)
        except (OSError, BootstrapError) as exc:
            log_message("Relais interface : " + str(exc))
            messagebox.showerror("Ouverture de l’interface", str(exc), parent=self.root)
            self.outcome = "erreur"
            self._close_window()
            return
        self.handoff_performed = True
        user = None
        hwnd_bootstrap = 0
        if os.name == "nt":
            try:
                from ctypes import wintypes
                user = ctypes.windll.user32
                user.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
                user.GetAncestor.restype = wintypes.HWND
                user.GetForegroundWindow.argtypes = ()
                user.GetForegroundWindow.restype = wintypes.HWND
                user.AllowSetForegroundWindow.argtypes = (wintypes.DWORD,)
                user.AllowSetForegroundWindow.restype = wintypes.BOOL
                user.SetForegroundWindow.argtypes = (wintypes.HWND,)
                user.SetForegroundWindow.restype = wintypes.BOOL
                user.IsIconic.argtypes = (wintypes.HWND,)
                user.IsWindowVisible.argtypes = (wintypes.HWND,)
                user.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
                hwnd_bootstrap = user.GetAncestor(self.root.winfo_id(), 2)
                allowed = bool(user.AllowSetForegroundWindow(process_handle.pid))
                log_message(f"Relais interface : autorisation premier plan={allowed}.")
            except (OSError, AttributeError, ctypes.ArgumentError) as exc:
                log_message(f"Relais interface : API Windows indisponible : {exc}.")
                user = None
        start_pos = time.monotonic()

        def finish():
            handoff.unlink(missing_ok=True)
            self._close_window()

        def wait_for():
            if process_handle.poll() is not None:
                self.outcome = "erreur"
                log_message(f"Relais interface : processus terminé, code {process_handle.returncode}.")
                messagebox.showerror("Ouverture de l’interface", "La nouvelle interface s’est arrêtée avant son affichage.\n\n" + str(UI_STARTUP_LOG), parent=self.root)
                finish()
                return
            if handoff.is_file():
                try:
                    info = json.loads(handoff.read_text(encoding="utf-8"))
                    if info.get("pid") != process_handle.pid:
                        raise ValueError("PID inattendu")
                    hwnd = int(info.get("hwnd", 0))
                    if user is not None and hwnd:
                        if user.IsIconic(hwnd):
                            user.ShowWindow(hwnd, 9)  # SW_RESTORE
                        elif not user.IsWindowVisible(hwnd):
                            user.ShowWindow(hwnd, 5)
                        # The setup window stays active until handoff.
                        # Do not take focus from other applications.
                        foreground_window = user.GetForegroundWindow()
                        transfer = None
                        if foreground_window == hwnd_bootstrap:
                            # Renew foreground permission at the moment of handoff.
                            # The user may have interacted while startup was running.
                            user.AllowSetForegroundWindow(process_handle.pid)
                            transfer = bool(user.SetForegroundWindow(hwnd))
                        log_message(f"Relais interface : bootstrap_actif={foreground_window == hwnd_bootstrap}, transfert={transfer}, visible={bool(user.IsWindowVisible(hwnd))}, iconifie={bool(user.IsIconic(hwnd))}, premier_plan={user.GetForegroundWindow() == hwnd}.")
                    else:
                        log_message("Relais interface : fenêtre graphique prête.")
                except (OSError, ValueError, TypeError, AttributeError, ctypes.ArgumentError) as exc:
                    log_message(f"Relais interface : diagnostic indisponible : {exc}.")
                finish()
                return
            if time.monotonic() - start_pos > 30:
                log_message("Relais interface : délai de confirmation dépassé ; processus laissé actif.")
                finish()
                return
            self.root.after(100, wait_for)

        self.root.after(100, wait_for)

    def _run_worker(self, mode: str, acceleration: str) -> None:
        try:
            progress_callback = lambda display_name, byte_count, total, reused: self._file(
                "progression", display_name, byte_count, total, reused)
            configure_runtime(mode, self.components, dict(self.status_info), self.cancellation,
                              progress_callback, lambda status: self._file("status", status))
            # Save preferences only after successful setup.
            # Cancellation must not persist partial settings.
            save_acceleration(acceleration)
            self._file("succes")
        except Cancelled:
            self._file("annule")
        except Exception as exc:
            # Re-enable the UI on unexpected errors as well.
            log_message("Erreur : " + str(exc))
            self._file("erreur", str(exc) or type(exc).__name__)

    def begin(self, forced_mode: str | None = None) -> None:
        if self.configure_button.instate(["disabled"]) or self.outcome:
            return
        mode = forced_mode or self.mode_chosen.get()
        python_status_info = self.status_info.get("python") or {}
        if mode == "optimise" and (not python_status_info or python_status_info.get("mode") == "local"):
            messagebox.showwarning("Configuration",
                                   "Aucun Python hôte compatible : le mode autonome est requis.",
                                   parent=self.root)
            return
        self.mode_selected = mode
        self._update_acceleration()
        self.button_widget_browse.configure(state="disabled")
        self.configure_button.configure(state="disabled")
        self.option_optimized.configure(state="disabled")
        self.option_standalone.configure(state="disabled")
        self.radio_gpu.configure(state="disabled")
        self.radio_cpu.configure(state="disabled")
        log_message("Mode demandé : " + mode + ".")
        thread = threading.Thread(
            target=self._run_worker,
            args=(mode, self.choice_gpu.get()),
            daemon=True,
        )
        thread.start()

    def cancel(self) -> None:
        if self.outcome:
            return
        if self.configure_button.instate(["disabled"]):
            self.cancellation.set()
            self.in_progress.configure(text=tr("ui.cancellation_requested"))
            return
        self.outcome = "annule"
        self._close_window()

    def _close_window(self) -> None:
        if self._poll_id is not None:
            self.root.after_cancel(self._poll_id)
            self._poll_id = None
        self.root.destroy()

    def loop(self) -> str | None:
        self.root.mainloop()
        return self.outcome


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    argument_parser = argparse.ArgumentParser(description="Configure and launch the application runtime.")
    argument_parser.add_argument("--verify", "--verifier", dest='verify_resource', action="store_true",
                           help="read-only check without a window or writes")
    argument_parser.add_argument("--mode", type=lambda value: {"optimized": "optimise", "standalone": "autonome"}.get(value, value),
                           choices=("optimise", "autonome"), metavar="{optimized,standalone}",
                           help="force a mode for automated testing")
    argument_parser.add_argument("--non-interactive", "--non-interactif", dest='non_interactive', action="store_true",
                           help="apply mode without a window (tests only)")
    argument_parser.add_argument("--measure", "--mesurer", dest='measure_mode', action="store_true",
                           help="show startup check timings")
    argument_parser.add_argument("--verify-imports", "--verifier-imports", dest='verify_imports', action="store_true",
                           help="force actual imports of heavy libraries (diagnostic)")
    argument_parser.add_argument("--configure", "--configurer", dest='configure_runtime', action="store_true", help="open setup even when ready")
    argument_parser.add_argument("--quick-timing", "--mesurer-rapide", dest='quick_timing', action="store_true", help="measure normal startup without opening the UI or writing")
    argument_parser.add_argument("--hote-memorise", dest='remembered_host', action="store_true", help=argparse.SUPPRESS)
    argument_parser.add_argument("--parent-interface", type=int, default=0, help=argparse.SUPPRESS)
    arguments = argument_parser.parse_args(argv)
    if arguments.quick_timing:
        arguments.measure_mode = True
    fast = arguments.quick_timing or not (arguments.verify_resource or arguments.measure_mode or arguments.configure_runtime
                                             or arguments.non_interactive or arguments.mode or arguments.verify_imports)

    try:
        if not (arguments.verify_resource or arguments.measure_mode):
            with timed("dossiers_locaux"):
                for directory_path in (STATUS_INFO, CACHE, TEMP):
                    directory_path.mkdir(parents=True, exist_ok=True)
        with timed("manifests"):
            components = load_dependencies()
        with timed("python_interprete"):
            interpreter = choose_interpreter()
        if arguments.remembered_host and not interpreter:
            # Tell the VBS launcher to rediscover available interpreters.
            return 5
        with timed("etat_complet"):
            status_info = inspect_runtime(interpreter, components, arguments.verify_imports, startup_fast=fast)
    except BootstrapError as exc:
        message = str(exc)
        log_message("Erreur manifeste : " + message)
        if arguments.verify_resource:
            print(json.dumps({"pret": False, "erreur": message}, ensure_ascii=False))
            return 1
        messagebox.showerror("Synchronisation audio — amorçage", message)
        return 2

    if arguments.verify_resource or arguments.measure_mode:
        report = {
            "pret": status_info["pret"],
            "python": interpreter,
            "paquets_manquants": status_info["paquets_manquants"],
            "ressources_manquantes": status_info["ressources_manquantes"],
            "langues_auto": status_info["langues_auto"],
        }
        if arguments.measure_mode:
            report["mesures_ms"] = {item_name: round(stored_value, 2)
                                     for item_name, stored_value in MEASUREMENTS_STARTUP}
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if status_info["pret"] else 1

    if status_info["pret"] and not arguments.configure_runtime:
        status_info_final = {"python": interpreter, "composants": components,
                      "ressources": status_info["ressources"], "paquets": status_info["paquets"],
                      "imports_verifies": status_info["imports_verifies"], "pret": True}
        with timed("enregistrement_etat"):
            save_status_info_valid(status_info_final, clean_archives=False)
        with timed("ouverture_interface"):
            open_ui(interpreter)
        if MEASUREMENTS_STARTUP:
            detail = ", ".join(f"{item_name}={stored_value:.1f} ms" for item_name, stored_value in MEASUREMENTS_STARTUP)
            log_message("Vérifications au démarrage : " + detail + ".")
        log_message("État valide — ouverture directe de l'interface.")
        return 0

    if READY.is_file() and not status_info["pret"]:
        READY.unlink()
        log_message("Marqueur écarté : le contrôle réel a détecté un composant manquant.")

    mode = arguments.mode or ("optimise" if interpreter else "autonome")
    if arguments.non_interactive:
        try:
            configure_runtime(mode, components, status_info, threading.Event())
        except Cancelled:
            return 3
        except (BootstrapError, OSError) as exc:
            log_message("Erreur : " + str(exc))
            print("Erreur de configuration : " + str(exc))
            return 2
        open_ui(choose_interpreter(force_local=(mode == "autonome")),
                          after_event_configuration=True, parent_interface=arguments.parent_interface)
        return 0

    dialog_window = SetupWindow(status_info, components, arguments.mode)
    outcome = dialog_window.loop()
    if outcome == "annule":
        log_message("Configuration annulée par l'utilisateur.")
        return 3
    if outcome != "ok":
        return 2
    if dialog_window.handoff_performed:
        return 0
    interpreter_final = choose_interpreter(
        force_local=((dialog_window.mode_selected or mode) == "autonome"))
    open_ui(interpreter_final, after_event_configuration=True,
                      parent_interface=arguments.parent_interface)
    return 0


if __name__ == "__main__":
    sys.exit(main())
