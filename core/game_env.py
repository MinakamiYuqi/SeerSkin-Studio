"""Game directory detection, Win32 process checks, atomic I/O & original bundle backup."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
from typing import Any, List, Optional

GAME_PROCESS_NAMES = ("Seer.exe", "NewSeer.exe")
OFFICIAL_CDN_ROOT = "https://newseer.61.com/Assets/StandaloneWindows64"


def resource_root() -> str:
    """Read-only bundled resources root (supports both dev and PyInstaller frozen EXE)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return str(getattr(sys, "_MEIPASS"))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def app_data_root() -> str:
    """Default writable data/backup root beside the application / EXE."""
    if getattr(sys, "frozen", False):
        base = os.path.dirname(os.path.abspath(sys.executable))
    else:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "userdata")


def is_valid_game_root(root: Optional[str]) -> bool:
    if not root or not os.path.isdir(root):
        return False
    yoo = os.path.join(root, "Seer_Data", "yoo", "PetAnimPackage", "ManifestFiles")
    return os.path.isdir(yoo)


def normalize_game_root(hint: Optional[str]) -> Optional[str]:
    if not hint:
        return None
    hint = os.path.abspath(hint.strip().strip('"'))
    if is_valid_game_root(hint):
        return hint
    # Walk up if user chose Seer_Data or Seer.exe
    cur = hint if os.path.isdir(hint) else os.path.dirname(hint)
    for _ in range(3):
        if is_valid_game_root(cur):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    # Walk down up to 3 levels (e.g., SeerLauncher -> Games -> NewSeer)
    if os.path.isdir(hint):
        base_depth = hint.rstrip("\\/").count(os.sep)
        for dp, dns, _ in os.walk(hint):
            depth = dp.rstrip("\\/").count(os.sep) - base_depth
            if depth > 3:
                dns[:] = []
                continue
            if is_valid_game_root(dp):
                return dp
    return None


def detect_game_root() -> Optional[str]:
    """Auto-detect local NewSeer installation."""
    candidates: List[str] = []
    for drv in "CDEFGHIJ":
        candidates.extend(
            [
                f"{drv}:\\SeerLauncher\\Games\\NewSeer",
                f"{drv}:\\Program Files\\SeerLauncher\\Games\\NewSeer",
                f"{drv}:\\Program Files (x86)\\SeerLauncher\\Games\\NewSeer",
                f"{drv}:\\Games\\NewSeer",
                f"{drv}:\\NewSeer",
                f"{drv}:\\Seer\\NewSeer",
            ]
        )
    for cand in candidates:
        norm = normalize_game_root(cand)
        if norm:
            return norm
    return None


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(wintypes.ULONG)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def detect_running_game_process() -> Optional[str]:
    """Return running game executable name if active, else None."""
    targets = {n.lower() for n in GAME_PROCESS_NAMES}
    if os.name == "nt":
        try:
            k32 = ctypes.windll.kernel32
            snap = k32.CreateToolhelp32Snapshot(0x00000002, 0)
            if snap != wintypes.HANDLE(-1).value:
                try:
                    entry = _PROCESSENTRY32W()
                    entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
                    if k32.Process32FirstW(snap, ctypes.byref(entry)):
                        while True:
                            exe = entry.szExeFile
                            if exe.lower() in targets:
                                return exe
                            if not k32.Process32NextW(snap, ctypes.byref(entry)):
                                break
                    return None
                finally:
                    k32.CloseHandle(snap)
        except Exception:
            pass
        try:
            out = subprocess.check_output(
                ["tasklist", "/FO", "CSV", "/NH"],
                creationflags=0x08000000,
                text=True,
                errors="ignore",
                timeout=3,
            )
            for line in out.splitlines():
                if not line.startswith('"'):
                    continue
                exe = line.split('"', 2)[1]
                if exe.lower() in targets:
                    return exe
        except Exception:
            pass
    return None


def atomic_write_bytes(path: str, data: bytes) -> None:
    import time as _time

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp_", dir=os.path.dirname(os.path.abspath(path)))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        last_err: Optional[Exception] = None
        for attempt in range(6):
            try:
                os.replace(tmp, path)
                return
            except PermissionError as exc:
                last_err = exc
                _time.sleep(0.05 * (attempt + 1))
        # Final fallback on Windows when AV / thumbnailer momentarily blocks os.replace
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        try:
            with open(path, "wb") as f2:
                f2.write(data)
                f2.flush()
                os.fsync(f2.fileno())
            return
        except Exception:
            if last_err is not None:
                raise last_err
            raise
    except Exception:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise


def atomic_write_json(path: str, obj: Any) -> None:
    raw = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
    atomic_write_bytes(path, raw)


def read_json(path: str, default: Any) -> Any:
    if not os.path.isfile(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def atomic_copy_file(src: str, dst: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".copy_", dir=os.path.dirname(os.path.abspath(dst)))
    os.close(fd)
    try:
        shutil.copyfile(src, tmp)
        os.replace(tmp, dst)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise


def original_bundle_backup_path(data_root: str, package: str, orig_fhash: str) -> str:
    return os.path.join(
        data_root,
        "backup",
        "original_bundles",
        package,
        orig_fhash[:2],
        orig_fhash,
        "__data",
    )


def preserve_original_bundle(
    data_root: str, package: str, orig_fhash: str, src_data_path: str
) -> str:
    dst = original_bundle_backup_path(data_root, package, orig_fhash)
    if not os.path.isfile(dst) and os.path.isfile(src_data_path):
        atomic_copy_file(src_data_path, dst)
    return dst
