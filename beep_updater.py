"""Self-update Beep Beep from GitHub releases.

The check talks to the network on a worker thread. Failures stay quiet so a
missing connection or a GitHub rate limit never stops the plugin. Installing
asks first, writes into the folder this copy is running from, and leaves
commander lists, settings, and custom sounds alone.
"""
import importlib.util
import json
import os
import re
import shutil
import tempfile
import threading
import urllib.error
import urllib.request
import zipfile

GITHUB_REPO = "Duceowen/beep-beep-gui"
LATEST_RELEASE_URL = "https://api.github.com/repos/{0}/releases/latest".format(GITHUB_REPO)
USER_AGENT = "BeepBeep/updater"
API_TIMEOUT = 10
DOWNLOAD_TIMEOUT = 60
MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
MAX_ARCHIVE_FILES = 500
REQUIRED_FILES = ("load.py", "version.py")

# Runtime files that live in the plugin folder and are not part of a release zip.
_USER_FILES = frozenset({
    "seen_commanders.json",
    "beepbeep_config.json",
    "instance_seen.json",
    "kill_tally.json",
    "kill_tally_v2.txt",
    "kills_backfilled.txt",
    "beep_marks.jsonl",
    "instance_presence.json",
    "name_candidates.json",
})
_USER_DIRS = frozenset({"backups", "recordings"})
_SHIPPED_SOUNDS = frozenset({"sounds/quack.wav"})

_check_started = False


def plugin_dir():
    """Folder this copy of the plugin is running from."""
    return os.path.dirname(os.path.abspath(__file__))


def installed_version():
    """Read this plugin's version.py by path.

    EDMC puts every plugin on sys.path, so ``import version`` can return
    another plugin's module that was imported first.
    """
    try:
        path = os.path.join(plugin_dir(), "version.py")
        spec = importlib.util.spec_from_file_location("_beep_beep_gui_version", path)
        if spec is None or spec.loader is None:
            return ""
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        value = getattr(module, "__version__", None)
        if isinstance(value, str) and value.strip():
            return value.strip()
    except Exception:
        return ""
    return ""


def normalize_version(value):
    """Drop a leading v and surrounding space so v1.1.48 and 1.1.48 match."""
    text = str(value or "").strip()
    if text[:1] in ("v", "V"):
        text = text[1:].strip()
    return text


def version_key(value):
    parts = re.findall(r"\d+", normalize_version(value))
    return tuple(int(part) for part in parts) if parts else (0,)


def is_newer(remote, local):
    return version_key(remote) > version_key(local)


def is_user_path(relative):
    """True for settings, lists, backups, and custom sounds the zip must not replace."""
    rel = str(relative or "").replace("\\", "/").lstrip("./")
    if not rel or rel.endswith("/"):
        rel = rel.rstrip("/")
    if not rel:
        return False
    parts = [part for part in rel.split("/") if part and part != "."]
    if not parts:
        return False
    if parts[0] in _USER_DIRS or parts[0].startswith("code-backup-"):
        return True
    name = parts[-1]
    if name in _USER_FILES or name.startswith("kill_tally.json."):
        return True
    if name.endswith(".tmp") or ".bak-" in name:
        return True
    if name.startswith("beep-beep-") and name.endswith(".wav"):
        return True
    if parts[0] == "sounds":
        joined = "/".join(parts)
        if joined in _SHIPPED_SOUNDS or joined.startswith("sounds/default/") or joined == "sounds/default":
            return False
        return True
    return False


def plain_notes(body):
    """Release notes as plain text, without pictures or the install steps."""
    lines, skipping = [], False
    for line in str(body or "").splitlines():
        heading = re.match(r"#+\s+(.+?)\s*#*$", line)
        if heading:
            skipping = heading[1].lower().startswith("install")
            line = heading[1]
        if skipping:
            continue
        line = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", line)
        line = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", line)
        line = re.sub(r"^(\s*)[-*]\s+", "\\1\u2022 ", line)
        lines.append(re.sub(r"\*\*|`", "", line).rstrip())
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return text


