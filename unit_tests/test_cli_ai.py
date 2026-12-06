"""The AI commands of the terminal version (src/app/cli_ai.py): settings, model download, the content grade. The
config module is replaced by a fake one, so nothing is downloaded and no AI library is needed."""

import io
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from rich.console import Console  # noqa: E402

from app import cli, cli_ai  # noqa: E402
from common import i18n  # noqa: E402
from common.gpu_check import Check, HardwareReport  # noqa: E402


class FakeConfig(types.SimpleNamespace):
    """What cli_ai uses of analysis.modules.llm.config, with the settings in a dict."""

    def __init__(self, model_dir, runtime=True, models=False):
        super().__init__(MODEL_DIR=Path(model_dir), MODEL_PROFILE="full", saved={"device": "cpu", "n_gpu_layers": 0},
                         runtime=runtime, models=models, downloads=0)

    def llm_runtime_available(self):
        return self.runtime

    def load_config(self):
        return dict(self.saved)

    def save_config(self, cfg):
        self.saved = dict(cfg)

    def reload_config(self):
        self.MODEL_PROFILE = self.saved.get("model_profile", "full")
        if "model_dir" in self.saved:
            self.MODEL_DIR = Path(self.saved["model_dir"] or self.default_model_dir())

    def default_model_dir(self):
        return Path(self.default_dir)

    def ai_models_status(self):
        return {"gemma": self.models, "vision": self.models, "mmproj": self.models, "embeddings": True}

    def are_ai_models_downloaded(self):
        return self.models

    def download_ai_models_with_progress(self, report):
        self.downloads += 1
        report(15, "Gemma")
        (self.MODEL_DIR / "gemma.gguf").write_bytes(b"x" * 1024)
        self.models = True


