#!/usr/bin/env python3
"""PyPack - pip/pip-essentials fixer + any-library installer.
Fix pip, update everything, search + install any PyPI lib.
Only stdlib + tkinter. Win/Mac/Linux. Bare-PC boot via PyPack-Setup launchers.
"""
import sys, os, subprocess, threading, platform, webbrowser, json, queue, tempfile, re, shutil
import difflib, gzip, io, time, zlib
import http.client
from pathlib import Path
import urllib.request as urlreq

APP = "PyPack"
FROZEN = getattr(sys, "frozen", False)
PYS = None if FROZEN else (sys.executable or "python3")
_TARGET_INFO = None
_RUN_LOCK = threading.RLock()
OS = platform.system()  # Windows, Darwin, Linux
_PIPVER = None  # cache: pip version changes only after ensure_essentials
_INSTALLED_CACHE = None
_ACTIVE = None  # child process that cancel_current() can kill
_ACTIVE_LOCK = threading.Lock()
_CANCEL = threading.Event()  # also stops multi-package loops between subprocesses
_INDEX_TTL = 43200  # 12h; an older index is still served when PyPI is unreachable
_VERSION = None
_INDEX_NAMES = None
_POPULAR = None
_LOGGER = None


def app_dir():
    """Directory beside the executable (frozen) or script (source)."""
    if FROZEN:
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def is_portable():
    """Portable mode keeps cache/logs next to the app instead of user AppData/home."""
    env = os.environ.get("PYPACK_PORTABLE", "").strip().lower()
    if env in ("1", "true", "yes"):
        return True
    if env in ("0", "false", "no"):
        return False
    base = app_dir()
    return (base / "portable.txt").is_file() or (base / "portable").is_file()


def resource_path(name):
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / name


def app_version():
    global _VERSION
    if _VERSION is None:
        try:
            _VERSION = resource_path("VERSION").read_text(encoding="utf-8").strip() or "0.0.0"
        except OSError:
            _VERSION = "0.0.0"
    return _VERSION


def user_agent():
    return f"{APP}/{app_version()}"


def data_dir():
    """Per-user application directory, or adjacent PyPack-data in portable mode."""
    if is_portable():
        return app_dir() / "PyPack-data"
    if OS == "Windows":
        return Path(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")) / "PyPack"
    if OS == "Darwin":
        return Path.home() / "Library" / "Application Support" / "PyPack"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "pypack"


def cache_dir():
    if is_portable():
        return data_dir() / "cache"
    if OS == "Windows":
        return data_dir() / "cache"
    if OS == "Darwin":
        return Path.home() / "Library" / "Caches" / "PyPack"
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "pypack"


def log_dir():
    return data_dir() / "logs"


def legacy_cache(name):
    """Caches written before 0.1.2 lived loose in LOCALAPPDATA/home."""
    return Path(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")) / name


_NORMALIZE = re.compile(r"[-_.]+")


def normalize(name):
    """PEP 503 project-name comparison key."""
    return _NORMALIZE.sub("-", name).lower()


def run(cmd, timeout=180):
    """Run cmd list, return (ok, out+err). Uses current Python when pip."""
    global _ACTIVE
    if _CANCEL.is_set():
        return False, "Cancelled."
    try:
        options = {}
        if OS == "Windows":
            options["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            options["start_new_session"] = True  # own process group, so Stop kills pip's children too
        environment = os.environ.copy()
        if FROZEN:
            environment.pop("PYTHONHOME", None)
            environment.pop("PYTHONPATH", None)
        with _RUN_LOCK:
            if FROZEN and OS == "Windows":
                import ctypes
                ctypes.windll.kernel32.SetDllDirectoryW(None)
            try:
                process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                           text=True, encoding="utf-8", errors="replace",
                                           env=environment, **options)
                with _ACTIVE_LOCK:
                    _ACTIVE = process
                try:
                    out, err = process.communicate(timeout=timeout)
                except subprocess.TimeoutExpired:
                    kill_tree(process)
                    out, err = process.communicate()
                    return False, f"timed out after {timeout}s\n{(out or '') + (err or '')}"
                return process.returncode == 0, (out or "") + (err or "")
            finally:
                with _ACTIVE_LOCK:
                    _ACTIVE = None
                if FROZEN and OS == "Windows":
                    ctypes.windll.kernel32.SetDllDirectoryW(str(getattr(sys, "_MEIPASS", "")))
    except Exception as e:
        return False, str(e)


def kill_tree(process):
    """Kill a child and its descendants; pip spawns build backends of its own."""
    if process.poll() is not None:
        return
    try:
        if OS == "Windows":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)],
                           capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            import signal
            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
    except Exception:
        try:
            process.kill()
        except Exception:
            pass


def cancel_current():
    """Stop the running package operation. Returns True if a child was killed."""
    _CANCEL.set()
    with _ACTIVE_LOCK:
        process = _ACTIVE
    if process is None or process.poll() is not None:
        return False
    kill_tree(process)
    return True

def pip_cmd(*args):
    if not PYS:
        raise RuntimeError("Choose a Python interpreter first.")
    return [PYS, "-m", "pip", "--disable-pip-version-check", "--no-input", *args]

def index_url():
    """pip's configured index, so a private mirror is not reported as offline."""
    return (os.environ.get("PIP_INDEX_URL") or "https://pypi.org/simple/").rstrip("/") + "/"

def has_net(timeout=6):
    url = index_url()
    try:  # HEAD probe avoids downloading the multi-megabyte simple index body
        req = urlreq.Request(url, method="HEAD", headers={"User-Agent": user_agent()})
        r = urlreq.urlopen(req, timeout=timeout)
        r.read(64)
        r.close()
        return True
    except urlreq.HTTPError as err:
        if err.code not in (405, 501):
            return False
    except Exception:
        return False
    try:  # fallback for mirrors rejecting HEAD
        r = urlreq.urlopen(url, timeout=timeout)
        r.read(64)
        r.close()
        return True
    except Exception:
        return False

def py_ver():
    return _TARGET_INFO["version"] if _TARGET_INFO else platform.python_version()

def pip_ver(refresh=False):
    """pip version, cached so each GUI log line doesn't spawn a subprocess."""
    global _PIPVER
    if _PIPVER is not None and not refresh:
        return _PIPVER
    ok, out = run(pip_cmd("--version"), timeout=15)
    if ok and out:
        try:
            _PIPVER = out.split()[1]
        except Exception:
            _PIPVER = out.strip()[:40]
    else:
        _PIPVER = "missing"
    return _PIPVER

