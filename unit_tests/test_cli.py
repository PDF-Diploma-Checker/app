"""The terminal version (src/app/cli.py): paths typed or dropped into the terminal, commands, the findings it lists,
and that it runs without Qt."""

import io
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

import pymupdf as fitz  # noqa: E402
from rich.console import Console  # noqa: E402

from app import cli  # noqa: E402
from common import i18n  # noqa: E402


def finding(page, category, comment="Uwaga", text="tekst", y=100):
    return {"page": page, "category": category, "scope": "page", "found_text": text, "comment": comment,
            "coords": {"x": 72, "y": y, "w": 100, "h": 12}, "extra_rects": []}


class PathTest(unittest.TestCase):
    def test_quotes_of_a_dropped_file_are_removed(self):
        self.assertEqual(cli.clean_path("'/home/ola/moja praca.pdf' "), "/home/ola/moja praca.pdf")
        self.assertEqual(cli.clean_path('"C:\\Prace\\praca.pdf"'), "C:\\Prace\\praca.pdf")

    def test_file_address_is_a_path(self):
        self.assertEqual(cli.clean_path("file:///home/ola/moja%20praca.pdf"), "/home/ola/moja praca.pdf")

    @unittest.skipIf(os.name == "nt", "backslashes are folder separators on Windows")
    def test_escaped_spaces_are_unescaped(self):
        self.assertEqual(cli.clean_path("/home/ola/moja\\ praca.pdf"), "/home/ola/moja praca.pdf")

    def test_a_dropped_absolute_path_is_not_a_command(self):
        self.assertFalse(cli.is_command("/home/ola/praca.pdf"))
        self.assertFalse(cli.is_command("praca.pdf"))
        self.assertTrue(cli.is_command("/lista wdowy"))
        self.assertTrue(cli.is_command("/LISTA"))
        self.assertTrue(cli.is_command("/nieznane"))     # answered with "unknown command", not read as a file


class SessionTest(unittest.TestCase):
    def setUp(self):
        i18n.set_locale("pl")
        self.addCleanup(i18n.set_locale, "pl")
        self.out = io.StringIO()
        self.session = cli.Session(Console(file=self.out, width=200, color_system=None))

    def output(self):
        text = self.out.getvalue()
        self.out.seek(0)
        self.out.truncate()
        return text

    def test_detailed_mode_needs_the_ai_module(self):
        with mock.patch("analysis.modules.llm.config.llm_runtime_available", return_value=False):
            self.assertTrue(self.session.handle("/tryb szczegółowy"))
        self.assertEqual(self.session.mode, "fast")
        self.assertIn(i18n.t("cli.detailed_unavailable"), self.output())

    def test_settings_accept_polish_and_english_names(self):
        self.session.handle("/jezyk-pracy EN")
        self.assertEqual(self.session.language, "en")
        self.session.handle("/thesis-language xx")
        self.assertEqual(self.session.language, "en")
        self.assertIn("pl, en", self.output())

    def test_jezyk_sets_the_language_of_the_program_not_of_the_thesis(self):
        with mock.patch.object(cli, "save_program_locale") as save:
            self.session.handle("/jezyk en")
        self.assertEqual(i18n.current_locale(), "en")
        self.assertEqual(self.session.language, "pl")
        save.assert_called_once_with("en")

    def test_findings_need_an_analysis_first(self):
        for line in ("/lista", "/strona 3", "/otworz", "/zapisz"):
            self.session.handle(line)
            self.assertIn(i18n.t("cli.no_results"), self.output())

    def test_quit_ends_the_session(self):
        self.assertFalse(self.session.handle("/wyjdz"))
        self.assertFalse(self.session.handle("/quit"))
        self.assertTrue(self.session.handle("/nieznane"))
        self.assertIn("/nieznane", self.output())

    def test_a_category_is_found_by_its_name_in_either_language(self):
        self.session.findings = [finding(0, "widow", "Wykryto wdowę", "krótki wiersz"),
                                 finding(2, "TYPOS", "Literówka", "slwo")]
        i18n.set_locale("en")
        self.session.handle("/list wdowy")
        listed = self.output()
        self.assertIn("krótki wiersz", listed)
        self.assertNotIn("slwo", listed)
        self.session.handle("/list typ")
        self.assertIn("slwo", self.output())

    def test_page_lists_only_its_findings_counted_from_one(self):
        self.session.findings = [finding(0, "widow", text="pierwsza"), finding(2, "TYPOS", text="trzecia")]
        self.session.handle("/strona 3")
        listed = self.output()
        self.assertIn("trzecia", listed)
        self.assertNotIn("pierwsza", listed)
        self.session.handle("/strona 2")
        self.assertIn(i18n.t("cli.no_findings_page", page=2), self.output())


class AnalyzeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.pdf = self.dir / "praca.pdf"
        doc = fitz.open()
        for _ in range(2):
            doc.new_page()
        doc.save(self.pdf)
        doc.close()
        self.out = io.StringIO()
        self.session = cli.Session(Console(file=self.out, width=200, color_system=None))

    def test_missing_file_and_not_a_pdf(self):
        self.assertEqual(self.session.analyze(str(self.dir / "brak.pdf")), cli.EXIT_FAILED)
        (self.dir / "notatki.txt").write_text("x", encoding="utf-8")
        self.assertEqual(self.session.analyze(str(self.dir / "notatki.txt")), cli.EXIT_FAILED)

    def test_annotated_copy_is_written_next_to_the_thesis(self):
        report = mock.Mock(linguistics_errors=[{"page": 1, "category": "TYPOS", "content": "slwo",
                                                "message": "Literówka", "bbox": [72, 100, 120, 112]}],
                           llm_result=None)
        with mock.patch.object(cli.Session, "_run", return_value=report):
            code = self.session.analyze(f"'{self.pdf}'")
        self.assertEqual(code, cli.EXIT_OK)
        target = self.dir / f"{i18n.t('main.annotated_prefix')}praca.pdf"
        self.assertEqual(self.session.annotated_path, target)
        with fitz.open(target) as doc:
            self.assertEqual([len(list(page.annots() or [])) for page in doc], [0, 1])

    def test_a_failed_analysis_returns_an_error_code(self):
        with mock.patch.object(cli.Session, "_run", return_value=RuntimeError("Brak Javy")):
            self.assertEqual(self.session.analyze(str(self.pdf)), cli.EXIT_FAILED)
        self.assertIn("Brak Javy", self.out.getvalue())

    def test_the_analysis_runs_in_a_folder_of_the_app(self):
        """The extraction empties a folder "images" in the current folder: never the one of the user."""
        seen = {}

        def fake_analysis(**kwargs):
            seen["cwd"] = os.getcwd()
            return mock.Mock(linguistics_errors=[], llm_result=None)

        work = self.dir / "work"
        work.mkdir()
        with mock.patch("app.entry.run_analysis_for_pdf", side_effect=fake_analysis), \
                mock.patch("analysis.modules.llm.config.download_specific_language"), \
                mock.patch.object(cli, "work_dir", return_value=work), \
                mock.patch("common.crash_log.analysis_started"), mock.patch("common.crash_log.analysis_finished"):
            before = os.getcwd()
            self.assertEqual(self.session.analyze(str(self.pdf)), cli.EXIT_OK)
        self.assertEqual(seen["cwd"], str(work))
        self.assertEqual(os.getcwd(), before)


class WithoutQtTest(unittest.TestCase):
    def test_analysis_and_terminal_version_do_not_import_qt(self):
        script = textwrap.dedent(f"""
            import sys
            class Block:
                def find_spec(self, name, path=None, target=None):
                    if name == "PySide6" or name.startswith("PySide6."):
                        raise ImportError("Qt imported: " + name)
            sys.meta_path.insert(0, Block())
            sys.path.insert(0, {str(SRC)!r})
            import app.cli, app.entry, app.pipeline, app.results, app.llm_task, app.llm_process
            import common.annotated_pdf, common.findings, ui.report_pdf
            import analysis.modules.llm.config, analysis.modules.linguistics.run_linguistics
        """)
        result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
