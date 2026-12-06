"""Locate installed media tools and models without downloads."""
from __future__ import annotations

from manifest_schema import read_manifest
import os
import shutil
from pathlib import Path

from language_policy import PIVOT_LANGUAGE, LEGACY_ROOT_MODEL_LANGUAGE, is_translation_language, normalize_language_code
from safe_files import read_paths

ROOTS_SEARCH = [
    Path.home() / ".cache" / "huggingface" / "hub",
    Path(os.environ.get("HF_HOME", str(Path.home() / ".cache" / "huggingface"))) / "hub",
]


# Prefer resources bundled with the standalone application
# over those installed elsewhere on the machine.
from runtime_paths import APP_ROOT as APP_ROOT_PATH, RESOURCE_DIR, PATHS_FILE, TRANSLATION_DIR


def _file_paths_saved() -> dict:
    'Read resource paths selected manually by the user.'
    return read_paths(PATHS_FILE)


def _deduplicate(file_paths: list[Path]) -> list[Path]:
    seen: set[str] = set()
    outcome = []
    for file_path in file_paths:
        lookup_key = str(file_path).lower()
        if lookup_key not in seen:
            seen.add(lookup_key)
            outcome.append(file_path)
    return outcome


def is_valid_whisper_model(file_path: Path | str | None) -> bool:
    'Validate a local resource quickly without downloads or expensive hashing.'
    if not file_path:
        return False
    try:
        directory_path = Path(file_path)
        names = ("config.json", "model.bin", "preprocessor_config.json",
                "tokenizer.json", "vocabulary.json")
        return all((directory_path / item_name).is_file() and (directory_path / item_name).stat().st_size > 0
                   for item_name in names)
    except (OSError, ValueError, TypeError):
        return False


def find_whisper_model() -> Path | None:
    'Find the Whisper model validated by setup, ignoring stale paths.'
    local = RESOURCE_DIR / "whisper"
    manual = _file_paths_saved().get("whisper")
    # Use the same priority order and size criteria as setup.
    try:
        catalog = read_manifest(APP_ROOT_PATH / "bootstrap" / "manifests" /
                                "TRANSLATION_MODELS.json")
        byte_size = next(m for m in catalog["modeles_whisper"]
                      if m["id"] == "whisper-large-v3-turbo-ct2")["tailles_octets"]["model.bin"]
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        byte_size = None

    def compatible(directory_path):
        try:
            return is_valid_whisper_model(directory_path) and (not byte_size or
                    (directory_path / "model.bin").stat().st_size == int(byte_size))
        except (OSError, ValueError):
            return False

    for directory_path in [local] + ([Path(manual)] if manual else []):
        if compatible(directory_path):
            return directory_path
    for root in _deduplicate(list(reversed(ROOTS_SEARCH))):
        try:
            for directory_path in sorted(root.glob("models--*faster-whisper*/snapshots/*")):
                if compatible(directory_path):
                    return directory_path
        except OSError:
            continue
    return None


def find_cuda_dll() -> Path | None:
    'Find cublas64_12.dll, required by CTranslate2 on Windows.'
    local = RESOURCE_DIR / "cuda"
    if (local / "cublas64_12.dll").is_file():
        return local
    manual = _file_paths_saved().get("cuda")
    if manual and (Path(manual) / "cublas64_12.dll").is_file():
        return Path(manual)
    for root in _deduplicate(ROOTS_SEARCH):
        if not root.exists():
            continue
        for pattern in ["**/_internal/torch/lib/cublas64_12.dll", "**/torch/lib/cublas64_12.dll"]:
            try:
                for p in root.glob(pattern):
                    return p.parent
            except OSError:
                pass
    return None


def find_binary(item_name: str) -> str:
    'Prefer the bundled FFmpeg or FFprobe, with PATH as a fallback.'
    local = RESOURCE_DIR / "bin" / (item_name + (".exe" if os.name == "nt" else ""))
    if local.is_file():
        return str(local)
    manual = _file_paths_saved().get(item_name)
    if manual and Path(manual).is_file():
        return str(Path(manual))
    return item_name


def find_vlc() -> Path | None:
    'Find an installed VLC instance without downloading it.'
    candidate_windows: list[Path] = []
    if os.name == "nt":
        try:
            import winreg
            for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    with winreg.OpenKey(root, r"SOFTWARE\VideoLAN\VLC") as lookup_key:
                        directory_path = str(winreg.QueryValueEx(lookup_key, "InstallDir")[0])
                    if directory_path:
                        candidate_windows.append(Path(directory_path) / "vlc.exe")
                except OSError:
                    pass
        except ImportError:
            pass
        local_app_data = os.environ.get("LOCALAPPDATA", "")
        if local_app_data:
            candidate_windows.append(Path(local_app_data) / "Programs" / "VideoLAN" / "VLC" / "vlc.exe")
        candidate_windows += [
            Path(r"C:\Program Files\VideoLAN\VLC\vlc.exe"),
            Path(r"C:\Program Files (x86)\VideoLAN\VLC\vlc.exe"),
        ]
    exe = "vlc.exe" if os.name == "nt" else "vlc"
    located = shutil.which(exe)
    if located:
        candidate_windows.append(Path(located))
    for candidate_item in _deduplicate(candidate_windows):
        try:
            if candidate_item.is_file():
                return candidate_item
        except OSError:
            continue
    return None


def find_translation_model(language_code: str | None = None) -> Path | None:
    'Find an installed CTranslate2 model for the selected language to English.'
    code = normalize_language_code(language_code)
    if not is_translation_language(code):
        return None
    directory_list = [TRANSLATION_DIR / f"{code}_{PIVOT_LANGUAGE}"]
    if code == LEGACY_ROOT_MODEL_LANGUAGE:
        directory_list.append(TRANSLATION_DIR)
    try:
        from model_manager import is_valid_model as _valid
    except Exception:
        def _valid(directory_path: Path) -> bool:
            return (
                directory_path.is_dir()
                and (directory_path / "config.json").is_file()
                and (directory_path / "model.bin").is_file()
                and any((directory_path / item_name).is_file() for item_name in (
                    "vocab.json", "shared_vocabulary.json",
                    "source_vocabulary.json", "target_vocabulary.json"))
            )
    for directory_path in directory_list:
        if _valid(directory_path):
            return directory_path
    # Use a manually selected model read-only:
    # never modify or remove it.
    try:
        file_paths = _file_paths_saved()
        external = file_paths.get("modeles", {}).get(code)
        if external:
            directory_path = Path(external)
            if _valid(directory_path):
                return directory_path
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return None
