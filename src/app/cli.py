"""The terminal version: the same analysis as the window version, without Qt.

    DiplomaChecker-cli                      a session: type or drop the path of a PDF, commands start with /
    DiplomaChecker-cli thesis.pdf [...]     checks the files, writes the annotated PDFs and exits

The annotated PDF is written next to the checked file (or into --out). Exit code: 0 done, 1 an analysis failed,
130 cancelled with Ctrl+C.
"""

import multiprocessing
import os
import sys

# The AI part runs in a child process started from this same executable (app.llm_process): freeze_support() runs it
# and exits, before anything else happens.
multiprocessing.freeze_support()

if not getattr(sys, "frozen", False):        # from source: python src/app/cli.py
    _SRC = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    if _SRC not in sys.path:
        sys.path.insert(0, _SRC)

# before anything imports llama_cpp (analysis.modules.llm.config does on import): the CUDA or the Vulkan library of
# llama.cpp. The AI processes started from here inherit the choice.
from common import gpu_backend
gpu_backend.select()

import logging
import re
import subprocess
import threading
import time
import unicodedata
import warnings
from pathlib import Path
from urllib.parse import unquote, urlparse

import click
from rich.console import Console
from rich.markup import escape
from rich.progress import BarColumn, Progress, SpinnerColumn, TaskProgressColumn, TextColumn, TimeElapsedColumn
from rich.table import Table

from common import i18n
from common.i18n import t
from common.logging_setup import configure_logging, get_log_file_path

logger = logging.getLogger(__name__)

EXIT_OK, EXIT_FAILED, EXIT_CANCELLED = 0, 1, 130

MODES = {"fast": ("szybki", "fast"), "detailed": ("szczegolowy", "detailed")}
LANGS = ("pl", "en")

# id: (Polish name, English name, other accepted names, argument key or None)
COMMANDS = {
    "analyze": ("analizuj", "analyze", ("sprawdz",), "cli.arg_file"),
    "mode": ("tryb", "mode", (), "cli.arg_mode"),
    "lang": ("jezyk-pracy", "thesis-language", ("jezykpracy", "thesis-lang"), "cli.arg_lang"),
    "config": ("config", "config", ("konfiguracja",), "cli.arg_config"),
    "list": ("lista", "list", ("uwagi",), "cli.arg_category"),
    "page": ("strona", "page", (), "cli.arg_page"),
    "open": ("otworz", "open", (), None),
    "save": ("zapisz", "save", (), "cli.arg_path"),
    "locale": ("jezyk", "language", ("lang",), "cli.arg_lang"),
    "images": ("grafiki", "figures", ("obrazy", "images"), "cli.arg_images"),
    "ai": ("ai", "ai", (), "cli.arg_ai"),
    "models": ("modele", "models", (), "cli.arg_models"),
    "help": ("pomoc", "help", ("?", "h"), None),
    "quit": ("wyjdz", "quit", ("exit", "q", "koniec"), None),
}
_ALIASES = {name: cid for cid, (pl, en, other, _arg) in COMMANDS.items() for name in (pl, en, *other)}


def plain(text):
    """Lower case without Polish letters: 'Szczegółowy' -> 'szczegolowy', to compare what the user typed."""
    text = unicodedata.normalize("NFKD", str(text).replace("ł", "l").replace("Ł", "L"))
    return "".join(c for c in text if not unicodedata.combining(c)).casefold().strip()


def is_command(text):
    """'/lista wdowy' is a command, '/home/ola/praca.pdf' (a dropped file on Linux or macOS) is not."""
    if not text.startswith("/"):
        return False
    name = text[1:].split(" ", 1)[0]
    if plain(name) in _ALIASES:
        return True
    return not ("/" in name or "." in name or os.path.exists(clean_path(text)))


def category_names(key, raw):
    """Every name a category can be asked for by: its key and its title in each language ('wdowy', 'widows')."""
    from ui.translations import PHRASES
    titles = [PHRASES[locale].get("finding_categories", {}).get(key, "") for locale in LANGS]
    return {plain(name) for name in (key, raw, *titles) if name}


def command_name(cid):
    pl, en, _other, _arg = COMMANDS[cid]
    return pl if i18n.current_locale() == "pl" else en


