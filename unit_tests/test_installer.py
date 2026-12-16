'''
What the installer decides and how it replaces the files. No network and no window.
'''
import sys
import tempfile
import unittest
from pathlib import Path, PurePosixPath
from unittest import mock

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "tools" / "installer"),
                str(Path(__file__).resolve().parents[1] / "src")]

import install_core as core  # noqa: E402
from common.update_errors import UpdateError  # noqa: E402


class VariantTest(unittest.TestCase):
    def test_an_nvidia_card_means_gpu(self):
        self.assertEqual(core.recommended_variant([{"name": "RTX", "vram_gb": 16.0}]), "gpu")
        self.assertEqual(core.recommended_variant([{"name": "GTX", "vram_gb": 4.0}]), "gpu")

    def test_no_card_means_cpu(self):
        self.assertEqual(core.recommended_variant([]), "cpu")

    def test_an_amd_or_intel_card_means_gpu(self):
        with mock.patch.object(core.gpu_check, "nvidia_gpus", return_value=[]), \
                mock.patch.object(core, "other_gpus", return_value=[{"name": "AMD Radeon RX 7800 XT", "vram_gb": 16.0,
                                                                      "integrated": False}]):
            self.assertEqual(core.recommended_variant(core.detect_gpus()), "gpu")


class OtherGpuTest(unittest.TestCase):
    def test_a_card_with_its_own_memory_counts(self):
        self.assertTrue(core.counts_as_gpu({"name": "AMD Radeon RX 6600", "vram_gb": 8.0, "integrated": False}))
        self.assertTrue(core.counts_as_gpu({"name": "Intel Arc A380", "vram_gb": 6.0, "integrated": False}))

    def test_integrated_graphics_do_not_count(self):
        self.assertFalse(core.counts_as_gpu({"name": "Intel UHD Graphics 770", "vram_gb": 0.125, "integrated": False}))
        self.assertFalse(core.counts_as_gpu({"name": "AMD Radeon 780M", "vram_gb": 2.0, "integrated": False}))
        self.assertFalse(core.counts_as_gpu({"name": "Intel Iris Xe", "vram_gb": None, "integrated": True}))

    def test_a_dedicated_card_with_unknown_memory_counts(self):
        self.assertTrue(core.counts_as_gpu({"name": "Intel Arc A770", "vram_gb": None, "integrated": False}))

    def test_nvidia_comes_first_then_the_biggest(self):
        cards = [{"name": "Intel Arc A770", "vram_gb": None, "integrated": False},
                 {"name": "AMD RX 7600", "vram_gb": 8.0, "integrated": False},
                 {"name": "Intel UHD", "vram_gb": 0.125, "integrated": False}]
        with mock.patch.object(core.gpu_check, "nvidia_gpus", return_value=[{"name": "RTX 3060", "vram_gb": 12.0}]), \
                mock.patch.object(core.sys, "platform", "win32"), \
                mock.patch.object(core, "parse_windows_cards", return_value=cards), \
                mock.patch.object(core.system_info, "_run", return_value=""):
            self.assertEqual([g["name"] for g in core.detect_gpus()], ["RTX 3060", "AMD RX 7600", "Intel Arc A770"])

    def test_a_failing_probe_means_no_card(self):
        with mock.patch.object(core.sys, "platform", "linux"), \
                mock.patch.object(core, "linux_cards", side_effect=OSError("boom")):
            self.assertEqual(core.other_gpus(), [])

    def test_windows_memory_comes_from_the_registry(self):
        out = "\n".join([
            "C|PCI\\VEN_1002&DEV_747E&SUBSYS_12345678&REV_C8\\6&1|AMD Radeon RX 7800 XT|4293918720",
            "C|PCI\\VEN_8086&DEV_A780&SUBSYS_0&REV_04\\3&1|Intel(R) UHD Graphics 770|134217728",
            "C|PCI\\VEN_10DE&DEV_2803&SUBSYS_0\\4&1|NVIDIA GeForce RTX 4060 Ti|4293918720",
            "C|ROOT\\DISPLAY\\0000|Microsoft Basic Display Adapter|",
            "R|pci\\ven_1002&dev_747e|17163091968",
            "R|pci\\ven_8086&dev_a780|",
            "R||",
        ])
        cards = core.parse_windows_cards(out)
        self.assertEqual([c["name"] for c in cards], ["AMD Radeon RX 7800 XT", "Intel(R) UHD Graphics 770"])
        self.assertAlmostEqual(cards[0]["vram_gb"], 15.98, places=2)       # qwMemorySize, not the 4 GB AdapterRAM
        self.assertAlmostEqual(cards[1]["vram_gb"], 0.125)                  # no registry size: AdapterRAM
        self.assertEqual([c["name"] for c in cards if core.counts_as_gpu(c)], ["AMD Radeon RX 7800 XT"])

    def test_nothing_from_windows(self):
        self.assertEqual(core.parse_windows_cards(None), [])

    def test_linux_cards_from_sysfs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pci = root / "devices"

            def card(index, slot, vendor, vram=None):
                device = pci / slot
                device.mkdir(parents=True)
                (device / "vendor").write_text(vendor + "\n")
                if vram is not None:
                    (device / "mem_info_vram_total").write_text(f"{vram}\n")
                (root / "drm" / f"card{index}").mkdir(parents=True)
                (root / "drm" / f"card{index}" / "device").symlink_to(device)

            card(0, "0000:00:02.0", "0x8086")                       # the processor's own graphics
            card(1, "0000:03:00.0", "0x1002", 16 * 1024 ** 3)       # Radeon on amdgpu
            card(2, "0000:04:00.0", "0x8086")                       # Arc on i915: no memory size
            card(3, "0000:01:00.0", "0x10de")                       # NVIDIA: nvidia-smi tells about it
            (root / "drm" / "card1-DP-1").mkdir()                   # a connector, not a card
            lspci = '0000:03:00.0 "VGA compatible controller" "Advanced Micro Devices, Inc. [AMD/ATI]" ' \
                    '"Navi 32 [Radeon RX 7700 XT / 7800 XT]" -rc8 "Sapphire" "Device 2426"\n'
            with mock.patch.object(core.system_info, "_run", return_value=lspci):
                cards = core.linux_cards(root / "drm")
        self.assertEqual(cards, [
            {"name": "Intel GPU", "vram_gb": None, "integrated": True},
            {"name": "AMD Navi 32 [Radeon RX 7700 XT / 7800 XT]", "vram_gb": 16.0, "integrated": False},
            {"name": "Intel GPU", "vram_gb": None, "integrated": False},
        ])
        self.assertEqual([core.counts_as_gpu(c) for c in cards], [False, True, True])

    def test_sizes_add_up_the_parts_of_an_archive(self):
        assets = [
            {"name": "DiplomaChecker-linux-gpu.manifest.json", "size": 5},
            {"name": "DiplomaChecker-linux-gpu.tar.gz.001", "size": 100},
            {"name": "DiplomaChecker-linux-gpu.tar.gz.002", "size": 20},
            {"name": "DiplomaChecker-linux-gpu.tar.gz.sha256", "size": 9},
            {"name": "DiplomaChecker-linux-base.manifest.json", "size": 5},
            {"name": "DiplomaChecker-linux-base.tar.gz", "size": 7},
            {"name": "DiplomaChecker-linux-cpu.tar.gz", "size": 8},          # no manifest: cannot be installed
            {"name": "DiplomaChecker-windows-gpu.manifest.json", "size": 5},
        ]
        self.assertEqual(core.variant_sizes({"assets": assets}, "linux"), {"gpu": 120, "base": 7})

    def test_a_release_without_archives_yet_has_no_size(self):
        assets = [{"name": "DiplomaChecker-linux-base.manifest.json", "size": 5},
                  {"name": "DiplomaChecker-linux-base.pack.003", "size": 70}]
        self.assertEqual(core.variant_sizes({"assets": assets}, "linux"), {"base": 0})


