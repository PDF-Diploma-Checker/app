"""Another program holding the video memory is reported."""

import unittest
from unittest.mock import patch

from common import gpu_check



class OtherProgramsOnTheCard(unittest.TestCase):
    def test_only_big_foreign_processes_are_reported(self):
        listing = ("100, 11500, /opt/ollama/llama-server\n"
                   "101, 300, /usr/bin/firefox\n"
                   "102, [N/A], C:\\Program Files\\game.exe\n"
                   f"103, 9000, {gpu_check.sys.executable}\n")
        with patch.object(gpu_check.system_info, "_run", return_value=listing):
            self.assertEqual(gpu_check.other_gpu_processes(), [("llama-server", 11500.0)])


if __name__ == "__main__":
    unittest.main()
