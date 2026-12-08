"""Self-update from GitHub Releases of bekhruzsuleyman/alethic-agent.

    check      at startup, in a background thread: at most once a day, 3 s timeout, never blocks or fails loudly.
               A release counts when its tag (v0.2.0) is newer than alethic.__version__ and it has the setup exe.
    /update    downloads alethic-agent-setup.exe (the program only, no model) into the temp folder, checks its sha256,
               then a small script waits for Alethic to close, runs the installer quietly into the same folder and
               opens Alethic again. Model files live in the models folder (launcher.models_dir) and are never touched.

The network is injected (fetch_json, open_url), so the tests never need a connection."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

from alethic import __version__

REPO = "bekhruzsuleyman/alethic-agent"
API = "https://api.github.com/repos/%s/releases/latest" % REPO
ASSET = "alethic-agent-setup.exe"
CHECK_EVERY = 24 * 3600
TIMEOUT = 3
AGENT = "AlethicAgent/%s (+https://bekhruz.org)" % __version__


# ---------------------------------------------------------------- versions
def parse_version(text: str) -> tuple:
    """'v0.2.10' -> (0, 2, 10). Anything after the numbers (-beta) is ignored; no numbers -> ()."""
    m = re.match(r"\s*v?(\d+(?:\.\d+)*)", text or "")
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


def is_newer(remote: str, local: str = __version__) -> bool:
    r, l = parse_version(remote), parse_version(local)
    n = max(len(r), len(l))
    return bool(r) and r + (0,) * (n - len(r)) > l + (0,) * (n - len(l))


# ---------------------------------------------------------------- release info
def release_info(rel: dict) -> dict | None:
    """GitHub's release JSON -> {version, url, size, sha256, notes}, or None when it has no setup exe or is a draft."""
    if not rel or rel.get("draft") or rel.get("prerelease"):
        return None
    asset = next((a for a in rel.get("assets") or [] if a.get("name") == ASSET), None)
    if not asset:
        return None
    sha = ""
    digest = asset.get("digest") or ""                      # GitHub fills "sha256:<hex>" for uploaded assets
    if digest.startswith("sha256:"):
        sha = digest[7:]
    else:                                                   # older releases: the release text has "sha256: <hex>"
        m = re.search(r"sha256:\s*([0-9a-fA-F]{64})", rel.get("body") or "")
        sha = m.group(1) if m else ""
    notes = "\n".join((rel.get("body") or "").strip().splitlines()[:8])
    notes = re.sub(r"(?im)^\s*sha256:.*$", "", notes).strip()
    return {"version": (rel.get("tag_name") or "").lstrip("v"), "url": asset["browser_download_url"],
            "size": int(asset.get("size") or 0), "sha256": sha.lower(), "notes": notes}


def fetch_json(url: str, timeout: float = TIMEOUT) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def state_path() -> str:
    from alethic.agent.launcher import user_folder
    return os.path.join(user_folder(), "update.json")


def _load(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save(path: str, data: dict) -> None:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, path)
    except OSError:
        pass


def check(force: bool = False, fetch=fetch_json, now=time.time, path: str | None = None, local: str = __version__) -> dict | None:
    """-> info of a newer release, or None. Asks GitHub at most once per CHECK_EVERY unless force; errors -> None."""
    path = path or state_path()
    st = _load(path)
    info = st.get("latest")
    if force or "checked" not in st or now() - float(st["checked"]) >= CHECK_EVERY:
        try:
            info = release_info(fetch(API))
        except Exception:
            return info if info and is_newer(info.get("version", ""), local) else None   # offline: keep what we knew
        _save(path, {"checked": now(), "latest": info})
    return info if info and is_newer(info.get("version", ""), local) else None


