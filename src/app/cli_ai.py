"""The AI part of the terminal version (variants cli-cpu and cli-gpu): what the window version does in its AI setup
and model download dialogs (ui/ai_setup_dialog.py, ui/model_download_dialog.py), as commands:

    /ai                       the settings and whether the models are there
    /ai sprawdz               check the hardware and use what it recommends
    /ai cpu | /ai gpu [n]     processor, or graphics card with n model layers on it (-1 = all)
    /ai profil pelny|lekki    Gemma 12B or Gemma 4B
    /ai folder <path>         where the models are kept
    /modele pobierz           download the models (Ctrl+C stops, the next download continues)

The settings are the same app_config.json the window version uses.
"""

import logging
import os
from pathlib import Path

from rich.markup import escape

from common.i18n import t

logger = logging.getLogger(__name__)

PROFILE_NAMES = {"full": ("pelny", "full", "dokladny", "12b"), "light": ("lekki", "light", "4b")}
LEVEL_MARKS = {"ok": ("✔", "green"), "warn": ("!", "yellow"), "fail": ("✖", "red"), "info": ("·", "dim")}


def _config():
    from analysis.modules.llm import config
    return config


def available():
    return _config().llm_runtime_available()


def save_settings(**changes):
    config = _config()
    cfg = config.load_config()
    cfg.update(changes)
    config.save_config(cfg)
    config.reload_config()


def device_text(cfg=None):
    cfg = cfg or _config().load_config()
    if cfg.get("device") == "cuda":
        layers = cfg.get("n_gpu_layers", 0)
        return t("cli.ai_device_gpu", layers=t("cli.ai_all_layers") if layers == -1 else layers)
    return t("cli.ai_device_cpu")


def short_device(cfg=None):
    cfg = cfg or _config().load_config()
    return "GPU" if cfg.get("device") == "cuda" else "CPU"


def profile_text(profile):
    return t("ai_setup.profile_light" if profile == "light" else "ai_setup.profile_full")


def models_size(profile=None):
    from common import gpu_check
    return gpu_check.models_size_gb(profile or _config().MODEL_PROFILE)


def show_status(session):
    config = _config()
    cfg = config.load_config()
    session.say(t("cli.ai_header"), "bold")
    session.say("  " + t("cli.ai_device", device=device_text(cfg)))
    session.say("  " + t("cli.ai_profile", profile=profile_text(config.MODEL_PROFILE)))
    session.say("  " + t("cli.ai_folder", path=config.MODEL_DIR))
    status = config.ai_models_status()
    if all(status.values()):
        session.say("  " + t("cli.ai_models_ready"), "green")
    else:
        missing = ", ".join(name for name, present in status.items() if not present)
        session.say("  " + t("cli.ai_models_missing", missing=missing, size=f"{models_size():.0f}"), "yellow")


def check_hardware(session, apply):
    """Show what this computer can do; with apply, save what it recommends (as the first start of the window's AI
    setup does)."""
    from common import gpu_check
    config = _config()
    with session.console.status(escape(t("cli.ai_checking"))):
        report = gpu_check.check_hardware(config.MODEL_DIR)
    for check in report.checks:
        mark, style = LEVEL_MARKS.get(check.level, ("·", "dim"))
        session.console.print(f"  [{style}]{mark}[/{style}] {escape(t(f'hw.{check.id}.{check.level}', **check.params))}",
                              highlight=False)
        fix_key = f"hw.{check.id}.{check.level}_fix"
        fix = t(fix_key, **check.params)
        if fix != fix_key:
            session.say("    " + fix, "dim")
    device = {"device": report.recommended_device, "n_gpu_layers": report.recommended_layers}
    session.say(t("cli.ai_recommended", device=device_text(device), profile=profile_text(report.recommended_profile)),
                "bold")
    if apply:
        save_settings(device=report.recommended_device, n_gpu_layers=report.recommended_layers,
                      model_profile=report.recommended_profile, hardware_configured=True)
        session.say(t("cli.ai_applied"), "green")
    return report


def ensure_configured(session):
    """Before the first download or AI analysis: the hardware has to be looked at once, as in the window version."""
    if not _config().load_config().get("hardware_configured"):
        session.say(t("cli.ai_first_setup"), "bold")
        check_hardware(session, apply=True)


def set_device(session, words):
    from common import gpu_check
    if words[0] == "cpu":
        save_settings(device="cpu", n_gpu_layers=0, hardware_configured=True)
    else:
        if not gpu_check.llama_gpu_support():
            session.error(t("cli.ai_gpu_unsupported"))
            return
        layers = _config().load_config().get("n_gpu_layers") or 25
        if len(words) > 1:
            try:
                layers = int(words[1])
            except ValueError:
                session.error(t("cli.ai_bad_layers"))
                return
        save_settings(device="cuda", n_gpu_layers=layers, hardware_configured=True)
    session.say(t("cli.ai_device", device=device_text()))


