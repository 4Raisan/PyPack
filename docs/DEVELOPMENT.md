# Development and releases

Use Python 3.10 or newer. The application and offline tests use the standard library; `tkinter` is needed for the GUI.

```sh
python -m unittest discover -s tests -v
python scripts/build_release.py --allow-dirty
```

## `Release/` output layout

The release builder writes an organized, gitignored `Release/` tree:

```text
Release/
├── Portable/
│   ├── Windows/
│   │   ├── PyPack-<ver>-win64-portable.exe     # Lean PyInstaller --onefile
│   │   └── PyPack-<ver>-win64-portable.zip     # Fast --onedir folder + portable.txt
│   ├── Linux/
│   │   ├── PyPack.sh                           # Single-process standalone launcher
│   │   └── PyPack-<ver>-linux-portable.tar.gz  # Portable folder + portable.txt
│   └── macOS/
│       ├── PyPack.command                      # Single-process standalone launcher
│       └── PyPack-<ver>-macos-portable.zip     # Native PyPack.app bundle
├── Setup/
│   ├── Windows/
│   │   ├── PyPack-<ver>-win64-setup.exe        # Inno Setup 6 installer
│   │   └── Install-PyPack.ps1                  # Lightweight PowerShell installer
│   ├── Linux/
│   │   └── PyPack-<ver>-linux-setup.sh         # Installs to ~/.local (+ --uninstall)
│   └── macOS/
│       └── PyPack-<ver>-macos-setup.sh         # Installs to ~/Applications (+ --uninstall)
├── Source/
│   └── PyPack-<ver>-source.zip
└── SHA256SUMS.txt
```

Pass `--flat-dir build/gh-release` to copy every artifact into a flat directory with a flat `SHA256SUMS.txt` for GitHub Releases uploads.

`build_source` refuses a dirty working tree, because `git ls-files` reads the index and the ZIP would otherwise differ from the commit the release points at. Use `--allow-dirty` for local iteration; commit before building anything you intend to publish.

The source ZIP includes `SOURCE_FILES.json`, so an extracted source download can run the same tests and builder without Git or a `.git` directory.

The GUI tests need a display. They skip automatically without one; on headless Linux run them under `xvfb-run -a`, which is what CI does.

## Windows builds & Inno Setup

Install build tools into a dedicated environment and ensure [Inno Setup 6](https://jrsoftware.org/isinfo.php) (`ISCC.exe`) is installed (`winget install --exact --id JRSoftware.InnoSetup`):

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-build.txt
.venv\Scripts\python scripts/build_release.py --windows
```

Verify both Windows portable binaries via `--self-test`:

```powershell
$env:PYPACK_PYTHON = (Get-Command python).Source
$p1 = Start-Process -FilePath "$PWD\Release\Portable\Windows\PyPack-0.3.0-win64-portable.exe" -ArgumentList '--self-test', 'build/runtime-check-onefile.json' -WindowStyle Hidden -Wait -PassThru
if ($p1.ExitCode -ne 0) { throw 'Portable onefile self-test failed' }
Get-Content build/runtime-check-onefile.json
```

[scripts/pypack.spec](scripts/pypack.spec) strips unused stdlib modules and unused Tcl/Tk timezone/demo/catalog files while preserving Tcl encodings, `ttk` themes, the icon, `pypack-bootstrap.ps1`, `LICENSE`, and `VERSION`. [scripts/installer/pypack.iss](scripts/installer/pypack.iss) builds the per-user Inno Setup installer (`PrivilegesRequired=lowest`, optional Desktop shortcut and user `PATH` integration).

## Publish a release

1. Update `VERSION` and add `docs/releases/VERSION.md`. Commit all source, installer scripts, tests, and workflows before building.
2. Push to `main` and wait for **Check PyPack** to pass on Windows, Linux, and macOS with Python 3.10 and 3.14.
3. Run **Build PyPack downloads** from GitHub Actions on `main`. It builds the `Release/` tree on Windows, checks both portable builds via `--self-test`, attests build provenance for every asset, and verifies Unix launchers, setup scripts, and hashes on Linux.
4. Inspect the resulting draft release and artifacts, then publish.

Downloads belong in GitHub Releases. Keep `Release/`, `dist/`, `build/`, and `releases/` out of source commits.
