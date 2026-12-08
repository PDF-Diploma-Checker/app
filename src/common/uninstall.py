"""Removing a built app on Linux: the window version and the terminal version.

Only what the app itself created is listed, by name: the models folder may be shared with other programs
(~/models also holds those of Ollama), and so may the settings folder. A folder is removed as a whole only when
nothing but the app writes there; otherwise it goes only once it is empty.

The files are deleted by a small shell script that waits for the app to close: a built app loads parts of itself
while it runs.
"""

import logging
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from common import path as app_path, process_guard

logger = logging.getLogger(__name__)

# entries of the app folder; "data" (settings, history) and "models" are removed only when asked for
APP_ENTRIES = ("_internal", "images", "logs", ".update", ".write_test")
DESKTOP_ENTRY = Path(".local") / "share" / "applications" / "diplomachecker.desktop"

# $1 is the process to wait for; then the paths to delete, "--", and the folders to remove if they are empty
_SCRIPT = """
pid="$1"; shift
while kill -0 "$pid" 2>/dev/null; do sleep 0.2; done
while [ $# -gt 0 ] && [ "$1" != "--" ]; do rm -rf -- "$1"; shift; done
[ $# -gt 0 ] && shift
for folder in "$@"; do rmdir -- "$folder" 2>/dev/null; done
exit 0
"""


@dataclass
class Plan:
    remove: list = field(default_factory=list)          # files and folders deleted with their content
    if_empty: list = field(default_factory=list)        # folders removed only when nothing is left in them

    def size(self):
        """Bytes the removal frees."""
        total = 0
        for entry in self.remove:
            if entry.is_dir() and not entry.is_symlink():
                total += sum(f.stat().st_size for f in entry.rglob("*") if f.is_file() and not f.is_symlink())
            elif entry.is_file():
                total += entry.stat().st_size
        return total


def available():
    """Only a built app on Linux can remove itself (Windows has its own ways, a source checkout is not installed)."""
    return sys.platform.startswith("linux") and bool(getattr(sys, "frozen", False))


def app_folder():
    return Path(sys.executable).resolve().parent


def model_files(model_dir):
    """The model files and folders the app downloads into `model_dir`, and the folders it creates for them."""
    from analysis.modules.llm import config

    model_dir = Path(model_dir)
    groups = {
        config.GEMMA_SUBDIR: (config.GEMMA_FILE,),
        config.LIGHT_SUBDIR: (config.LIGHT_FILE,),
        config.VISION_SUBDIR: (config.VISION_FILE, config.VISION_MMPROJ_FILE),
    }
    files = [model_dir / name for name in config.REPLACED_MODEL_FILES]
    folders = []
    for subdir, names in groups.items():
        files += [model_dir / subdir / name for name in names]
        # the notes huggingface_hub keeps next to a download it made
        files.append(model_dir / subdir / ".cache")
        folders.append(model_dir / subdir)
    embeddings = model_dir / "embeddings"
    files.append(embeddings / config.EMBEDDING_MODEL.split("/")[-1])
    folders += [embeddings, model_dir]
    return files, folders


def known_model_dirs():
    from analysis.modules.llm import config

    dirs = [config.MODEL_DIR, app_path.DEFAULT_MODEL_DIR, app_path.LEGACY_MODEL_DIR]
    return list(dict.fromkeys(Path(d) for d in dirs))


def make_plan(folder=None, executable=None, remove_models=True, remove_data=False, model_dirs=None, home=None,
              legacy_dirs=None):
    """What removing the app in `folder` deletes. Raises ValueError when `folder` does not hold a built app."""
    folder = Path(folder) if folder else app_folder()
    executable = executable or Path(sys.executable).name
    home = Path(home) if home else Path.home()
    if folder in (home, Path(folder.anchor)) or not (folder / "_internal").is_dir() or not (folder / executable).is_file():
        raise ValueError(f"Not the folder of the app: {folder}")

    plan = Plan()
    plan.remove = [folder / executable] + [folder / name for name in APP_ENTRIES]

    entry = home / DESKTOP_ENTRY
    try:
        if str(folder / executable) in entry.read_text(encoding="utf-8"):     # not the entry of another copy
            plan.remove.append(entry)
    except OSError:
        pass

    # downloads of the language checker: fetched again by any copy that needs them
    plan.remove += [home / app_path.APP_NAME / "LanguageTool", folder / "data" / "LanguageTool"]

    if remove_models:
        for model_dir in model_dirs if model_dirs is not None else known_model_dirs():
            files, folders = model_files(model_dir)
            plan.remove += files
            plan.if_empty += folders

    if remove_data:
        config_dir, data_dir, log_dir = legacy_dirs or (
            app_path._LEGACY_CONFIG_DIR, app_path._LEGACY_DATA_DIR, app_path.LEGACY_LOG_DIR)
        plan.remove.append(folder / "data")
        # by name: these folders hold other things too (a developer's keys, a copy installed inside the data folder)
        plan.remove += [config_dir / "app_config.json", config_dir / "DiplomaChecker.conf",
                        home / app_path.APP_NAME / "index.json", log_dir]
        plan.remove += [data_dir / name for name in
                        ("index.json", "run_history.json", "approved_dictionary.json", "assistant", "output")]
        plan.if_empty += [config_dir, data_dir]

    plan.remove = [p for p in dict.fromkeys(plan.remove) if p.exists() or p.is_symlink()]
    # the deepest first: a folder is empty only once the folders inside it are gone
    plan.if_empty = sorted(dict.fromkeys(plan.if_empty + [home / app_path.APP_NAME, folder]),
                           key=lambda p: len(p.parts), reverse=True)
    return plan


def _environment():
    """The environment of the system, without the libraries of the build (/bin/sh must not load them)."""
    env = dict(os.environ)
    original = env.pop("LD_LIBRARY_PATH_ORIG", None)
    if original is not None:
        env["LD_LIBRARY_PATH"] = original
    else:
        env.pop("LD_LIBRARY_PATH", None)
    return env


def start(plan, wait_for=None):
    """Delete what `plan` lists once the process `wait_for` (this one by default) has ended. The caller quits."""
    arguments = [str(wait_for or os.getpid()), *map(str, plan.remove), "--", *map(str, plan.if_empty)]
    logger.info("Uninstalling: %s", ", ".join(map(str, plan.remove)))
    helper = subprocess.Popen(["/bin/sh", "-c", _SCRIPT, "uninstall", *arguments], env=_environment(), cwd="/",
                              start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)
    process_guard.spare(helper.pid)         # the app ends its child processes when it closes, not this one
    return helper
