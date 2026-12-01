# -*- mode: python ; coding: utf-8 -*-
"""Lean PyInstaller spec for PyPack (supports onefile and onedir via PYPACK_BUILD_MODE)."""
import os
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent
BUILD_MODE = os.environ.get("PYPACK_BUILD_MODE", "onefile").strip().lower()
if BUILD_MODE not in ("onefile", "onedir"):
    raise ValueError(f"Unsupported PYPACK_BUILD_MODE: {BUILD_MODE}")

EXCLUDES = [
    "unittest", "pydoc", "doctest", "sqlite3",
    "decimal", "_decimal", "_pydecimal",
    "lzma", "_lzma", "_zstd", "bz2", "tarfile",
    "multiprocessing", "asyncio", "concurrent",
    "xmlrpc", "ftplib", "imaplib", "smtplib", "poplib", "telnetlib", "nntplib",
    "venv", "ensurepip", "curses", "idlelib", "turtle", "turtledemo",
    "tkinter.tix", "tkinter.scrolledtext", "tkinter.test", "test",
    "lib2to3", "distutils", "pydoc_data",
    "pdb", "cProfile", "profile", "trace", "tracemalloc",
]

a = Analysis(
    [str(ROOT / "pypack_setup.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[
        (str(ROOT / "assets/pypack-icon.png"), "assets"),
        (str(ROOT / "pypack-bootstrap.ps1"), "."),
        (str(ROOT / "LICENSE"), "."),
        (str(ROOT / "VERSION"), "."),
    ],
    hiddenimports=["tkinter", "tkinter.ttk", "tkinter.messagebox", "tkinter.filedialog"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
    optimize=2,
)

# Drop unused Tcl/Tk timezone data, message catalogs, demos, and stock Tk images
# while keeping encodings and ttk themes intact.
_DROP_DATA_PREFIXES = (
    "_tcl_data/tzdata/",
    "_tcl_data/msgs/",
    "_tk_data/demos/",
    "_tk_data/images/",
    "_tk_data/msgs/",
)
a.datas = [
    entry for entry in a.datas
    if not entry[0].replace("\\", "/").startswith(_DROP_DATA_PREFIXES)
]

pyz = PYZ(a.pure)

if BUILD_MODE == "onedir":
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="PyPack",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=True,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        icon=[str(ROOT / "assets/pypack.ico")],
        hide_console="hide-early",
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        upx_exclude=[],
        name="PyPack",
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name="PyPack",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        upx_exclude=[],
        runtime_tmpdir=None,
        console=True,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        icon=[str(ROOT / "assets/pypack.ico")],
        hide_console="hide-early",
    )
