"""Resolve application paths independently of the current working directory.

Existing installations keep their runtime files in place. New installations
use English directory and file names. No migration copies or deletes data.
"""
from pathlib import Path

SOURCE_DIR = Path(__file__).resolve().parent
APP_ROOT = SOURCE_DIR.parent
BOOTSTRAP = APP_ROOT / "bootstrap"
LOCALE_DIR = SOURCE_DIR / "locales"


def compatible_directory(parent: Path, english: str, legacy: str) -> Path:
    """Prefer the legacy directory if present, including mixed upgrades."""
    old = parent / legacy
    return old if old.is_dir() else parent / english


RESOURCE_DIR = compatible_directory(APP_ROOT, "resources", "ressources")
STATE_DIR = compatible_directory(BOOTSTRAP, "state", "etat")
TRANSLATION_DIR = compatible_directory(RESOURCE_DIR, "ct2_models", "traduction_ct2")
LEGACY_STATE = STATE_DIR.name == "etat"


def compatible_file(parent: Path, english: str, legacy: str) -> Path:
    """Keep existing files; otherwise follow the selected runtime layout."""
    old = parent / legacy
    new = parent / english
    if old.is_file():
        return old
    if new.is_file():
        return new
    return old if LEGACY_STATE else new


READY_FILE = compatible_file(APP_ROOT, "ready.json", "pret.json")
INTERFACE_SETTINGS = compatible_file(APP_ROOT, "interface_settings.json", "parametres_interface.json")
HOST_PYTHON_FILE = compatible_file(STATE_DIR, "host_python.txt", "python_hote.txt")
LANGUAGE_FILE = compatible_file(STATE_DIR, "interface_language.txt", "langue_interface.txt")
PATHS_FILE = compatible_file(STATE_DIR, "paths.json", "chemins.json")
WINDOW_FILE = compatible_file(STATE_DIR, "window.json", "fenetre.json")
SETUP_LOG = compatible_file(STATE_DIR, "setup.log", "journal.txt")
EVIDENCE_FILE = compatible_file(STATE_DIR, "validation_records.json", "preuves.json")
DOWNLOAD_HASHES = compatible_file(STATE_DIR, "download_hashes.json", "hashes_telechargements.json")
ARCHIVE_HASHES = compatible_file(STATE_DIR, "archive_hashes.json", "hashes_archives.json")
STARTUP_ERROR = compatible_file(APP_ROOT, "startup_error.txt", "erreur_demarrage.txt")
STARTUP_DIAGNOSTICS = compatible_file(APP_ROOT, "startup_diagnostics.txt", "diagnostic_demarrage.txt")
