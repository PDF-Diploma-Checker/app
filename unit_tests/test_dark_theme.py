"""The dark theme is made from the light colours: style sheets, icons and the palette are translated in one place."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ["DIPLOMACHECKER_HOME"] = tempfile.mkdtemp(prefix="dc_test_home_")

try:
    from PySide6.QtWidgets import QApplication, QPushButton
    from ui import styles, theme
except ImportError as error:                      # pragma: no cover - CI without the GUI libraries
    raise unittest.SkipTest(str(error))


class DarkThemeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self):
        theme.set_theme("light")

    def test_light_theme_leaves_a_style_sheet_unchanged(self):
        sheet = "QWidget { background-color: #FFFFFF; color: #111827; }"
        self.assertEqual(theme.remap(sheet), sheet)

    def test_dark_theme_swaps_text_and_background_separately(self):
        theme.set_theme("dark")
        out = theme.remap("QWidget { background-color: #FFFFFF; color: #111827; border: 1px solid #E5E7EB; }")
        self.assertIn("background-color: #111827", out)
        self.assertIn("color: #E5E7EB;", out)
        self.assertIn("border: 1px solid #263042", out)

    def test_white_text_on_a_blue_button_stays_white(self):
        theme.set_theme("dark")
        self.assertIn("color: white", theme.remap("QPushButton { background-color: #1E8CFA; color: white; }"))

    def test_a_widget_follows_the_switch_without_being_rebuilt(self):
        button = QPushButton()
        button.setStyleSheet("QPushButton { background-color: #FFFFFF; }")
        theme.set_theme("dark")
        self.assertIn("#111827", button.styleSheet())
        theme.set_theme("light")
        self.assertIn("#FFFFFF", button.styleSheet())

    def test_the_choice_is_remembered(self):
        theme.set_theme("dark")
        self.assertEqual(theme._settings().value("ui/theme"), "dark")
        self.assertTrue(theme.is_dark())


if __name__ == "__main__":
    unittest.main()