def set_profile(session, value):
    from app.cli import plain
    profile = next((name for name, names in PROFILE_NAMES.items() if plain(value) in names), None)
    if profile is None:
        session.error(t("cli.ai_usage"))
        return
    save_settings(model_profile=profile)
    session.say(t("cli.ai_profile", profile=profile_text(profile)))


def set_folder(session, value):
    config = _config()
    path = session.resolve(value)
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError:
        session.error(t("cli.ai_folder_unwritable", path=path))
        return
    # the default folder is kept as "" so that moving the app folder moves the models with it
    chosen = "" if path.resolve() == Path(config.default_model_dir()).resolve() else str(path)
    save_settings(model_dir=chosen)
    session.say(t("cli.ai_folder", path=config.MODEL_DIR))


def command(session, arg):
    """/ai [...]"""
    from app.cli import plain
    if not available():
        session.error(t("cli.ai_unavailable"))
        return
    words = arg.split(None, 1)
    first = plain(words[0]) if words else ""
    rest = words[1] if len(words) > 1 else ""
    if not first:
        show_status(session)
    elif first in ("sprawdz", "check"):
        check_hardware(session, apply=True)
    elif first in ("cpu", "gpu"):
        set_device(session, [first, *rest.split()])
    elif first in ("profil", "profile", "model"):
        set_profile(session, rest)
    elif first in ("folder", "katalog", "dir"):
        if rest.strip():
            set_folder(session, rest)
        else:
            session.say(t("cli.ai_folder", path=_config().MODEL_DIR))
    else:
        session.error(t("cli.ai_usage"))


def models_command(session, arg):
    """/modele [pobierz]"""
    from app.cli import plain
    if not available():
        session.error(t("cli.ai_unavailable"))
        return True
    word = plain(arg)
    if not word:
        show_status(session)
        return True
    if word in ("pobierz", "download"):
        return download(session)
    session.error(t("cli.models_usage"))
    return True


def _folder_size(path):
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def download(session):
    """Download the models that are missing, with the size downloaded so far on the progress bar. True when the models
    are there afterwards."""
    from common import gpu_check
    config = _config()
    ensure_configured(session)
    if config.are_ai_models_downloaded():
        session.say(t("cli.models_already"), "green")
        return True
    profile = config.MODEL_PROFILE
    folder = Path(config.MODEL_DIR)
    free = gpu_check.free_space_gb(folder)
    present_gb = _folder_size(folder) / 1024 ** 3 if folder.is_dir() else 0.0
    needed = max(gpu_check.needed_free_gb(profile) - present_gb, 0.0)
    if 0 < free < needed:
        session.error(t("cli.models_low_space", path=folder, free=f"{free:.0f}", needed=f"{needed:.0f}"))
        return False
    total_gb = gpu_check.models_size_gb(profile)
    session.say(t("cli.models_downloading", path=folder, size=f"{total_gb:.0f}"), "bold")

    def size_progress(stage):
        done = _folder_size(folder) / 1024 ** 3
        return min(done / total_gb * 100, 99), t("cli.models_progress", stage=stage, done=done, total=total_gb)

    kind, value = session.background(t("progress.download_gemma"),
                                     lambda report, token: config.download_ai_models_with_progress(report),
                                     poll=size_progress)
    if kind == "cancelled":
        session.say(t("cli.models_cancelled"), "yellow")
        return False
    if kind == "error":
        session.error(t("cli.models_failed", error=value))
        return False
    if not config.are_ai_models_downloaded():
        session.error(t("cli.models_failed", error=t("cli.ai_models_missing", missing="?", size=f"{total_gb:.0f}")))
        return False
    session.say(t("cli.models_done"), "green")
    return True


def show_result(session, llm_result):
    """The content grade (and why it is missing) after a detailed analysis."""
    failure = llm_result.get("analysis_error")
    if isinstance(failure, dict):
        session.error(t("cli.ai_failed", stage=failure.get("stage", "?"), error=failure.get("error", "?")))
        if failure.get("hint"):
            session.say(str(failure["hint"]), "dim")
    elif llm_result.get("gpu_layers_fallback") is not None:
        session.say(t("main.ai_gpu_fallback", layers=llm_result["gpu_layers_fallback"]), "yellow")
    grade = llm_result.get("content_grade")
    if grade is None:
        return
    if isinstance(grade, dict):
        value, maximum = grade.get("grade", 0), grade.get("max_grade", 100) or 100
    else:
        value, maximum = grade, 100

    def number(x):
        try:
            x = float(x)
        except (TypeError, ValueError):
            return str(x)
        return f"{x:.0f}" if x == int(x) else f"{x:.1f}"

    session.say(t("cli.grade", grade=number(value), max=number(maximum)), "bold")
    if isinstance(grade, dict):
        session.say("  " + t("main.off_topic", count=grade.get("off_topic_sections", 0), percent=grade.get("p_off", 0)))
        for heading in grade.get("off_topic_headings", []) or []:
            session.say(f"    • {heading}", "yellow")
        if grade.get("purpose_score") is not None:
            session.say("  " + t("cli.purpose", score=number(grade["purpose_score"])))
        if grade.get("purpose_reason"):
            session.say("    " + str(grade["purpose_reason"]), "dim")
