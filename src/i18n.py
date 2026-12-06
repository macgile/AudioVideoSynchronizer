'User-facing message translation with no external dependencies. Catalogs are cached for the lifetime of the process.'
from __future__ import annotations

import ctypes
import functools
import json
import locale
import os
import re

from safe_files import atomic_write_text

from runtime_paths import LOCALE_DIR, LANGUAGE_FILE as LANGUAGE_PREFERENCE_PATH


@functools.lru_cache(maxsize=32)
def _read_json(file_path):
    try:
        payload = json.loads(file_path.read_text(encoding="utf-8-sig"))
        return payload if isinstance(payload, dict) else {}
    except (OSError, ValueError, UnicodeError):
        return {}


@functools.lru_cache(maxsize=1)
def interface_languages():
    'Discover interface languages from their catalogs rather than a hard-coded list.'
    outcome = {"auto": ""}
    for file_path in sorted(LOCALE_DIR.glob("*.json")):
        code = file_path.stem.lower()
        if not re.fullmatch(r"[a-z]{2}", code):
            continue
        payload = _read_json(file_path)
        if isinstance(payload.get("_nom"), str):
            outcome[code] = payload["_nom"]
    return outcome


def _language_available(code):
    'Open only the selected locale until the settings panel needs the full list.'
    return (isinstance(code, str) and re.fullmatch(r"[a-z]{2}", code) is not None
            and isinstance(_read_json(LOCALE_DIR / (code + ".json")).get("_nom"), str))


def language_preference():
    try:
        code = LANGUAGE_PREFERENCE_PATH.read_text(encoding="utf-8-sig").strip().lower()
    except (OSError, UnicodeError):
        code = "auto"
    return code if code == "auto" or _language_available(code) else "auto"


def save_language(code):
    if code not in interface_languages():
        raise ValueError("Langue inconnue : " + str(code))
    LANGUAGE_PREFERENCE_PATH.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(LANGUAGE_PREFERENCE_PATH, code + "\n")


def system_language():
    item_name = ""
    if os.name == "nt":
        try:
            # Use the display language, not the regional format or media language.
            identifier = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            item_name = locale.windows_locale.get(identifier, "")
            if not item_name:
                primary = identifier & 0x3ff
                item_name = next((v for k, v in locale.windows_locale.items()
                            if k & 0x3ff == primary), "")
        except (AttributeError, OSError):
            pass
    if not item_name:
        item_name = (os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES")
               or os.environ.get("LANG") or "")
        if not item_name:
            try:
                item_name = locale.getlocale()[0] or ""
            except (ValueError, TypeError):
                pass
    code = re.split(r"[-_.]", item_name)[0].lower()
    return code if _language_available(code) else "en"


def effective_language():
    code = language_preference()
    return system_language() if code == "auto" else code


# Apply a new display language at the next launch so pages and dialogs
# are not rebuilt mid-operation.
UI_LANGUAGE = effective_language()


@functools.lru_cache(maxsize=1)
def _legacy_message_ids():
    """Map old rendered diagnostics to IDs without making them catalog keys."""
    return _read_json(LOCALE_DIR / "legacy_message_ids.json")


@functools.lru_cache(maxsize=1)
def _legacy_sources():
    return {message_id: source for source, message_id in _legacy_message_ids().items()}


@functools.lru_cache(maxsize=16)
def _catalog(language):
    return {
        key: value
        for key, value in _read_json(LOCALE_DIR / (language + ".json")).items()
        if key.startswith("ui.") and isinstance(value, str)
    }


@functools.lru_cache(maxsize=16)
def _messages(language):
    catalog = _catalog(language)
    return {**_catalog("en"), **catalog} if language != "fr" else catalog


@functools.lru_cache(maxsize=16)
def _table(language):
    """Provide legacy templates for preformatted and multiline diagnostics."""
    sources = _legacy_sources()
    return {sources[key]: text for key, text in _messages(language).items() if key in sources}


_PARAM = re.compile(r"\{(\d+)\}")


@functools.lru_cache(maxsize=16)
def _patterns(code):
    patterns = []
    for lookup_key, translation in _table(code).items():
        sections = list(_PARAM.finditer(lookup_key))
        if not sections:
            continue
        chunks, end_pos, names = [], 0, set()
        for p in sections:
            chunks.append(re.escape(lookup_key[end_pos:p.start()]))
            item_name = "p" + p.group(1)
            chunks.append(f"(?P<{item_name}>.+?)" if item_name not in names else f"(?P={item_name})")
            names.add(item_name)
            end_pos = p.end()
        chunks.append(re.escape(lookup_key[end_pos:]))
        # Match specific patterns before generic templates.
        weight_value = len(_PARAM.sub("", lookup_key))
        patterns.append((weight_value, re.compile("".join(chunks), re.DOTALL), translation))
    return sorted(patterns, key=lambda x: -x[0])


def _translate(message_text, code, depth=0):
    if not isinstance(message_text, str) or not message_text or depth > 7 or code == "fr":
        return message_text
    table = _table(code)
    if message_text in table:
        return table[message_text]
    # Preserve line breaks, indentation and unknown external diagnostics.
    if "\n" in message_text:
        return "\n".join(_translate(text_line, code, depth + 1) for text_line in message_text.split("\n"))
    stripped = message_text.strip()
    if not stripped:
        return message_text
    if stripped != message_text:
        start_pos = len(message_text) - len(message_text.lstrip())
        end_pos = len(message_text.rstrip())
        return message_text[:start_pos] + _translate(stripped, code, depth + 1) + message_text[end_pos:]
    if len(message_text) > 4000:
        return message_text
    for _, motif, translation in _patterns(code):
        m = motif.fullmatch(message_text)
        if m:
            return _PARAM.sub(lambda p: _translate(m.group("p" + p.group(1)), code, depth + 1), translation)
    return message_text


def tr(message_text, *arguments, language_code=None):
    'Translate a stable message ID or a legacy diagnostic. Preserve unrecognized paths, tool output, model names and numeric values.'
    code = language_code or UI_LANGUAGE
    if not isinstance(message_text, str):
        return message_text
    if message_text.startswith("ui."):
        source = _legacy_sources().get(message_text)
        messages = _messages(code)
        if source is not None or message_text in messages:
            text = source if code == "fr" and source is not None else messages.get(message_text, source)
            return _PARAM.sub(lambda match: str(arguments[int(match.group(1))]), text) if arguments else text
    if arguments:
        translation = _table(code).get(message_text, message_text) if code != "fr" else message_text
        return _PARAM.sub(lambda p: str(arguments[int(p.group(1))]), translation)
    return _translate(message_text, code)
