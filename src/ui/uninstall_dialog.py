"""Settings > Uninstall (the built app on Linux): what goes is chosen here, the deleting is common.uninstall."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QCheckBox, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from common import uninstall

from . import styles
from .i18n import t
from .message_box import MessageBox, fit_minimum_height


class UninstallDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("UninstallDialog")
        self.setWindowTitle(t("uninstall.title"))
        self.setModal(True)
        self.setMinimumWidth(520)
        self.setStyleSheet(f"QDialog#UninstallDialog {{ background-color: {styles.SURFACE}; }}")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(12)
        layout.addWidget(self._text(t("uninstall.text", folder=uninstall.app_folder())))
        self.models = QCheckBox(t("uninstall.models"))
        self.models.setChecked(True)
        self.data = QCheckBox(t("uninstall.data"))
        for box in (self.models, self.data):
            box.setStyleSheet(styles.checkbox_style())
            box.toggled.connect(self._update_size)
            layout.addWidget(box)
        self.size = self._text("")
        layout.addWidget(self.size)
        layout.addWidget(self._text(t("uninstall.kept")))

        row = QHBoxLayout()
        row.setSpacing(10)
        row.addStretch(1)
        cancel = QPushButton(t("common.cancel"))
        cancel.setStyleSheet(styles.GRAY_BUTTON_STYLE)
        cancel.setDefault(True)             # Enter must not delete anything
        cancel.clicked.connect(self.reject)
        self.confirm = QPushButton(t("uninstall.confirm"))
        self.confirm.setStyleSheet(styles.RED_BUTTON_STYLE)
        self.confirm.setAutoDefault(False)
        self.confirm.clicked.connect(self._uninstall)
        for button in (cancel, self.confirm):
            button.setCursor(Qt.PointingHandCursor)
            button.setMinimumHeight(38)
            row.addWidget(button)
        layout.addLayout(row)
        self._update_size()
        fit_minimum_height(self)

    @staticmethod
    def _text(text):
        label = QLabel(text)
        label.setWordWrap(True)
        label.setStyleSheet(f"font-size: 14px; color: {styles.TEXT}; background: transparent;")
        return label

    def _plan(self):
        return uninstall.make_plan(remove_models=self.models.isChecked(), remove_data=self.data.isChecked())

    def _update_size(self):
        try:
            self.size.setText(t("uninstall.size", size=f"{self._plan().size() / 1024 ** 3:.1f}"))
        except (OSError, ValueError):
            self.size.setText("")

    def _uninstall(self):
        try:
            uninstall.start(self._plan())
        except (OSError, ValueError) as e:
            MessageBox.critical(self, t("uninstall.title"), t("uninstall.failed", error=e))
            return
        MessageBox.information(self, t("uninstall.title"), t("uninstall.done"))
        self.accept()
        QApplication.instance().quit()      # the files are deleted once the app has closed
