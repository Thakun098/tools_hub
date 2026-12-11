# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Tools Hub — the handcrafted utility launcher.

Produces a one-folder portable build (COLLECT) containing:
  - ToolsHub.exe          (windowed launcher: no console window; startup
                           errors go to hub_startup.log next to the exe)
  - _internal/hub/templates/   (Jinja2 HTML templates)
  - _internal/hub/static/hub/  (CSS + JS assets)
The hub creates plugins/ (user-installed plugins) and data/ beside the exe
at runtime.

Build from a clean venv holding only requirements.txt + pyinstaller
(scripts/build_hub.ps1). Plugins run inside this frozen interpreter, so they
only get flask/requests and the stdlib modules traced here; excludes below
keep stray site-packages out of a build made from a busy interpreter.
"""
import os
from pathlib import Path
from PyInstaller.building.build_main import Analysis, PYZ, EXE, COLLECT

ROOT = Path(SPECPATH).resolve()
HUB_DIR = ROOT / "hub"

datas = [
    (str(HUB_DIR / "templates"), os.path.join("hub", "templates")),
    (str(HUB_DIR / "static"), os.path.join("hub", "static")),
    (str(HUB_DIR / "services" / "core_updater.ps1"), os.path.join("hub", "services")),
]

a = Analysis(
    [str(ROOT / "launcher.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=["flask", "requests", "waitress"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter", "_tkinter", "turtle", "turtledemo", "idlelib",
        "numpy", "PIL", "IPython", "matplotlib", "pandas", "scipy",
        "jupyter", "jupyter_client", "jupyter_core", "ipykernel", "notebook",
        "pytest", "_pytest", "setuptools", "pkg_resources", "pip",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ToolsHub",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="ToolsHub",
)
