"""Round button that switches between the light and the dark theme: a moon in the light theme, a sun in the dark one."""

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QPushButton

from . import icons, styles, theme
from .i18n import language_signals, t


class ThemeSwitch(QPushButton):
    """All instances stay in sync through `theme.signals.changed`."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(40, 40)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setStyleSheet(styles.ICON_BUTTON_STYLE)
        self.setIconSize(QSize(20, 20))
        self.clicked.connect(theme.toggle)
        theme.signals.changed.connect(self.retranslate_ui)
        language_signals.changed.connect(self.retranslate_ui)
        self.retranslate_ui()

    def retranslate_ui(self, *_):
        dark = theme.is_dark()
        self.setIcon(icons.icon("sun" if dark else "moon", styles.TEXT_3, 20, 2.0))
        tip = t("theme.to_light" if dark else "theme.to_dark")
        self.setToolTip(tip)
        self.setAccessibleName(tip)