def _file_log(message):
    """The frozen exe hides its console, so this is the only durable record of a failure."""
    global _LOGGER
    if _LOGGER is None:
        import logging.handlers
        try:
            directory = log_dir()
            directory.mkdir(parents=True, exist_ok=True)
            handler = logging.handlers.RotatingFileHandler(
                directory / "pypack.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
            logger = logging.getLogger("pypack")
            logger.setLevel(logging.INFO)
            logger.addHandler(handler)
            logger.propagate = False
            _LOGGER = logger
        except OSError:
            _LOGGER = False  # tried and failed; do not retry on every line
    if _LOGGER:
        _LOGGER.info(message)

def log_fn(msg, widget=None):
    msg = str(msg)
    print(msg, flush=True)
    _file_log(msg)
    if widget is not None:
        try:
            widget.after(0, lambda: (_w(widget, msg)))
        except Exception:
            pass

def _w(widget, msg):
    widget.configure(state="normal")
    widget.insert("end", msg + "\n")
    try:
        lines = int(widget.index("end-1c").split(".")[0])
        if lines > 2000:
            widget.delete("1.0", "501.0")
    except Exception:
        pass
    widget.see("end")
    widget.configure(state="disabled")

def can_modify_environment(log=log_fn):
    """Respect OS-managed Python and read-only site-packages; override neither."""
    import sysconfig
    if _TARGET_INFO:
        managed = _TARGET_INFO["managed"]
        writable = _TARGET_INFO.get("writable", True)
    else:
        marker = os.path.join(sysconfig.get_path("stdlib"), "EXTERNALLY-MANAGED")
        managed = sys.prefix == sys.base_prefix and os.path.isfile(marker)
        site = sysconfig.get_path("purelib")
        writable = not os.path.isdir(site) or os.access(site, os.W_OK)
    if managed:
        log("!! This Python is managed by the operating system; packages cannot go into it.")
    elif not writable:
        log("!! site-packages is not writable for this Python (often an all-users install).")
    else:
        return True
    log("   Use New venv in the PyPack window, or run:")
    log(f'   "{PYS}" -m venv .venv')
    log("   then activate that environment and run PyPack from it.")
    return False

def check_dependencies(log=log_fn):
    """Surface broken requirements after an install or bulk upgrade."""
    ok, out = run(pip_cmd("check"), timeout=120)
    if ok:
        return True
    log("!! Dependency conflicts reported by pip check:")
    log(out.strip()[-1500:] or "   (no detail)")
    return False

def ensure_essentials(log=log_fn, progress=None):
    """Replaces 'after python': ensure pip + upgrade pip/setuptools/wheel."""
    def say(m, p=None):
        log(m)
        if progress:
            try:
                progress(p or m)
            except Exception:
                pass
    if not can_modify_environment(log):
        return False
    say("Checking internet...", "Checking internet")
    if not has_net():
        say("!! OFFLINE - connect to internet and retry.")
        return False
    say("Internet OK. Checking pip...", "Checking pip")
    run([PYS, "-m", "ensurepip", "--upgrade"], timeout=120)
    # bootstrap via get-pip.py if still no pip
    ok, _ = run(pip_cmd("--version"), timeout=30)
    if not ok:
        say("pip missing, installing it...", "Installing pip")
        try:
            with tempfile.TemporaryDirectory(prefix="pypack-pip-") as directory:
                script = os.path.join(directory, "get-pip.py")
                urlreq.urlretrieve("https://bootstrap.pypa.io/get-pip.py", script)
                ok, out = run([PYS, script], timeout=180)
                if not ok:
                    say(f"!! pip bootstrap failed: {out[-1500:]}")
                    return False
        except Exception as e:
            say(f"!! get-pip failed: {e}")
            return False
    say("Updating pip + essentials...", "Updating pip")
    ok, out = run(pip_cmd("install", "--upgrade", "-q",
                          "pip", "setuptools", "wheel"), timeout=300)
    if not ok:
        say(out[-1500:] if len(out) > 1500 else out)
        say("!! essentials update failed.")
        return False
    say(f"Ready. pip {pip_ver(refresh=True)}")
    global _INSTALLED_CACHE
    _INSTALLED_CACHE = None
    return True

class _FlatIndex:
    """Compact UTF-8 byte buffer holding newline-delimited PyPI project names.

    Avoids allocating ~955k Python str objects (~60 MB) and separate offset/bucket
    structures (~12 MB) while scanning at C speed with bytes.find().
    """
    __slots__ = ("raw", "low", "_ascii_aligned")

    def __init__(self, raw):
        if raw and raw != b"\n\n":
            if b"\r" in raw:
                raw = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
            stripped = raw.strip(b"\n")
            if stripped:
                self.raw = b"\n" + stripped + b"\n"
                self.low = self.raw.lower()
                self._ascii_aligned = len(self.raw) == len(self.low)
                return
        self.raw = b""
        self.low = b""
        self._ascii_aligned = True

    @classmethod
    def from_names(cls, names):
        encoded = [n.strip().encode("utf-8") for n in names if n and n.strip()]
        if not encoded:
            return cls(b"")
        return cls(b"\n" + b"\n".join(encoded) + b"\n")

    def __bool__(self):
        return len(self.raw) > 2

    def __len__(self):
        return (self.raw.count(b"\n") - 1) if self.raw else 0

    def __iter__(self):
        if not self.raw:
            return
        for item in self.raw[1:-1].split(b"\n"):
            if item:
                yield item.decode("utf-8")

    def to_list(self):
        return list(self)

    def __eq__(self, other):
        if isinstance(other, _FlatIndex):
            return self.raw == other.raw
        if isinstance(other, list):
            return self.to_list() == other
        return NotImplemented

    def scan(self, query):
        if not self.raw or not query or "\n" in query:
            return [], [], []
        if not self._ascii_aligned:
            q = query.lower()
            exact, starts, contains = [], [], []
            for name in self:
                low = name.lower()
                if low == q:
                    exact.append(name)
                elif low.startswith(q):
                    starts.append(name)
                elif q in low:
                    contains.append(name)
            return exact, starts, contains
        q = query.lower().encode("utf-8")
        qlen = len(q)
        raw, low = self.raw, self.low
        exact, starts, contains = [], [], []
        pos = low.find(q)
        while pos != -1:
            line_start = low.rfind(b"\n", 0, pos) + 1
            line_end = low.find(b"\n", pos + qlen)
            name = raw[line_start:line_end].decode("utf-8")
            if pos != line_start:
                contains.append(name)
            elif pos + qlen == line_end:
                exact.append(name)
            else:
                starts.append(name)
            pos = low.find(q, line_end)
        return exact, starts, contains

    def prefix_bucket(self, prefix):
        pref = (prefix or "")[:2].lower()
        if not self.raw or not pref:
            return []
        if not self._ascii_aligned:
            return [name for name in self if name[:2].lower() == pref]
        needle = b"\n" + pref.encode("utf-8")
        raw, low = self.raw, self.low
        out = []
        pos = low.find(needle)
        while pos != -1:
            start = pos + 1
            end = low.find(b"\n", start)
            out.append(raw[start:end].decode("utf-8"))
            pos = low.find(needle, end)
        return out


def _read_lines(path, ttl):
    """Cached lines, or None. ttl=None accepts any age, for the offline fallback."""
    try:
        if ttl is not None and time.time() - path.stat().st_mtime >= ttl:
            return None
        with open(path, encoding="utf-8") as handle:
            lines = [line.strip() for line in handle if line.strip()]
        return lines or None
    except OSError:
        return None


def _read_flat_index(path, ttl):
    """Read cached project names straight into a compact _FlatIndex."""
    try:
        if ttl is not None and time.time() - path.stat().st_mtime >= ttl:
            return None
        data = path.read_bytes()
        index = _FlatIndex(data)
        return index if index else None
    except OSError:
        return None


def _write_bytes_atomic(path, data):
    """Atomic binary write so an interrupted write never corrupts the cache."""
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("wb", dir=path.parent,
                                         prefix=path.name + ".", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(data)
        temporary.replace(path)
    except OSError:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def _write_lines(path, lines):
    """Atomic: a kill mid-write must not leave a truncated index that still looks valid."""
    _write_bytes_atomic(path, "\n".join(lines).encode("utf-8"))


_NAME_RE = re.compile(rb'"name"\s*:\s*"([^"\\]+)"')
_ESCAPED_NAME_RE = re.compile(rb'"name"\s*:\s*"[^"\\]*\\')
_LAST_INDEX_ETAG = None


def _iter_response_chunks(response, chunk_size=65536):
    """Yield byte chunks from real HTTP/IO streams, or a single read() from mocks."""
    if isinstance(response, (io.IOBase, http.client.HTTPResponse)):
        while True:
            chunk = response.read(chunk_size)
            if not chunk:
                break
            yield chunk
    else:
        data = response.read()
        if data:
            yield data


def _fetch_index_names(etag=None):
    """Stream PyPI's Simple JSON index into a compact _FlatIndex (~18 MB peak RAM)."""
    global _LAST_INDEX_ETAG
    headers = {
        "User-Agent": user_agent(),
        "Accept": "application/vnd.pypi.simple.v1+json",
        "Accept-Encoding": "gzip",
    }
    if etag:
        headers["If-None-Match"] = etag
    request = urlreq.Request("https://pypi.org/simple/", headers=headers)
    try:
        with urlreq.urlopen(request, timeout=90) as response:
            _LAST_INDEX_ETAG = response.headers.get("ETag")
            encoding = (response.headers.get("Content-Encoding") or "").lower()
            is_gzip = encoding == "gzip"
            decomp = None
            first = True
            carry = b""
            saw_projects = False
            escape_fallback = False
            raw_chunks = []
            out = bytearray()

            for raw_chunk in _iter_response_chunks(response):
                if first:
                    first = False
                    if is_gzip or raw_chunk[:2] == b"\x1f\x8b":
                        decomp = zlib.decompressobj(16 + zlib.MAX_WBITS)
                chunk = decomp.decompress(raw_chunk) if decomp is not None else raw_chunk
                if not chunk:
                    continue
                if escape_fallback:
                    raw_chunks.append(chunk)
                    continue
                buf = carry + chunk
                if not saw_projects:
                    marker = buf.find(b'"projects"')
                    if marker == -1:
                        carry = buf[-32:]
                        if len(raw_chunks) < 64:
                            raw_chunks.append(chunk)
                        continue
                    saw_projects = True
                    buf = buf[marker:]
                if _ESCAPED_NAME_RE.search(buf):
                    escape_fallback = True
                    raw_chunks.append(buf)
                    continue
                last_end = 0
                for match in _NAME_RE.finditer(buf):
                    if out:
                        out.append(10)  # '\n'
                    out.extend(match.group(1))
                    last_end = match.end()
                if last_end:
                    carry = buf[last_end:]
                else:
                    carry = buf[-512:]
                if len(raw_chunks) < 4:
                    raw_chunks.append(chunk)

            if decomp is not None:
                tail = decomp.flush()
                if tail:
                    if escape_fallback:
                        raw_chunks.append(tail)
                    else:
                        buf = carry + tail
                        for match in _NAME_RE.finditer(buf):
                            if out:
                                out.append(10)
                            out.extend(match.group(1))

            if escape_fallback:
                full = b"".join(raw_chunks)
                return _FlatIndex.from_names([p["name"] for p in json.loads(full)["projects"]])
            if not out and carry:
                for match in _NAME_RE.finditer(carry):
                    if out:
                        out.append(10)
                    out.extend(match.group(1))
            if not out and raw_chunks:
                full = b"".join(raw_chunks)
                return _FlatIndex.from_names([p["name"] for p in json.loads(full)["projects"]])
            return _FlatIndex(bytes(out))
    except urlreq.HTTPError as err:
        if err.code == 304 and etag:
            return None
        raise


def _pypi_names():
    """All PyPI project names (~955k), loaded once per process as a compact byte buffer."""
    global _INDEX_NAMES
    if _INDEX_NAMES is not None:
        return _INDEX_NAMES
    path = cache_dir() / "pypi-index.txt"
    etag_path = cache_dir() / "pypi-index.etag"
    legacy = legacy_cache(".pypack_pypi_index.txt")
    # A fresh pre-0.1.2 cache is still fresh: upgrading must not re-download 14 MB.
    names = _read_flat_index(path, _INDEX_TTL) or _read_flat_index(legacy, _INDEX_TTL)
    if names is None:
        etag = None
        if path.is_file() and etag_path.is_file():
            try:
                etag = etag_path.read_text(encoding="utf-8").strip() or None
            except OSError:
                etag = None
        try:
            fetched = _fetch_index_names(etag=etag) if etag else _fetch_index_names()
            if fetched is None and path.is_file():
                # 304 Not Modified: refresh cache timestamp and reuse local file.
                try:
                    os.utime(path, None)
                except OSError:
                    pass
                names = _read_flat_index(path, None)
            elif isinstance(fetched, _FlatIndex):
                names = fetched
                if names:
                    _write_bytes_atomic(path, names.raw[1:-1])
                    if _LAST_INDEX_ETAG:
                        _write_bytes_atomic(etag_path, _LAST_INDEX_ETAG.encode("utf-8"))
            else:
                names = fetched
                if names:
                    _write_lines(path, names)
                    if _LAST_INDEX_ETAG:
                        _write_bytes_atomic(etag_path, _LAST_INDEX_ETAG.encode("utf-8"))
        except Exception:
            # A day-old index still answers searches; an empty result set does not.
            names = _read_flat_index(path, None) or _read_flat_index(legacy, None)
    if names:
        _INDEX_NAMES = names
    return names


def _pypi_popularity():
    """Top projects by recent downloads (hugovk top-pypi-packages), as an ordered
    mapping of name -> 30-day download count. Iteration order is the rank."""
    global _POPULAR
    if _POPULAR is not None:
        return _POPULAR
    path = cache_dir() / "pypi-popular.txt"
    legacy = legacy_cache(".pypack_pypi_popular.txt")
    lines = _read_lines(path, _INDEX_TTL) or _read_lines(legacy, _INDEX_TTL)
    if lines is None:
        try:
            request = urlreq.Request(
                "https://hugovk.dev/top-pypi-packages/top-pypi-packages.min.json",
                headers={"User-Agent": user_agent(), "Accept-Encoding": "gzip"})
            with urlreq.urlopen(request, timeout=60) as response:
                raw = response.read()
                encoding = (response.headers.get("Content-Encoding") or "").lower()
            if encoding == "gzip" or raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            data = json.loads(raw)
            lines = [f"{row['project']}\t{int(row['download_count'])}"
                     if row.get("download_count") is not None else row["project"]
                     for row in data.get("rows", [])]
            _write_lines(path, lines)
        except Exception:
            lines = _read_lines(path, None)
    if lines is None:  # pre-0.1.2 cache stored names only, without counts
        lines = _read_lines(legacy, None) or []
    counts = {}
    for line in lines:
        name, _, count = line.partition("\t")
        if name:
            counts[name] = int(count) if count.isdigit() else None
    _POPULAR = counts
    return _POPULAR


_RANK_SOURCE = None
_RANK = None


def _popularity_rank(popular):
    """Normalized rank lookup, built once per index rather than once per search."""
    global _RANK_SOURCE, _RANK
    if _RANK_SOURCE is not popular:
        _RANK = {normalize(n): i for i, n in enumerate(popular)}
        _RANK_SOURCE = popular
    return _RANK


def download_count(name):
    """30-day downloads, or None when the project is outside the published top list."""
    return (_pypi_popularity() or {}).get(normalize(name))


def human_downloads(count):
    if count is None:
        return "—"
    for unit, size in (("B", 10**9), ("M", 10**6), ("k", 10**3)):
        if count >= size:
            return f"{count / size:.1f}{unit}"
    return str(count)


_SCAN_SOURCE = None
_HAYSTACK = None
_OFFSETS = None


def _scan_index(query, names):
    """Exact / prefix / substring tiers in one C-level pass over a flat byte buffer."""
    global _SCAN_SOURCE, _HAYSTACK, _OFFSETS
    if isinstance(names, _FlatIndex):
        return names.scan(query)
    if _SCAN_SOURCE is not names:
        _HAYSTACK = _FlatIndex.from_names(names)
        _OFFSETS = None
        _SCAN_SOURCE = names
    return _HAYSTACK.scan(query)


_BUCKET_SOURCE = None
_BUCKETS = None


def _buckets(names):
    """First-two-character buckets so fuzzy matching scans thousands, not 955k."""
    global _BUCKET_SOURCE, _BUCKETS
    if _BUCKET_SOURCE is not names:
        buckets = {}
        for name in names:
            buckets.setdefault(name[:2].lower(), []).append(name)
        _BUCKET_SOURCE, _BUCKETS = names, buckets
    return _BUCKETS


def _fuzzy(query, names, limit):
    """Close spellings of query. Length-scoped so a transposition still matches."""
    if len(query) < 4 or not names:
        return []
    span = 1 if len(query) < 7 else 2
    candidates = [n for n in names if abs(len(n) - len(query)) <= span]
    return difflib.get_close_matches(query, candidates, n=limit, cutoff=0.75)


def search_pypi(name, limit=20):
    """Light PyPI search via stdlib only. Returns [names] (best first).

    A close spelling of a widely downloaded project outranks an exact substring
    hit on an obscure one, so `numpi` finds numpy and `reqeusts` finds requests
    rather than a name-squatter that happens to contain the typo.
    """
    name = (name or "").strip()
    if not name or limit <= 0 or "\n" in name:
        return []
    try:
        names = _pypi_names()
        if names:
            query = name.lower()
            popular = _pypi_popularity() or {}
            rank = _popularity_rank(popular)
            exact, starts, contains = _scan_index(query, names)
            fuzzy = []
            # Fuzzy is a rescue for when nothing well-downloaded matched by name.
            if not any(normalize(n) in rank for n in exact + starts):
                fuzzy = _fuzzy(query, list(popular), limit)
                # Only scan the whole index when nothing else matched at all.
                if not fuzzy and not (exact or starts or contains):
                    bucket = names.prefix_bucket(query[:2]) if isinstance(names, _FlatIndex) else _buckets(names).get(query[:2], [])
                    fuzzy = _fuzzy(query, bucket, limit)
            # (in top-download list, not in it) per tier: exact, prefix, fuzzy, substring.
            # An exact name keeps privilege over prefix and substring hits, but a widely
            # downloaded close spelling beats an obscure exact namesake — that is what
            # separates numpy from NuMPI for the query "numpi".
            weights = ((0, 2), (4, 22), (1, 20), (6, 24))
            scored, seen = [], set()
            for quality, tier in enumerate((exact, starts, fuzzy, contains)):
                listed, obscure = weights[quality]
                for candidate in tier:
                    key = normalize(candidate)
                    if key in seen:
                        continue
                    seen.add(key)
                    scored.append((listed if key in rank else obscure,
                                   rank.get(key, 10**9), len(candidate), candidate.lower(), candidate))
            scored.sort()
            return [item[4] for item in scored[:limit]]
    except Exception:
        pass
    # Slow lanes: exact name via pip, then JSON, then installed-fuzzy.
    ok, outp = run(pip_cmd("index", "versions", name), timeout=30)
    if ok and outp and outp.splitlines():
        for line in outp.splitlines():
            match = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)\s+\([^)]+\)", line)
            if match:
                return [match.group(1)]
    try:
        req = urlreq.Request(f"https://pypi.org/pypi/{name}/json",
                             headers={"User-Agent": user_agent()})
        with urlreq.urlopen(req, timeout=8) as r:
            return [json.load(r)["info"]["name"]]
    except Exception:
        pass
    cands = []
    try:
        ok2, lst = run(pip_cmd("list", "--format=freeze"), timeout=60)
        if ok2:
            installed = [l.split("==")[0] for l in lst.splitlines() if "==" in l]
            cands = difflib.get_close_matches(name, installed, n=limit, cutoff=0.6)
    except Exception:
        pass
    return cands or []

