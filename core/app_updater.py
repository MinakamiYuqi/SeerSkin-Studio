"""Non-intrusive online update checker & China-direct high-speed downloader for SeerSkin Studio."""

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
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import game_env as ge

APP_VERSION = "1.6.5"
DEFAULT_REPO = "MinakamiYuqi/SeerSkin-Studio"
DEFAULT_BRANCH = "main"
DEFAULT_EXE_NAME = "SeerSkinStudio.exe"

LogFn = Callable[[str], None]

# (node_id, label, url_template, prefer_system_proxy)
VERSION_JSON_MIRRORS: Tuple[Tuple[str, str, str, bool], ...] = (
    ("gh_proxy", "国内直连 (gh-proxy)", "https://gh-proxy.com/https://raw.githubusercontent.com/{repo}/{branch}/version.json", False),
    ("gcore_jsdelivr", "国内直连 (gcore CDN)", "https://gcore.jsdelivr.net/gh/{repo}@{branch}/version.json", False),
    ("testingcf_jsdelivr", "国内直连 (testingcf CDN)", "https://testingcf.jsdelivr.net/gh/{repo}@{branch}/version.json", False),
    ("ghfast", "国内直连 (ghfast)", "https://ghfast.top/https://raw.githubusercontent.com/{repo}/{branch}/version.json", False),
    ("github_raw", "GitHub Raw", "https://raw.githubusercontent.com/{repo}/{branch}/version.json", True),
)

RELEASE_DOWNLOAD_MIRRORS: Tuple[Tuple[str, str, str, bool], ...] = (
    ("gh_proxy", "国内高速直连 (gh-proxy)", "https://gh-proxy.com/{gh_url}", False),
    ("ghfast", "国内高速直连 (ghfast)", "https://ghfast.top/{gh_url}", False),
    ("ghproxy_net", "国内直连备用 (ghproxy.net)", "https://ghproxy.net/{gh_url}", False),
    ("github_direct", "GitHub 官方直连", "{gh_url}", True),
)


class UpdaterError(RuntimeError):
    """Raised on update check or download failure."""


def parse_semver(ver: str) -> Tuple[int, int, int]:
    """Parse version string like 'v1.6.1' or '1.6.0-beta' -> (1, 6, 1)."""
    s = str(ver or "").strip().lstrip("vV")
    nums = [int(x) for x in re.findall(r"\d+", s)[:3]]
    while len(nums) < 3:
        nums.append(0)
    return (nums[0], nums[1], nums[2])


def is_newer_version(remote_ver: str, local_ver: str = APP_VERSION) -> bool:
    return parse_semver(remote_ver) > parse_semver(local_ver)


def updates_dir(data_root: str) -> str:
    d = os.path.join(data_root, "updates")
    os.makedirs(d, exist_ok=True)
    return d


def resolve_download_dir(data_root: str) -> str:
    """Prefer the running EXE's own directory (same volume, easy to spot & atomic rename);
    fall back to `userdata/updates` when running from source or if EXE directory is read-only."""
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        try:
            probe = os.path.join(exe_dir, f".seerskin_write_probe_{os.getpid()}.tmp")
            with open(probe, "wb") as f:
                f.write(b"ok")
            os.remove(probe)
            return exe_dir
        except OSError:
            pass
    return updates_dir(data_root)


def _build_opener(use_system_proxy: bool) -> urllib.request.OpenerDirector:
    if use_system_proxy:
        return urllib.request.build_opener()
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _http_get_bytes(url: str, *, use_system_proxy: bool, timeout: int = 8) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"SeerSkinStudio/{APP_VERSION}",
            "Accept": "application/json, */*",
            "Cache-Control": "no-cache",
        },
    )
    opener = _build_opener(use_system_proxy)
    with opener.open(req, timeout=timeout) as resp:
        if getattr(resp, "status", 200) >= 400:
            raise UpdaterError(f"HTTP {resp.status}")
        return resp.read()