def release_notes(body):
    """Prefer the What's new section so the prompt is not the whole README."""
    text = str(body or "")
    match = re.search(r"(?im)^##\s+What.s new\s*$", text)
    if match:
        rest = text[match.end():]
        nxt = re.search(r"(?m)^##\s+", rest)
        text = rest[:nxt.start()] if nxt else rest
    notes = plain_notes(text)
    if len(notes) > 2500:
        notes = notes[:2497].rstrip() + "..."
    return notes


def zip_asset(release):
    """Pick a zip from the release and keep its browser_download_url."""
    assets = release.get("assets") if isinstance(release, dict) else None
    if not isinstance(assets, list):
        return None
    zips = []
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "")
        url = str(asset.get("browser_download_url") or "").strip()
        if name.lower().endswith(".zip") and url:
            zips.append(asset)
    if not zips:
        return None
    for preferred in ("beep-beep-gui.zip",):
        for asset in zips:
            if asset.get("name") == preferred:
                return asset
    return zips[0]


def _log(level, message, *args):
    try:
        from logutil import log
        getattr(log, level)(message, *args)
    except Exception:
        pass


def tl(text, **kwargs):
    try:
        from i18n import tl as translate
        return translate(text, **kwargs)
    except Exception:
        try:
            return str(text).format(**kwargs) if kwargs else str(text)
        except Exception:
            return str(text)


