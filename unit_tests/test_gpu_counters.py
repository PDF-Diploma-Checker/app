"""Load and video memory of AMD / Intel cards from the system's counters (no nvidia-smi)."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from common import gpu_check, gpu_counters, resource_monitor

AMD = "luid_0x00000000_0x0000F713"
BASIC = "luid_0x00000000_0x0000FA7A"


def engine(pid, luid, kind, eng=0):
    return f"pid_{pid}_{luid}_phys_0_eng_{eng}_engtype_{kind}"


class SummarizeTest(unittest.TestCase):
    def test_card_with_most_memory_and_busiest_engine_type(self):
        memory = {f"{AMD}_phys_0": 1645 * 1024 ** 2, f"{BASIC}_phys_0": 0.0}
        engines = {
            engine(10, AMD, "Compute 0"): 30.0, engine(11, AMD, "Compute 0", 1): 20.0,   # summed: 50
            engine(10, AMD, "3D"): 8.0,
            engine(12, BASIC, "3D"): 90.0,                                               # the other card
        }
        stats = gpu_counters.summarize(engines, memory)
        self.assertAlmostEqual(stats["mem_used_mb"], 1645)
        self.assertAlmostEqual(stats["util"], 50.0)

    def test_load_is_capped_at_100(self):
        memory = {f"{AMD}_phys_0": 1.0}
        engines = {engine(1, AMD, "3D"): 80.0, engine(2, AMD, "3D"): 70.0}
        self.assertEqual(gpu_counters.summarize(engines, memory)["util"], 100.0)

    def test_no_card_gives_none(self):
        self.assertIsNone(gpu_counters.summarize({}, {}))


class LinuxAmdgpuTest(unittest.TestCase):
    def test_reads_sysfs(self):
        with tempfile.TemporaryDirectory() as root:
            device = Path(root) / "card1" / "device"
            device.mkdir(parents=True)
            (device / "mem_info_vram_total").write_text(str(4 * 1024 ** 3))
            (device / "mem_info_vram_used").write_text(str(1024 ** 3))
            (device / "gpu_busy_percent").write_text("42\n")
            (Path(root) / "card0" / "device").mkdir(parents=True)     # a card without amdgpu files
            stats = gpu_counters.linux_stats(root)
        self.assertEqual(stats, {"util": 42.0, "mem_used_mb": 1024.0, "mem_total_mb": 4096.0})


class FallbackTest(unittest.TestCase):
    def test_monitor_falls_back_to_counters_without_nvidia_smi(self):
        amd = {"util": 50.0, "mem_used_mb": 1645.0, "mem_total_mb": 3840.0, "temp": None}
        with mock.patch.object(resource_monitor.system_info, "_run", return_value=None), \
                mock.patch.object(gpu_counters, "live_stats", return_value=amd):
            self.assertEqual(resource_monitor.gpu_live_stats(), amd)

    def test_status_line_without_total(self):
        sample = {"cpu": 20.0, "gpu": {"util": 50.0, "mem_used_mb": 1536.0, "mem_total_mb": None, "temp": None}}
        line = resource_monitor.format_stats(sample, lambda key, **kw: f"{kw['used']}/{kw['total']}")
        self.assertEqual(line, "1.5/?")

    def test_vulkan_memory_comes_from_the_system(self):
        # the AMD driver reports the whole memory as free through Vulkan, so its 0 MB must not be used
        with mock.patch.object(gpu_check.gpu_backend, "current", return_value="vulkan"), \
                mock.patch.object(gpu_counters, "vram_used_mb", return_value=1645.0), \
                mock.patch.object(gpu_check, "gpus", return_value=[{"used_mb": 0.0}]):
            self.assertEqual(gpu_check.gpu_memory_used_mb(), 1645.0)


if __name__ == "__main__":
    unittest.main()