_DIST_PROBE = (
    "import importlib.metadata as md, json\n"
    "seen=set()\n"
    "for d in sorted(md.distributions(), key=lambda x: (x.metadata.get('Name') or '').lower()):\n"
    " n=(d.metadata.get('Name') or '').strip()\n"
    " if not n or n.lower() in seen: continue\n"
    " try:\n"
    "  du=d.read_text('direct_url.json')\n"
    "  if du:\n"
    "   info=json.loads(du)\n"
    "   if info.get('dir_info',{}).get('editable') or info.get('url'): continue\n"
    " except Exception: pass\n"
    " seen.add(n.lower()); print(f'{n}=={d.version}')\n"
)

def installed_packages():
    """(name, version) pairs for everything installed, via fast stdlib metadata probe."""
    if not PYS:
        raise RuntimeError("Choose a Python interpreter first.")
    ok, out = run([PYS, "-c", _DIST_PROBE], timeout=30)
    if not ok:
        ok, out = run(pip_cmd("list", "--format=freeze"), timeout=60)
    if not ok:
        return []
    pairs = []
    for line in out.splitlines():
        name, separator, version = line.partition("==")
        if separator and name.strip():
            pairs.append((name.strip(), version.strip()))
    return pairs

def installed_set():
    """Lowercase names of all installed packages."""
    return {name.lower() for name, _ in installed_packages()}

