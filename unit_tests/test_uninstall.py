"""Removing the app on Linux deletes what the app created and nothing else."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from analysis.modules.llm import config  # noqa: E402
from common import process_guard, uninstall  # noqa: E402


def touch(path, text="x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@unittest.skipUnless(sys.platform.startswith("linux"), "removal is offered on Linux only")
class UninstallTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(self.temporary.name) / "home"
        self.data_dir = self.home / ".local" / "share" / "DiplomaChecker"
        self.app = self.data_dir / "DiplomaChecker"           # where the installer puts it
        self.config_dir = self.home / ".config" / "DiplomaChecker"
        self.models = self.home / "models"                     # a folder shared with other programs

        touch(self.app / "DiplomaChecker")
        touch(self.app / "_internal" / "lib.so")
        touch(self.app / "images" / "p1.png")
        touch(self.app / "logs" / "app.log")
        self.settings = touch(self.app / "data" / "app_config.json")
        self.entry = touch(self.home / uninstall.DESKTOP_ENTRY, f'Exec="{self.app / "DiplomaChecker"}"\n')
        self.language_tool = touch(self.home / "DiplomaChecker" / "LanguageTool" / "lt.jar")

        self.ours = [touch(self.models / config.GEMMA_SUBDIR / config.GEMMA_FILE),
                     touch(self.models / config.VISION_SUBDIR / config.VISION_FILE),
                     touch(self.models / config.GEMMA_SUBDIR / ".cache" / "note"),
                     touch(self.models / "embeddings" / config.EMBEDDING_MODEL.split("/")[-1] / "model.safetensors")]
        self.foreign = [touch(self.models / "ollama" / "blob"),
                        touch(self.models / config.GEMMA_SUBDIR / "my-own-model.gguf"),
                        touch(self.config_dir / "dictionary-admin-credentials.json"),
                        touch(self.home / "praca.pdf"),
                        touch(self.app / "notes-of-the-user.txt")]

    def remove(self, **options):
        plan = uninstall.make_plan(self.app, "DiplomaChecker", home=self.home, model_dirs=[self.models],
                                   legacy_dirs=(self.config_dir, self.data_dir, self.home / "logs"), **options)
        done = subprocess.Popen(["true"])
        done.wait()
        self.assertEqual(uninstall.start(plan, wait_for=done.pid).wait(timeout=30), 0)
        return plan

    def test_app_and_models_go_but_nothing_of_others(self):
        self.remove(remove_models=True)

        for path in (self.app / "DiplomaChecker", self.app / "_internal", self.app / "images", self.entry,
                     self.language_tool, *self.ours):
            self.assertFalse(path.exists(), path)
        for path in (*self.foreign, self.settings):
            self.assertTrue(path.exists(), path)
        self.assertFalse((self.models / config.VISION_SUBDIR).exists())      # empty now

    def test_the_models_can_stay(self):
        self.remove(remove_models=False)

        for path in self.ours:
            self.assertTrue(path.exists(), path)
        self.assertFalse((self.app / "_internal").exists())

    def test_settings_go_when_asked_for(self):
        (self.app / "notes-of-the-user.txt").unlink()
        self.foreign.pop()

        self.remove(remove_models=True, remove_data=True)

        self.assertFalse(self.app.exists())
        self.assertTrue((self.config_dir / "dictionary-admin-credentials.json").exists())

    def test_the_menu_entry_of_another_copy_stays(self):
        self.entry.write_text('Exec="/opt/other/DiplomaChecker"\n', encoding="utf-8")

        self.remove(remove_models=False)

        self.assertTrue(self.entry.exists())

    def test_a_folder_without_the_app_is_refused(self):
        for folder in (self.home, self.models):
            with self.assertRaises(ValueError):
                uninstall.make_plan(folder, "DiplomaChecker", home=self.home, model_dirs=[])

    def test_closing_the_app_does_not_end_the_removal(self):
        running = subprocess.Popen(["sleep", "60"])
        self.addCleanup(running.kill)
        plan = uninstall.make_plan(self.app, "DiplomaChecker", home=self.home, model_dirs=[])
        script = uninstall.start(plan, wait_for=running.pid)
        self.addCleanup(script.kill)

        process_guard.kill_children(timeout=0.5)      # what the app does on its way out

        running.wait(timeout=10)                      # an ordinary child is ended
        self.assertEqual(script.wait(timeout=30), 0)
        self.assertFalse((self.app / "_internal").exists())

    def test_waits_for_the_app_to_close(self):
        running = subprocess.Popen(["sleep", "60"])
        self.addCleanup(running.kill)
        plan = uninstall.make_plan(self.app, "DiplomaChecker", home=self.home, model_dirs=[])
        script = uninstall.start(plan, wait_for=running.pid)
        with self.assertRaises(subprocess.TimeoutExpired):
            script.wait(timeout=1)
        self.assertTrue((self.app / "_internal").exists())
        running.kill()
        running.wait()
        script.wait(timeout=30)
        self.assertFalse((self.app / "_internal").exists())


if __name__ == "__main__":
    unittest.main()