def build_download_mirrors(tag: str, exe_name: str = DEFAULT_EXE_NAME, repo: str = DEFAULT_REPO) -> List[Dict[str, Any]]:
    clean_tag = str(tag or "").strip()
    if clean_tag and not clean_tag.startswith(("v", "V", "pc-")):
        clean_tag = f"v{clean_tag}"
    gh_url = f"https://github.com/{repo}/releases/download/{clean_tag}/{exe_name}"
    out: List[Dict[str, Any]] = []
    for nid, label, tmpl, prefer_proxy in RELEASE_DOWNLOAD_MIRRORS:
        out.append(
            {
                "id": nid,
                "label": label,
                "url": tmpl.format(gh_url=gh_url),
                "prefer_proxy": prefer_proxy,
            }
        )
    return out


def _normalize_update_payload(
    raw_obj: Dict[str, Any],
    *,
    current_version: str,
    source_node: str,
    source_label: str,
    repo: str = DEFAULT_REPO,
) -> Dict[str, Any]:
    latest = str(raw_obj.get("pc_version") or raw_obj.get("version") or "").strip().lstrip("vV")
    tag = str(raw_obj.get("tag") or (f"v{latest}" if latest else "")).strip()
    exe_name = str(raw_obj.get("pc_exe_name") or DEFAULT_EXE_NAME).strip() or DEFAULT_EXE_NAME
    exe_size = int(raw_obj.get("pc_exe_size") or 0)
    exe_sha256 = str(raw_obj.get("pc_exe_sha256") or "").strip().lower()
    released_at = str(raw_obj.get("released_at") or "").strip()
    release_url = str(raw_obj.get("release_url") or f"https://github.com/{repo}/releases/tag/{tag}").strip()
    highlights = raw_obj.get("highlights")
    if not isinstance(highlights, list):
        highlights = []
    highlights = [str(x).strip() for x in highlights if str(x).strip()]
    has_upd = bool(latest and is_newer_version(latest, current_version))
    return {
        "ok": True,
        "current_version": current_version,
        "latest_version": latest or current_version,
        "has_update": has_upd,
        "tag": tag,
        "released_at": released_at,
        "highlights": highlights,
        "android_version": str(raw_obj.get("android_version") or "").strip(),
        "exe_name": exe_name,
        "exe_size": exe_size,
        "exe_sha256": exe_sha256,
        "release_url": release_url,
        "download_mirrors": build_download_mirrors(tag, exe_name=exe_name, repo=repo) if tag else [],
        "source_node": source_node,
        "source_label": source_label,
        "is_frozen_exe": bool(getattr(sys, "frozen", False)),
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def _check_via_github_releases_api(
    current_version: str, repo: str = DEFAULT_REPO, timeout: int = 8
) -> Dict[str, Any]:
    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    last_err: Optional[Exception] = None
    for use_proxy in (True, False):
        try:
            data = _http_get_bytes(api_url, use_system_proxy=use_proxy, timeout=timeout)
            obj = json.loads(data.decode("utf-8"))
            tag = str(obj.get("tag_name") or "").strip()
            ver = tag.lstrip("vV")
            if ver.startswith("pc-v"):
                ver = ver[4:]
            exe_asset = next(
                (a for a in (obj.get("assets") or []) if str(a.get("name", "")).lower().endswith(".exe")),
                None,
            )
            body_lines = [
                ln.strip().lstrip("-*• ").strip()
                for ln in str(obj.get("body") or "").splitlines()
                if ln.strip().startswith(("-", "*", "•"))
            ][:6]
            digest = str((exe_asset or {}).get("digest") or "")
            sha = digest.split(":", 1)[1].lower() if digest.startswith("sha256:") else ""
            raw = {
                "pc_version": ver,
                "tag": tag,
                "released_at": str(obj.get("published_at") or "")[:10],
                "pc_exe_name": (exe_asset or {}).get("name") or DEFAULT_EXE_NAME,
                "pc_exe_size": int((exe_asset or {}).get("size") or 0),
                "pc_exe_sha256": sha,
                "release_url": obj.get("html_url") or f"https://github.com/{repo}/releases/tag/{tag}",
                "highlights": body_lines,
            }
            return _normalize_update_payload(
                raw,
                current_version=current_version,
                source_node="github_api",
                source_label="GitHub Release API",
                repo=repo,
            )
        except Exception as exc:
            last_err = exc
    raise UpdaterError(f"无法连接更新服务器：{last_err}")


def check_for_update(
    *,
    current_version: str = APP_VERSION,
    repo: str = DEFAULT_REPO,
    branch: str = DEFAULT_BRANCH,
    timeout: int = 6,
) -> Dict[str, Any]:
    """Check latest release version prioritizing China-direct mirrors (zero VPN required)."""
    last_err: Optional[Exception] = None
    for nid, label, tmpl, prefer_proxy in VERSION_JSON_MIRRORS:
        url = tmpl.format(repo=repo, branch=branch)
        try:
            raw_bytes = _http_get_bytes(url, use_system_proxy=prefer_proxy, timeout=timeout)
            obj = json.loads(raw_bytes.decode("utf-8"))
            if isinstance(obj, dict) and (obj.get("pc_version") or obj.get("version")):
                return _normalize_update_payload(
                    obj,
                    current_version=current_version,
                    source_node=nid,
                    source_label=label,
                    repo=repo,
                )
        except Exception as exc:
            last_err = exc
            continue

    # Fallback: GitHub Releases API (works even before version.json is synced on CDN)
    try:
        return _check_via_github_releases_api(current_version=current_version, repo=repo, timeout=timeout + 2)
    except Exception as exc:
        raise UpdaterError(f"检查更新失败（请确认网络连接）：{last_err or exc}")


class UpdateDownloadManager:
    """Thread-safe non-blocking streaming updater with China-direct mirror fallback & SHA-256 verification."""

    def __init__(self, data_root: str, log: LogFn = print) -> None:
        self.data_root = data_root
        self.log = log
        self._lock = threading.Lock()
        self._cancel_ev = threading.Event()
        self._worker: Optional[threading.Thread] = None
        self._status: Dict[str, Any] = {
            "state": "idle",  # idle | downloading | done | error | cancelled
            "tag": "",
            "version": "",
            "node": "",
            "node_label": "",
            "downloaded": 0,
            "total": 0,
            "percent": 0.0,
            "speed_bps": 0,
            "saved_path": "",
            "sha256_verified": False,
            "error": "",
        }

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._status)

    def cancel(self) -> Dict[str, Any]:
        self._cancel_ev.set()
        with self._lock:
            if self._status["state"] == "downloading":
                self._status["state"] = "cancelled"
                self._status["error"] = "已取消下载"
            return dict(self._status)

    def start_download(self, update_info: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            if self._status["state"] == "downloading":
                return dict(self._status)
            tag = str(update_info.get("tag") or "").strip()
            ver = str(update_info.get("latest_version") or tag.lstrip("vV")).strip()
            exe_name = str(update_info.get("exe_name") or DEFAULT_EXE_NAME).strip()
            mirrors = update_info.get("download_mirrors") or build_download_mirrors(tag, exe_name=exe_name)
            if not mirrors:
                raise UpdaterError("缺少可用的下载地址，请先点击「检查更新」")
            self._cancel_ev.clear()
            self._status = {
                "state": "downloading",
                "tag": tag,
                "version": ver,
                "node": mirrors[0]["id"],
                "node_label": mirrors[0]["label"],
                "downloaded": 0,
                "total": int(update_info.get("exe_size") or 0),
                "percent": 0.0,
                "speed_bps": 0,
                "saved_path": "",
                "sha256_verified": False,
                "error": "",
            }
            self._worker = threading.Thread(
                target=self._run_download,
                args=(tag, ver, exe_name, mirrors, str(update_info.get("exe_sha256") or "").lower()),
                daemon=True,
                name="SeerSkin-UpdateDL",
            )
            self._worker.start()
            return dict(self._status)

    def _run_download(
        self,
        tag: str,
        ver: str,
        exe_name: str,
        mirrors: List[Dict[str, Any]],
        expected_sha256: str,
    ) -> None:
        dst_dir = resolve_download_dir(self.data_root)
        safe_tag = re.sub(r"[^A-Za-z0-9._\-]", "_", tag or ver or "latest")
        out_path = os.path.join(dst_dir, f"SeerSkinStudio-{safe_tag}.exe")
        if getattr(sys, "frozen", False) and os.path.abspath(out_path).lower() == os.path.abspath(sys.executable).lower():
            out_path = os.path.join(dst_dir, f"SeerSkinStudio-{safe_tag}-new.exe")
        part_path = out_path + ".part"
        last_err: Optional[Exception] = None

        # Build attempt sequence: China-direct mirrors bypassing proxy first, then proxy fallback
        attempts: List[Tuple[str, str, str, bool]] = []
        for m in mirrors:
            attempts.append((m["id"], m["label"], m["url"], bool(m.get("prefer_proxy", False))))
            if not m.get("prefer_proxy", False):
                # Also keep system-proxy fallback for users on proxy-only networks
                attempts.append((m["id"] + "_proxy", m["label"] + " (系统代理)", m["url"], True))

        for nid, nlabel, url, use_proxy in attempts:
            if self._cancel_ev.is_set():
                return
            with self._lock:
                self._status["node"] = nid
                self._status["node_label"] = nlabel
                self._status["downloaded"] = 0
                self._status["percent"] = 0.0
                self._status["speed_bps"] = 0
            try:
                req = urllib.request.Request(url, headers={"User-Agent": f"SeerSkinStudio/{APP_VERSION}"})
                opener = _build_opener(use_proxy)
                with opener.open(req, timeout=20) as resp:
                    if getattr(resp, "status", 200) >= 400:
                        raise UpdaterError(f"HTTP {resp.status}")
                    clen = int(resp.headers.get("Content-Length") or 0)
                    if clen > 0:
                        with self._lock:
                            self._status["total"] = clen
                    hasher = hashlib.sha256()
                    dl = 0
                    t_start = time.monotonic()
                    first_chunk = b""
                    with open(part_path, "wb") as f:
                        while True:
                            if self._cancel_ev.is_set():
                                raise UpdaterError("CANCELLED")
                            chunk = resp.read(65536)
                            if not chunk:
                                break
                            if not first_chunk:
                                first_chunk = chunk[:16]
                                if not first_chunk.startswith(b"MZ"):
                                    raise UpdaterError("镜像返回的不是有效 EXE 文件（可能节点限流）")
                            f.write(chunk)
                            hasher.update(chunk)
                            dl += len(chunk)
                            dt = max(0.05, time.monotonic() - t_start)
                            with self._lock:
                                tot = self._status["total"] or clen
                                self._status["downloaded"] = dl
                                self._status["speed_bps"] = int(dl / dt)
                                if tot > 0:
                                    self._status["percent"] = round(min(100.0, dl * 100.0 / tot), 1)
                    if dl < 1_000_000:
                        raise UpdaterError(f"下载体积异常过小 ({dl} B)")
                    got_sha = hasher.hexdigest().lower()
                    sha_ok = False
                    if expected_sha256:
                        if got_sha != expected_sha256:
                            raise UpdaterError("SHA-256 校验不一致，已自动切换备用节点重试")
                        sha_ok = True
                    os.replace(part_path, out_path)
                    with self._lock:
                        self._status.update(
                            {
                                "state": "done",
                                "downloaded": dl,
                                "total": dl,
                                "percent": 100.0,
                                "saved_path": out_path,
                                "sha256_verified": sha_ok,
                                "error": "",
                            }
                        )
                    self.log(f"[在线更新] 已通过 {nlabel} 下载新版 {tag} -> {out_path} ({dl / 1048576:.2f} MB)")
                    return
            except Exception as exc:
                try:
                    if os.path.isfile(part_path):
                        os.remove(part_path)
                except OSError:
                    pass
                if self._cancel_ev.is_set() or str(exc) == "CANCELLED":
                    return
                last_err = exc
                continue

        with self._lock:
            self._status["state"] = "error"
            self._status["error"] = f"全部下载节点均未成功：{last_err}"
        self.log(f"[在线更新失败] {last_err}")


def _vbs_quote(s: str) -> str:
    return '"' + str(s).replace('"', '""') + '"'


def build_silent_swap_vbs(src_exe: str, cur_exe: str, *, relaunch: bool = True) -> str:
    """Build a UTF-16LE VBScript for zero-console-window, Unicode-safe EXE self-replacement.

    Why VBScript (`wscript.exe`) instead of `.bat` (`cmd.exe`):
    1. `wscript.exe` is a true WINDOWS_GUI subsystem binary -> 0 black console windows ever flash.
    2. UTF-16LE with BOM handles arbitrary Chinese/Unicode paths (`G:\\Gemini\\换肤软件\\...`) natively.
    3. PyInstaller `--onefile` spawns a parent bootloader process that holds the file lock on `cur_exe`
       even after the Python child (`os.getpid()`) exits; retrying `MoveFile curExe -> curExe.old`
       automatically waits until BOTH parent & child fully release the handle before swapping atomically.
    """
    src_q = _vbs_quote(os.path.abspath(src_exe))
    cur_q = _vbs_quote(os.path.abspath(cur_exe))
    bak_q = _vbs_quote(os.path.abspath(cur_exe) + ".old")
    relaunch_line = (
        '  sh.Run """" & curExe & """", 1, False\r\n'
        if relaunch
        else ""
    )
    return (
        "Option Explicit\r\n"
        'Dim fso, sh, srcExe, curExe, bakExe, i, swapped\r\n'
        'Set fso = CreateObject("Scripting.FileSystemObject")\r\n'
        'Set sh = CreateObject("WScript.Shell")\r\n'
        f"srcExe = {src_q}\r\n"
        f"curExe = {cur_q}\r\n"
        f"bakExe = {bak_q}\r\n"
        "swapped = False\r\n"
        "WScript.Sleep 600\r\n"
        "For i = 1 To 60\r\n"
        "  On Error Resume Next\r\n"
        "  Err.Clear\r\n"
        "  If fso.FileExists(bakExe) Then fso.DeleteFile bakExe, True\r\n"
        "  Err.Clear\r\n"
        "  If fso.FileExists(curExe) Then\r\n"
        "    fso.MoveFile curExe, bakExe\r\n"
        "  End If\r\n"
        "  If Err.Number = 0 Then\r\n"
        "    Err.Clear\r\n"
        "    fso.MoveFile srcExe, curExe\r\n"
        "    If Err.Number = 0 Then\r\n"
        "      swapped = True\r\n"
        "      If fso.FileExists(bakExe) Then fso.DeleteFile bakExe, True\r\n"
        "      Exit For\r\n"
        "    Else\r\n"
        "      Err.Clear\r\n"
        "      If fso.FileExists(bakExe) And Not fso.FileExists(curExe) Then fso.MoveFile bakExe, curExe\r\n"
        "    End If\r\n"
        "  End If\r\n"
        "  On Error GoTo 0\r\n"
        "  WScript.Sleep 300\r\n"
        "Next\r\n"
        "If swapped Then\r\n"
        f"{relaunch_line}"
        "Else\r\n"
        "  On Error Resume Next\r\n"
        '  If fso.FileExists(srcExe) Then sh.Run """" & srcExe & """", 1, False\r\n'
        "  On Error GoTo 0\r\n"
        "End If\r\n"
        "On Error Resume Next\r\n"
        "fso.DeleteFile WScript.ScriptFullName, True\r\n"
    )


def apply_downloaded_exe_and_restart(new_exe_path: str) -> Dict[str, Any]:
    """When running as a frozen single-file EXE, spawn a silent `wscript.exe` helper to swap & relaunch."""
    if not getattr(sys, "frozen", False):
        raise UpdaterError("当前为源码运行模式，请直接到下载目录查看或运行新版 EXE")
    src = os.path.abspath(str(new_exe_path or ""))
    if not os.path.isfile(src):
        raise UpdaterError("找不到已下载的新版 EXE 文件")
    with open(src, "rb") as f:
        if f.read(2) != b"MZ":
            raise UpdaterError("下载的文件不是有效的 Windows EXE")
    cur_exe = os.path.abspath(sys.executable)
    if src.lower() == cur_exe.lower():
        raise UpdaterError("新版文件与当前运行文件相同，无需重复替换")
    pid = os.getpid()
    vbs_path = os.path.join(tempfile.gettempdir(), f"seerskin_update_{pid}.vbs")
    vbs_code = build_silent_swap_vbs(src, cur_exe, relaunch=True)
    # UTF-16LE with BOM guarantees wscript.exe reads Chinese/Unicode paths identically on all Windows locales
    with open(vbs_path, "wb") as f:
        f.write(b"\xff\xfe" + vbs_code.encode("utf-16-le"))
    wscript = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "wscript.exe")
    if not os.path.isfile(wscript):
        wscript = "wscript.exe"
    subprocess.Popen([wscript, "//B", "//Nologo", vbs_path], close_fds=True)
    return {"scheduled": True, "target_exe": cur_exe, "source_exe": src}