class LanguageTest(unittest.TestCase):
    def test_polish_on_a_polish_system(self):
        for name, expected in (("pl_PL", "pl"), ("Polish_Poland", "pl"), ("en_US", "en"), (None, "en")):
            with mock.patch.object(core.locale, "getlocale", return_value=(name, "UTF-8")):
                self.assertEqual(core.language(), expected, name)


class RetryTest(unittest.TestCase):
    def run_install(self, errors):
        with mock.patch.object(core, "_fetch", side_effect=errors) as fetch, mock.patch.object(core, "_swap") as swap, \
                mock.patch.object(core, "_wait"):
            try:
                core.install({}, "cpu", "linux", "/tmp/x", lambda *a: None, lambda: False)
            finally:
                self.calls, self.swapped = fetch.call_count, swap.called

    def test_a_server_error_is_tried_again(self):
        self.run_install([UpdateError("http"), UpdateError("no_manifest"), None])
        self.assertEqual(self.calls, 3)
        self.assertTrue(self.swapped)

    def test_it_gives_up_after_the_last_attempt(self):
        with self.assertRaises(UpdateError):
            self.run_install([UpdateError("http")] * core.ATTEMPTS)
        self.assertEqual(self.calls, core.ATTEMPTS)
        self.assertFalse(self.swapped)

    def test_no_room_is_not_tried_again(self):
        with self.assertRaises(UpdateError):
            self.run_install([UpdateError("space", free=1, needed=2)])
        self.assertEqual(self.calls, 1)


class FolderTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def test_new_or_empty_folder_is_used(self):
        self.assertEqual(core.resolve_target(self.root / "new"), self.root / "new")
        (self.root / "empty").mkdir()
        self.assertEqual(core.resolve_target(self.root / "empty"), self.root / "empty")

    def test_the_folder_of_the_app_is_used(self):
        (self.root / "app" / "_internal").mkdir(parents=True)
        self.assertEqual(core.resolve_target(self.root / "app"), self.root / "app")

    def test_a_folder_with_other_files_gets_a_subfolder(self):
        (self.root / "docs").mkdir()
        (self.root / "docs" / "thesis.pdf").write_text("x")
        self.assertEqual(core.resolve_target(self.root / "docs"), self.root / "docs" / core.APP_DIR_NAME)

    def make_install(self):
        target, staging = self.root / "app", self.root / "app.installing"
        (target / "_internal").mkdir(parents=True)
        (target / "_internal" / "old.py").write_text("old")
        (target / "models").mkdir()
        (target / "models" / "gemma.gguf").write_text("model")
        (staging / "_internal").mkdir(parents=True)
        (staging / "_internal" / "new.py").write_text("new")
        (staging / "DiplomaChecker").write_text("exe")
        return target, staging

    def test_only_the_entries_of_the_app_are_replaced(self):
        target, staging = self.make_install()
        core._swap(staging, target)
        self.assertEqual((target / "_internal" / "new.py").read_text(), "new")
        self.assertFalse((target / "_internal" / "old.py").exists())
        self.assertEqual((target / "models" / "gemma.gguf").read_text(), "model")
        self.assertFalse(staging.exists())
        self.assertFalse((self.root / "app.old").exists())

    def test_a_locked_app_stays_as_it_was(self):
        target, staging = self.make_install()
        real = core.os.replace

        def locked(source, destination):
            if Path(source).name == "DiplomaChecker":
                raise PermissionError("in use")
            real(source, destination)

        with mock.patch.object(core.os, "replace", locked), self.assertRaises(UpdateError) as caught:
            core._swap(staging, target)
        self.assertEqual(caught.exception.code, "locked")
        self.assertEqual((target / "_internal" / "old.py").read_text(), "old")
        self.assertEqual((staging / "_internal" / "new.py").read_text(), "new")


class ShortcutTest(unittest.TestCase):
    def test_the_menu_entry_quotes_the_path(self):
        with mock.patch.object(sys, "platform", "linux"):
            entry = core._desktop_entry(PurePosixPath("/home/a b/DiplomaChecker"))
        self.assertIn('Exec="/home/a b/DiplomaChecker/DiplomaChecker"', entry)
        self.assertIn("/_internal/ui/assets/logo.png", entry)

    def test_the_app_does_not_inherit_the_libraries_of_the_installer(self):
        with mock.patch.dict(core.os.environ, {"LD_LIBRARY_PATH": "/tmp/_MEI", "LD_LIBRARY_PATH_ORIG": "/usr/lib",
                                               "TCL_LIBRARY": "/tmp/_MEI/tcl"}):
            env = core.clean_environment()
        self.assertEqual(env["LD_LIBRARY_PATH"], "/usr/lib")
        self.assertNotIn("TCL_LIBRARY", env)
        self.assertEqual(env["PYINSTALLER_RESET_ENVIRONMENT"], "1")


if __name__ == "__main__":
    unittest.main()


try:
    import installer
except ImportError:                     # no tkinter
    installer = None


@unittest.skipIf(installer is None, "tkinter is not installed")
class GpuTextTest(unittest.TestCase):
    def test_the_memory_is_left_out_when_unknown(self):
        texts = installer._TEXTS["en"]
        self.assertEqual(installer.gpu_text(texts, {"name": "AMD Radeon RX 7800 XT", "vram_gb": 16.0}),
                         "Found AMD Radeon RX 7800 XT (16 GB). We recommend the GPU version.")
        self.assertEqual(installer.gpu_text(texts, {"name": "Intel Arc A770", "vram_gb": None}),
                         "Found Intel Arc A770. We recommend the GPU version.")

    def test_both_languages_name_all_three_firms(self):
        for language in ("pl", "en"):
            for key in ("gpu_none", "gpu_desc"):
                for firm in ("NVIDIA", "AMD", "Intel"):
                    self.assertIn(firm, installer._TEXTS[language][key])
