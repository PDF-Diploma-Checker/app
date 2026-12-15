# -*- mode: python ; coding: utf-8 -*-
# The terminal version (src/app/cli.py): the same analysis as DiplomaChecker.spec, without Qt. Built by
# build_linux.sh cli; the result is dist/cli/DiplomaChecker-cli.
import importlib.util
import os
import sys

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

# collect_* import our own packages, so src/ must be importable (also in the isolated child).
SRC = os.path.join(SPECPATH, "src")
sys.path.insert(0, SRC)
os.environ["PYTHONPATH"] = SRC + os.pathsep + os.environ.get("PYTHONPATH", "")

# the window's icons are not needed, only the fonts and logo of the PDF report and the terms of use
datas = [(f"src/ui/assets/{name}", "ui/assets")
         for name in ("Roboto-Regular.ttf", "Roboto-Bold.ttf", "logo.png", "TERMS.txt")]
binaries = []
hiddenimports = []


def add_all(pkg):
    if importlib.util.find_spec(pkg) is None:
        print(f"[spec] optional package not installed, skipping: {pkg}")
        return
    d, b, h = collect_all(pkg)
    datas.extend(d)
    binaries.extend(b)
    hiddenimports.extend(h)


# Always required
for pkg in ("spacy", "pl_core_news_lg", "en_core_web_lg", "morfeusz2",
            "lingua", "spellchecker", "language_tool_python", "pypdf"):
    add_all(pkg)

# Optional AI runtime (extras cpu/gpu). llama_cpp loads its shared libs via ctypes,
# so PyInstaller only ships them thanks to collect_all.
for pkg in ("llama_cpp", "sentence_transformers"):
    add_all(pkg)

# Our own code
hiddenimports += collect_submodules("analysis")
# of ui only what has no Qt: the phrases and the PDF report
hiddenimports += ["ui", "ui.translations", "ui.styles", "ui.report_pdf"]
hiddenimports += collect_submodules("common")
hiddenimports += collect_submodules("app", filter=lambda n: n not in (
    "app.launcher", "app.cli_launcher", "app.main", "app.setup"))
# only what the app reads at run time: test data and saved results (with the text of real theses) stay out of the build
datas += collect_data_files("analysis", excludes=[
    "**/wyniki/**", "**/evaluation/**", "**/redaction_debug/**", "**/example_img/**", "**/support_scripts/**",
    "modules/redaction/test", "**/*.md",
])

# _internal/VERSION.txt: the APP_VERSION this build was made from. tools/prepare_release_assets.py compares it with
# the release tag, so a build of an old version cannot be published under a new tag.
import re
with open(os.path.join(SRC, "common", "version.py"), encoding="utf-8") as _f:
    _version = re.search(r"^APP_VERSION\s*=\s*[\"']([^\"']+)[\"']", _f.read(), re.M).group(1)
_version_file = os.path.join(workpath, "VERSION.txt")
os.makedirs(workpath, exist_ok=True)
with open(_version_file, "w", encoding="utf-8") as _f:
    _f.write(_version + "\n")
datas.append((_version_file, "."))
datas.append(("LICENSE", "."))
print(f"[spec] building version {_version}")

a = Analysis(
    ["src/app/cli_launcher.py"],
    pathex=["src"],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["PySide6", "shiboken6"],
    noarchive=False,
    optimize=0,
    # plain files next to the executable: a change in our code touches them and not the executable, so an update
    # downloads kilobytes and tools/patch_code.py can change a finished build. Only the libraries stay inside.
    module_collection_mode={"ui": "py", "common": "py", "analysis": "py", "app": "py"},
)
# the Vulkan loader belongs to the graphics driver of the user's computer: a copy from the build machine (the Vulkan SDK)
# could be older than the driver or miss its configuration. llama_cpp/lib_vulkan finds the system's loader at run time.
a.binaries = [b for b in a.binaries if not os.path.basename(b[0]).lower().startswith(("libvulkan.so", "vulkan-1."))]
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="DiplomaChecker-cli",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
)
coll = COLLECT(
    exe, a.binaries, a.datas,
    strip=False, upx=False, name="DiplomaChecker-cli",
)