def _cached_installed_set():
    global _INSTALLED_CACHE
    if _INSTALLED_CACHE is None:
        _INSTALLED_CACHE = installed_set()
    return _INSTALLED_CACHE

def installed_ver(pkg):
    ok, out = run(pip_cmd("show", pkg), timeout=30)
    if not ok:
        return None
    for line in out.splitlines():
        if line.lower().startswith("version:"):
            return line.split(":", 1)[1].strip()
    return "?"

def _batch_installed_vers(pkgs):
    """Look up versions for multiple packages in one Python call."""
    if len(pkgs) <= 1 or not PYS:
        return {p: installed_ver(p) for p in pkgs}
    names = [re.split(r"[<>=!~;\[\s]", p, 1)[0] for p in pkgs]
    probe = (
        "import sys, json, importlib.metadata as md\n"
        "res={}\n"
        "for n in sys.argv[1:]:\n"
        " try: res[n]=md.version(n)\n"
        " except Exception: pass\n"
        "print(json.dumps(res))\n"
    )
    ok, out = run([PYS, "-c", probe, *names], timeout=20)
    versions = {}
    if ok and out:
        try:
            resolved = json.loads(out.strip())
            if isinstance(resolved, dict):
                versions = {p: resolved.get(n) for p, n in zip(pkgs, names)}
        except ValueError:
            versions = {}
    for p in pkgs:
        if not versions.get(p):
            versions[p] = installed_ver(p)
    return versions

PROTECTED = {"pip", "setuptools", "wheel"}

def uninstall_pkgs(pkgs, log=log_fn, progress=None):
    """Remove packages. pip/setuptools/wheel are refused: removing them breaks
    the environment and PyPack's own repair path."""
    global _INSTALLED_CACHE
    pkgs = [(p or "").strip() for p in (pkgs or [])]
    pkgs = [p for p in pkgs if p]
    if not pkgs:
        log("!! nothing to uninstall (empty name).")
        return False
    if not can_modify_environment(log):
        return False
    if any(p.startswith("-") for p in pkgs):
        log("!! Pass package names, not pip options.")
        return False
    blocked = [p for p in pkgs if normalize(p) in PROTECTED]
    if blocked:
        log(f"!! Refusing to uninstall {', '.join(blocked)}: pip needs them to work.")
        return False
    log(f"Uninstalling {', '.join(pkgs)} ...")
    if progress:
        try:
            progress("Uninstalling " + ", ".join(pkgs))
        except Exception:
            pass
    ok, out = run(pip_cmd("uninstall", "-y", "-q", "--", *pkgs), timeout=600)
    if not ok:
        log(out[-1500:] if len(out) > 1500 else out)
        log(f"!! uninstall failed for: {', '.join(pkgs)}")
        return False
    _INSTALLED_CACHE = None
    for p in pkgs:
        log(f"Removed: {p}")
    check_dependencies(log)
    return True