class AiCommandsTest(unittest.TestCase):
    def setUp(self):
        i18n.set_locale("pl")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.config = FakeConfig(self.dir / "models")
        self.config.default_dir = self.dir / "models"
        patcher = mock.patch.object(cli_ai, "_config", return_value=self.config)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.out = io.StringIO()
        self.session = cli.Session(Console(file=self.out, width=200, color_system=None))

    def output(self):
        text = self.out.getvalue()
        self.out.seek(0)
        self.out.truncate()
        return text

    def report(self, device="cuda", layers=25, profile="light"):
        return HardwareReport(checks=[Check("gpu_none", "warn")], gpu_usable=device == "cuda",
                              recommended_device=device, recommended_layers=layers, recommended_profile=profile)

    def test_a_version_without_ai_says_so(self):
        self.config.runtime = False
        self.session.handle("/ai")
        self.session.handle("/modele pobierz")
        self.assertEqual(self.output().count(i18n.t("cli.ai_unavailable")), 2)
        self.assertEqual(self.config.downloads, 0)

    def test_status_names_the_missing_models(self):
        self.session.handle("/ai")
        text = self.output()
        self.assertIn(i18n.t("cli.ai_device_cpu"), text)
        self.assertIn("gemma, vision, mmproj", text)

    def test_hardware_check_applies_the_recommendation(self):
        with mock.patch("common.gpu_check.check_hardware", return_value=self.report()):
            self.session.handle("/ai sprawdz")
        self.assertEqual(self.config.saved["device"], "cuda")
        self.assertEqual(self.config.saved["n_gpu_layers"], 25)
        self.assertEqual(self.config.saved["model_profile"], "light")
        self.assertTrue(self.config.saved["hardware_configured"])
        self.assertIn(i18n.t("hw.gpu_none.warn"), self.output())

    def test_gpu_needs_a_build_that_can_use_it(self):
        with mock.patch("common.gpu_check.llama_gpu_support", return_value=False):
            self.session.handle("/ai gpu 30")
        self.assertEqual(self.config.saved["device"], "cpu")
        self.assertIn(i18n.t("cli.ai_gpu_unsupported"), self.output())
        with mock.patch("common.gpu_check.llama_gpu_support", return_value=True):
            self.session.handle("/ai gpu -1")
        self.assertEqual((self.config.saved["device"], self.config.saved["n_gpu_layers"]), ("cuda", -1))
        self.assertIn(i18n.t("cli.ai_all_layers"), self.output())
        self.session.handle("/ai cpu")
        self.assertEqual((self.config.saved["device"], self.config.saved["n_gpu_layers"]), ("cpu", 0))

    def test_profile_by_polish_or_english_name(self):
        self.session.handle("/ai profil lekki")
        self.assertEqual(self.config.saved["model_profile"], "light")
        self.session.handle("/ai profile FULL")
        self.assertEqual(self.config.saved["model_profile"], "full")
        self.session.handle("/ai profil średni")
        self.assertIn(i18n.t("cli.ai_usage"), self.output())

    def test_folder_is_saved_and_the_default_stays_empty(self):
        self.session.handle(f"/ai folder {self.dir / 'inne'}")
        self.assertEqual(self.config.saved["model_dir"], str(self.dir / "inne"))
        self.session.handle(f"/ai folder {self.dir / 'models'}")
        self.assertEqual(self.config.saved["model_dir"], "")

    def test_download_configures_the_hardware_first_and_fills_the_folder(self):
        with mock.patch("common.gpu_check.check_hardware", return_value=self.report("cpu", 0, "full")) as check, \
                mock.patch("common.gpu_check.free_space_gb", return_value=100.0):
            self.config.MODEL_DIR.mkdir()
            self.assertTrue(cli_ai.download(self.session))
            self.assertTrue(cli_ai.download(self.session))       # already there: nothing downloaded again
        check.assert_called_once()
        self.assertEqual(self.config.downloads, 1)
        self.assertIn(i18n.t("cli.models_already"), self.output())

    def test_download_stops_without_enough_space(self):
        self.config.saved["hardware_configured"] = True
        with mock.patch("common.gpu_check.free_space_gb", return_value=2.0):
            self.assertFalse(cli_ai.download(self.session))
        self.assertEqual(self.config.downloads, 0)
        self.assertIn("2 GB", self.output())

    def test_detailed_mode_needs_the_models(self):
        with mock.patch("analysis.modules.llm.config.llm_runtime_available", return_value=True), \
                mock.patch("analysis.modules.llm.config.are_ai_models_downloaded", return_value=False):
            self.session.handle("/tryb szczegolowy")
        self.assertEqual(self.session.mode, "fast")
        self.assertIn(i18n.t("cli.models_missing"), self.output())

    def test_grade_and_failure_of_the_ai_part(self):
        cli_ai.show_result(self.session, {"content_grade": {"grade": 72.5, "max_grade": 100, "off_topic_sections": 1,
                                                            "p_off": 10, "off_topic_headings": ["2.3 Historia"],
                                                            "purpose_score": 80}})
        text = self.output()
        self.assertIn(i18n.t("cli.grade", grade="72.5", max="100"), text)
        self.assertIn("2.3 Historia", text)
        self.assertIn(i18n.t("cli.purpose", score="80"), text)
        cli_ai.show_result(self.session, {"analysis_error": {"stage": "sota", "error": "brak pamięci"}})
        self.assertIn("brak pamięci", self.output())


class BackgroundTest(unittest.TestCase):
    def setUp(self):
        self.session = cli.Session(Console(file=io.StringIO(), width=120, color_system=None))

    def test_result_error_and_cancel(self):
        from common.cancellation import AnalysisCancelled
        self.assertEqual(self.session.background("x", lambda report, token: 42), ("done", 42))
        def failing(report, token):
            raise ValueError("zle")
        with self.assertLogs("app.cli", "ERROR"):
            kind, error = self.session.background("x", failing)
        self.assertEqual((kind, str(error)), ("error", "zle"))

        def cancelled(report, token):
            raise AnalysisCancelled()
        self.assertEqual(self.session.background("x", cancelled), ("cancelled", None))


if __name__ == "__main__":
    unittest.main()
