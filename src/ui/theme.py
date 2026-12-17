"""Light and dark theme of the window version.

The whole UI is written with light colours (the tokens in styles.py and a few hex values in the widgets). The dark theme
is made from them in one place: every style sheet that goes through QWidget.setStyleSheet / QApplication.setStyleSheet is
translated to the dark colours, and the original text is kept on the widget so that a switch can translate it again
without rebuilding the window. Icons are drawn again the same way. The choice is remembered between starts."""

import re

from PySide6.QtCore import QObject, QSettings, Signal
from PySide6.QtWidgets import QAbstractButton, QApplication, QWidget

LIGHT, DARK = "light", "dark"
_SETTINGS_KEY = "ui/theme"
_STYLE_PROPERTY = "_dc_qss"
_ICON_PROPERTY = "_dc_icon"

# light colour -> dark colour. A colour means something else as text than as a fill or a border, so there are two tables.
_TEXT = {
    "#111827": "#E5E7EB", "#4b5563": "#CBD5E1", "#6b7280": "#9CA3AF",
    "#047a68": "#34D3B3", "#b45309": "#FBBF24", "#b91c1c": "#F87171", "#991b1b": "#FCA5A5",
    "#1d4ed8": "#60A5FA", "#0f63b8": "#7CC0FF", "#1478dc": "#5BB0FF", "#666": "#9CA3AF",
    "#c4c9d2": "#4B5563",
}
_FILL = {
    "#ffffff": "#111827", "white": "#111827", "#fff": "#111827",
    "#f8fafc": "#0B1220", "#f9fafb": "#172033", "#fafbfc": "#141C2C", "#f8faff": "#101A2E",
    "#f3f4f6": "#1F2937", "#f1f2f4": "#1F2937", "#eef1f5": "#0F172A", "#e9edf2": "#1F2937",
    "#e5e7eb": "#263042", "#d1d5db": "#374151", "#c4c9d2": "#4B5563", "#b6bcc6": "#4B5563",
    "#9ca3af": "#6B7280", "#4b5563": "#6B7280", "#111827": "#374151",
    "#f2f8ff": "#0F2540", "#dceeff": "#12304F", "#e8f3ff": "#12304F", "#badcfe": "#1D4C7A",
    "#e6faf6": "#0B2B26", "#fffbeb": "#2B2108", "#fef3c7": "#3A2D0A", "#fde68a": "#78560F", "#fcd34d": "#92400E",
    "#fef2f2": "#301616", "#fee2e2": "#3B1A1A",
}
_TEXT_PROPERTIES = {"color", "selection-color"}

_COLOR = re.compile(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b|\bwhite\b")
_DECLARATION = re.compile(r"([\w-]+)(\s*:\s*)([^;{}]*)")


class _Signals(QObject):
    changed = Signal(str)


signals = _Signals()
_dark = False


def _settings():
    return QSettings("DiplomaChecker", "DiplomaChecker")


def is_dark():
    return _dark


def current():
    return DARK if _dark else LIGHT


def text(color):
    """A text colour for the current theme (the light one is returned in the light theme)."""
    return _TEXT.get(color.lower(), color) if _dark else color


def fill(color):
    """A background or border colour for the current theme."""
    return _FILL.get(color.lower(), color) if _dark else color


def remap(sheet):
    """Translate a style sheet written with light colours to the current theme."""
    if not _dark or not sheet:
        return sheet

    def declaration(match):
        table = _TEXT if match.group(1).lower() in _TEXT_PROPERTIES else _FILL
        value = _COLOR.sub(lambda c: table.get(c.group(0).lower(), c.group(0)), match.group(3))
        return match.group(1) + match.group(2) + value

    return _DECLARATION.sub(declaration, sheet)


_widget_set_style = QWidget.setStyleSheet
_app_set_style = QApplication.setStyleSheet
_button_set_icon = QAbstractButton.setIcon
_installed = False


def _set_widget_style(self, sheet):
    self.setProperty(_STYLE_PROPERTY, sheet)
    _widget_set_style(self, remap(sheet))


def _set_app_style(self, sheet):
    self._dc_sheet = sheet
    _app_set_style(self, remap(sheet))


def _set_button_icon(self, icon):
    from . import icons
    recipe = icons.recipe_of(icon)
    self.setProperty(_ICON_PROPERTY, list(recipe) if recipe else None)
    _button_set_icon(self, icon)


def install():
    """Route style sheets and button icons through the theme. Safe to call more than once."""
    global _installed, _dark
    if _installed:
        return
    _installed = True
    _dark = _settings().value(_SETTINGS_KEY, LIGHT) == DARK
    QWidget.setStyleSheet = _set_widget_style
    QApplication.setStyleSheet = _set_app_style
    QAbstractButton.setIcon = _set_button_icon


def _refresh():
    app = QApplication.instance()
    if app is None:
        return
    from . import icons, styles
    styles.apply_global_style(app)
    for widget in app.allWidgets():
        sheet = widget.property(_STYLE_PROPERTY)
        if isinstance(sheet, str):
            _widget_set_style(widget, remap(sheet))
        if isinstance(widget, QAbstractButton):
            recipe = widget.property(_ICON_PROPERTY)
            if recipe:
                _button_set_icon(widget, icons.icon(*recipe))
        widget.update()


def set_theme(name):
    global _dark
    wanted = name == DARK
    if wanted == _dark:
        return
    _dark = wanted
    _settings().setValue(_SETTINGS_KEY, current())
    _refresh()
    signals.changed.emit(current())


def toggle():
    set_theme(LIGHT if _dark else DARK)