def install_pkgs(pkgs, log=log_fn, upgrade=True, progress=None):
    global _INSTALLED_CACHE
    pkgs = [(p or "").strip() for p in (pkgs or [])]
    pkgs = [p for p in pkgs if p]
    if not pkgs:
        log("!! nothing to install (empty name).")
        return False
    if not can_modify_environment(log):
        return False
    if any(p.startswith("-") for p in pkgs):
        log("!! Pass package names or requirements, not pip options.")
        return False
    args = ["install", "-q"] + (["--upgrade"] if upgrade else []) + ["--"] + pkgs
    log(f"Installing {', '.join(pkgs)} ...")
    if progress:
        try:
            progress("Installing " + ", ".join(pkgs))
        except Exception:
            pass
    ok, out = run(pip_cmd(*args), timeout=900)
    if not ok:  # quiet hid the reason, show tail only on failure
        log(out[-1500:] if len(out) > 1500 else out)
        log(f"!! install failed for: {', '.join(pkgs)} (name wrong? no net? no compiler?)")
        return False
    _INSTALLED_CACHE = None
    versions = _batch_installed_vers(pkgs)
    for p in pkgs:
        log(f"Done: {p} {versions.get(p) or ''}".strip())
    check_dependencies(log)
    return True

def update_all(log=log_fn, progress=None):
    """Update essentials + outdated installed pkgs to latest."""
    global _INSTALLED_CACHE
    def say(m, p=None):
        log(m)
        if progress:
            try:
                progress(p or m)
            except Exception:
                pass
    say("Updating everything to latest...", "Updating everything")
    if not ensure_essentials(log, progress):
        return False
    ok, out = run(pip_cmd("list", "--outdated", "--format=json"), timeout=60)
    pkgs = None
    if ok and out.lstrip().startswith("["):
        try:
            entries = json.loads(out)
            pkgs = [item["name"] for item in entries
                    if isinstance(item, dict) and item.get("name")
                    and normalize(item["name"]) not in PROTECTED]
            if not pkgs:
                say("All packages are already up to date.")
                return True
        except ValueError:
            pkgs = None
    if pkgs is None:
        if not ok:
            ok, out = run(pip_cmd("list", "--format=freeze"), timeout=60)
        if not ok:
            say("!! could not list packages.")
            return False
        pkgs = [l.split("==")[0] for l in out.splitlines() if "==" in l
                and not l.lower().startswith(("pip==", "setuptools==", "wheel=="))]
        if not pkgs:
            say("Nothing else to update.")
            return True
    say(f"Found {len(pkgs)} packages to update...", f"Updating {len(pkgs)} packages")
    good, bad = 0, []
    for i, p in enumerate(pkgs, 1):
        if _CANCEL.is_set():
            say(f"Cancelled. {good} updated before stopping.")
            return False
        if progress:
            try:
                progress(f"Updating {i}/{len(pkgs)}: {p}")
            except Exception:
                pass
        okp, outp = run(pip_cmd("install", "--upgrade", "-q", p), timeout=600)
        if okp:
            good += 1
        else:
            bad.append(p)
            say(f"Skipped {p}: {outp[-1500:]}")
    _INSTALLED_CACHE = None
    say(f"Done: {good} updated" + (f", {len(bad)} skipped: {', '.join(bad)}" if bad else "."))
    check_dependencies(log)
    return not bad

def open_python_download(log=log_fn):
    url = "https://www.python.org/downloads/"
    if OS == "Darwin":
        url = "https://www.python.org/downloads/macos/"
    log(f">> Get/Update Python: {url}")
    log(">> Win: winget install Python.Python.3.12 | Mac: brew install python | Linux: sudo apt install python3 python3-pip")
    webbrowser.open(url)

def _enable_dpi_awareness():
    if OS != "Windows":
        return
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            import ctypes
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

