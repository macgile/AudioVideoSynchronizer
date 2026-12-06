'Transactional writes for local files, using the standard library only.'
from contextlib import contextmanager
from pathlib import Path
import csv
import os
import tempfile

@contextmanager
def atomic_file(file_path, *, newline=None):
    'Publish a text file only after closing the temporary file successfully.'
    file_path = Path(file_path)
    fd, item_name = tempfile.mkstemp(prefix=".ecriture-", suffix=".tmp", dir=file_path.parent)
    temporary = Path(item_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline=newline) as input_stream:
            yield input_stream
            input_stream.flush()
        os.replace(temporary, file_path)
    finally:
        temporary.unlink(missing_ok=True)

def atomic_write_text(file_path, message_text, encoding="utf-8"):
    if encoding != "utf-8":
        raise ValueError("Encodage non pris en charge")
    with atomic_file(file_path) as input_stream:
        input_stream.write(message_text)

def read_dictionary(file_path, fallback=None):
    import json
    try:
        file_contents = json.loads(Path(file_path).read_text(encoding="utf-8"))
        if isinstance(file_contents, dict):
            return file_contents
    except (OSError, ValueError):
        pass
    return {} if fallback is None else fallback


def read_paths(file_path):
    'Ignore non-string values in saved paths.'
    file_contents = read_dictionary(file_path)
    outcome = {k: v for k, v in file_contents.items() if isinstance(v, str) and v}
    models = file_contents.get("modeles", {})
    outcome["modeles"] = {k: v for k, v in models.items() if isinstance(v, str) and v} if isinstance(models, dict) else {}
    return outcome


def atomic_write_json(file_path, payload, *, ensure_ascii=True, indent=2):
    """Publish JSON using the same serialization and atomic write policy."""
    import json
    atomic_write_text(file_path, json.dumps(payload, ensure_ascii=ensure_ascii, indent=indent))


def write_csv(file_path: Path, column_names: list[str], file_lines: list[dict]) -> None:
    'Write UTF-8 CSV using the requested column order.'
    with atomic_file(file_path, newline="") as input_stream:
        writer = csv.DictWriter(input_stream, fieldnames=column_names)
        writer.writeheader()
        writer.writerows(file_lines)


def read_csv(file_path: Path) -> list[dict]:
    'Read CSV rows as dictionaries; an empty list indicates an unusable cache.'
    with file_path.open(encoding="utf-8") as input_stream:
        return list(csv.DictReader(input_stream))


# Keep old settings readable by RC5 while writing English aliases.
PREFERENCE_ALIASES = {
    'sortie': 'output',
    'modele': 'model',
    'langue_ref': 'reference_language',
    'langue_src': 'source_language',
    'verifier_image': 'check_picture',
    'incruster_sous_titres': 'burn_in_subtitles',
    'normaliser_volume': 'normalize_volume',
    'utiliser_sous_titres_integres': 'use_embedded_subtitles',
}


def normalize_interface_preferences(payload):
    """Return settings with English keys taking precedence over legacy keys."""
    result = dict(payload)
    for legacy, english in PREFERENCE_ALIASES.items():
        if english not in result and legacy in result:
            result[english] = result[legacy]
    return result


def compatible_interface_preferences(payload):
    """Write equivalent aliases for applications using the legacy schema."""
    result = normalize_interface_preferences(payload)
    for legacy, english in PREFERENCE_ALIASES.items():
        if english in result:
            result[legacy] = result[english]
    return result