def clean_path(text):
    """A path as the user typed it or as the terminal pasted a dropped file: in quotes, with escaped spaces, as a
    file:// address, with ~."""
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        text = text[1:-1]
    elif os.name != "nt":
        text = re.sub(r"\\(.)", r"\1", text)      # "My\ Thesis.pdf" -> "My Thesis.pdf"
    if text.startswith("file://"):
        text = unquote(urlparse(text).path)
        if os.name == "nt" and len(text) > 2 and text[0] == "/" and text[2] == ":":
            text = text[1:]
    return os.path.expanduser(text)


def duration(seconds):
    seconds = int(round(seconds))
    if seconds < 60:
        return f"{seconds} s"
    return f"{seconds // 60} min {seconds % 60:02d} s"


def open_file(path):
    if sys.platform == "win32":
        os.startfile(path)      # noqa: S606 (the user's own file, in the viewer they chose)
        return
    opener = "open" if sys.platform == "darwin" else "xdg-open"
    subprocess.Popen([opener, str(path)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def work_dir():
    """Where the analysis may write its temporary files. The extraction writes (and empties) a folder "images" in the
    current folder: never in the folder of the user, whose thesis may keep its own pictures in "images"."""
    from common.path import DATA_DIR
    path = Path(DATA_DIR) / "work"
    path.mkdir(parents=True, exist_ok=True)
    return path


class Session:
    """The settings of the terminal version and what the last analysis found."""

    def __init__(self, console, mode="fast", language="pl", config_path=None, out_dir=None):
        self.console = console
        self.mode = mode
        self.check_images = True
        self.language = language
        self.config_path = config_path
        self.out_dir = out_dir
        self.cwd = os.getcwd()
        self.pdf_path = None
        self.findings = None
        self.annotated_path = None

    # ------------------------------------------------------------------ messages
    def say(self, text, style=None):
        self.console.print(escape(str(text)), style=style, highlight=False)

    def error(self, text):
        self.say(text, style="red")

    def status_line(self):
        config = Path(self.config_path).name if self.config_path else t("cli.config_default")
        line = t("cli.status", mode=t(f"cli.mode_{self.mode}"), lang=self.language, config=config)
        if self.mode == "detailed":
            from app import cli_ai
            line += t("cli.status_ai", device=cli_ai.short_device())
        return line

    def resolve(self, text):
        path = Path(clean_path(text))
        return path if path.is_absolute() else Path(self.cwd) / path

    # ------------------------------------------------------------------ settings
    def set_mode(self, value):
        wanted = next((mode for mode, names in MODES.items() if plain(value) in names), None)
        if wanted is None:
            self.error(t("cli.bad_value", values=t("cli.mode_values")))
            return False
        if wanted == "detailed":
            from analysis.modules.llm.config import are_ai_models_downloaded, llm_runtime_available
            if not llm_runtime_available():
                self.error(t("cli.detailed_unavailable"))
                return False
            if not are_ai_models_downloaded():
                self.error(t("cli.models_missing"))
                return False
            from app import cli_ai
            cli_ai.ensure_configured(self)
        self.mode = wanted
        return True

    def set_language(self, value):
        if plain(value) not in LANGS:
            self.error(t("cli.bad_value", values=t("cli.lang_values")))
            return False
        self.language = plain(value)
        return True

    def set_config(self, value):
        if plain(value) in ("", "domyslna", "default"):
            self.config_path = None
            return True
        path = self.resolve(value)
        if not path.is_file():
            self.error(t("cli.config_missing", path=path))
            return False
        self.config_path = str(path)
        return True

    # ------------------------------------------------------------------ analysis
    def check_pdf(self, text):
        path = self.resolve(text)
        if not path.is_file():
            self.error(t("cli.file_missing", path=path))
            return None
        if path.suffix.lower() != ".pdf":
            self.error(t("cli.not_pdf", path=path))
            return None
        return path.resolve()

    def analyze(self, text):
        """Check one PDF, write the annotated copy and show the summary. Returns an exit code."""
        path = self.check_pdf(text)
        if path is None:
            return EXIT_FAILED
        self.say(t("cli.analysing", name=path.name, mode=t(f"cli.mode_{self.mode}"), lang=self.language), "bold")
        started = time.monotonic()
        outcome = self._run(path)
        if outcome == "cancelled":
            self.say(t("cli.cancelled"), "yellow")
            return EXIT_CANCELLED
        if isinstance(outcome, BaseException):
            self.error(t("cli.failed", error=outcome))
            self.say(t("cli.log_hint", path=get_log_file_path()), "dim")
            return EXIT_FAILED

        from app.results import report_findings
        self.pdf_path = path
        self.findings = report_findings(outcome)
        self.annotated_path = None
        self.show_summary(time.monotonic() - started)
        code = EXIT_OK if self.save_annotated(self.default_output(path)) else EXIT_FAILED
        llm_result = getattr(outcome, "llm_result", None)
        if isinstance(llm_result, dict) and llm_result:
            if self.mode == "detailed":
                from app import cli_ai
                cli_ai.show_result(self, llm_result)
            self.save_report(path, llm_result)
        return code

    def background(self, first_text, work, poll=None):
        """Run work(report, token) in a thread with a progress bar; Ctrl+C cancels it (a second Ctrl+C ends the
        program). report(value, text) moves the bar (value -1: only the text). poll(stage text) -> (value, text) is
        asked every second instead, when the bar follows something else (the size of a download).
        Returns ("done", result), ("error", exception) or ("cancelled", None)."""
        from common import run_control
        from common.cancellation import AnalysisCancelled, CancelToken

        token = CancelToken()
        outcome = {}
        stage = {"text": first_text}
        progress = Progress(SpinnerColumn(), TextColumn("{task.description}"), BarColumn(), TaskProgressColumn(),
                            TimeElapsedColumn(), console=self.console, transient=True)
        task = progress.add_task(escape(first_text), total=100)

        def report(value, text):
            token.check()
            if text:
                stage["text"] = str(text)
            if poll is not None:
                return
            if value is not None and value >= 0:
                progress.update(task, completed=value, description=escape(stage["text"]))
            else:
                progress.update(task, description=escape(stage["text"]))

        def problem(title, text, _popup=False):
            progress.console.print(escape(t("cli.problem", title=title, text=text)), style="yellow", highlight=False)

        def target():
            run_control.bind(token, report, problem)
            try:
                outcome["result"] = work(report, token)
            except AnalysisCancelled:
                outcome["cancelled"] = True
            except BaseException as e:      # noqa: BLE001 (shown to the user, the log has the trace)
                logger.exception("Background work failed")
                outcome["error"] = e
            finally:
                run_control.unbind()

        thread = threading.Thread(target=target, name="cli-work", daemon=True)
        with progress:
            self.say(t("cli.ctrl_c_hint"), "dim")
            thread.start()
            polled = 0.0
            while thread.is_alive():
                try:
                    thread.join(0.2)
                    if poll is not None and not token.is_cancelled() and time.monotonic() - polled >= 1:
                        polled = time.monotonic()
                        value, text = poll(stage["text"])
                        progress.update(task, completed=value, description=escape(text))
                except KeyboardInterrupt:
                    if token.is_cancelled():
                        raise
                    token.cancel()
                    progress.update(task, description=t("cli.cancelling"))
        if token.is_cancelled() or outcome.get("cancelled"):
            return "cancelled", None
        if "error" in outcome:
            return "error", outcome["error"]
        return "done", outcome.get("result")

    def _run(self, path):
        """The analysis in the background. Returns the FinalReport, the exception that stopped it or "cancelled"."""
        from analysis.modules.llm.config import download_specific_language
        from app.entry import run_analysis_for_pdf
        from common import crash_log

        def work(report, token):
            crash_log.analysis_started(path)
            try:
                download_specific_language(self.language)
                return run_analysis_for_pdf(
                    pdf_path=str(path), config_path=self.config_path, progress_callback=report,
                    use_llm=self.mode == "detailed", language=self.language, check_images=self.check_images,
                    cancel_token=token)
            finally:
                crash_log.analysis_finished()

        previous = os.getcwd()
        os.chdir(work_dir())
        try:
            kind, value = self.background(t("analysis.checking_language"), work)
        finally:
            os.chdir(previous)
        if kind == "cancelled":
            # Ctrl+C in a terminal reaches LanguageTool (Java) too, and it ends: the next analysis starts a new one
            from common import process_guard
            process_guard._close_language_tools()
            return "cancelled"
        return value

    # ------------------------------------------------------------------ output
    def default_output(self, path):
        folder = Path(self.out_dir) if self.out_dir else path.parent
        return folder / f"{t('main.annotated_prefix')}{path.name}"

    def save_annotated(self, target):
        from common.annotated_pdf import write_annotated_pdf
        try:
            Path(target).parent.mkdir(parents=True, exist_ok=True)
            write_annotated_pdf(str(self.pdf_path), self.findings, str(target))
        except Exception as e:      # noqa: BLE001
            logger.exception("Writing the annotated PDF failed")
            self.error(t("cli.save_failed", path=target, error=e))
            return False
        self.annotated_path = Path(target)
        self.say(t("cli.saved", path=target), "green")
        return True

    def save_report(self, path, llm_result):
        from common.path import resource_path
        from ui import report_pdf
        lang = llm_result.get("language", self.language)
        texts = report_pdf.STRINGS.get(lang, report_pdf.STRINGS["pl"])
        folder = Path(self.out_dir) if self.out_dir else path.parent
        target = folder / f"{texts['rep_file_prefix']}{path.name}"
        try:
            report_pdf.build_report_pdf(
                llm_result, path.name, lang, str(target),
                font_regular=resource_path(os.path.join("ui", "assets", "Roboto-Regular.ttf")),
                font_bold=resource_path(os.path.join("ui", "assets", "Roboto-Bold.ttf")),
                logo_path=resource_path(os.path.join("ui", "assets", "logo.png")),
                findings=self.findings,
            )
        except Exception as e:      # noqa: BLE001
            logger.exception("Report generation failed")
            self.error(t("cli.save_failed", path=target, error=e))
            return
        self.say(t("cli.report_saved", path=target), "green")

    # ------------------------------------------------------------------ findings
    def _groups(self):
        from common.findings import assign_finding_ids, group_findings_by_category
        return group_findings_by_category(assign_finding_ids(self.findings))

    @staticmethod
    def category_title(key, raw):
        if not key:
            return t("finding_categories.other")
        phrase = t(f"finding_categories.{key}")
        return phrase if phrase != f"finding_categories.{key}" else (raw or t("finding_categories.other"))

    @staticmethod
    def pages_text(items, limit=12):
        from common.findings import page_ranges
        ranges = page_ranges(sorted({int(item.get("page", 0)) for item in items}))
        parts = [f"{a + 1}–{b + 1}" if b > a else str(a + 1) for a, b in ranges]
        return ", ".join(parts[:limit]) + (", …" if len(parts) > limit else "")

    def show_summary(self, seconds):
        from common.findings import finding_kind, global_finding_text, margin_summary
        groups = self._groups()
        count = sum(len(items) for _key, _raw, items in groups)
        pages = len({int(item.get("page", 0)) for _key, _raw, items in groups for item in items})
        if count:
            self.say(t("cli.done", time=duration(seconds), count=count, pages=pages), "bold green")
            table = Table(box=None, pad_edge=False, show_edge=False, header_style="bold")
            table.add_column(t("cli.col_category"))
            table.add_column(t("cli.col_count"), justify="right")
            table.add_column(t("cli.col_page"), style="dim")
            for key, raw, items in groups:
                table.add_row(escape(self.category_title(key, raw)), str(len(items)), self.pages_text(items))
            self.console.print(table)
        else:
            self.say(t("cli.done_none", time=duration(seconds)), "bold green")

        notes = []
        for item in self.findings:
            if finding_kind(item) == "global":
                notes.append(global_finding_text(item))
        margins = margin_summary(self.findings)
        if margins and margins.get("pages"):
            if margins.get("whole"):
                notes.append(t("cli.margins_whole", bad=len(margins["pages"]), total=margins.get("evaluated") or "?"))
            else:
                notes.append(t("cli.margins", pages=self.pages_text([{"page": p} for p in margins["pages"]])))
        for kind, key in (("raster", "main.raster_findings"), ("caption_source", "main.caption_source_findings")):
            found = sum(1 for item in self.findings if finding_kind(item) == kind)
            if found:
                notes.append(t(key, count=found))
        if notes:
            self.say(t("cli.global_header"), "bold")
            for note in notes:
                self.say(f"  • {note}", "yellow")
        if count:
            self.say(t("cli.list_hint"), "dim")

    def _print_findings(self, items):
        from common.findings import finding_label
        table = Table(box=None, pad_edge=False, show_edge=False, header_style="bold", expand=True)
        table.add_column("#", style="dim", no_wrap=True)
        table.add_column(t("cli.col_page"), justify="right", no_wrap=True)
        table.add_column(t("cli.col_text"), ratio=1, style="cyan")
        table.add_column(t("cli.col_comment"), ratio=2)
        for item in items:
            text = str(item.get("found_text", "") or "")
            table.add_row(finding_label(item), str(int(item.get("page", 0)) + 1),
                          escape(text if len(text) <= 120 else text[:117] + "…"), escape(str(item.get("comment", ""))))
        self.console.print(table)

    def list_findings(self, arg):
        if self.findings is None:
            self.error(t("cli.no_results"))
            return
        groups = self._groups()
        if arg.strip():
            wanted = plain(arg)
            groups = [g for g in groups if any(name.startswith(wanted) for name in category_names(g[0], g[1]))]
            if not groups:
                names = ", ".join(self.category_title(k, r) for k, r, _i in self._groups()) or "—"
                self.error(t("cli.no_category", name=arg.strip(), names=names))
                return
        for key, raw, items in groups:
            self.say(f"{self.category_title(key, raw)} ({len(items)})", "bold")
            self._print_findings(items)

    def page_findings(self, arg):
        if self.findings is None:
            self.error(t("cli.no_results"))
            return
        try:
            page = int(arg.strip())
        except ValueError:
            self.error(t("cli.bad_page"))
            return
        items = [item for _k, _r, group in self._groups() for item in group if int(item.get("page", 0)) == page - 1]
        if not items:
            self.say(t("cli.no_findings_page", page=page))
            return
        self._print_findings(sorted(items, key=lambda item: item.get("finding_id") or 0))

    # ------------------------------------------------------------------ commands
    def help(self):
        self.say(t("cli.help_header"), "bold")
        table = Table(box=None, pad_edge=False, show_edge=False, show_header=False)
        table.add_column(style="cyan", no_wrap=True)
        table.add_column(style="dim", no_wrap=True)
        table.add_column()
        table.add_row(escape(t("cli.help_path")), "", escape(t("cli.help_path_desc")))
        for cid, (_pl, _en, _other, arg) in COMMANDS.items():
            table.add_row(f"/{command_name(cid)}", escape(t(arg)) if arg else "", escape(t(f"cli.cmd_{cid}")))
        self.console.print(table)

    def handle(self, line):
        """One line of the session. Returns False when the session should end."""
        line = line.strip()
        if not line:
            return True
        if not is_command(line):
            self.analyze(line)
            return True
        name, _sep, arg = line[1:].partition(" ")
        cid = _ALIASES.get(plain(name))
        if cid is None:
            self.error(t("cli.unknown_command", command=f"/{name}"))
        elif cid == "quit":
            return False
        elif cid == "help":
            self.help()
        elif cid == "analyze":
            self.analyze(arg) if arg.strip() else self.error(t("cli.no_results"))
        elif cid == "mode":
            if self.set_mode(arg):
                self.say(t("cli.set_mode", mode=t(f"cli.mode_{self.mode}")))
        elif cid == "lang":
            if self.set_language(arg):
                self.say(t("cli.set_lang", lang=self.language))
        elif cid == "config":
            if not arg.strip():
                self.say(self.status_line())
            elif self.set_config(arg):
                self.say(t("cli.set_config", config=self.config_path or t("cli.config_default")))
        elif cid == "locale":
            if plain(arg) not in LANGS:
                self.error(t("cli.bad_value", values=t("cli.lang_values")))
            else:
                i18n.set_locale(plain(arg))
                save_program_locale(plain(arg))
                self.say(t("cli.set_ui"))
        elif cid == "images":
            value = plain(arg)
            if value in t("cli.yes_values").split(",") or value in t("cli.no_values").split(","):
                self.check_images = value in t("cli.yes_values").split(",")
                self.say(t("cli.set_images", state=t("cli.state_on" if self.check_images else "cli.state_off")))
            else:
                self.error(t("cli.bad_value", values=t("cli.arg_images").replace("|", ", ")))
        elif cid == "ai":
            from app import cli_ai
            cli_ai.command(self, arg)
        elif cid == "models":
            from app import cli_ai
            cli_ai.models_command(self, arg)
        elif cid == "list":
            self.list_findings(arg)
        elif cid == "page":
            self.page_findings(arg)
        elif cid in ("open", "save") and self.findings is None:
            self.error(t("cli.no_results"))
        elif cid == "open":
            target = self.annotated_path or self.pdf_path
            try:
                open_file(target)
            except Exception as e:      # noqa: BLE001
                self.error(t("cli.open_failed", path=target, error=e))
        elif cid == "save":
            self.save_annotated(self.resolve(arg) if arg.strip() else self.default_output(self.pdf_path))
        return True


# ---------------------------------------------------------------------------------------------- the interactive part

def make_completer(session):
    from prompt_toolkit.completion import Completer, Completion, PathCompleter, WordCompleter
    from prompt_toolkit.document import Document

    def pdf_or_folder(name):
        return os.path.isdir(name) or name.lower().endswith(".pdf")

    def json_or_folder(name):
        return os.path.isdir(name) or name.lower().endswith(".json")

    pdf_paths = PathCompleter(file_filter=pdf_or_folder, expanduser=True)
    json_paths = PathCompleter(file_filter=json_or_folder, expanduser=True)
    any_paths = PathCompleter(expanduser=True)

    class SessionCompleter(Completer):
        def get_completions(self, document, complete_event):
            text = document.text_before_cursor
            if not text.startswith("/") or ("/" in text[1:].split(" ", 1)[0]):
                yield from pdf_paths.get_completions(document, complete_event)
                return
            name, sep, arg = text[1:].partition(" ")
            if not sep:
                for cid, (pl, en, _other, _arg) in COMMANDS.items():
                    shown = command_name(cid)
                    if any(candidate.startswith(plain(name)) for candidate in (pl, en)):
                        yield Completion(f"/{shown}", start_position=-len(text), display_meta=t(f"cli.cmd_{cid}"))
                return
            cid = _ALIASES.get(plain(name))
            sub = Document(arg, len(arg))
            if cid == "analyze":
                yield from pdf_paths.get_completions(sub, complete_event)
            elif cid == "config":
                yield from json_paths.get_completions(sub, complete_event)
            elif cid == "save":
                yield from any_paths.get_completions(sub, complete_event)
            elif cid in ("mode", "lang", "locale", "images", "ai", "models"):
                pl = i18n.current_locale() == "pl"
                words = {"mode": [names[0] if pl else names[1] for names in MODES.values()],
                         "lang": list(LANGS), "locale": list(LANGS),
                         "images": ["tak", "nie"] if pl else ["yes", "no"],
                         "ai": (["sprawdz", "cpu", "gpu", "profil", "folder"] if pl
                                else ["check", "cpu", "gpu", "profile", "folder"]),
                         "models": ["pobierz"] if pl else ["download"]}[cid]
                yield from WordCompleter(words).get_completions(sub, complete_event)
            elif cid == "list" and session.findings:
                titles = [session.category_title(k, r) for k, r, _i in session._groups()]
                yield from WordCompleter(titles, ignore_case=True, sentence=True).get_completions(sub, complete_event)

    return SessionCompleter()


def interactive(session):
    from prompt_toolkit import PromptSession
    from prompt_toolkit.history import FileHistory
    from prompt_toolkit.styles import Style

    from common.path import DATA_DIR
    from common.version import APP_VERSION

    console = session.console
    console.print(f"[bold]{escape(t('cli.banner', version=APP_VERSION))}[/bold]", highlight=False)
    session.say(t("cli.start_hint"), "dim")

    try:
        history = FileHistory(str(Path(DATA_DIR) / "cli_history"))
    except OSError:
        history = None
    prompt = PromptSession(
        history=history, completer=make_completer(session), complete_while_typing=True,
        bottom_toolbar=lambda: " " + session.status_line(),
        style=Style.from_dict({"bottom-toolbar": "noreverse #888888", "prompt": "bold #6366F1"}),
    )
    last_interrupt = 0.0
    while True:
        console.print()
        try:
            line = prompt.prompt([("class:prompt", "> ")])
        except KeyboardInterrupt:
            if time.monotonic() - last_interrupt < 2:
                return EXIT_OK
            last_interrupt = time.monotonic()
            session.say(t("cli.exit_hint"), "dim")
            continue
        except EOFError:
            return EXIT_OK
        try:
            if not session.handle(line):
                return EXIT_OK
        except KeyboardInterrupt:
            continue


# ---------------------------------------------------------------------------------------------- start

def load_program_locale():
    try:
        from analysis.modules.llm import config
        return config.load_config().get("cli_locale")
    except Exception:       # noqa: BLE001
        return None


def save_program_locale(locale):
    try:
        from analysis.modules.llm import config
        cfg = config.load_config()
        cfg["cli_locale"] = locale
        config.save_config(cfg)
    except Exception:       # noqa: BLE001
        logger.exception("Could not save the language of the terminal version")


def ensure_terms(console, accept, interactive_input):
    from common import license_terms
    if license_terms.is_accepted():
        return True
    if not accept:
        if not interactive_input:
            console.print(escape(t("cli.terms_noninteractive")), style="red", highlight=False)
            return False
        console.print(escape(t("cli.terms_intro")), style="bold", highlight=False)
        console.print(escape(license_terms.read_terms()), highlight=False)
        try:
            answer = console.input(escape(t("cli.terms_question")))
        except (EOFError, KeyboardInterrupt):
            answer = ""
        if plain(answer) not in t("cli.terms_yes").split(","):
            console.print(escape(t("cli.terms_declined")), style="red", highlight=False)
            return False
    license_terms.accept()
    return True


SMOKE_MODULES = [
    "app.entry", "app.pipeline", "app.results", "common.annotated_pdf", "common.process_guard", "ui.report_pdf",
    "analysis.modules.linguistics.run_linguistics", "analysis.modules.redaction.redaction_validator",
    "prompt_toolkit", "rich.progress",
]


def smoke_test():
    """Import everything, load the spaCy models, check that Qt is not in the build. Exit code 0 = OK. For checking a
    build (build_linux.sh): --smoke-test, writes smoke_test.log."""
    import importlib
    import importlib.util
    failures = []
    for name in SMOKE_MODULES:
        try:
            importlib.import_module(name)
        except Exception as e:      # noqa: BLE001
            failures.append(f"import {name}: {e!r}")
    from analysis.modules.llm.config import llm_runtime_available
    if llm_runtime_available():     # cli-cpu, cli-gpu: as the smoke test of the window version
        for name in ("app.cli_ai", "app.llm_process", "common.gpu_check", "llama_cpp", "analysis.modules.llm.similarity",
                     "analysis.modules.llm.get_grade", "analysis.modules.llm.image_analysis.run_image",
                     "analysis.modules.llm.image_analysis.font_checker",
                     "analysis.modules.llm.image_analysis.image_quality_checker"):
            try:
                importlib.import_module(name)
            except Exception as e:      # noqa: BLE001
                failures.append(f"import {name}: {e!r}")
    try:
        import spacy
        for model in ("pl_core_news_lg", "en_core_web_lg"):
            spacy.load(model)
    except Exception as e:      # noqa: BLE001
        failures.append(f"spacy: {e!r}")
    if getattr(sys, "frozen", False) and importlib.util.find_spec("PySide6") is not None:
        failures.append("PySide6 is in the build of the terminal version")
    with open("smoke_test.log", "w", encoding="utf-8") as f:
        f.write("\n".join(failures) if failures else "SMOKE OK")
    return 1 if failures else 0


def _smoke(ctx, _param, value):
    if value and not ctx.resilient_parsing:
        ctx.exit(smoke_test())


def uninstall_program(console, keep_models, remove_data, yes):
    """--uninstall: list what goes, ask unless --yes, and delete once this process has ended."""
    from common import uninstall

    if not uninstall.available():
        console.print(escape(t("cli.uninstall_unavailable")), style="red", highlight=False)
        return EXIT_FAILED
    try:
        plan = uninstall.make_plan(remove_models=not keep_models, remove_data=remove_data)
    except (OSError, ValueError) as e:
        console.print(escape(t("uninstall.failed", error=e)), style="red", highlight=False)
        return EXIT_FAILED
    for path in plan.remove:
        console.print(escape(f"  {path}"), highlight=False, soft_wrap=True)
    console.print(escape(t("uninstall.size", size=f"{plan.size() / 1024 ** 3:.1f}")), highlight=False)
    if not yes:
        try:
            answer = input(t("cli.uninstall_confirm"))
        except (EOFError, KeyboardInterrupt):
            answer = ""
        if answer.strip().lower() != t("cli.uninstall_yes"):
            console.print(escape(t("cli.uninstall_cancelled")), highlight=False)
            return EXIT_CANCELLED
    uninstall.start(plan)
    console.print(escape(t("cli.uninstall_started")), highlight=False)
    return EXIT_OK


def _version(ctx, _param, value):
    if value and not ctx.resilient_parsing:
        from common.version import APP_VERSION
        click.echo(f"DiplomaChecker {APP_VERSION}")
        ctx.exit()


@click.command(context_settings={"help_option_names": ["-h", "--help"]})
@click.argument("pdf", nargs=-1, type=click.Path(dir_okay=False))
@click.option("-m", "--mode", default="fast", help="szybki|szczegolowy (fast|detailed)")
@click.option("-l", "--lang", "language", default="pl", help="Język pracy / thesis language: pl|en")
@click.option("-c", "--config", "config_path", type=click.Path(exists=True, dir_okay=False),
              help="Plik konfiguracyjny (JSON) / configuration file")
@click.option("-o", "--out", "out_dir", type=click.Path(file_okay=False),
              help="Folder na PDF z uwagami (domyślnie obok pracy) / folder for the annotated PDF")
@click.option("--program-lang", "program_locale", type=click.Choice(LANGS),
              help="Język komunikatów programu / language of the program")
@click.option("--no-images", is_flag=True, help="Tryb szczegółowy bez oceny grafik / detailed mode without rating figures")
@click.option("--download-models", is_flag=True,
              help="Pobierz brakujące modele AI przed analizą (cli-cpu, cli-gpu) / download missing AI models first")
@click.option("--accept-terms", is_flag=True, help="Akceptuję licencję i warunki / I accept the terms of use")
@click.option("--uninstall", "remove_app", is_flag=True,
              help="Odinstaluj program (Linux) / uninstall the program (Linux)")
@click.option("--keep-models", is_flag=True, help="Przy --uninstall zostaw modele AI / keep the AI models")
@click.option("--remove-data", is_flag=True, help="Przy --uninstall usuń też ustawienia / also remove the settings")
@click.option("--yes", is_flag=True, help="Przy --uninstall nie pytaj o potwierdzenie / do not ask for confirmation")
@click.option("--version", is_flag=True, expose_value=False, is_eager=True, callback=_version)
@click.option("--smoke-test", is_flag=True, expose_value=False, is_eager=True, hidden=True, callback=_smoke)
def main(pdf, mode, language, config_path, out_dir, program_locale, no_images, download_models, accept_terms,
         remove_app, keep_models, remove_data, yes):
    """DiplomaChecker: bez argumentów rozpoczyna sesję w terminalu; z plikami PDF sprawdza je i kończy działanie.

    Without arguments it starts a terminal session; with PDF files it checks them and exits."""
    from common import crash_log, process_guard

    locale = program_locale or load_program_locale()
    if locale in LANGS:
        i18n.set_locale(locale)
    console = Console(highlight=False)
    crash_log.enable()
    process_guard.install()

    if remove_app:      # before the terms: nobody has to accept them to remove the program
        process_guard.exit_now(uninstall_program(console, keep_models, remove_data, yes))

    interactive_input = sys.stdin.isatty()
    if not ensure_terms(console, accept_terms, interactive_input and not pdf):
        process_guard.exit_now(EXIT_FAILED)

    session = Session(console, out_dir=os.path.abspath(out_dir) if out_dir else None)
    session.check_images = not no_images
    if download_models:
        from app import cli_ai
        if not cli_ai.available():
            console.print(escape(t("cli.ai_unavailable")), style="red", highlight=False)
            process_guard.exit_now(EXIT_FAILED)
        if not cli_ai.download(session):
            process_guard.exit_now(EXIT_FAILED)
    ok = session.set_mode(mode) and session.set_language(language)
    ok = ok and (config_path is None or session.set_config(config_path))
    if not ok:
        process_guard.exit_now(EXIT_FAILED)

    if pdf:
        code = EXIT_OK
        for name in pdf:
            result = session.analyze(name)
            if result == EXIT_CANCELLED:
                code = EXIT_CANCELLED
                break
            code = code or result
            if len(pdf) > 1:
                console.print()
    else:
        code = interactive(session)
    process_guard.exit_now(code)


def run():
    if multiprocessing.current_process().name == "MainProcess":
        configure_logging(console=False)
        # what libraries print on their own goes to the log, not between the results
        logging.captureWarnings(True)
        warnings.simplefilter("default")
        os.environ.setdefault("TQDM_DISABLE", "1")      # the LanguageTool download: the progress bar says it already
        import pymupdf
        pymupdf.set_messages(pylogging=True)
        pymupdf.no_recommend_layout()
    try:
        main(prog_name="DiplomaChecker-cli")
    except Exception:
        logger.exception("Unhandled exception, terminal version terminating")
        raise


if __name__ == "__main__":
    run()