def launch_gui(auto_update=False):
    """Optional compact package browser with an always-visible activity terminal."""
    _enable_dpi_awareness()
    import tkinter as tk
    from tkinter import ttk, messagebox, filedialog
    from tkinter import font as tkfont

    root = tk.Tk()
    root.title(f"{APP} {app_version()}")
    icon = resource_path("assets/pypack-icon.png")
    if icon.exists():
        root._app_icon = tk.PhotoImage(file=str(icon))
        root.iconphoto(True, root._app_icon)
    root.minsize(480, 1)
    BG, CARD, FG, SUB, AC = "#0e1117", "#161b26", "#e8eaf0", "#8b90a5", "#6c5ce7"
    root.configure(background=BG)
    root.columnconfigure(0, weight=1)
    root.rowconfigure(4, weight=1)
    # Segoe UI and Consolas are Windows-only; pick the first family actually present.
    present = set(tkfont.families(root))
    def family(*choices):
        return next((c for c in choices if c in present), "Helvetica")
    BODY = family("Segoe UI", "SF Pro Text", "Helvetica Neue", "Ubuntu", "Noto Sans", "DejaVu Sans")
    MONO = family("Consolas", "SF Mono", "Menlo", "Ubuntu Mono", "DejaVu Sans Mono", "Courier New")
    st = ttk.Style(root)
    try:
        st.theme_use("clam")
    except tk.TclError:
        pass
    st.configure(".", background=BG, foreground=FG, font=(BODY, 10))
    st.configure("TFrame", background=BG)
    st.configure("Card.TFrame", background=CARD)
    st.configure("TLabel", background=BG, foreground=FG)
    st.configure("Sub.TLabel", foreground=SUB)
    st.configure("Title.TLabel", font=(BODY, 18, "bold"), foreground="#a29bfe")
    st.configure("TButton", background="#232a3b", foreground=FG, padding=(10, 5), borderwidth=0)
    st.map("TButton", background=[("active", "#2e3750")], foreground=[("disabled", "#656b80")])
    st.configure("Accent.TButton", background=AC, foreground="white")
    st.map("Accent.TButton", background=[("disabled", "#232a3b"), ("active", "#7f71f0")])
    st.configure("TEntry", fieldbackground="#1a2030", foreground=FG, insertcolor=FG, padding=6)
    st.configure("Treeview", background="#1a2030", fieldbackground="#1a2030", foreground=FG,
                 rowheight=26, borderwidth=0)
    st.configure("Treeview.Heading", background="#232a3b", foreground=SUB, padding=(8, 5))
    st.map("Treeview", background=[("selected", AC)], foreground=[("selected", "white")])
    st.configure("TScrollbar", background="#2e3750", troughcolor=CARD, arrowcolor=SUB, borderwidth=0)

    status = tk.StringVar(value="Ready. Search for packages, fix pip, or update packages.")
    info = tk.StringVar(value=f"Python {py_ver()}  |  checking pip…  |  {OS}")
    count = tk.StringVar(value="Search results")
    selection = tk.StringVar(value="Select packages, then Install.")
    head = ttk.Frame(root, padding=(14, 10, 14, 4))
    head.grid(row=0, column=0, sticky="ew")
    ttk.Label(head, text=APP, style="Title.TLabel").pack(side="left")
    ttk.Label(head, textvariable=info, style="Sub.TLabel", font=(BODY, 9)).pack(side="right")

    toolbar = ttk.Frame(root, padding=(14, 4, 14, 8))
    toolbar.grid(row=1, column=0, sticky="ew")
    controls = []
    def button(parent, text, command, accent=False):
        widget = ttk.Button(parent, text=text, command=command,
                            style="Accent.TButton" if accent else "TButton")
        controls.append(widget)
        return widget
    button(toolbar, "Fix pip", lambda: start("Fixing pip", ensure_essentials)).pack(side="left", padx=(0, 6))
    button(toolbar, "Update all", lambda: confirm_update()).pack(side="left", padx=(0, 6))
    button(toolbar, "New venv", lambda: new_venv()).pack(side="left", padx=(0, 6))
    button(toolbar, "Get Python", lambda: open_python_download(log)).pack(side="left")

    browser = ttk.Frame(root, padding=(14, 0, 14, 0))
    browser.grid(row=2, column=0, sticky="nsew")
    browser.columnconfigure(0, weight=1)
    searchrow = ttk.Frame(browser)
    searchrow.grid(row=0, column=0, sticky="ew", pady=(0, 6))
    entry = ttk.Entry(searchrow)
    entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
    controls.append(entry)
    button(searchrow, "Search", lambda: do_search(), True).pack(side="right")
    button(searchrow, "Installed", lambda: show_installed()).pack(side="right", padx=(0, 6))
    ttk.Label(browser, textvariable=count, style="Sub.TLabel").grid(row=1, column=0, sticky="w", pady=(0, 5))
    results = ttk.Frame(browser)
    results.grid(row=2, column=0, sticky="nsew")
    results.rowconfigure(0, weight=1)
    results.columnconfigure(0, weight=1)
    tree = ttk.Treeview(results, columns=("name", "detail"), show="tree headings",
                        selectmode="browse", height=3)
    tree.heading("#0", text="")
    tree.column("#0", width=32, minwidth=32, stretch=False, anchor="center")
    tree.heading("name", text="Package")
    tree.column("name", width=270, minwidth=120, anchor="w")
    tree.heading("detail", text="Downloads/30d")
    tree.column("detail", width=110, minwidth=90, stretch=False, anchor="e")
    tree.tag_configure("inst", foreground="#7ee787")
    tree.tag_configure("rare", foreground="#e3b341")
    tree.tag_configure("core", foreground=SUB)
    tree.grid(row=0, column=0, sticky="nsew")
    scrollbar = ttk.Scrollbar(results, orient="vertical", command=tree.yview)
    scrollbar.grid(row=0, column=1, sticky="ns")
    tree.configure(yscrollcommand=scrollbar.set)
    results.grid_remove()
    installrow = ttk.Frame(browser)
    installrow.grid(row=3, column=0, sticky="ew", pady=(4, 0))
    installrow.grid_remove()
    install_button = button(installrow, "Install", lambda: do_install_at(), True)
    install_button.pack(side="right")
    upgrade_button = button(installrow, "Upgrade", lambda: upgrade_checked(), True)
    uninstall_button = button(installrow, "Uninstall", lambda: uninstall_checked())
    ttk.Label(installrow, textvariable=selection, style="Sub.TLabel").pack(side="left", fill="x", expand=True)

    activitybar = ttk.Frame(root, padding=(14, 8, 14, 4))
    activitybar.grid(row=3, column=0, sticky="ew")
    ttk.Label(activitybar, text="Activity", style="Sub.TLabel").pack(side="left")
    # Stop sits beside the activity it cancels, keeping the toolbar inside the
    # compact minimum width. Outside `controls`: it enables while they disable.
    stop_button = ttk.Button(activitybar, text="Stop", command=lambda: stop(), state="disabled")
    stop_button.pack(side="right")
    progressbar = ttk.Progressbar(activitybar, mode="indeterminate", length=100)
    progressbar.pack(side="right")
    progressbar.pack_forget()
    activity = ttk.Frame(root, padding=(14, 0, 14, 0))
    activity.grid(row=4, column=0, sticky="nsew")
    activity.columnconfigure(0, weight=1)
    activity.rowconfigure(0, weight=1)
    logbox = tk.Text(activity, width=60, height=4, state="disabled", wrap="word", font=(MONO, 9),
                     relief="flat", bg="#1a2030", fg="#c9d1e3", insertbackground=FG)
    logbox.grid(row=0, column=0, sticky="nsew")
    logscroll = ttk.Scrollbar(activity, orient="vertical", command=logbox.yview)
    logscroll.grid(row=0, column=1, sticky="ns")
    logbox.configure(yscrollcommand=logscroll.set)
    status_label = ttk.Label(root, textvariable=status, style="Sub.TLabel", padding=(14, 5, 14, 8), wraplength=600)
    status_label.grid(row=5, column=0, sticky="ew")

    state = {"busy": False, "closed": False, "search": 0, "poll": None, "poll_ms": 30, "mode": "search"}
    callbacks = queue.Queue()
    def schedule(fn):
        if not state["closed"]:
            callbacks.put(fn)
    def log(message):
        message = str(message)
        print(message, flush=True)
        _file_log(message)
        schedule(lambda: _w(logbox, message))
    def poll():
        ran = False
        for _ in range(100):
            try:
                fn = callbacks.get_nowait()
            except queue.Empty:
                break
            ran = True
            try:
                fn()
            except Exception as error:
                # One failed callback must not stop every future GUI update.
                log(f"!! Interface error: {error}")
        if not state["closed"]:
            if ran or state["busy"]:
                state["poll_ms"] = 30
            else:
                state["poll_ms"] = min(250, state["poll_ms"] + 50)
            state["poll"] = root.after(state["poll_ms"], poll)
    checked = set()
    def resize(event):
        if event.widget is root:
            status_label.configure(wraplength=max(200, event.width - 28))
    root.bind("<Configure>", resize)
    def update_selection():
        n = len(checked)
        if state["mode"] == "search":
            selection.set(f"{n} checked" if n else "Check packages to install.")
            install_button.configure(text=f"Install ({n})" if n else "Install")
            install_button.configure(state="disabled" if state["busy"] or (tree.get_children() and not n) else "normal")
        else:
            selection.set(f"{n} checked" if n else "Check packages to upgrade or uninstall.")
            for widget, label in ((upgrade_button, "Upgrade"), (uninstall_button, "Uninstall")):
                widget.configure(text=f"{label} ({n})" if n else label)
                widget.configure(state="disabled" if state["busy"] or not n else "normal")
    def set_mode(mode):
        state["mode"] = mode
        if mode == "search":
            tree.heading("detail", text="Downloads/30d")
            upgrade_button.pack_forget()
            uninstall_button.pack_forget()
            install_button.pack(side="right")
        else:
            tree.heading("detail", text="Installed")
            install_button.pack_forget()
            upgrade_button.pack(side="right")
            uninstall_button.pack(side="right", padx=(0, 6))
        update_selection()
    def toggle_package(event):
        if state["busy"]:
            return "break"
        item = tree.focus() if event.keysym == "space" else tree.identify_row(event.y)
        if not item:
            return
        if state["mode"] == "installed" and normalize(item) in PROTECTED:
            status.set("pip, setuptools and wheel cannot be removed; pip needs them.")
            return "break"
        if item in checked:
            checked.remove(item)
        else:
            checked.add(item)
        tree.item(item, text="☑" if item in checked else "☐")
        tree.focus_set()
        tree.focus(item)
        tree.selection_set(item)
        update_selection()
        return "break"
    tree.bind("<Button-1>", toggle_package)
    tree.bind("<space>", toggle_package)
    def busy(value, message=""):
        state["busy"] = value
        if value and not state["closed"] and state["poll_ms"] > 30:
            state["poll_ms"] = 30
            if state["poll"] is not None:
                root.after_cancel(state["poll"])
                state["poll"] = root.after(30, poll)
        for widget in controls:
            widget.configure(state="disabled" if value else "normal")
        stop_button.configure(state="normal" if value else "disabled")
        if value:
            progressbar.pack(side="right")
            progressbar.start(12)
        else:
            progressbar.stop()
            progressbar.pack_forget()
        update_selection()
        if message:
            status.set(message)
    def progress(message):
        schedule(lambda: status.set(str(message)))
    def refresh_info():
        version = pip_ver()
        schedule(lambda: info.set(f"Python {py_ver()}  |  pip {version}  |  {OS}"))
    def start(message, fn, done_message="Done.", refresh=False):
        if state["busy"]:
            return
        _CANCEL.clear()
        busy(True, message)
        def worker():
            try:
                ok = fn(log, progress)
                if _CANCEL.is_set():
                    result = "Cancelled."
                else:
                    result = done_message if ok else "Operation failed. See Activity for details."
            except Exception as error:
                log(f"!! {error}")
                result = "Operation failed. See Activity for details."
            schedule(lambda: busy(False, result))
            if refresh and not _CANCEL.is_set():
                schedule(show_installed)  # versions changed; re-read the installed list
            refresh_info()
        threading.Thread(target=worker, daemon=True).start()
    def stop():
        if not state["busy"]:
            return
        log("Stopping the current operation…")
        if not cancel_current():
            log("No package command is running right now; stopping before the next one.")
        status.set("Stopping…")
    def new_venv():
        if state["busy"]:
            return
        directory = filedialog.askdirectory(
            parent=root, mustexist=False,
            title="Choose a project folder — a .venv is created inside it")
        if not directory:
            return
        target = Path(directory) / ".venv"
        start("Creating virtual environment…",
              lambda log, progress: create_venv(target, log, progress),
              "Virtual environment ready. Packages install there now.")
    def confirm_update():
        if state["busy"]:
            return
        if messagebox.askyesno(APP, "Update every installed package to latest?\nThis can take a while."):
            start("Updating packages…", update_all, "Packages updated.")
    def do_search():
        if state["busy"]:
            return
        query = entry.get().strip()
        if not query:
            status.set("Type a package name first, e.g. pandas or pillow.")
            return
        state["search"] += 1
        token = state["search"]
        busy(True, f"Searching for {query}…")
        count.set(f"Searching for {query}…")
        def fill(names, error):
            if token != state["search"]:
                return
            children = tree.get_children()
            if children:
                tree.delete(*children)
            checked.clear()
            set_mode("search")
            tree.configure(height=max(1, min(5, len(names))))
            installrow.grid()
            popular = _pypi_popularity() or {}
            rank = _popularity_rank(popular)
            for name in names:
                downloads = download_count(name)
                # Outside the top-download list, or barely downloaded, is the tell
                # for a name-squatter. Unknown counts alone are not evidence.
                rare = bool(rank) and (normalize(name) not in rank
                                       or (downloads is not None and downloads < 1000))
                tree.insert("", "end", iid=name, text="☐",
                            values=(name, human_downloads(downloads)),
                            tags=("rare",) if rare else ())
            if names:
                results.grid()
                tree.see(names[0])
            if not names:
                results.grid_remove()
            count.set(f"{len(names)} results for ‘{query}’")
            message = error or (f"Found {len(names)} packages. Check one or more to install." if names
                               else f"No match for ‘{query}’. Install can try the exact name.")
            update_selection()
            busy(False, message)
        def annotate(names, installed):
            if token != state["search"]:
                return
            installed = {normalize(name) for name in installed}
            for name in names:
                if tree.exists(name) and normalize(name) in installed:
                    values = list(tree.item(name, "values"))
                    values[0] = name + "  (installed)"
                    tree.item(name, values=values, tags=("inst",))
        def worker():
            log(f"Searching '{query}' …")
            try:
                names = list(dict.fromkeys(search_pypi(query)))
                error = None
                log(f"Search done: {len(names)} candidates")
            except Exception as exc:
                names, error = [], f"Search failed: {exc}"
                log(error)
            schedule(lambda: fill(names, error))
            if names:
                try:
                    installed = _cached_installed_set()
                    schedule(lambda: annotate(names, installed))
                except Exception as exc:
                    log(f"Could not check installed packages: {exc}")
        threading.Thread(target=worker, daemon=True).start()
    def show_installed():
        global _INSTALLED_CACHE
        if state["busy"]:
            return
        _INSTALLED_CACHE = None
        state["search"] += 1  # invalidate any in-flight search fill
        token = state["search"]
        busy(True, "Listing installed packages…")
        count.set("Listing installed packages…")
        def fill_installed(pairs, error):
            if token != state["search"]:
                return
            children = tree.get_children()
            if children:
                tree.delete(*children)
            checked.clear()
            set_mode("installed")
            tree.configure(height=max(1, min(5, len(pairs))))
            installrow.grid()
            for name, version in pairs:
                core = normalize(name) in PROTECTED
                tree.insert("", "end", iid=name, text="☐", values=(name, version),
                            tags=("core",) if core else ())
            if pairs:
                results.grid()
                tree.see(pairs[0][0])
            else:
                results.grid_remove()
            count.set(f"{len(pairs)} installed packages")
            message = error or (f"{len(pairs)} installed. Check packages to upgrade or uninstall."
                                if pairs else "No packages installed in this environment.")
            update_selection()
            busy(False, message)
        def worker():
            try:
                pairs = installed_packages()
                error = None
                log(f"Installed: {len(pairs)} packages")
            except Exception as exc:
                pairs, error = [], f"Could not list packages: {exc}"
                log(error)
            schedule(lambda: fill_installed(pairs, error))
        threading.Thread(target=worker, daemon=True).start()
    def checked_names():
        return [name for name in tree.get_children() if name in checked]
    def upgrade_checked():
        if state["busy"]:
            return
        names = checked_names()
        if not names:
            status.set("Check one or more packages first.")
            return
        start("Upgrading " + ", ".join(names),
              lambda log, progress: install_pkgs(names, log, True, progress),
              "Upgrade complete.", refresh=True)
    def uninstall_checked():
        if state["busy"]:
            return
        names = checked_names()
        if not names:
            status.set("Check one or more packages first.")
            return
        if not messagebox.askyesno(APP, f"Uninstall {len(names)} package(s)?\n\n{', '.join(names)}\n\n"
                                        "Other packages that depend on them may stop working."):
            return
        start("Uninstalling " + ", ".join(names),
              lambda log, progress: uninstall_pkgs(names, log, progress),
              "Uninstall complete.", refresh=True)
    def do_install_at(event=None):
        if state["busy"]:
            return
        names = [name for name in tree.get_children() if name in checked]
        if not names and tree.get_children():
            status.set("Check one or more packages first.")
            return
        if not names:
            names = [entry.get().strip()]
        names = [name for name in names if name]
        if not names:
            status.set("Select a package or type its exact name first.")
            return
        start("Installing " + ", ".join(names),
              lambda log, progress: install_pkgs(names, log, True, progress), "Installation complete.")
    def close():
        state["closed"] = True
        # Never leave pip writing to site-packages after the window is gone.
        cancel_current()
        progressbar.stop()  # its animation timer would otherwise fire after destroy
        if state["poll"] is not None:
            root.after_cancel(state["poll"])
        root.destroy()
    root.protocol("WM_DELETE_WINDOW", close)
    entry.bind("<Return>", lambda event: do_search())
    entry.focus_set()
    state["poll"] = root.after(30, poll)
    log(f"{APP} ready. Python {py_ver()}.")
    log(f"Package target: {PYS}")
    if is_portable():
        log(f"Portable mode: {data_dir()}")
    threading.Thread(target=refresh_info, daemon=True).start()
    if auto_update:
        start("Updating packages…", update_all, "Packages updated.")
    root.mainloop()


