import os
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QLayout, QLineEdit, QListView, QPushButton, QScrollArea, QWidget, QStyledItemDelegate, QVBoxLayout,
)
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QGuiApplication
from analysis.modules.llm import config as app_config

from . import icons, styles
from .i18n import t
from .message_box import MessageBox
from .ai_setup_dialog import AiSetupDialog
from .license_dialog import LicenseDialog
from .model_download_dialog import download_models
from .uninstall_dialog import UninstallDialog
from common import gpu_check, uninstall
from common.version import APP_VERSION

CONTROL_WIDTH = 150
COMBO_WIDTH = 230
SCREEN_MARGIN = 40
CONTROL_HEIGHT = 40


def _plain_label(text):
    """The phrase tables keep a trailing colon ("Katalog modeli (model_dir):"); rows here don't need it."""
    return text.rstrip(": ")


def _field_style():
    """Local additions to the global style: a visible chevron on combo boxes and a fixed field height."""
    chevron = icons.png_path("chevron-down", styles.TEXT_2, 12, 2.5)
    return (
        f"QLineEdit, QComboBox {{ min-height: {CONTROL_HEIGHT - 20}px; }}"
        "QComboBox { padding-right: 30px; }"
        "QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: center right;"
        " width: 30px; border: none; }"
        f"QComboBox::down-arrow {{ image: url({chevron}); width: 12px; height: 12px; }}"
        f"QComboBox QAbstractItemView {{ background-color: {styles.SURFACE}; border: 1px solid {styles.BORDER_STRONG};"
        f" border-radius: 10px; padding: 4px; outline: none; }}"
        f"QComboBox QAbstractItemView::item {{ min-height: 32px; padding: 0 10px; border-radius: 6px;"
        f" color: {styles.TEXT}; }}"
        f"QComboBox QAbstractItemView::item:hover {{ background-color: {styles.NEUTRAL_BG}; }}"
        f"QComboBox QAbstractItemView::item:selected {{ background-color: {styles.PRIMARY_50};"
        f" color: {styles.TEXT}; }}"
    )


def _separator():
    line = QFrame()
    line.setFixedHeight(1)
    line.setStyleSheet(f"background-color: {styles.BORDER}; border: none;")
    return line


class DropdownCombo(QComboBox):
    """QComboBox whose list opens neatly below the field.

    Fusion opens the list on top of the field and draws a square frame behind our rounded list.
    This opens it just under the field (or above it when there is no room) with a transparent frame."""

    GAP = 4

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setView(QListView())
        # the default combo delegate ignores the ::item rules (row heights/padding), a styled one honours them
        self.setItemDelegate(QStyledItemDelegate(self))
        container = self.view().window()
        container.setWindowFlags(
            container.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint
        )
        container.setAttribute(Qt.WA_TranslucentBackground, True)
        container.setStyleSheet(
            "QComboBoxPrivateContainer { background: transparent; border: none; margin: 0; padding: 0; }"
        )

    def showPopup(self):
        super().showPopup()
        popup = self.view().window()
        view = self.view()
        view.doItemsLayout()  # recompute row heights now that the ::item rules apply
        view.scrollToTop()
        # size the list to its rows (+ the view's padding and border) so no row is cut off
        rows = min(self.count(), self.maxVisibleItems())
        view.setFixedHeight(rows * view.sizeHintForRow(0) + 2 * 5 + 2)
        popup.adjustSize()
        # the transparent frame around the view has its own margin: compensate so the visible gap is GAP
        top_margin = view.geometry().y()
        bottom_margin = popup.height() - view.geometry().bottom() - 1
        pos = self.mapToGlobal(QPoint(0, self.height() + self.GAP - top_margin))
        screen = QGuiApplication.screenAt(pos) or QGuiApplication.primaryScreen()
        if pos.y() + popup.height() > screen.availableGeometry().bottom():
            pos = self.mapToGlobal(QPoint(0, -popup.height() - self.GAP + bottom_margin))
        popup.move(pos)
        popup.setFixedWidth(self.width())


