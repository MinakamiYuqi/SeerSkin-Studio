"""Cloud on-demand player-made Flash .swf showcase & downloader (backed by Git repository)."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import game_env as ge
from . import swf_compiler as swfc

DEFAULT_REPO = "MinakamiYuqi/SeerSkin-Studio"
DEFAULT_BRANCH = "main"

# (source_id, url_template, prefer_system_proxy)
# Prioritize China-direct fast CDN mirrors first so users without VPN download SWFs in ~2-3s.
COMMUNITY_SWF_RAW_BASES: Tuple[Tuple[str, str, bool], ...] = (
    ("gh_proxy", "https://gh-proxy.com/https://raw.githubusercontent.com/{repo}/{branch}/community_swf/{rel}", False),
    ("gcore_jsdelivr", "https://gcore.jsdelivr.net/gh/{repo}@{branch}/community_swf/{rel}", False),
    ("testingcf_jsdelivr", "https://testingcf.jsdelivr.net/gh/{repo}@{branch}/community_swf/{rel}", False),
    ("jsdelivr_cdn", "https://cdn.jsdelivr.net/gh/{repo}@{branch}/community_swf/{rel}", False),
    ("github_raw", "https://raw.githubusercontent.com/{repo}/{branch}/community_swf/{rel}", True),
)

_LAST_FAST_SOURCE_ID: Optional[str] = None


class CommunitySwfError(RuntimeError):
    """Domain error raised for community SWF catalog or download issues."""


class DownloadPausedError(CommunitySwfError):
    """Raised when a streaming SWF download is intentionally paused (keeping .part checkpoint)."""

    def __init__(self, downloaded_bytes: int = 0) -> None:
        super().__init__("下载已暂停")
        self.downloaded_bytes = downloaded_bytes


class DownloadCancelledError(CommunitySwfError):
    """Raised when a streaming SWF download is intentionally cancelled."""


def community_swf_cache_dir(data_root: str) -> str:
    return os.path.join(data_root, "exports", "swf_community_cache")


def community_preview_cache_dir(data_root: str) -> str:
    return os.path.join(community_swf_cache_dir(data_root), "previews")


def _remote_catalog_path(data_root: str) -> str:
    return os.path.join(community_swf_cache_dir(data_root), "catalog.remote.json")


def _builtin_community_dir() -> str:
    return os.path.join(ge.resource_root(), "community_swf")


def _repo_community_dir() -> str:
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "community_swf")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _fetch_remote_bytes(
    rel_path: str, repo: str, branch: str, timeout: int = 12
) -> Tuple[bytes, str, str]:
    """Download bytes across China-direct CDN mirrors & GitHub with sticky fastest-node memory."""
    global _LAST_FAST_SOURCE_ID
    last_err: Optional[Exception] = None
    bases = list(COMMUNITY_SWF_RAW_BASES)
    if _LAST_FAST_SOURCE_ID:
        bases.sort(key=lambda x: 0 if x[0] == _LAST_FAST_SOURCE_ID else 1)
    for src_id, tmpl, prefer_proxy in bases:
        url = tmpl.format(repo=repo, branch=branch, rel=rel_path.lstrip("/"))
        openers = (
            (urllib.request.build_opener(), urllib.request.build_opener(urllib.request.ProxyHandler({})))
            if prefer_proxy
            else (urllib.request.build_opener(urllib.request.ProxyHandler({})), urllib.request.build_opener())
        )
        for opener in openers:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 SeerSkinStudio"})
            try:
                with opener.open(req, timeout=timeout) as resp:
                    data = resp.read()
                    _LAST_FAST_SOURCE_ID = src_id
                    return data, src_id, url
            except urllib.error.HTTPError as e:
                last_err = e
                if e.code == 404:
                    break
            except Exception as e:
                last_err = e
    raise CommunitySwfError(f"云端拉取 {rel_path} 失败：{last_err or '网络不可达'}")


def _read_raw_catalog(data_root: str) -> Dict[str, Any]:
    builtin_path = os.path.join(_builtin_community_dir(), "catalog.json")
    base = ge.read_json(builtin_path, {}) if os.path.isfile(builtin_path) else {}
    if not isinstance(base, dict) or not isinstance(base.get("items"), list):
        base = {"version": 1, "repo": DEFAULT_REPO, "branch": DEFAULT_BRANCH, "categories": [], "items": []}

    remote_path = _remote_catalog_path(data_root)
    if os.path.isfile(remote_path):
        rem = ge.read_json(remote_path, {})
        if isinstance(rem, dict) and isinstance(rem.get("items"), list) and rem["items"]:
            # Prefer remote catalog only if it has at least as many entries or higher version
            if int(rem.get("version", 1)) >= int(base.get("version", 1)) and len(rem["items"]) >= len(base["items"]):
                return rem
    return base


def load_community_catalog(
    data_root: str,
    *,
    refresh_remote: bool = False,
    log: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Load offline baseline or refreshed Git community SWF catalog with cache/compiled status."""
    cat = _read_raw_catalog(data_root)
    repo = str(cat.get("repo") or DEFAULT_REPO)
    branch = str(cat.get("branch") or DEFAULT_BRANCH)
    remote_status = "offline"
    remote_error = ""

    if refresh_remote:
        try:
            raw_b, src_id, _url = _fetch_remote_bytes("catalog.json", repo, branch, timeout=12)
            rem = json.loads(raw_b.decode("utf-8"))
            if isinstance(rem, dict) and isinstance(rem.get("items"), list) and rem["items"]:
                os.makedirs(community_swf_cache_dir(data_root), exist_ok=True)
                ge.atomic_write_json(_remote_catalog_path(data_root), rem)
                cat = rem
                repo = str(cat.get("repo") or DEFAULT_REPO)
                branch = str(cat.get("branch") or DEFAULT_BRANCH)
                remote_status = f"updated:{src_id}"
                if log:
                    log(f"[玩家自制SWF] 已从 {src_id} 同步最新云端目录（{len(rem['items'])} 款）")
        except Exception as e:
            remote_status = "error"
            remote_error = str(e)
            if log:
                log(f"[玩家自制SWF] 云端目录刷新失败，继续使用本地收录基线：{e}")

    cache_dir = community_swf_cache_dir(data_root)
    compiled_items = swfc.list_compiled_swf_bundles(data_root)
    by_comm_id: Dict[str, str] = {}
    by_title: Dict[str, str] = {}
    by_swf_stem: Dict[str, str] = {}
    for cb in compiled_items:
        bn = cb.get("bundle_filename") or ""
        cid = str(cb.get("source_community_id") or "").strip()
        if cid and cid not in by_comm_id:
            by_comm_id[cid] = bn
        nm = str(cb.get("name") or "").strip()
        if nm and nm not in by_title:
            by_title[nm] = bn
        swfn = os.path.splitext(str(cb.get("source_swf") or ""))[0]
        if swfn and swfn not in by_swf_stem:
            by_swf_stem[swfn] = bn

    items_out: List[Dict[str, Any]] = []
    counts: Dict[str, int] = {"all": 0, "downloaded": 0}
    total_bytes = 0
    downloaded_bytes = 0

    for raw_it in cat.get("items") or []:
        if not isinstance(raw_it, dict):
            continue
        it = dict(raw_it)
        sid = str(it.get("id") or "").strip()
        fn = os.path.basename(str(it.get("filename") or f"{sid}.swf"))
        sz = int(it.get("size_bytes") or 0)
        cat_id = str(it.get("category") or "other")

        local_swf = os.path.join(cache_dir, fn)
        is_dl = bool(os.path.isfile(local_swf) and (sz <= 0 or os.path.getsize(local_swf) == sz))
        compiled_bn = (
            by_comm_id.get(sid)
            or by_title.get(str(it.get("title") or "").strip())
            or by_swf_stem.get(sid)
            or ""
        )

        it["downloaded"] = is_dl
        it["local_swf_path"] = local_swf if is_dl else ""
        it["compiled_bundle"] = compiled_bn
        it["preview_url"] = f"/api/community_swf/preview/{sid}"
        items_out.append(it)

        counts["all"] += 1
        counts[cat_id] = counts.get(cat_id, 0) + 1
        total_bytes += sz
        if is_dl:
            counts["downloaded"] += 1
            downloaded_bytes += sz

    return {
        "version": cat.get("version", 1),
        "repo": repo,
        "branch": branch,
        "updated_at": cat.get("updated_at", ""),
        "categories": cat.get("categories") or [],
        "items": items_out,
        "counts": counts,
        "total_bytes": total_bytes,
        "downloaded_bytes": downloaded_bytes,
        "cache_dir": cache_dir,
        "remote_status": remote_status,
        "remote_error": remote_error,
    }