def venv_python(directory):
    return Path(directory) / ("Scripts/python.exe" if OS == "Windows" else "bin/python")


def create_venv(directory, log=log_fn, progress=None):
    """Create a virtual environment and retarget PyPack at it.

    Managed and read-only interpreters otherwise dead-end a GUI user into a
    terminal command they cannot run from a double-clicked executable.
    """
    directory = Path(directory).expanduser()
    if directory.exists() and any(directory.iterdir()):
        log(f"!! {directory} already exists and is not empty.")
        return False
    log(f"Creating virtual environment in {directory} ...")
    if progress:
        try:
            progress("Creating virtual environment")
        except Exception:
            pass
    ok, out = run([PYS, "-m", "venv", str(directory)], timeout=300)
    if not ok:
        log(out[-1500:] or "!! could not create it (on Debian/Ubuntu, install python3-venv).")
        return False
    if not select_python(str(venv_python(directory))):
        log("!! The new environment did not provide a usable Python.")
        return False
    log(f"Ready. Packages now install into {directory}")
    return True


def select_python(path):
    """Validate a real interpreter and cache its environment, never this EXE."""
    global PYS, _TARGET_INFO, _PIPVER, _INSTALLED_CACHE
    if not path or (FROZEN and os.path.normcase(os.path.abspath(path)) == os.path.normcase(sys.executable)):
        return False
    # os.access only. A real create-and-delete probe can block indefinitely on
    # security software that hooks writes to site-packages, which would make
    # interpreter discovery time out and reject every Python on the machine.
    probe = (
        "import sys,os,json,platform,sysconfig,importlib.metadata as md\n"
        "site=sysconfig.get_path('purelib')\n"
        "try:\n pver=md.version('pip')\n"
        "except Exception:\n pver=None\n"
        "print(json.dumps({'path':sys.executable,'version':platform.python_version(),"
        "'supported':sys.version_info >= (3,10),'pip':pver,"
        "'managed':sys.prefix == sys.base_prefix and "
        "os.path.isfile(os.path.join(sysconfig.get_path('stdlib'),'EXTERNALLY-MANAGED')),"
        "'writable':not os.path.isdir(site) or os.access(site,os.W_OK)}))\n")
    ok, output = run([str(path), "-c", probe], timeout=15)
    if not ok:
        return False
    try:
        info = json.loads(output.strip())
        if not info["supported"]:
            return False
        PYS, _TARGET_INFO, _PIPVER, _INSTALLED_CACHE = info["path"], info, info.get("pip"), None
        return True
    except (ValueError, KeyError):
        return False


