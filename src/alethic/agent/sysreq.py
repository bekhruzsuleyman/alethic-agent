"""Can this computer run a given model locally? Worked out from the model itself, never from a fixed size:

    weights   = size of the .pt file (local file, else Hugging Face's file size, else params x 4 bytes from the config)
    kv cache  = 2 x n_layers x n_kv_heads x head_dim x max_seq_len x 4 bytes
    need RAM  = 1.25 x weights + kv cache + 0.7 GB   (Python + PyTorch + loading headroom)
    need disk = weights + 0.2 GB in the models folder (only when it still has to be downloaded)

verdict:  ok     total and free RAM both cover it
          tight  the computer has enough RAM, but not enough is free now: close other programs (it still starts)
          no     total RAM (or 64-bit Python) is not enough: it can't run here, wait for the API / subscription
The probes (memory, disk, file size) are injected, so the tests never depend on the machine they run on."""
from __future__ import annotations

import ctypes
import os
import shutil
import struct
import sys
from dataclasses import dataclass

GB = 1024 ** 3
LOAD_FACTOR, RUNTIME = 1.25, int(0.7 * GB)
API_HINT = ("Running it on this computer isn't possible. Alethic will also be available through an API / subscription: "
            "keep Alethic updated (/update) and it will show up there.")


@dataclass
class Check:
    verdict: str            # "ok" | "tight" | "no"
    need_ram: int
    total_ram: int
    free_ram: int
    message: str


def params_from_config(cfg: dict) -> int:
    if cfg.get("expected_params"):
        return int(cfg["expected_params"])
    d, layers, v = cfg["d_model"], cfg["n_layers"], cfg["vocab_size"]
    q = cfg["n_heads"] * cfg["head_dim"]
    kv = cfg.get("n_kv_heads", cfg["n_heads"]) * cfg["head_dim"]
    per_layer = d * q + 2 * d * kv + q * d + 3 * d * cfg["ffn_hidden"] + 2 * d
    return v * d + layers * per_layer + d          # output head tied to the embedding


def kv_cache_bytes(cfg: dict, bytes_per=4) -> int:
    return 2 * cfg["n_layers"] * cfg.get("n_kv_heads", cfg["n_heads"]) * cfg["head_dim"] * cfg["max_seq_len"] * bytes_per


def need_ram(cfg: dict, weights_bytes: int | None) -> int:
    w = weights_bytes or params_from_config(cfg) * 4
    return int(LOAD_FACTOR * w) + kv_cache_bytes(cfg) + RUNTIME


# ---------------------------------------------------------------- probes
def memory() -> tuple[int, int]:
    """(total, available) bytes; (0, 0) when it can't be read (then nothing is blocked)."""
    try:
        if os.name == "nt":
            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                            ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong),
                            ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                            ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MS()
            m.dwLength = ctypes.sizeof(MS)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
                return int(m.ullTotalPhys), int(m.ullAvailPhys)
        elif sys.platform == "darwin":
            import subprocess
            total = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=2).stdout)
            vm = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=2).stdout
            page = int(vm.split("page size of")[1].split()[0]) if "page size of" in vm else 4096
            pages = {k.strip(): int(v.strip().rstrip(".")) for k, v in (l.split(":", 1) for l in vm.splitlines()[1:] if ":" in l)
                     if v.strip().rstrip(".").isdigit()}
            free = sum(pages.get(k, 0) for k in ("Pages free", "Pages inactive", "Pages speculative", "Pages purgeable"))
            return total, free * page
        else:
            info = {}
            with open("/proc/meminfo") as f:
                for line in f:
                    k, v = line.split(":", 1)
                    info[k] = int(v.split()[0]) * 1024
            return info["MemTotal"], info.get("MemAvailable", info.get("MemFree", 0))
    except Exception:
        pass
    return 0, 0


def disk_free(folder: str) -> int:
    path = folder
    while path and not os.path.exists(path):
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    try:
        return shutil.disk_usage(path or ".").free
    except OSError:
        return 0


def remote_size(repo: str, filename: str) -> int | None:
    """File size on Hugging Face (a HEAD request, 3 s), or None offline."""
    try:
        from huggingface_hub import get_hf_file_metadata, hf_hub_url
        return get_hf_file_metadata(hf_hub_url(repo, filename), timeout=3).size
    except Exception:
        return None


def _gb(n: int) -> str:
    return "%.1f GB" % (n / GB)


# ---------------------------------------------------------------- the check
def check(label: str, cfg: dict, weights_bytes: int | None, mem=memory, bits=None) -> Check:
    need = need_ram(cfg, weights_bytes)
    total, free = mem()
    if (bits or struct.calcsize("P") * 8) < 64:
        return Check("no", need, total, free, "%s needs 64-bit Windows/Python. %s" % (label, API_HINT))
    if not total:                                           # can't read memory: don't block anyone
        return Check("ok", need, 0, 0, "")
    if total < need:
        return Check("no", need, total, free, "%s needs about %s of memory (RAM); this computer has %s in total. %s"
                     % (label, _gb(need), _gb(total), API_HINT))
    if free < need:
        return Check("tight", need, total, free, "%s needs about %s of free memory, and %s is free right now. "
                     "Close other programs (browser tabs use a lot), or it may be very slow." % (label, _gb(need), _gb(free)))
    return Check("ok", need, total, free, "")


def check_disk(label: str, weights_bytes: int | None, folder: str, free_fn=disk_free) -> str:
    """'' when the download fits, else a message. Unknown size or unreadable disk -> ''."""
    if not weights_bytes:
        return ""
    free = free_fn(folder)
    need = weights_bytes + int(0.2 * GB)
    if free and free < need:
        return ("Downloading %s needs %s of free disk space in %s, and %s is free. Free some space and start again."
                % (label, _gb(need), folder, _gb(free)))
    return ""


def report(cfg: dict, weights_bytes: int | None, mem=memory) -> str:
    """One line for /status."""
    total, free = mem()
    need = need_ram(cfg, weights_bytes)
    if not total:
        return "needs ~%s RAM (this computer's memory could not be read)" % _gb(need)
    return "needs ~%s RAM · this computer: %s total, %s free" % (_gb(need), _gb(total), _gb(free))


def preflight(label: str, cfg_path: str, weights_path: str, repo: str | None = None, hf_file: str | None = None,
              mem=memory, size_fn=remote_size, free_fn=disk_free) -> Check:
    """Everything to decide before downloading or loading a model. verdict 'no' -> don't download, don't load."""
    from alethic.agent.modelio import read_config
    cfg = read_config(cfg_path)
    have = os.path.isfile(weights_path)
    size = os.path.getsize(weights_path) if have else (size_fn(repo, hf_file) if repo and hf_file else None)
    c = check(label, cfg, size, mem)
    if c.verdict != "no" and not have:
        disk = check_disk(label, size, os.path.dirname(os.path.abspath(weights_path)), free_fn)
        if disk:
            return Check("no", c.need_ram, c.total_ram, c.free_ram, disk)
    return c