def _http_get(url, timeout, max_bytes=None):
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github+json, application/octet-stream;q=0.9, */*;q=0.8",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        status = getattr(response, "status", 200)
        if status != 200:
            raise urllib.error.HTTPError(url, status, "unexpected status", response.headers, None)
        limit = MAX_DOWNLOAD_BYTES if max_bytes is None else max_bytes
        chunks = []
        total = 0
        while True:
            chunk = response.read(64 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise ValueError("download is larger than expected")
            chunks.append(chunk)
        return b"".join(chunks)


class Update:
    """A GitHub release newer than the installed plugin."""

    def __init__(self, version, changelog, download_url, target_dir):
        self.version = version
        self.changelog = changelog
        self.download_url = download_url
        self.plugin_dir = target_dir

    def install(self):
        """Download the release zip and unpack it over this plugin folder."""
        if not self.download_url:
            raise ValueError("release has no download URL")
        _log("info", "Beep Beep update: fetching %s", self.download_url)
        payload = _http_get(self.download_url, DOWNLOAD_TIMEOUT, MAX_DOWNLOAD_BYTES)
        install_zip_bytes(payload, self.plugin_dir)
        _log("info", "Beep Beep update installed (%s)", self.version)


def find_update(local_version=None, target_dir=None, fetch=None):
    """Return an Update if GitHub has a newer release, else None. Blocking."""
    local_version = installed_version() if local_version is None else local_version
    target_dir = plugin_dir() if target_dir is None else target_dir
    getter = fetch or (lambda url, timeout: _http_get(url, timeout, 2 * 1024 * 1024))
    raw = getter(LATEST_RELEASE_URL, API_TIMEOUT)
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    release = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(release, dict):
        return None
    if release.get("draft") or release.get("prerelease"):
        return None
    version = normalize_version(release.get("tag_name") or release.get("name") or "")
    local_version = normalize_version(local_version)
    # A missing local version must not look older than every release.
    if not version or not local_version or not is_newer(version, local_version):
        return None
    asset = zip_asset(release)
    if asset is None:
        return None
    url = str(asset.get("browser_download_url") or "").strip()
    if not url:
        return None
    notes = release_notes(release.get("body") or "")
    return Update(version, notes, url, target_dir)


def _member_name(info):
    name = info.filename.replace("\\", "/")
    while name.startswith("./"):
        name = name[2:]
    return name


def archive_prefix(names):
    """Return the shared top-level folder to strip, or '' if files sit at the root."""
    files = []
    for name in names:
        cleaned = str(name or "").replace("\\", "/")
        while cleaned.startswith("./"):
            cleaned = cleaned[2:]
        if cleaned and not cleaned.endswith("/"):
            files.append(cleaned)
    if not files:
        raise ValueError("archive is empty")
    tops = {name.split("/", 1)[0] for name in files}
    if len(tops) == 1:
        only = next(iter(tops))
        if only and all(name.startswith(only + "/") for name in files):
            return only + "/"
    return ""


def _safe_relative(name, prefix):
    cleaned = name.replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    if prefix:
        if cleaned == prefix.rstrip("/"):
            return ""
        if not cleaned.startswith(prefix):
            raise ValueError("archive member is outside the plugin folder")
        cleaned = cleaned[len(prefix):]
    cleaned = cleaned.lstrip("/")
    if not cleaned or cleaned.endswith("/"):
        return ""
    parts = []
    for part in cleaned.split("/"):
        if part in ("", "."):
            continue
        if part == ".." or part.startswith(".."):
            raise ValueError("archive path is not safe")
        parts.append(part)
    if not parts:
        return ""
    return "/".join(parts)


def validate_archive(archive):
    """Raise ValueError if the zip is not a Beep Beep release."""
    if not isinstance(archive, zipfile.ZipFile):
        raise ValueError("not a zip archive")
    infos = archive.infolist()
    if not infos or len(infos) > MAX_ARCHIVE_FILES:
        raise ValueError("archive file count is not valid")
    names = [_member_name(info) for info in infos]
    prefix = archive_prefix(names)
    total = 0
    found = set()
    for info in infos:
        if info.flag_bits & 0x1:
            raise ValueError("encrypted archives are not supported")
        relative = _safe_relative(_member_name(info), prefix)
        if not relative:
            continue
        total += max(0, int(info.file_size or 0))
        if total > MAX_UNCOMPRESSED_BYTES:
            raise ValueError("archive is larger than expected")
        found.add(relative)
        # Read the member so a truncated zip fails here, before anything is overwritten.
        archive.read(info)
    missing = [name for name in REQUIRED_FILES if name not in found]
    if missing:
        raise ValueError("archive is missing " + ", ".join(missing))
    return prefix


def _copy_plugin(source, dest):
    os.makedirs(dest, exist_ok=True)
    for root, dirs, files in os.walk(source):
        dirs[:] = [name for name in dirs if name != "__pycache__"]
        relative = os.path.relpath(root, source)
        target_root = dest if relative == "." else os.path.join(dest, relative)
        os.makedirs(target_root, exist_ok=True)
        for name in files:
            if name.endswith(".pyc"):
                continue
            shutil.copy2(os.path.join(root, name), os.path.join(target_root, name))


def _restore_plugin(backup, target):
    """Put the backup files back. User files that were never in the backup stay."""
    backup_files = set()
    for root, dirs, files in os.walk(backup):
        dirs[:] = [name for name in dirs if name != "__pycache__"]
        relative_root = os.path.relpath(root, backup)
        for name in files:
            relative = name if relative_root == "." else os.path.join(relative_root, name)
            backup_files.add(relative.replace("\\", "/"))
            dest = os.path.join(target, relative)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.copy2(os.path.join(root, name), dest)
    for root, dirs, files in os.walk(target, topdown=False):
        relative_root = os.path.relpath(root, target)
        for name in files:
            relative = name if relative_root == "." else os.path.join(relative_root, name)
            key = relative.replace("\\", "/")
            if key in backup_files or is_user_path(key):
                continue
            try:
                os.remove(os.path.join(root, name))
            except OSError:
                pass
        if relative_root != ".":
            try:
                os.rmdir(root)
            except OSError:
                pass


def _extract_into(archive, prefix, staging):
    for info in archive.infolist():
        relative = _safe_relative(_member_name(info), prefix)
        if not relative or is_user_path(relative):
            continue
        dest = os.path.normpath(os.path.join(staging, *relative.split("/")))
        staging_root = os.path.normpath(staging)
        if dest != staging_root and not dest.startswith(staging_root + os.sep):
            raise ValueError("archive path is not safe")
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with archive.open(info) as source, open(dest, "wb") as handle:
            shutil.copyfileobj(source, handle)


def _overlay_staging(staging, target):
    for root, dirs, files in os.walk(staging):
        relative_root = os.path.relpath(root, staging)
        for name in files:
            relative = name if relative_root == "." else os.path.join(relative_root, name)
            key = relative.replace("\\", "/")
            if is_user_path(key):
                continue
            dest = os.path.join(target, relative)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.copy2(os.path.join(root, name), dest)


def install_zip_bytes(payload, target_dir):
    """Validate, back up, unpack, and roll back if the overlay fails."""
    if not payload:
        raise ValueError("empty download")
    target_dir = os.path.abspath(target_dir)
    if not os.path.isdir(target_dir):
        raise ValueError("plugin folder is missing")
    staging = tempfile.mkdtemp(prefix="beep-beep-update-")
    backup = tempfile.mkdtemp(prefix="beep-beep-backup-")
    try:
        zip_path = os.path.join(staging, "release.zip")
        with open(zip_path, "wb") as handle:
            handle.write(payload)
        try:
            archive = zipfile.ZipFile(zip_path)
        except zipfile.BadZipFile as err:
            raise ValueError("download is not a zip file") from err
        with archive:
            prefix = validate_archive(archive)
            unpacked = os.path.join(staging, "unpacked")
            os.makedirs(unpacked, exist_ok=True)
            _extract_into(archive, prefix, unpacked)
        for required in REQUIRED_FILES:
            if not os.path.isfile(os.path.join(unpacked, required)):
                raise ValueError("archive is missing " + required)
        _copy_plugin(target_dir, backup)
        try:
            _overlay_staging(unpacked, target_dir)
        except Exception:
            _restore_plugin(backup, target_dir)
            raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        shutil.rmtree(backup, ignore_errors=True)


def check_for_update(parent, local_version=None, target_dir=None):
    """Start a quiet background check. Safe to call from plugin_app()."""
    global _check_started
    if _check_started:
        return
    _check_started = True
    try:
        local_version = installed_version() if local_version is None else local_version
        target_dir = plugin_dir() if target_dir is None else target_dir

        def work():
            update = None
            try:
                update = find_update(local_version, target_dir)
            except Exception as err:
                _log("info", "Beep Beep update check skipped: %s", err)
                update = None

            def done():
                if update is None:
                    return
                try:
                    _offer(parent, update)
                except Exception as err:
                    _log("info", "Beep Beep update prompt skipped: %s", err)

            try:
                parent.after(0, done)
            except Exception as err:
                _log("info", "Beep Beep update check could not reach the UI: %s", err)

        thread = threading.Thread(target=work, name="beep-beep-update-check", daemon=True)
        thread.start()
    except Exception as err:
        _log("info", "Beep Beep update check skipped: %s", err)


def _offer(parent, update):
    import tkinter as tk
    from tkinter import messagebox

    accepted = _ask_install(parent, update)
    if not accepted:
        return

    waiting = tk.Toplevel(parent)
    waiting.title(tl("Beep Beep"))
    waiting.resizable(False, False)
    waiting.transient(parent.winfo_toplevel())
    tk.Label(
        waiting,
        text=tl("Downloading and installing update, please wait…"),
        padx=24,
        pady=16,
    ).pack()
    _raise_soon(waiting, parent)
    try:
        waiting.grab_set()
    except Exception:
        pass

    def finish(error):
        try:
            waiting.grab_release()
        except Exception:
            pass
        try:
            waiting.destroy()
        except Exception:
            pass
        if error:
            _log("info", "Beep Beep update failed: %s", error)
            try:
                _show_messagebox(
                    messagebox.showerror,
                    tl("Beep Beep"),
                    tl("Update failed. Check the EDMC log for details."),
                    parent,
                )
            except Exception:
                pass
            return
        try:
            _show_messagebox(
                messagebox.showinfo,
                tl("Beep Beep"),
                tl("Update installed. EDMC will now close."),
                parent,
            )
        except Exception:
            pass
        try:
            parent.winfo_toplevel().event_generate("<<Quit>>")
        except Exception as err:
            _log("info", "Beep Beep could not ask EDMC to quit: %s", err)

    def work():
        error = None
        try:
            update.install()
        except Exception as err:
            error = err

        def done():
            finish(error)

        try:
            parent.after(0, done)
        except Exception:
            pass

    threading.Thread(target=work, name="beep-beep-update-install", daemon=True).start()


def _ask_install(parent, update):
    import tkinter as tk

    result = {"install": False}
    window = tk.Toplevel(parent)
    window.title(tl("Beep Beep"))
    window.transient(parent.winfo_toplevel())
    window.resizable(True, True)
    _raise_soon(window, parent)

    header = tl("New Beep Beep update available! ({VERSION})", VERSION=update.version)
    hint = tl("If you choose to install it, EDMC will close so the update can take effect.")
    tk.Label(window, text=header, justify="left", anchor="w", padx=12, pady=8).pack(fill="x")
    tk.Label(window, text=hint, justify="left", anchor="w", wraplength=460, padx=12).pack(fill="x")

    notes = update.changelog or ""
    if notes:
        frame = tk.Frame(window)
        frame.pack(fill="both", expand=True, padx=12, pady=8)
        scroll = tk.Scrollbar(frame)
        text = tk.Text(frame, width=64, height=16, wrap="word", yscrollcommand=scroll.set)
        scroll.config(command=text.yview)
        scroll.pack(side="right", fill="y")
        text.pack(side="left", fill="both", expand=True)
        text.insert("1.0", notes)
        text.config(state="disabled")

    tk.Label(window, text=tl("Install?"), justify="left", anchor="w", padx=12, pady=4).pack(fill="x")

    buttons = tk.Frame(window)
    buttons.pack(fill="x", padx=12, pady=10)

    def choose(install):
        result["install"] = bool(install)
        try:
            window.grab_release()
        except Exception:
            pass
        window.destroy()

    tk.Button(buttons, text=tl("Install"), command=lambda: choose(True)).pack(side="right", padx=4)
    tk.Button(buttons, text=tl("Not now"), command=lambda: choose(False)).pack(side="right", padx=4)
    window.protocol("WM_DELETE_WINDOW", lambda: choose(False))
    try:
        window.grab_set()
    except Exception:
        pass
    parent.wait_window(window)
    return result["install"]


def _window_is_topmost(window):
    if window is None:
        return False
    try:
        if not window.winfo_exists():
            return False
        return bool(window.wm_attributes("-topmost"))
    except Exception:
        return False


def _app_has_topmost(widget, ignore=None):
    """True when any mapped window in this Tk app is always-on-top."""
    if widget is None:
        return False
    try:
        root = widget._root()
    except Exception:
        root = widget
    stack = [root]
    seen = set()
    while stack:
        current = stack.pop()
        marker = id(current)
        if marker in seen:
            continue
        seen.add(marker)
        if current is ignore:
            try:
                stack.extend(current.winfo_children())
            except Exception:
                pass
            continue
        if _window_is_topmost(current):
            try:
                if current.winfo_viewable():
                    return True
            except Exception:
                return True
        try:
            stack.extend(current.winfo_children())
        except Exception:
            continue
    return False


def _raise_above_topmost(window, owner=None):
    """Keep an updater window in front of EDMC and any always-on-top plugin window."""
    if window is None:
        return
    try:
        if not window.winfo_exists():
            return
        keep = _app_has_topmost(owner or window, ignore=window)
        window.wm_attributes("-topmost", True)
        window.lift()
        if not keep:
            window.wm_attributes("-topmost", False)
            window.lift()
    except Exception:
        pass


def _raise_soon(window, owner=None):
    _raise_above_topmost(window, owner)
    try:
        window.after(40, lambda: _raise_above_topmost(window, owner))
        window.after(120, lambda: _raise_above_topmost(window, owner))
    except Exception:
        pass


def _show_messagebox(func, title, message, parent):
    if parent is not None:
        try:
            parent.after(1, lambda: _raise_mapped_dialogs(parent))
            parent.after(40, lambda: _raise_mapped_dialogs(parent))
            parent.after(120, lambda: _raise_mapped_dialogs(parent))
        except Exception:
            pass
    return func(title, message, parent=parent)


def _raise_mapped_dialogs(host):
    import tkinter as tk

    if host is None:
        return
    try:
        root = host.winfo_toplevel()
    except Exception:
        root = host
    stack = [root, host]
    seen = set()
    while stack:
        current = stack.pop()
        marker = id(current)
        if marker in seen:
            continue
        seen.add(marker)
        try:
            children = current.winfo_children()
        except Exception:
            continue
        for child in children:
            stack.append(child)
            if isinstance(child, tk.Toplevel):
                _raise_above_topmost(child, host)


def reset_for_tests():
    global _check_started
    _check_started = False