def discover_python():
    candidates = []
    if os.environ.get("PYPACK_PYTHON"):
        candidates.append(os.environ["PYPACK_PYTHON"])
    if os.environ.get("VIRTUAL_ENV"):
        candidates.append(str(Path(os.environ["VIRTUAL_ENV"]) / ("Scripts/python.exe" if OS == "Windows" else "bin/python")))
    if not FROZEN:
        candidates.append(sys.executable)
    if OS == "Windows":
        # Prefer actual executables over Store execution aliases on PATH.
        bases = [Path(os.environ.get("ProgramFiles") or "C:/Program Files")]
        local = os.environ.get("LOCALAPPDATA")
        if local:  # Path.home() raises when the profile environment is absent
            bases.insert(0, Path(local) / "Programs/Python")
        for base in bases:
            candidates.extend(str(item) for item in sorted(base.glob("Python*/python.exe"), reverse=True))
        launcher = shutil.which("py")
        if launcher:
            ok, output = run([launcher, "-3", "-c", "import sys; print(sys.executable)"], timeout=15)
            if ok:
                candidates.append(output.strip())
    candidates.extend(shutil.which(name) for name in ("python3", "python"))
    if OS == "Darwin":
        candidates.extend(("/opt/homebrew/bin/python3", "/usr/local/bin/python3"))
    for candidate in dict.fromkeys(candidates):
        if candidate and select_python(candidate):
            return True
    return False


def prepare_python(gui):
    if discover_python():
        return True
    if not gui:
        print("No Python 3.10+ found. Set PYPACK_PYTHON to a real interpreter path.")
        return False
    _enable_dpi_awareness()
    import tkinter as tk
    from tkinter import filedialog, messagebox
    dialog = tk.Tk()
    dialog.withdraw()
    try:
        if OS == "Windows":
            choice = messagebox.askyesnocancel(APP, "Python 3.10+ is required to install packages.\n\nYes: install Python\nNo: choose an existing Python\nCancel: close", parent=dialog)
            if choice is None:
                return False
            if choice:
                messagebox.showinfo(APP, "Python will now install. This can take a few minutes.\nPyPack will open when installation finishes.", parent=dialog)
                ok, output = run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(resource_path("pypack-bootstrap.ps1"))], timeout=900)
                if ok and discover_python():
                    return True
                messagebox.showerror(APP, "Python installation did not finish successfully.\n" + output[-1000:], parent=dialog)
                return False
        path = filedialog.askopenfilename(parent=dialog, title="Choose Python 3.10+", filetypes=[("Python executable", "*.exe"), ("All files", "*")])
        if path and select_python(path):
            return True
        if path:
            messagebox.showerror(APP, "That file is not a supported Python interpreter.", parent=dialog)
        return False
    finally:
        dialog.destroy()


def usage():
    return ("Usage: pypack_setup.py [--gui] [--update] | fix | update-all | "
            "search <query> | install <packages> | uninstall <packages> | list | get-python\n"
            "       pypack_setup.py --help | --version\n"
            "Exit codes: 0 success, 1 operational failure, 2 invalid arguments.")


def main(argv):
    """Return a process status; dispatch only the first argument as a command."""
    args = argv[1:]
    if args and args[0].lower() in ("--help", "-h", "help"):
        print(usage())
        return 0
    if args and args[0].lower() in ("--version", "-v"):
        print(f"{APP} {app_version()}")
        return 0
    if sys.version_info < (3, 10):
        print(f"!! Python {py_ver()} too old (need 3.10+). Opening download page...")
        open_python_download()
        return 1
    if len(args) == 2 and args[0] == "--self-test":
        report = {"frozen": FROZEN, "ok": False, "app": app_version()}
        try:
            if not prepare_python(False):
                raise RuntimeError("No supported target Python found")
            import tkinter as tk
            test_root = tk.Tk()
            test_root.withdraw()
            try:
                image = tk.PhotoImage(file=str(resource_path("assets/pypack-icon.png")))
                test_root.iconphoto(True, image)
                report.update(python=PYS, version=py_ver(), pip=pip_ver(),
                              icon_size=[image.width(), image.height()],
                              tcl=test_root.tk.call("info", "patchlevel"),
                              writable=_TARGET_INFO.get("writable", True),
                              portable=is_portable(),
                              data_dir=str(data_dir()),
                              self_recursion=os.path.normcase(PYS) == os.path.normcase(sys.executable))
                report["ok"] = report["pip"] != "missing" and not (FROZEN and report["self_recursion"])
            finally:
                test_root.destroy()
        except Exception as error:
            report["error"] = str(error)
        destination = Path(args[1])
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(report, indent=2), encoding="utf-8")
        return 0 if report["ok"] else 1
    if FROZEN or os.environ.get("PYPACK_PYTHON"):
        if not prepare_python(not args or args[0].lower() in ("--gui", "--update", "--auto-update")):
            return 1
    command = args[0].lower() if args else "--gui"
    if command == "--gui" or (len(args) == 1 and command in ("--update", "--auto-update")):
        if any(arg.lower() not in ("--gui", "--update", "--auto-update") for arg in args):
            print("!! Unknown GUI option.")
            return 2
        try:
            launch_gui(auto_update=any(arg.lower() in ("--update", "--auto-update") for arg in args))
            return 0
        except Exception as error:
            print(f"GUI unavailable ({error}). Install tkinter or use the CLI:")
            print(f"  {PYS} pypack_setup.py fix | update-all | search <query> | install <packages>")
            return 1
    if command in ("fix", "essentials", "update-all", "update", "get-python", "list"):
        if len(args) != 1:
            print(f"!! {command} does not accept extra arguments.")
            return 2
        if command == "get-python":
            open_python_download()
            return 0
        if command == "list":
            print(json.dumps([{"name": n, "version": v} for n, v in installed_packages()]))
            return 0
        operation = ensure_essentials if command in ("fix", "essentials") else update_all
        return 0 if operation() else 1
    if command == "uninstall":
        if len(args) < 2:
            print("Usage: pypack_setup.py uninstall <package> [more packages]")
            return 2
        return 0 if uninstall_pkgs(args[1:]) else 1
    if command == "search":
        if len(args) != 2 or not args[1].strip():
            print("Usage: pypack_setup.py search <query>")
            return 2
        print(json.dumps(search_pypi(args[1])))
        return 0
    if command == "install":
        if len(args) < 2:
            print("Usage: pypack_setup.py install <package> [more packages]")
            return 2
        return 0 if install_pkgs(args[1:]) else 1
    print(usage())
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
