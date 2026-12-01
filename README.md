# PyPack

<p align="center"><img src="assets/pypack-logo.png" alt="PyPack" width="440"></p>

A fast, compact Python package manager. Search PyPI, check one or several packages, then install, upgrade, or uninstall them. Fix `pip`, manage virtual environments, or update outdated packages from the same lightweight window.

## Download

The latest release is **0.3.0**, featuring a low-memory streaming PyPI index, single-process Unix launchers, High-DPI Windows rendering, Portable Mode, and organized **Portable** and **Setup** downloads for every platform from the [latest release](https://github.com/4Raisan/PyPack/releases/latest).

### Portable (no installation required)

| Platform | Download | Best for | Start |
| --- | --- | --- | --- |
| Windows 64-bit (single file) | [PyPack-0.3.0-win64-portable.exe](https://github.com/4Raisan/PyPack/releases/latest/download/PyPack-0.3.0-win64-portable.exe) | USB drives & one-file sharing | Double-click the executable. |
| Windows 64-bit (fast folder) | [PyPack-0.3.0-win64-portable.zip](https://github.com/4Raisan/PyPack/releases/latest/download/PyPack-0.3.0-win64-portable.zip) | Fastest startup (no temp unpack) | Extract and run `PyPack.exe` (`portable.txt` included). |
| Linux (single file) | [PyPack.sh](https://github.com/4Raisan/PyPack/releases/latest/download/PyPack.sh) | Minimal single-file launcher (~145 KB) | Run `sh PyPack.sh`. |
| Linux (portable folder) | [PyPack-0.3.0-linux-portable.tar.gz](https://github.com/4Raisan/PyPack/releases/latest/download/PyPack-0.3.0-linux-portable.tar.gz) | Self-contained folder with `PyPack-data/` | Extract and run `sh pypack-setup.sh`. |
| macOS (single file) | [PyPack.command](https://github.com/4Raisan/PyPack/releases/latest/download/PyPack.command) | Minimal launcher (~145 KB) | Run `chmod +x PyPack.command`, then double-click. |
| macOS (app bundle) | [PyPack-0.3.0-macos-portable.zip](https://github.com/4Raisan/PyPack/releases/latest/download/PyPack-0.3.0-macos-portable.zip) | Native `PyPack.app` with app icon | Unzip and drag `PyPack.app` anywhere. |

### Setup (installers with shortcuts & uninstall)

| Platform | Download | What it installs |
| --- | --- | --- |
| Windows 64-bit | [PyPack-0.3.0-win64-setup.exe](https://github.com/4Raisan/PyPack/releases/latest/download/PyPack-0.3.0-win64-setup.exe) | Per-user installer (Start Menu, optional Desktop shortcut & PATH, Add/Remove Programs uninstaller). |
| Windows script | [Install-PyPack.ps1](https://github.com/4Raisan/PyPack/releases/latest/download/Install-PyPack.ps1) | Lightweight PowerShell setup (`-AddToPath`, `-Uninstall`) beside the portable ZIP/EXE. |
| Linux | [PyPack-0.3.0-linux-setup.sh](https://github.com/4Raisan/PyPack/releases/latest/download/PyPack-0.3.0-linux-setup.sh) | Installs to `~/.local/share/pypack`, `~/.local/bin/pypack`, and desktop menu (`--uninstall` supported). |
| macOS | [PyPack-0.3.0-macos-setup.sh](https://github.com/4Raisan/PyPack/releases/latest/download/PyPack-0.3.0-macos-setup.sh) | Installs `PyPack.app` to `~/Applications` and `~/.local/bin/pypack` (`--uninstall` supported). |

Windows bundles a Python-install helper and trimmed Tcl/Tk runtime; it detects Python 3.10+ or offers to install/select it when missing. Linux and macOS require Python 3.10+ and `tkinter`.

### Portable Mode

Place an empty `portable.txt` file next to `PyPack.exe` or `pypack_setup.py` (included automatically in the portable archives) or set `PYPACK_PORTABLE=1`. PyPack will store its cache and rotating logs in `./PyPack-data/` beside the app instead of writing to `%LOCALAPPDATA%` or `~`.

Verify downloads against [SHA256SUMS.txt](https://github.com/4Raisan/PyPack/releases/latest/download/SHA256SUMS.txt).

## Use

1. Open PyPack and search for a package, such as `panda`.
2. Check the packages you want to install.
3. Click **Install** and follow the Activity log.

The window starts compact; the empty results table takes no space. Activity shows the exact Python interpreter receiving packages. Opening PyPack does not upgrade packages automatically.

Search corrects mistyped names, so `numpi` finds numpy and `reqeusts` finds requests. Each result shows its 30-day download count, and names outside the published top-download list are highlighted in amber. Check package names carefully: popularity and spelling suggestions do not establish that a package is safe.

**Stop** cancels a running install or upgrade and attempts to stop the pip process tree; closing the window also requests cancellation. After installing or upgrading, PyPack runs `pip check` and reports any dependency conflicts.

**Installed** lists everything in the target environment with its version. Check rows to **Upgrade** just those packages, or **Uninstall** them (PyPack asks first). `pip`, `setuptools` and `wheel` are shown greyed out and cannot be checked for removal, because pip needs them to keep working.

Activate a virtual environment before launching to use it, or click **New venv** to create one and switch to it without leaving the window. OS-managed Python and read-only `site-packages` both require a virtual environment; PyPack detects each and says so. You can also set `PYPACK_PYTHON` to a Python executable path.

Activity is also written to a rotating log (and kept to the latest 2,000 lines in the UI): `%LOCALAPPDATA%\PyPack\logs\pypack.log`, `~/Library/Application Support/PyPack/logs/pypack.log` on macOS, and `~/.local/share/pypack/logs/pypack.log` on Linux (or `./PyPack-data/logs/pypack.log` in Portable Mode).

## Performance & Footprint

- **Streaming PyPI index & conditional refresh:** Streams `/simple/` JSON in chunks (`~56 MB` peak instead of `~357 MB` full `json.loads()`), sends `If-None-Match` (`ETag`) so unchanged 12-hour refreshes return `304 Not Modified`, and stores the index as a compact flat UTF-8 buffer scanned at C speed (`~27 MB` steady RAM instead of `~86 MB`).
- **Minimal subprocess churn:** Queries `pip` version inside the interpreter discovery probe, lists installed distributions via stdlib `importlib.metadata`, caches installed package sets between searches, batches multi-package version checks, and upgrades only outdated packages in `Update all`.
- **Lean builds & low idle CPU:** Unix launchers execute `pypack_setup.py` in a single Python process, the GUI adapts idle polling from `30 ms` to `250 ms` (**8× fewer idle wakeups**), and the trimmed PyInstaller bundle strips unused stdlib/Tcl/Tk data.

## How it works

![PyPack architecture](assets/architecture.svg)

## Run from source

Keep `pypack_setup.py`, `PyPack-Setup.bat`, `pypack-bootstrap.ps1`, `pypack-setup.sh`, `VERSION`, and `assets` together. On Windows, double-click `PyPack-Setup.bat`; on Linux/macOS, run `sh pypack-setup.sh`.

```text
python pypack_setup.py --gui
python pypack_setup.py search panda
python pypack_setup.py install pandas pillow
python pypack_setup.py uninstall pillow
python pypack_setup.py list
python pypack_setup.py fix
python pypack_setup.py update-all
python pypack_setup.py --version
python pypack_setup.py --help
```

`search` and `list` print JSON, so they can be piped to other tools. Exit codes: 0 success, 1 operational failure, 2 invalid arguments. `--gui --update` explicitly upgrades outdated packages at startup.

## Verification

Run `python -m unittest discover -s tests -v` for offline checks covering command routing, interpreter selection, protected and read-only environments, streaming/ETag index caching, flat-index search parity, portable mode, install/upgrade/uninstall failures, cancellation, GUI interaction, and `Release/` packaging. Nothing installs or upgrades a package, and no test contacts PyPI.

GitHub Actions runs these checks on Windows, Linux, and macOS with Python 3.10 and 3.14, using a virtual display on Linux. The release workflow builds the Windows portable EXE, portable ZIP, and Inno Setup installer, verifies bundled icons and Tcl/Tk via `--self-test`, attests build provenance for every asset, and checks Unix launchers and setup scripts.

A native desktop session and clean-machine Python installation still require manual validation. Windows executables are unsigned — see [SECURITY.md](SECURITY.md) for how to verify downloads with `SHA256SUMS.txt` and `gh attestation verify`.

## Build `Release/` downloads

Run `python scripts/build_release.py` to generate the organized `Release/` folder:

```text
Release/
├── Portable/   # Windows (.exe, .zip), Linux (PyPack.sh, .tar.gz), macOS (PyPack.command, .zip)
├── Setup/      # Windows (Inno Setup .exe, Install-PyPack.ps1), Linux (.sh), macOS (.sh)
├── Source/     # PyPack-<version>-source.zip
└── SHA256SUMS.txt
```

On Windows, install `requirements-build.txt` and [Inno Setup 6](https://jrsoftware.org/isinfo.php), then run `python scripts/build_release.py --windows`. Generated binaries stay gitignored in `Release/` and ship via GitHub Releases.

See [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) for build commands and the release checklist. Built with [PyInstaller](https://pyinstaller.org/en/stable/usage.html) and [Inno Setup](https://jrsoftware.org/isinfo.php). [MIT licensed](LICENSE).
