"""Phrases in the current language, without Qt: the analysis and the terminal version use this module. The window
version (ui/i18n.py) adds remembering the language between starts and telling its widgets about a switch."""

from ui.translations import PHRASES

DEFAULT_LOCALE = "pl"
SUPPORTED_LOCALES = ("pl", "en")


def _flatten(phrases, prefix="", out=None):
    """Turn nested phrase dicts into {"section.key": text}."""
    if out is None:
        out = {}
    for key, value in phrases.items():
        full_key = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            _flatten(value, full_key, out)
        else:
            out[full_key] = value
    return out


# Flattened once at import; switching language only swaps which dict is active.
_TABLES = {locale: _flatten(PHRASES[locale]) for locale in SUPPORTED_LOCALES}

_locale = DEFAULT_LOCALE
_active = _TABLES[_locale]


def t(key, **kwargs):
    """Return the phrase for `key` in the current language; unknown keys return the key itself."""
    phrase = _active.get(key, key)
    if not kwargs:
        return phrase
    try:
        return phrase.format(**kwargs)
    except (KeyError, IndexError, ValueError):
        return phrase


def current_locale():
    return _locale


def set_locale(locale):
    """Switch the language for this run. Returns True when it changed."""
    global _locale, _active
    if locale not in SUPPORTED_LOCALES or locale == _locale:
        return False
    _locale = locale
    _active = _TABLES[locale]
    return True