def _find_catalog_item(item_id: str, data_root: str) -> Tuple[Dict[str, Any], str, str]:
    sid = str(item_id or "").strip()
    cat = _read_raw_catalog(data_root)
    repo = str(cat.get("repo") or DEFAULT_REPO)
    branch = str(cat.get("branch") or DEFAULT_BRANCH)
    for it in cat.get("items") or []:
        if str(it.get("id") or "") == sid:
            return dict(it), repo, branch
    raise CommunitySwfError(f"未在云端目录中找到自制皮肤：{item_id}")


def download_community_swf(
    item_id: str,
    data_root: str,
    *,
    force: bool = False,
    log: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Download an archive-hosted community SWF into swf_community_cache and verify SHA-256."""
    item, repo, branch = _find_catalog_item(item_id, data_root)
    fn = os.path.basename(str(item.get("filename") or f"{item['id']}.swf"))
    expected_sha = str(item.get("sha256") or "").strip().lower()
    cache_dir = community_swf_cache_dir(data_root)
    os.makedirs(cache_dir, exist_ok=True)
    local_swf = os.path.join(cache_dir, fn)

    if not force and os.path.isfile(local_swf):
        try:
            with open(local_swf, "rb") as f:
                hdr = f.read(3)
            if hdr in (b"FWS", b"CWS", b"ZWS") and (not expected_sha or _sha256_file(local_swf) == expected_sha):
                return {
                    "item": item,
                    "swf_path": local_swf,
                    "from_cache": True,
                    "source": "cache",
                    "url": local_swf,
                }
        except OSError:
            pass

    data: Optional[bytes] = None
    src_id = ""
    url = ""
    remote_err: Optional[Exception] = None
    try:
        data, src_id, url = _fetch_remote_bytes(f"files/{fn}", repo, branch, timeout=40)
    except Exception as e:
        remote_err = e

    if data is None and not getattr(sys, "frozen", False):
        local_repo_fp = os.path.join(_repo_community_dir(), "files", fn)
        if os.path.isfile(local_repo_fp):
            with open(local_repo_fp, "rb") as f:
                data = f.read()
            src_id = "local_repo"
            url = local_repo_fp
            if log:
                log(f"[玩家自制SWF] 远程尚未同步 {fn}，已从本地仓库文件载入")

    if data is None:
        raise CommunitySwfError(str(remote_err or f"下载 {fn} 失败"))

    if len(data) < 12 or data[:3] not in (b"FWS", b"CWS", b"ZWS"):
        raise CommunitySwfError(f"下载的 {fn} 不是有效 SWF 文件（文件头：{data[:4]!r}）")

    if expected_sha:
        actual_sha = _sha256_bytes(data)
        if actual_sha != expected_sha:
            raise CommunitySwfError(
                f"{fn} SHA-256 校验不通过（预期 {expected_sha[:12]}，实际 {actual_sha[:12]}）"
            )

    ge.atomic_write_bytes(local_swf, data)
    if log and src_id != "local_repo":
        log(f"[玩家自制SWF] 已从 {src_id} 下载 {item.get('title') or fn}（{len(data)//1024} KB，SHA-256 校验通过）")

    return {
        "item": item,
        "swf_path": local_swf,
        "from_cache": False,
        "source": src_id,
        "url": url,
    }


def clear_community_swf_part(item_id: str, data_root: str) -> bool:
    try:
        item, _, _ = _find_catalog_item(item_id, data_root)
        fn = os.path.basename(str(item.get("filename") or f"{item['id']}.swf"))
        pf = os.path.join(community_swf_cache_dir(data_root), fn + ".part")
        if os.path.isfile(pf):
            os.remove(pf)
            return True
    except Exception:
        pass
    return False


def download_community_swf_streaming(
    item_id: str,
    data_root: str,
    *,
    force: bool = False,
    pause_event: Optional[threading.Event] = None,
    cancel_event: Optional[threading.Event] = None,
    progress_cb: Optional[Callable[[Dict[str, Any]], None]] = None,
    log: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Resumable streaming community SWF download with HTTP Range, live speed/progress, pause & cancel."""
    global _LAST_FAST_SOURCE_ID
    item, repo, branch = _find_catalog_item(item_id, data_root)
    fn = os.path.basename(str(item.get("filename") or f"{item['id']}.swf"))
    title = str(item.get("title") or fn)
    expected_sha = str(item.get("sha256") or "").strip().lower()
    expected_size = int(item.get("size_bytes") or 0)
    cache_dir = community_swf_cache_dir(data_root)
    os.makedirs(cache_dir, exist_ok=True)
    local_swf = os.path.join(cache_dir, fn)
    part_file = local_swf + ".part"

    def emit(
        src_id: str,
        downloaded: int,
        total: int,
        speed: int,
        status_text: str,
        paused: bool = False,
    ) -> None:
        if progress_cb:
            progress_cb(
                {
                    "item_id": item["id"],
                    "title": title,
                    "source_id": src_id,
                    "downloaded_bytes": downloaded,
                    "total_bytes": total,
                    "speed_bps": speed,
                    "status_text": status_text,
                    "paused": paused,
                }
            )

    if not force and os.path.isfile(local_swf):
        try:
            with open(local_swf, "rb") as f:
                hdr = f.read(3)
            if hdr in (b"FWS", b"CWS", b"ZWS") and (not expected_sha or _sha256_file(local_swf) == expected_sha):
                sz = os.path.getsize(local_swf)
                if os.path.isfile(part_file):
                    try:
                        os.remove(part_file)
                    except OSError:
                        pass
                emit("cache", sz, sz, 0, "本地已缓存")
                return {
                    "item": item,
                    "swf_path": local_swf,
                    "from_cache": True,
                    "source": "cache",
                    "url": local_swf,
                }
        except OSError:
            pass

    if force and os.path.isfile(part_file):
        try:
            os.remove(part_file)
        except OSError:
            pass

    bases = list(COMMUNITY_SWF_RAW_BASES)
    if _LAST_FAST_SOURCE_ID:
        bases.sort(key=lambda x: 0 if x[0] == _LAST_FAST_SOURCE_ID else 1)

    last_err: Optional[Exception] = None
    for idx, (src_id, tmpl, prefer_proxy) in enumerate(bases):
        if cancel_event and cancel_event.is_set():
            clear_community_swf_part(item_id, data_root)
            raise DownloadCancelledError("下载已取消")
        if pause_event and pause_event.is_set():
            raise DownloadPausedError(os.path.getsize(part_file) if os.path.isfile(part_file) else 0)

        url = tmpl.format(repo=repo, branch=branch, rel=f"files/{fn}")
        openers = (
            (urllib.request.build_opener(), urllib.request.build_opener(urllib.request.ProxyHandler({})))
            if prefer_proxy
            else (urllib.request.build_opener(urllib.request.ProxyHandler({})), urllib.request.build_opener())
        )

        for opener in openers:
            if cancel_event and cancel_event.is_set():
                clear_community_swf_part(item_id, data_root)
                raise DownloadCancelledError("下载已取消")
            if pause_event and pause_event.is_set():
                raise DownloadPausedError(os.path.getsize(part_file) if os.path.isfile(part_file) else 0)

            existing = os.path.getsize(part_file) if os.path.isfile(part_file) else 0
            if expected_size > 0 and existing >= expected_size:
                existing = 0
                try:
                    os.remove(part_file)
                except OSError:
                    pass

            emit(
                src_id,
                existing,
                expected_size,
                0,
                f"正在从 {src_id} 断点续传 ({idx + 1}/{len(bases)})..."
                if existing > 0
                else f"正在连接 {src_id} 节点 ({idx + 1}/{len(bases)})...",
            )

            headers = {"User-Agent": "Mozilla/5.0 SeerSkinStudio"}
            if existing > 0:
                headers["Range"] = f"bytes={existing}-"
            req = urllib.request.Request(url, headers=headers)
            try:
                with opener.open(req, timeout=12) as resp:
                    status = getattr(resp, "status", 200)
                    is_resume = status == 206 and existing > 0
                    base_off = existing if is_resume else 0
                    clen = resp.headers.get("Content-Length")
                    total = (base_off + int(clen)) if (clen and clen.isdigit()) else expected_size
                    mode = "ab" if is_resume else "wb"
                    downloaded = base_off
                    win_bytes = 0
                    win_t0 = time.monotonic()
                    last_emit = 0.0
                    speed = 0

                    with open(part_file, mode) as out_f:
                        while True:
                            if cancel_event and cancel_event.is_set():
                                out_f.flush()
                                raise DownloadCancelledError("下载已取消")
                            if pause_event and pause_event.is_set():
                                out_f.flush()
                                raise DownloadPausedError(downloaded)
                            chunk = resp.read(16384)
                            if not chunk:
                                break
                            out_f.write(chunk)
                            downloaded += len(chunk)
                            win_bytes += len(chunk)
                            now = time.monotonic()
                            if now - win_t0 >= 0.35:
                                speed = int(win_bytes / max(0.05, now - win_t0))
                                win_bytes = 0
                                win_t0 = now
                            if now - last_emit >= 0.12:
                                last_emit = now
                                emit(
                                    src_id,
                                    downloaded,
                                    total,
                                    speed,
                                    f"断点续传中 · {src_id}" if is_resume else f"下载中 · {src_id}",
                                )
                        out_f.flush()

                if cancel_event and cancel_event.is_set():
                    clear_community_swf_part(item_id, data_root)
                    raise DownloadCancelledError("下载已取消")
                if pause_event and pause_event.is_set():
                    raise DownloadPausedError(downloaded)

                with open(part_file, "rb") as rf:
                    data = rf.read()
                if len(data) < 12 or data[:3] not in (b"FWS", b"CWS", b"ZWS"):
                    try:
                        os.remove(part_file)
                    except OSError:
                        pass
                    last_err = CommunitySwfError(f"{src_id} 返回无效 SWF 文件头")
                    continue
                if expected_sha and _sha256_bytes(data) != expected_sha:
                    try:
                        os.remove(part_file)
                    except OSError:
                        pass
                    last_err = CommunitySwfError(f"{src_id} SHA-256 校验失败")
                    continue

                os.replace(part_file, local_swf)
                _LAST_FAST_SOURCE_ID = src_id
                emit(src_id, len(data), len(data), speed, "下载完成并校验通过")
                if log:
                    log(f"[玩家自制SWF] 已从 {src_id} 下载 {title}（{len(data)//1024} KB，SHA-256 校验通过）")
                return {
                    "item": item,
                    "swf_path": local_swf,
                    "from_cache": False,
                    "source": src_id,
                    "url": url,
                }
            except (DownloadCancelledError, DownloadPausedError):
                raise
            except urllib.error.HTTPError as e:
                if e.code == 416 and existing > 0:
                    try:
                        os.remove(part_file)
                    except OSError:
                        pass
                last_err = e
                if e.code == 404:
                    break
            except Exception as e:
                if cancel_event and cancel_event.is_set():
                    clear_community_swf_part(item_id, data_root)
                    raise DownloadCancelledError("下载已取消")
                if pause_event and pause_event.is_set():
                    raise DownloadPausedError(os.path.getsize(part_file) if os.path.isfile(part_file) else 0)
                last_err = e

    # Dev-mode local repo fallback
    if not getattr(sys, "frozen", False):
        local_repo_fp = os.path.join(_repo_community_dir(), "files", fn)
        if os.path.isfile(local_repo_fp):
            with open(local_repo_fp, "rb") as f:
                data = f.read()
            ge.atomic_write_bytes(local_swf, data)
            emit("local_repo", len(data), len(data), 0, "已从本地仓库载入")
            return {
                "item": item,
                "swf_path": local_swf,
                "from_cache": False,
                "source": "local_repo",
                "url": local_repo_fp,
            }

    raise CommunitySwfError(str(last_err or f"下载 {fn} 失败"))


def delete_community_swf_cache(item_id: str, data_root: str) -> Dict[str, Any]:
    item, _, _ = _find_catalog_item(item_id, data_root)
    fn = os.path.basename(str(item.get("filename") or f"{item['id']}.swf"))
    clear_community_swf_part(item_id, data_root)
    local_swf = os.path.join(community_swf_cache_dir(data_root), fn)
    removed = False
    if os.path.isfile(local_swf):
        os.remove(local_swf)
        removed = True
    return {"id": item["id"], "removed": removed, "filename": fn}


def get_community_preview_bytes(item_id: str, data_root: str) -> Optional[Tuple[bytes, str]]:
    """Return (image_bytes, content_type) for a community SWF card preview."""
    sid = os.path.basename(str(item_id or "").strip())
    if not sid:
        return None
    exts = ((".jpg", "image/jpeg"), (".jpeg", "image/jpeg"), (".png", "image/png"))
    search_dirs = (
        os.path.join(_builtin_community_dir(), "previews"),
        community_preview_cache_dir(data_root),
    )
    for d in search_dirs:
        if not os.path.isdir(d):
            continue
        for ext, mime in exts:
            fp = os.path.join(d, sid + ext)
            if os.path.isfile(fp):
                with open(fp, "rb") as f:
                    return f.read(), mime

    # Lazy remote fetch when catalog was updated dynamically
    try:
        item, repo, branch = _find_catalog_item(sid, data_root)
        p_fn = os.path.basename(str(item.get("preview") or f"{sid}.jpg"))
        raw_b, _src, _url = _fetch_remote_bytes(f"previews/{p_fn}", repo, branch, timeout=12)
        pdir = community_preview_cache_dir(data_root)
        os.makedirs(pdir, exist_ok=True)
        ge.atomic_write_bytes(os.path.join(pdir, p_fn), raw_b)
        mime = "image/png" if p_fn.lower().endswith(".png") else "image/jpeg"
        return raw_b, mime
    except Exception:
        return None