class SettingsDialog(QDialog):
    """Okno dialogowe do zarządzania plikiem app_config.json"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("SettingsDialog")
        self.setWindowTitle(t("settings.window_title"))
        self.setFixedWidth(640)
        self.setStyleSheet(
            f"QDialog#SettingsDialog {{ background-color: {styles.SURFACE}; }}" + _field_style()
        )

        self.config_path = app_config.APP_CONFIG_PATH

        self.setup_ui()
        self.load_config()
        self._baseline = self._values()
        for field in (self.input_model_dir, self.input_gpu_layers):
            field.editingFinished.connect(lambda f=field: f.setText(f.text().strip()))   # no stray spaces
        # height follows the content (wrapped descriptions differ per language)
        needed = self.body.layout().totalHeightForWidth(self.width()) + self.footer.sizeHint().height() + 1
        self.setFixedHeight(min(needed, self.screen().availableGeometry().height() - SCREEN_MARGIN))

    # ------------------------------------------------------------ building
    def _row(self, title, description, control, stacked=False):
        """One setting: title + description on the left, the control on the right (or underneath)."""
        text_col = QVBoxLayout()
        text_col.setSpacing(4)
        title_label = QLabel(_plain_label(title))
        title_label.setStyleSheet(
            f"font-size: 15px; font-weight: 600; color: {styles.TEXT}; background: transparent; border: none;"
        )
        desc_label = QLabel(description)
        desc_label.setWordWrap(True)
        desc_label.setStyleSheet(styles.HINT_STYLE)
        text_col.addWidget(title_label)
        text_col.addWidget(desc_label)

        if stacked:
            box = QVBoxLayout()
            box.setSpacing(12)
            box.addLayout(text_col)
            if isinstance(control, QLayout):
                box.addLayout(control)
            else:
                box.addWidget(control)
            return box

        box = QHBoxLayout()
        box.setSpacing(24)
        box.addLayout(text_col, 1)
        if isinstance(control, QLayout):
            box.addLayout(control)
        else:
            box.addWidget(control, 0, Qt.AlignVCenter)
        return box

    def setup_ui(self):
        # the settings scroll and the buttons stay: the dialog is never higher than the screen
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.body = QWidget()
        self.body.setObjectName("SettingsBody")
        self.body.setStyleSheet(f"QWidget#SettingsBody {{ background-color: {styles.SURFACE}; }}")
        main_layout = QVBoxLayout(self.body)
        main_layout.setContentsMargins(32, 28, 32, 16)
        main_layout.setSpacing(0)

        title_label = QLabel(t("settings.header"))
        title_label.setStyleSheet(
            f"font-size: 22px; font-weight: 600; color: {styles.TEXT}; background: transparent; border: none;"
        )
        subtitle_label = QLabel(t("settings.subtitle"))
        subtitle_label.setWordWrap(True)
        subtitle_label.setStyleSheet(styles.SUBTITLE_STYLE)
        main_layout.addWidget(title_label)
        main_layout.addSpacing(6)
        main_layout.addWidget(subtitle_label)
        main_layout.addSpacing(24)

        section_label = QLabel(t("settings.group"))
        section_label.setStyleSheet(
            f"font-size: 14px; font-weight: 600; color: {styles.TEXT_3}; background: transparent; border: none;"
        )
        main_layout.addWidget(section_label)
        main_layout.addSpacing(10)
        main_layout.addWidget(_separator())
        main_layout.addSpacing(20)

        # model directory: a path needs the full width, so it sits under its description
        self.input_model_dir = QLineEdit()
        self.input_model_dir.setPlaceholderText(t("settings.model_dir_placeholder"))
        self.input_model_dir.setFixedHeight(CONTROL_HEIGHT)
        btn_browse = QPushButton("  " + t("settings.browse"))
        btn_browse.setIcon(icons.icon("folder", styles.TEXT_3, 16, 2.0))
        btn_browse.setFixedHeight(CONTROL_HEIGHT)
        btn_browse.setMinimumWidth(CONTROL_WIDTH)
        btn_browse.setStyleSheet(styles.GRAY_BUTTON_STYLE + "QPushButton { padding: 0 14px; }")
        btn_browse.setCursor(Qt.PointingHandCursor)
        btn_browse.clicked.connect(self.browse_directory)
        dir_layout = QHBoxLayout()
        dir_layout.setSpacing(10)
        dir_layout.addWidget(self.input_model_dir, 1)
        dir_layout.addWidget(btn_browse)
        main_layout.addLayout(
            self._row(t("settings.model_dir"), t("settings.model_dir_desc"), dir_layout, stacked=True)
        )
        self.effective_dir_label = QLabel()
        self.effective_dir_label.setWordWrap(True)
        self.effective_dir_label.setStyleSheet(styles.HINT_STYLE)
        self.effective_dir_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        main_layout.addSpacing(6)
        main_layout.addWidget(self.effective_dir_label)
        main_layout.addSpacing(24)

        self.combo_device = DropdownCombo()
        self.combo_device.addItem(t("settings.device_gpu"), "cuda")
        self.combo_device.addItem(t("settings.device_cpu"), "cpu")
        self.combo_device.setFixedSize(COMBO_WIDTH, CONTROL_HEIGHT)
        self.combo_device.currentIndexChanged.connect(self._update_gpu_layers)
        main_layout.addLayout(self._row(t("settings.device"), t("settings.device_desc"), self.combo_device))
        main_layout.addSpacing(24)

        self.input_gpu_layers = QLineEdit()
        self.input_gpu_layers.setPlaceholderText(t("settings.gpu_layers_placeholder"))
        self.input_gpu_layers.setFixedSize(COMBO_WIDTH, CONTROL_HEIGHT)
        main_layout.addLayout(
            self._row(t("settings.gpu_layers"), t("settings.gpu_layers_desc"), self.input_gpu_layers)
        )
        main_layout.addSpacing(24)

        self.combo_language = DropdownCombo()
        self.combo_language.addItem("Polski", "pl")
        self.combo_language.addItem("English", "en")
        self.combo_language.setFixedSize(COMBO_WIDTH, CONTROL_HEIGHT)
        main_layout.addLayout(
            self._row(t("settings.default_language"), t("settings.default_language_desc"), self.combo_language)
        )

        main_layout.addSpacing(24)
        btn_setup = QPushButton("  " + t("settings.ai_setup"))
        btn_setup.setIcon(icons.icon("settings", styles.TEXT_3, 16, 2.0))
        btn_setup.setFixedHeight(CONTROL_HEIGHT)
        btn_setup.setStyleSheet(styles.GRAY_BUTTON_STYLE + "QPushButton { padding: 0 14px; }")
        btn_setup.setCursor(Qt.PointingHandCursor)
        btn_setup.clicked.connect(self.open_ai_setup)
        setup_row = QHBoxLayout()
        setup_row.addWidget(btn_setup)
        setup_row.addStretch(1)
        main_layout.addLayout(setup_row)

        # AI models: are they in the folder in use, and a button to download them without starting an analysis
        main_layout.addSpacing(24)
        self.models_status = QLabel()
        self.models_status.setWordWrap(True)
        self.btn_download = QPushButton("  " + t("settings.download_models"))
        self.btn_download.setIcon(icons.icon("download", "#FFFFFF", 16, 2.0))
        self.btn_download.setFixedHeight(CONTROL_HEIGHT)
        self.btn_download.setStyleSheet(styles.BLUE_BUTTON_STYLE + "QPushButton { padding: 0 14px; }")
        self.btn_download.setCursor(Qt.PointingHandCursor)
        self.btn_download.clicked.connect(self.download_models)
        models_row = QHBoxLayout()
        models_row.setSpacing(12)
        models_row.addWidget(self.models_status, 1)
        models_row.addWidget(self.btn_download, 0, Qt.AlignVCenter)
        main_layout.addLayout(self._row(t("settings.models"), t("settings.models_desc"), models_row, stacked=True))

        if uninstall.available():
            main_layout.addSpacing(24)
            btn_uninstall = QPushButton(t("uninstall.open"))
            btn_uninstall.setFixedHeight(CONTROL_HEIGHT)
            btn_uninstall.setStyleSheet(styles.GRAY_BUTTON_STYLE + "QPushButton { padding: 0 14px; }")
            btn_uninstall.setCursor(Qt.PointingHandCursor)
            btn_uninstall.setAutoDefault(False)
            btn_uninstall.clicked.connect(lambda: UninstallDialog(self).exec())
            uninstall_row = QHBoxLayout()
            uninstall_row.addWidget(btn_uninstall)
            uninstall_row.addStretch(1)
            main_layout.addLayout(uninstall_row)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet(f"QScrollArea {{ background-color: {styles.SURFACE}; border: none; }}")
        scroll.setWidget(self.body)
        outer.addWidget(scroll, 1)
        outer.addWidget(_separator())

        self.footer = QWidget()
        btn_layout = QHBoxLayout(self.footer)
        btn_layout.setContentsMargins(32, 16, 32, 24)
        btn_layout.setSpacing(10)
        btn_save = QPushButton(t("settings.save"))
        btn_save.setFixedHeight(42)
        btn_save.setStyleSheet(styles.BLUE_BUTTON_STYLE)
        btn_save.setCursor(Qt.PointingHandCursor)
        btn_save.setDefault(True)
        btn_save.clicked.connect(self.save_config)

        btn_cancel = QPushButton(t("common.cancel"))
        btn_cancel.setFixedHeight(42)
        btn_cancel.setStyleSheet(styles.GRAY_BUTTON_STYLE)
        btn_cancel.setCursor(Qt.PointingHandCursor)
        btn_cancel.clicked.connect(self.reject)

        version_label = QLabel(t("settings.version", version=APP_VERSION))
        version_label.setStyleSheet(styles.HINT_STYLE)
        version_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        btn_layout.addWidget(version_label, 0, Qt.AlignVCenter)
        btn_license = QPushButton(t("settings.license"))
        btn_license.setFixedHeight(42)
        btn_license.setStyleSheet(styles.GRAY_BUTTON_STYLE)
        btn_license.setCursor(Qt.PointingHandCursor)
        btn_license.clicked.connect(lambda: LicenseDialog(self).exec())
        btn_layout.addWidget(btn_license, 0, Qt.AlignVCenter)
        btn_layout.addStretch()
        btn_layout.addWidget(btn_cancel)
        btn_layout.addWidget(btn_save)
        outer.addWidget(self.footer)

    def _update_gpu_layers(self):
        """The layers on the graphics card mean nothing when the processor does the work."""
        self.input_gpu_layers.setEnabled(self.combo_device.currentData() == "cuda")

    def browse_directory(self):
        dir_path = QFileDialog.getExistingDirectory(self, t("settings.choose_model_dir"))
        if dir_path:
            self.input_model_dir.setText(os.path.normpath(dir_path))

    def open_ai_setup(self):
        """System check + CPU/GPU + models folder; afterwards the fields show what was saved."""
        dialog = AiSetupDialog(self, first_run=False)
        dialog.exec()
        self.load_config()
        if dialog.saved and dialog.download_requested:
            self.download_models()

    def download_models(self):
        download_models(self)
        self._update_models_status()

    def _update_models_status(self):
        available = app_config.llm_runtime_available()
        present = available and app_config.are_ai_models_downloaded()
        if not available:
            text, color = t("settings.models_no_runtime"), styles.TEXT_2
        elif present:
            text, color = t("settings.models_present"), styles.SUCCESS
        else:
            text, color = t("settings.models_missing", size=f"{gpu_check.models_size_gb(app_config.MODEL_PROFILE):.0f}"), styles.WARNING
        self.models_status.setText(text)
        self.models_status.setStyleSheet(f"font-size: 13px; color: {color}; background: transparent; border: none;")
        self.btn_download.setVisible(available and not present)

    def _values(self):
        """What the form holds now, to tell whether anything was changed."""
        return (self.combo_device.currentData(), self.input_gpu_layers.text().strip(),
                self.input_model_dir.text().strip(), self.combo_language.currentData())

    def reject(self):
        """Closing with Esc, Cancel or the window button asks first, but only when something was really changed."""
        if self._values() != self._baseline:
            answer = MessageBox.question(self, t("settings.discard_title"), t("settings.discard_text"),
                                         MessageBox.Yes | MessageBox.No, MessageBox.No)
            if answer != MessageBox.Yes:
                return
        super().reject()

    def load_config(self):
        data = app_config.load_config()
        self.input_model_dir.setText(data.get("model_dir", ""))
        self.effective_dir_label.setText(t("settings.effective_model_dir", path=app_config.MODEL_DIR))
        self._update_models_status()
        idx = self.combo_device.findData(data.get("device", "cpu"))
        if idx >= 0:
            self.combo_device.setCurrentIndex(idx)
        self.input_gpu_layers.setText(str(data.get("n_gpu_layers", 0)))
        idx = self.combo_language.findData(data.get("language", "pl"))
        if idx >= 0:
            self.combo_language.setCurrentIndex(idx)


    def save_config(self):
        try:
            gpu_layers = int(self.input_gpu_layers.text().strip())
            if gpu_layers < 0:
                raise ValueError
        except ValueError:
            MessageBox.warning(self, t("common.error"), t("settings.invalid_gpu_layers"))
            self.input_gpu_layers.setFocus()
            return

        data = app_config.load_config()
        data.update({
            "device": self.combo_device.currentData(),
            "n_gpu_layers": gpu_layers,
            "model_dir": self.input_model_dir.text().strip(),
            "language": self.combo_language.currentData(),
        })
        try:
            app_config.save_config(data)
            app_config.reload_config()
        except Exception as e:
            MessageBox.critical(self, t("common.error"), t("settings.save_failed", error=str(e)))
            return

        MessageBox.information(
            self, t("common.success"),
            t("settings.saved", path=self.config_path) + "\n\n"
            + t("settings.restart_note"),
        )
        self.accept()