"""The choice between the CUDA and the Vulkan library of llama.cpp, and how a card seen through Vulkan is treated."""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from common import gpu_backend, gpu_check, gpu_startup

RADEON = {"name": "AMD Radeon RX 7600", "driver": "", "backend": "vulkan", "vram_gb": 8.0, "used_mb": 300.0}
INTEL = {"name": "Intel(R) Arc(TM) A380 Graphics", "driver": "", "backend": "vulkan", "vram_gb": 6.0, "used_mb": 200.0}


def facts(**overrides):
    base = {
        "os": "Windows 11", "cpu": "Ryzen 5", "threads": 12, "ram_gb": 32.0, "ai_runtime": True, "gpu_build": True,
        "backend": "vulkan", "nvidia": None, "vulkan_gpu": RADEON, "other_gpus": [], "driver_cuda": None,
        "torch": "cuda", "java": True, "profile": "full", "models_ready": True, "model_dir": "/m", "free_gb": 100.0,
        "machine": "AMD64",
    }
    base.update(overrides)
    return base


class ChooseTest(unittest.TestCase):
    def test_a_build_without_the_vulkan_copy_stays_on_cuda(self):
        self.assertEqual(gpu_backend.choose(False, nvidia=False, vulkan_loader=True), "cuda")
        self.assertEqual(gpu_backend.choose(False, nvidia=False, vulkan_loader=True, override="vulkan"), "cuda")

    def test_nvidia_uses_cuda(self):
        self.assertEqual(gpu_backend.choose(True, nvidia=True, vulkan_loader=True), "cuda")

    def test_other_cards_use_vulkan(self):
        self.assertEqual(gpu_backend.choose(True, nvidia=False, vulkan_loader=True), "vulkan")

    def test_no_vulkan_loader_means_cuda(self):
        # the CUDA library then simply finds no card and the model runs on the processor, as before
        self.assertEqual(gpu_backend.choose(True, nvidia=False, vulkan_loader=False), "cuda")

    def test_override(self):
        self.assertEqual(gpu_backend.choose(True, nvidia=True, vulkan_loader=True, override="Vulkan"), "vulkan")
        self.assertEqual(gpu_backend.choose(True, nvidia=False, vulkan_loader=True, override="cuda"), "cuda")


class SelectTest(unittest.TestCase):
    def setUp(self):
        gpu_backend._chosen = None

    def tearDown(self):
        gpu_backend._chosen = None

    def test_vulkan_sets_the_library_path(self):
        folder = Path("/app/_internal/llama_cpp/lib_vulkan")
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(gpu_backend, "vulkan_lib_dir", return_value=folder), \
                mock.patch.object(gpu_backend, "nvidia_driver_present", return_value=False), \
                mock.patch.object(gpu_backend, "vulkan_loader_present", return_value=True):
            self.assertEqual(gpu_backend.select(), "vulkan")
            self.assertEqual(os.environ[gpu_backend.ENV_LIB_PATH], str(folder))

    def test_cuda_leaves_the_default_library(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(gpu_backend, "vulkan_lib_dir", return_value=Path("/x/lib_vulkan")), \
                mock.patch.object(gpu_backend, "nvidia_driver_present", return_value=True), \
                mock.patch.object(gpu_backend, "vulkan_loader_present", return_value=True):
            self.assertEqual(gpu_backend.select(), "cuda")
            self.assertNotIn(gpu_backend.ENV_LIB_PATH, os.environ)

    def test_a_child_process_keeps_the_choice_of_its_parent(self):
        folder = Path("/x/lib_vulkan")
        with mock.patch.dict(os.environ, {gpu_backend.ENV_LIB_PATH: str(folder)}, clear=True), \
                mock.patch.object(gpu_backend, "vulkan_lib_dir", return_value=folder), \
                mock.patch.object(gpu_backend, "nvidia_driver_present", side_effect=AssertionError("not asked")):
            self.assertEqual(gpu_backend.select(), "vulkan")


class VulkanCardTest(unittest.TestCase):
    def test_a_vulkan_card_is_usable(self):
        report = gpu_check.diagnose(facts())
        self.assertTrue(report.gpu_usable)
        self.assertEqual(report.recommended_device, "cuda")      # "cuda" is the config value for "the graphics card"
        self.assertEqual(report.gpu_name, RADEON["name"])
        ids = [check.id for check in report.checks]
        self.assertIn("vulkan", ids)
        self.assertNotIn("driver", ids)                           # no CUDA version to check
        self.assertNotIn("gpu_other", ids)

    def test_a_small_card_gets_fewer_layers(self):
        report = gpu_check.diagnose(facts(vulkan_gpu=INTEL))
        self.assertTrue(report.gpu_usable)
        self.assertEqual(report.recommended_profile, "light")
        self.assertIn("vram", [check.id for check in report.checks])

    def test_a_card_vulkan_does_not_see(self):
        report = gpu_check.diagnose(facts(vulkan_gpu=None, other_gpus=["AMD Radeon RX 580"]))
        self.assertFalse(report.gpu_usable)
        self.assertIn("gpu_other", [check.id for check in report.checks])

    def test_startup_reports_nothing_for_a_working_vulkan_card(self):
        models = {"gemma": True, "vision": True, "mmproj": True, "embeddings": True}
        card = dict(RADEON, name="AMD Radeon RX 7700 XT", vram_gb=12.0)
        self.assertEqual(gpu_startup.find_issues(facts(models=models, vulkan_gpu=card), {"device": "cuda"}), [])

    def test_gpus_lists_vulkan_cards_when_the_vulkan_library_is_used(self):
        with mock.patch.object(gpu_backend, "current", return_value="vulkan"), \
                mock.patch.object(gpu_backend, "devices", return_value=[dict(RADEON)]), \
                mock.patch.object(gpu_check, "nvidia_gpus", side_effect=AssertionError("not asked")), \
                mock.patch("common.gpu_counters.vram_used_mb", return_value=None):   # no system counters: Vulkan's number
            self.assertEqual(gpu_check.gpus()[0]["name"], RADEON["name"])
            self.assertEqual(gpu_check.gpu_memory_used_mb(), 300.0)


class TextsTest(unittest.TestCase):
    def test_every_new_check_has_texts(self):
        from ui.translations import PHRASES
        for language in ("pl", "en"):
            hw = PHRASES[language]["hw"]
            self.assertIn("ok", hw["vulkan"])
            self.assertNotIn("tylko na kartach NVIDIA", str(hw))
            self.assertNotIn("only work on NVIDIA", str(hw))


if __name__ == "__main__":
    unittest.main()