class Checker:
    """Runs check() in a daemon thread; notice() returns the one-line message once, when the answer is in."""

    def __init__(self, check_fn=check):
        self.info, self.done, self._shown = None, threading.Event(), False
        self._check = check_fn

    def start(self) -> "Checker":
        threading.Thread(target=self._run, daemon=True).start()
        return self

    def _run(self) -> None:
        try:
            self.info = self._check()
        except Exception:
            self.info = None
        self.done.set()

    def notice(self) -> str | None:
        if self._shown or not self.done.is_set() or not self.info:
            return None
        self._shown = True
        return "update %s is available (you have %s). type /update to install it; your models stay" % (self.info["version"], __version__)


# ---------------------------------------------------------------- install
def can_self_update() -> bool:
    return bool(getattr(sys, "frozen", False)) and os.name == "nt"


def download(info: dict, folder: str, open_url=None, progress=None) -> str:
    """Stream the setup exe to folder/.part, check size and sha256, then rename. Raises ValueError on a bad file."""
    open_url = open_url or (lambda u: urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": AGENT}), timeout=30))
    os.makedirs(folder, exist_ok=True)
    final = os.path.join(folder, "alethic-setup-%s.exe" % info["version"])
    part = final + ".part"
    h, got = hashlib.sha256(), 0
    try:
        with open_url(info["url"]) as r, open(part, "wb") as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk); h.update(chunk); got += len(chunk)
                if progress:
                    progress(got, info.get("size") or 0)
        if info.get("size") and got != info["size"]:
            raise ValueError("download stopped early (%d of %d bytes)" % (got, info["size"]))
        if info.get("sha256") and h.hexdigest() != info["sha256"]:
            raise ValueError("the file's sha256 does not match the release; it was not installed")
        os.replace(part, final)
        return final
    finally:
        if os.path.exists(part):
            os.remove(part)


def installer_script(setup: str, install_dir: str, version: str) -> str:
    exe = os.path.join(install_dir, "alethic.exe")
    return "\r\n".join([
        "@echo off",
        "chcp 65001 >nul",
        "title Updating Alethic",
        "echo Updating Alethic to %s. Your models are not touched." % version,
        "timeout /t 3 /nobreak >nul",
        '"%s" /quiet /no-weights "/dir=%s"' % (setup, install_dir),
        "if errorlevel 1 (",
        "  echo Update failed. Details: %TEMP%\\alethic-setup.log",
        "  echo Alethic was not changed if the installer stopped early. Run the setup file again: %s" % setup,
        "  pause",
        "  exit /b 1",
        ")",
        'del "%s" >nul 2>nul' % setup,
        'start "" "%s"' % exe,
        "exit /b 0", ""])


def start_install(setup: str, install_dir: str, version: str) -> str:
    """Write the update script and start it in its own window; the caller must then quit Alethic."""
    script = os.path.join(tempfile.gettempdir(), "alethic-update-%s.cmd" % version)
    with open(script, "w", encoding="utf-8") as f:
        f.write(installer_script(setup, install_dir, version))
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    subprocess.Popen(["cmd", "/c", script], creationflags=flags, close_fds=True)
    return script


def run_update(say=print, check_fn=check, download_fn=download, start_fn=start_install, frozen=None) -> tuple[str, bool]:
    """The /update command. -> (message, quit_now)."""
    info = check_fn(force=True)
    if not info:
        return "Alethic %s is the newest version" % __version__, False
    if not (can_self_update() if frozen is None else frozen):
        return ("update %s is out. this copy runs from source or pip, so update it yourself: git pull, or "
                "pip install -U alethic" % info["version"]), False
    size = info.get("size") or 0
    say("downloading Alethic %s (%d MB, the program only)..." % (info["version"], size // (1 << 20)))
    last = [0]

    def progress(got, total):
        if total and got * 10 // total > last[0]:
            last[0] = got * 10 // total
            say("  %d%%" % (last[0] * 10))
    try:
        setup = download_fn(info, os.path.join(tempfile.gettempdir(), "alethic-update"), progress=progress)
    except Exception as exc:
        return "update failed: %s. nothing was changed" % exc, False
    start_fn(setup, os.path.dirname(sys.executable), info["version"])
    return "closing Alethic to install %s; it opens again by itself" % info["version"], True
