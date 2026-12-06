"""The language of the window version: the phrases come from common/i18n.py, this module remembers the choice between
starts (QSettings) and tells the widgets about a switch."""

from PySide6.QtCore import QObject, QSettings, Signal

from common import i18n as _core
from common.i18n import DEFAULT_LOCALE, SUPPORTED_LOCALES, current_locale, t  # noqa: F401  (used through ui.i18n)

_SETTINGS_KEY = "ui/language"


class _LanguageSignals(QObject):
    changed = Signal(str)


language_signals = _LanguageSignals()


def _settings():
    return QSettings("DiplomaChecker", "DiplomaChecker")


def _load_saved_locale():
    value = _settings().value(_SETTINGS_KEY, DEFAULT_LOCALE)
    return value if value in SUPPORTED_LOCALES else DEFAULT_LOCALE


_core.set_locale(_load_saved_locale())


def set_locale(locale):
    """Switch UI language, remember it for the next start and notify widgets."""
    if not _core.set_locale(locale):
        return
    _settings().setValue(_SETTINGS_KEY, locale)
    language_signals.changed.emit(locale)
