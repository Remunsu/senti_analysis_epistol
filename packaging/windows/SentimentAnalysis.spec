from pathlib import Path
import sys

from PyInstaller.utils.hooks import (
    collect_all,
    collect_data_files,
    collect_submodules,
    copy_metadata,
)


ROOT = Path(SPECPATH).resolve().parents[1]
BACKEND = ROOT / "backend"
SCRIPTS = ROOT / "scripts"
FRONTEND_DIST = ROOT / "frontend" / "dist"

if not (FRONTEND_DIST / "index.html").is_file():
    raise RuntimeError("Frontend is not built. Run npm run build before PyInstaller.")

sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(SCRIPTS))

datas = [(str(FRONTEND_DIST), "frontend/dist")]
binaries = []
hiddenimports = [
    "model_manager",
    "tkinter",
    "tkinter.ttk",
]

for package in ("config", "corpora", "corpora.migrations"):
    hiddenimports += collect_submodules(package)

for package in (
    "django.contrib.admin.migrations",
    "django.contrib.auth.migrations",
    "django.contrib.contenttypes.migrations",
    "django.contrib.sessions.migrations",
    "rest_framework",
    "django_filters",
    "corsheaders",
):
    hiddenimports += collect_submodules(package)

for package in ("gliner", "pymorphy3", "webview"):
    package_datas, package_binaries, package_hiddenimports = collect_all(package)
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_hiddenimports

datas += collect_data_files("transformers")

for distribution in (
    "Django",
    "djangorestframework",
    "gliner",
    "huggingface-hub",
    "pymorphy3",
    "pywebview",
    "safetensors",
    "tokenizers",
    "torch",
    "transformers",
):
    try:
        datas += copy_metadata(distribution, recursive=True)
    except Exception:
        pass

a = Analysis(
    [str(SCRIPTS / "local_app.py")],
    pathex=[str(ROOT), str(BACKEND), str(SCRIPTS)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "django.contrib.gis",
        "IPython",
        "jupyter",
        "matplotlib",
        "notebook",
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="SentimentAnalysis",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT / "frontend" / "public" / "favicon.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="SentimentAnalysis",
)
