"""Media, Startup/Login, BGM & UI Theme Studio for SeerSkin Studio:
1. Startup & Login screens:
   - Replace login loop MP4 video (`StartupPackage` + `DefaultPackage`)
   - Replace login LOGO (`LOGO_V250321`) & loading runner spritesheet (`seer_walk`) & loading bar
2. Game BGM Studio (`DefaultPackage/game_audios_bgm_*`, 970+ tracks):
   - Featured login / lobby / battle / boss BGMs + full searchable catalog
   - Live WAV preview extraction & local MP3/WAV/M4A/OGG/FLAC replacement via native PCM16 FSB5
3. Lobby / Login / Battle UI Theme Workbench (`game_ui_mainpanel`, `game_ui_login`, `game_ui_battle`):
   - Categorized SpriteAtlas & standalone Texture2D preview, export, surgical replacement
   - Safe coexistence with `skill_fx_studio`'s `game_ui_battle` VideoPlayer Direct audio patch
   - Surgical single-entry restore & 100% byte-exact full restore.
"""

from __future__ import annotations

import copy
import hashlib
import io
import math
import os
import re
import struct
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import UnityPy
from PIL import Image
from UnityPy.enums import TextureFormat

from . import game_env as ge
from . import littlehero_studio as lhs
from . import skill_fx_studio as sfx
from . import tier2_studio as t2
from . import ui_atlas_patcher as uap
from . import yoo_manifest as ym

STARTUP_PKG = "StartupPackage"
DEF_PKG = "DefaultPackage"
CFG_PKG = "ConfigPackage"

BATTLE_SCENE_BUNDLE = "game_scenes_scene_sc_pve"
BATTLE_ENV_MAT_BUNDLE = "defaultpackage_share_assets_art_environmental_model_materials.bundle"
BATTLE_ENV_TEX_BUNDLE = "defaultpackage_share_assets_art_environmental_texture.bundle"
LOBBY_UI_BUNDLE = "game_ui_mainpanel"

# Deterministic PathIDs for injected full-screen Lobby MP4 VideoPlayer node inside MainPanel.prefab
_LOBBY_VID_PID_GO = 770010000000000101
_LOBBY_VID_PID_RECT = 770010000000000102
_LOBBY_VID_PID_CR = 770010000000000103
_LOBBY_VID_PID_RAWIMG = 770010000000000104
_LOBBY_VID_PID_VP = 770010000000000105
_LOBBY_VID_PID_RT = 770010000000000106
_LOBBY_VID_PID_VC = 770010000000000107
_LOBBY_VID_ALL_PIDS = (
    _LOBBY_VID_PID_GO,
    _LOBBY_VID_PID_RECT,
    _LOBBY_VID_PID_CR,
    _LOBBY_VID_PID_RAWIMG,
    _LOBBY_VID_PID_VP,
    _LOBBY_VID_PID_RT,
    _LOBBY_VID_PID_VC,
)

LogFn = Callable[[str], None]
_LOCK = threading.RLock()


class MediaUiError(RuntimeError):
    """Raised on media / BGM / UI theme patching errors."""


class _ResourceBlob:
    """In-memory UnityPy stream entry (.resource / .resS)."""

    def __init__(self, data: bytes, flags: int = 0) -> None:
        self.bytes = data
        self.flags = flags

    def save(self) -> bytes:
        return self.bytes


# Curated startup / login / loading slots
STARTUP_VIDEO_SLOTS: List[Dict[str, Any]] = [
    {
        "id": "welcome_loop",
        "pkg": DEF_PKG,
        "bundle": "game_videos_welcome_loop",
        "label": "登录页周更主动态封面（当前实机登录背景）",
        "desc": "每周更新的登录界面循环动态主封面视频（game_videos_welcome_loop，含活动标题与立绘动画）",
    },
    {
        "id": "login_v25",
        "pkg": STARTUP_PKG,
        "bundle": "startuppackage_assets_game_startup_v250321",
        "label": "首页启动动态视频（新版 V250321 主画面）",
        "desc": "登录界面新版启动期动态循环封面（Login_Loop_1.mp4）",
    },
    {
        "id": "login_startup",
        "pkg": STARTUP_PKG,
        "bundle": "startuppackage_startup",
        "label": "启动默认循环视频（Startup 主包）",
        "desc": "游戏启动主包内的登录动态封面（Login_Loop_1.mp4）",
    },
    {
        "id": "login_def1",
        "pkg": DEF_PKG,
        "bundle": "game_videos_login_loop_1",
        "label": "登录界面备用动态视频 1",
        "desc": "DefaultPackage 内的 Login_Loop_1.mp4",
    },
    {
        "id": "login_def2",
        "pkg": DEF_PKG,
        "bundle": "game_videos_login_loop_2",
        "label": "🚀 飞船起飞动画（Login_Loop_2 · 加载后飞船冲出星球）",
        "desc": "启动加载完成后播放的赛尔号飞船起飞过场（2.90s，最小化最容易卡死在此画面最后一帧）",
    },
    {
        "id": "login_enter_flash",
        "pkg": DEF_PKG,
        "bundle": "game_videos_login_loop_4",
        "label": "⚡ 登录白光过场（Login_Loop_4 · switchToEnter）",
        "desc": "点击登录/选服时的白光跃迁过场动画（2.80s）",
    },
    {
        "id": "login_exit_takeoff",
        "pkg": DEF_PKG,
        "bundle": "game_videos_login_loop_5",
        "label": "⚡ 进大厅跃迁过场（Login_Loop_5 · playExitVideo）",
        "desc": "退出登录页进入飞船大厅前的过渡动画（1.33s）",
    },
    {
        "id": "peak_first_video",
        "pkg": DEF_PKG,
        "bundle": "game_videos_dianfeng",
        "label": "巅峰圣战首页 · 神光赛季动态背景视频",
        "desc": "巅峰圣战主界面循环播放的动态视频背景（game_videos_dianfeng / dianfeng.mp4）",
    },
]

STARTUP_IMAGE_SLOTS: List[Dict[str, Any]] = [
    {
        "id": "login_logo",
        "pkg": STARTUP_PKG,
        "bundle": "startuppackage_assets_game_startup_v250321",
        "item": "LOGO_V250321",
        "label": "首页登录封面 LOGO",
        "desc": "新版登录画面左上/居中游戏 LOGO（228×88）",
        "fit_mode": "contain",
    },
    {
        "id": "loading_seer_walk",
        "pkg": STARTUP_PKG,
        "bundle": "startuppackage_startup",
        "item": "seer_walk",
        "label": "加载动画·小赛尔奔跑帧图",
        "desc": "启动加载页右下角奔跑小赛尔精灵图集（1024×512）",
        "fit_mode": "stretch",
    },
    {
        "id": "loading_bar_bg",
        "pkg": DEF_PKG,
        "bundle": "art_ui_common",
        "item": "loading_bar_bg_new",
        "label": "加载进度条底槽",
        "desc": "通用切场景加载进度条背景槽",
        "fit_mode": "stretch",
    },
    {
        "id": "loading_bar_fg",
        "pkg": DEF_PKG,
        "bundle": "art_ui_common",
        "item": "loading_bar_new",
        "label": "加载进度条填充条",
        "desc": "通用切场景加载进度条前景条",
        "fit_mode": "stretch",
    },
]

FEATURED_BGMS: List[Dict[str, str]] = [
    {"bundle": "game_audios_bgm_sound_mss_bgm_1", "title": "大厅主页 · 默认背景（飞船）专属 BGM（MSS_BGM_1）", "scene": "大厅主页"},
    {"bundle": "game_audios_bgm_sound_mss_bgm_2", "title": "大厅主页 · 悦动星辰（演唱会舞台）专属 BGM（MSS_BGM_2）", "scene": "大厅主页"},
    {"bundle": "game_audios_bgm_sound_mss_bgm_3", "title": "大厅主页 · 古堡晚宴 专属 BGM（MSS_BGM_3）", "scene": "大厅主页"},
    {"bundle": "game_audios_bgm_bgm_login", "title": "首页登录界面 BGM（主）", "scene": "首页登录"},
    {"bundle": "game_audios_bgm_sound_bgm_login", "title": "首页登录界面 BGM（同步副本）", "scene": "首页登录"},
    {"bundle": "game_audios_bgm_bgm_001", "title": "赛尔号飞船地图经典 BGM（BGM_001）", "scene": "经典地图"},
    {"bundle": "game_audios_bgm_sound_bgm_001", "title": "赛尔号飞船地图经典 BGM（sound/BGM_001）", "scene": "经典地图"},
    {"bundle": "game_audios_bgm_sound_bgm_001a", "title": "飞船地图变奏 BGM（BGM_001A）", "scene": "经典地图"},
    {"bundle": "game_audios_bgm_fightbg_sound", "title": "常规对战背景音乐（FightBg_Sound）", "scene": "对战音乐"},
    {"bundle": "game_audios_bgm_boss_sound", "title": "BOSS 战背景音乐（Boss_sound）", "scene": "对战音乐"},
    {"bundle": "game_audios_bgm_kingskin_bgm", "title": "王者/传说皮肤展示 BGM", "scene": "皮肤展厅"},
    {"bundle": "game_audios_bgm_mark_wheel_bgm", "title": "刻印轮盘界面 BGM", "scene": "刻印玩法"},
    {"bundle": "game_audios_bgm_pet_recruit_bgm", "title": "精灵招募界面 BGM", "scene": "活动玩法"},
    {"bundle": "game_audios_bgm_sound_2026yearsvip", "title": "2026 年费主题 BGM", "scene": "主题活动"},
]

LOBBY_SPINE_BUNDLE = "game_spine_mainpanel"
LOBBY_THUMB_BUNDLE = "art_ui_mainbg"
LOBBY_BG_SLOTS: List[Dict[str, Any]] = [
    {
        "id": "bg1",
        "num": 1,
        "prefix": "BG1",
        "thumb_item": "0",
        "name": "默认背景（飞船大厅）",
        "desc": "免费自带大厅飞船动态背景（BG1）",
        "bgm_bundle": "game_audios_bgm_sound_mss_bgm_1",
        "bgm_title": "大厅默认背景 BGM（MSS_BGM_1）",
    },
    {
        "id": "bg2",
        "num": 2,
        "prefix": "BG2",
        "thumb_item": "1",
        "name": "悦动星辰（演唱会舞台）",
        "desc": "蒂朵星光演唱会动态舞台背景（BG2）",
        "bgm_bundle": "game_audios_bgm_sound_mss_bgm_2",
        "bgm_title": "悦动星辰专属 BGM（MSS_BGM_2）",
    },
    {
        "id": "bg3",
        "num": 3,
        "prefix": "BG3",
        "thumb_item": "2",
        "name": "古堡晚宴（古堡壁炉厅）",
        "desc": "古堡晚宴动态烛火大厅背景（BG3）",
        "bgm_bundle": "game_audios_bgm_sound_mss_bgm_3",
        "bgm_title": "古堡晚宴专属 BGM（MSS_BGM_3）",
    },
]

UI_PACK_TARGETS: Dict[str, Dict[str, Any]] = {
    "battle": {
        "pkg": DEF_PKG,
        "bundle": "game_ui_battle",
        "title": "对战界面 UI（game_ui_battle）",
        "quick_items": [
            {"item": "battle_loding_leftBg", "label": "进战 VS 左侧加载背景", "desc": "764×640 双方开战对阵左半背景"},
            {"item": "battle_loding_rightBg", "label": "进战 VS 右侧加载背景", "desc": "762×640 双方开战对阵右半背景"},
            {"item": "imgHp1", "label": "新版精灵血条前景", "desc": "对战顶部血条填充条（NewLeftInfo）"},
            {"item": "imgHpdi1", "label": "新版精灵血条底槽", "desc": "对战顶部血条底槽"},
            {"item": "challenger_2", "label": "血条房主小旗子（实机生效）", "desc": "45×45 巅峰/PVP 血条末端房主 1P 小旗子（左右双方共用此图）"},
            {"item": "btnBattle 1", "label": "右下角「战斗」按钮", "desc": "新版操作栏主战斗按钮"},
            {"item": "btnPet 1", "label": "右下角「精灵」切换按钮", "desc": "新版操作栏切换精灵按钮"},
            {"item": "btnDaoju", "label": "右下角「道具」按钮", "desc": "新版操作栏背包道具按钮"},
            {"item": "btnChetui", "label": "右下角「撤退」按钮", "desc": "新版操作栏逃跑/撤退按钮"},
            {"item": "diwu 1", "label": "第五技能底板", "desc": "新版底部第五技能专属卡片底板"},
            {"item": "jineng 1", "label": "常规技能底板", "desc": "新版底部普通技能卡片底板"},
            {"item": "battle_skill_bar_bg", "label": "底部技能栏总底框", "desc": "技能操作条背景长条框"},
            {"item": "battle_clock_bg", "label": "回合倒计时星环底盘", "desc": "顶部中央回合计时盘"},
        ],
    },
    "mainpanel": {
        "pkg": DEF_PKG,
        "bundle": "game_ui_mainpanel",
        "title": "大厅主界面 UI（game_ui_mainpanel）",
        "quick_items": [
            {"item": "MainNew_dilan", "label": "大厅底部主功能底栏", "desc": "主界面底部长条导航栏背景"},
            {"item": "MainNew_di", "label": "大厅卡片底板", "desc": "主界面功能按钮底板"},
            {"item": "MainNew_SeerShip", "label": "赛尔号飞船图标", "desc": "主界面飞船快捷入口图标"},
            {"item": "MainNew_iconPet", "label": "精灵背包图标", "desc": "主界面精灵背包图标"},
            {"item": "MainNew_iconBag", "label": "背包图标", "desc": "主界面储物背包图标"},
            {"item": "MainNew_iconMap", "label": "星际地图图标", "desc": "主界面星际地图入口图标"},
        ],
    },
    "login": {
        "pkg": DEF_PKG,
        "bundle": "game_ui_login",
        "title": "登录界面 UI（game_ui_login）",
        "quick_items": [],
    },
    "headframe": {
        "pkg": DEF_PKG,
        "bundle": "art_ui_battleeffect_headframe",
        "title": "精灵专属战斗头像框（art_ui_battleeffect_headframe）",
        "quick_items": [],
    },
    "signbuff": {
        "pkg": DEF_PKG,
        "bundle": "art_ui_battleeffect_signbuff",
        "title": "精灵专属印记 / BUFF（art_ui_battleeffect_signbuff）",
        "quick_items": [],
    },
    "buff": {
        "pkg": DEF_PKG,
        "bundle": "art_ui_battleeffect_buff",
        "title": "常规战斗 BUFF 图标（art_ui_battleeffect_buff）",
        "quick_items": [],
    },
    "abnormal": {
        "pkg": DEF_PKG,
        "bundle": "art_ui_battleeffect_abnormal",
        "title": "战斗异常状态图标（art_ui_battleeffect_abnormal）",
        "quick_items": [],
    },
    "bosseffect": {
        "pkg": DEF_PKG,
        "bundle": "art_ui_battleeffect_bosseffect",
        "title": "BOSS 特性图标（art_ui_battleeffect_bosseffect）",
        "quick_items": [],
    },
    "ability": {
        "pkg": DEF_PKG,
        "bundle": "art_ui_battleeffect_ability",
        "title": "能力强化/弱化图标（art_ui_battleeffect_ability）",
        "quick_items": [],
    },
}

FEATURED_BGMS.extend(t2.EXTRA_FEATURED_BGMS)
UI_PACK_TARGETS.update(t2.TIER2_UI_PACK_TARGETS)


def _now_str() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _state_path(data_root: str) -> str:
    return os.path.join(data_root, "media_ui_state.json")


def load_media_ui_state(data_root: str) -> Dict[str, Any]:
    st = ge.read_json(_state_path(data_root), {})
    if not isinstance(st, dict):
        st = {}
    st.setdefault("entries", [])
    st.setdefault("orig_bundles", {})
    return st


def save_media_ui_state(data_root: str, st: Dict[str, Any]) -> None:
    ge.atomic_write_json(_state_path(data_root), st)


def _record_orig_bundle(
    st: Dict[str, Any], pkg: str, bname: str, fhash: str, fcrc: str, fsize: int
) -> Dict[str, Any]:
    ob = st.setdefault("orig_bundles", {})
    key = f"{pkg}:{bname}"
    if key not in ob:
        ob[key] = {
            "pkg": pkg,
            "bundle_name": bname,
            "orig_fhash": fhash,
            "orig_fcrc": fcrc,
            "orig_fsize": int(fsize),
        }
    return ob[key]


def _ensure_game_writable(game_root: str) -> str:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise MediaUiError("请先在设置页选择有效的赛尔号游戏目录")
    proc = ge.detect_running_game_process()
    if proc:
        raise MediaUiError(f"检测到赛尔号客户端正在运行 ({proc})，请先关闭游戏后再写入修改")
    return norm


def _cache_media_source(data_root: str, key: str, raw_bytes: bytes, ext: str) -> str:
    cdir = os.path.join(data_root, "backup", "media_ui_cache")
    os.makedirs(cdir, exist_ok=True)
    safe = "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in str(key))
    ext_clean = ext if ext.startswith(".") else f".{ext}"
    fp = os.path.join(cdir, f"{safe}{ext_clean}")
    ge.atomic_write_bytes(fp, raw_bytes)
    return fp


def _write_cache_bundle(cache_dir: str, data: bytes) -> Tuple[str, str, int]:
    fhash = ym.compute_md5(data)
    fcrc = ym.compute_crc32_hex(data)
    fsize = len(data)
    bdir, dp, ip = ym.bundle_cache_paths(cache_dir, fhash)
    os.makedirs(bdir, exist_ok=True)
    ge.atomic_write_bytes(dp, data)
    ge.atomic_write_bytes(ip, ym.build_cache_info_bytes(fcrc, fsize))
    return fhash, fcrc, fsize


def _parse_mp4_quick_stats(mp4_bytes: bytes) -> Tuple[float, int, List[int], List[int]]:
    fps = 30.0
    frame_cnt = 150
    aud_ch: List[int] = []
    aud_sr: List[int] = []
    try:
        dur = 0.0
        idx = mp4_bytes.find(b"mvhd")
        if idx >= 4 and idx + 28 < len(mp4_bytes):
            ver_b = mp4_bytes[idx + 4]
            if ver_b == 0:
                ts, d = struct.unpack_from(">II", mp4_bytes, idx + 16)
            else:
                ts, d = struct.unpack_from(">IQ", mp4_bytes, idx + 24)
            if ts > 0 and d > 0:
                dur = d / float(ts)
        if dur > 0.05:
            frame_cnt = max(1, int(round(dur * fps)))
        # Detect AAC audio track
        if b"soun" in mp4_bytes[:524288] or b"soun" in mp4_bytes[-524288:]:
            aud_ch.append(2)
            aud_sr.append(48000)
    except Exception:
        pass
    return fps, frame_cnt, aud_ch, aud_sr


# ---------------------------------------------------------------------------
# 1. Startup / Login Video & Image Customization
# ---------------------------------------------------------------------------
def get_startup_overview(game_root: str, data_root: str) -> Dict[str, Any]:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise MediaUiError("请先选择有效的游戏目录")
    st = load_media_ui_state(data_root)
    entries = st.get("entries") or []
    mod_by_slot = {str(e.get("slot_id") or ""): e for e in entries if e.get("slot_id")}

    manifests = {}
    cdirs = {}
    for pkg in (STARTUP_PKG, DEF_PKG):
        try:
            _, _, _, _, pm = ym.load_package_manifest(norm, pkg)
            _, pc = ym.package_dirs(norm, pkg)
            manifests[pkg] = pm
            cdirs[pkg] = pc
        except Exception:
            pass

    videos: List[Dict[str, Any]] = []
    for sl in STARTUP_VIDEO_SLOTS:
        pm = manifests.get(sl["pkg"])
        b = pm.bundle_by_name.get(sl["bundle"]) if pm else None
        cached = bool(b and os.path.isfile(ym.bundle_cache_paths(cdirs[sl["pkg"]], b.fhash)[1]))
        me = mod_by_slot.get(sl["id"])
        is_mod = me is not None
        nfh = str((me or {}).get("new_fhash") or "")
        is_live = bool(is_mod and b and cached and nfh and b.fhash == nfh)
        videos.append(
            {
                **sl,
                "entry_id": str((me or {}).get("id") or f"startup_vid_{sl['id']}"),
                "exists": b is not None,
                "cached": cached,
                "fsize": int(b.fsize) if b else 0,
                "modified": is_mod,
                "live": is_live if is_mod else True,
                "overwritten": bool(is_mod and not is_live),
                "can_reload": bool(is_mod and not is_live and os.path.isfile(str((me or {}).get("cache_path") or ""))),
                "mod_desc": (me or {}).get("source_desc", ""),
            }
        )

    images: List[Dict[str, Any]] = []
    for sl in STARTUP_IMAGE_SLOTS:
        pm = manifests.get(sl["pkg"])
        b = pm.bundle_by_name.get(sl["bundle"]) if pm else None
        cached = bool(b and os.path.isfile(ym.bundle_cache_paths(cdirs[sl["pkg"]], b.fhash)[1]))
        me = mod_by_slot.get(sl["id"])
        is_mod = me is not None
        nfh = str((me or {}).get("new_fhash") or "")
        is_live = bool(is_mod and b and cached and nfh and b.fhash == nfh)
        images.append(
            {
                **sl,
                "entry_id": str((me or {}).get("id") or f"startup_img_{sl['id']}"),
                "exists": b is not None,
                "cached": cached,
                "modified": is_mod,
                "live": is_live if is_mod else True,
                "overwritten": bool(is_mod and not is_live),
                "can_reload": bool(is_mod and not is_live and os.path.isfile(str((me or {}).get("cache_path") or ""))),
                "mod_desc": (me or {}).get("source_desc", ""),
            }
        )

    return {"videos": videos, "images": images, "entries": entries}


def extract_startup_video_mp4(game_root: str, slot_id: str) -> bytes:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise MediaUiError("游戏目录无效")
    sl = next((x for x in STARTUP_VIDEO_SLOTS if x["id"] == slot_id), None)
    if not sl:
        raise MediaUiError(f"未知启动视频槽位: {slot_id}")
    _, _, _, _, pm = ym.load_package_manifest(norm, sl["pkg"])
    _, pc = ym.package_dirs(norm, sl["pkg"])
    b = pm.bundle_by_name.get(sl["bundle"])
    if not b:
        raise MediaUiError(f"未找到包 {sl['pkg']}/{sl['bundle']}")
    _, dp, _ = ym.bundle_cache_paths(pc, b.fhash)
    if not os.path.isfile(dp):
        raise MediaUiError(f"本地未缓存 {sl['bundle']}")
    with open(dp, "rb") as f:
        env = UnityPy.load(f.read())
    for k, v in env.file.files.items():
        if k.endswith(".resource"):
            if hasattr(v, "bytes"):
                return bytes(v.bytes)
            if hasattr(v, "save"):
                return bytes(v.save())
            if hasattr(v, "read"):
                v.seek(0)
                return bytes(v.read())
    raise MediaUiError(f"{sl['bundle']} 中未找到视频流文件")


def extract_startup_image_png(game_root: str, slot_id: str, *, data_root: Optional[str] = None) -> bytes:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise MediaUiError("游戏目录无效")
    sl = next((x for x in STARTUP_IMAGE_SLOTS if x["id"] == slot_id), None)
    if not sl:
        raise MediaUiError(f"未知启动图片槽位: {slot_id}")
    _, _, _, _, pm = ym.load_package_manifest(norm, sl["pkg"])
    _, pc = ym.package_dirs(norm, sl["pkg"])
    b = pm.bundle_by_name.get(sl["bundle"])
    if not b:
        raise MediaUiError(f"未找到包 {sl['pkg']}/{sl['bundle']}")
    _, dp, _ = ym.bundle_cache_paths(pc, b.fhash)
    if not os.path.isfile(dp):
        dp = sfx._ensure_cached_bundle_path(norm, sl["pkg"], b.name)
    return uap.extract_sprite_or_texture_png_cached(
        dp,
        b.fhash,
        sl["item"],
        data_root=data_root,
        bundle_tag=f"{sl['pkg']}:{b.name}",
        allow_bulk=False,
    )


def _extract_first_mp4_from_bundle_bytes(raw_bundle: bytes) -> bytes:
    env = UnityPy.load(raw_bundle)
    for k, v in env.file.files.items():
        if k.endswith(".resource"):
            return bytes(v.bytes) if hasattr(v, "bytes") else bytes(v.save())
    return b""


def apply_login_takeoff_fast_skip(
    game_root: str,
    data_root: str,
    *,
    speed: float = 10.0,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Speed up ALL THREE non-looping login transition videos to 10x purely at the MP4 asset level
    (zero code/DLL change, never touches looping login cover `welcome_loop` / `Login_Loop_3`):
    - `game_videos_login_loop_2` (2.90s -> 0.29s): Spaceship blasting off over blue planet (most prone to minimize freeze!)
    - `game_videos_login_loop_4` (2.80s -> 0.28s): Login enter white-flash transition
    - `game_videos_login_loop_5` (1.33s -> 0.13s): Exit-to-lobby transition
    Total transition time drops from ~7.03s to ~0.70s! Always reads pristine backup when available."""
    from . import skin_engine as se

    spd = max(2.0, min(20.0, float(speed or 10.0)))
    norm = _ensure_game_writable(game_root)
    st = load_media_ui_state(data_root)
    out_dir = os.path.join(data_root, "exports", "media_ui_custom")
    os.makedirs(out_dir, exist_ok=True)

    target_slots = ("login_def2", "login_enter_flash", "login_exit_takeoff")
    applied_slots: List[str] = []
    skipped_slots: List[str] = []
    for sid in target_slots:
        sl = next((x for x in STARTUP_VIDEO_SLOTS if x["id"] == sid), None)
        if not sl:
            continue
        try:
            # Prefer pristine official backup if this slot was already accelerated before (avoid 10x*10x stacking!)
            ob_key = f"{sl['pkg']}:{sl['bundle']}"
            ob = (st.get("orig_bundles") or {}).get(ob_key)
            orig_mp4 = b""
            if ob and ob.get("orig_fhash"):
                bak = ge.original_bundle_backup_path(data_root, sl["pkg"], ob["orig_fhash"])
                if os.path.isfile(bak):
                    orig_mp4 = _extract_first_mp4_from_bundle_bytes(open(bak, "rb").read())
            if not orig_mp4:
                orig_mp4 = extract_startup_video_mp4(norm, sid)
            patched_mp4, _ = se.patch_mp4_playback_speed(orig_mp4, spd)
            tmp_mp4 = os.path.join(out_dir, f"{sid}_fast_{int(round(spd))}x.mp4")
            ge.atomic_write_bytes(tmp_mp4, patched_mp4)
            replace_startup_video(norm, data_root, [sid], tmp_mp4, enable_audio=False, log=log)
            applied_slots.append(sid)
        except Exception as exc:
            skipped_slots.append(f"{sid}: {exc}")
            log(f"[登录过场加速] 跳过 {sid}：{exc}")

    if not applied_slots:
        raise MediaUiError("未能加速任何登录过场视频：" + "；".join(skipped_slots))

    return {
        "applied": applied_slots,
        "skipped": skipped_slots,
        "speed": spd,
        "message": f"已为 {len(applied_slots)} 段登录飞船起飞/跃迁过场（Login_Loop_2 飞船起飞 + Loop_4/5）开启 {spd:g}x 极速跳过（约 7 秒压缩至 0.7 秒，随时可一键还原）！",
    }


def replace_startup_video(
    game_root: str,
    data_root: str,
    slot_ids: Sequence[str],
    mp4_path: str,
    *,
    enable_audio: bool = True,
    source_desc_override: str = "",
    log: LogFn = print,
) -> Dict[str, Any]:
    """Replace one or more startup/login loop MP4 videos with a user-selected MP4."""
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        if not os.path.isfile(mp4_path):
            raise MediaUiError(f"MP4 文件不存在: {mp4_path}")
        with open(mp4_path, "rb") as f:
            mp4_bytes = f.read()
        if b"ftyp" not in mp4_bytes[:64]:
            raise MediaUiError("所选文件不是有效的 MP4 视频（缺少 ftyp 头）")

        targets = [x for x in STARTUP_VIDEO_SLOTS if x["id"] in set(slot_ids)]
        if not targets:
            raise MediaUiError("请至少选择一个首页/登录视频槽位")

        fps, frame_cnt, aud_ch, aud_sr = _parse_mp4_quick_stats(mp4_bytes)
        st = load_media_ui_state(data_root)
        by_pkg: Dict[str, List[Dict[str, Any]]] = {}
        for sl in targets:
            by_pkg.setdefault(sl["pkg"], []).append(sl)

        applied: List[str] = []
        mp4_name = str(source_desc_override or "").strip() or os.path.basename(mp4_path)
        for pkg, slist in by_pkg.items():
            ver, mp, hp, raw_m, pm = ym.load_package_manifest(norm, pkg)
            _, pc = ym.package_dirs(norm, pkg)
            patches: List[Tuple[ym.BundleRecord, str, str, int]] = []
            for sl in slist:
                b = pm.bundle_by_name.get(sl["bundle"])
                if not b:
                    continue
                _, dp, _ = ym.bundle_cache_paths(pc, b.fhash)
                if not os.path.isfile(dp):
                    try:
                        dp = sfx._ensure_cached_bundle_path(norm, pkg, b.name, log=log)
                    except Exception:
                        continue
                ge.preserve_original_bundle(data_root, pkg, b.fhash, dp)
                # Refresh orig_bundles if official weekly update replaced this bundle with a fresh official hash!
                known_new_for_b = {
                    str(e.get("new_fhash") or "")
                    for e in (st.get("entries") or [])
                    if e.get("pkg") == pkg and e.get("bundle_name") == b.name
                }
                ob_key = f"{pkg}:{b.name}"
                cur_ob = (st.get("orig_bundles") or {}).get(ob_key)
                if isinstance(cur_ob, dict) and cur_ob.get("orig_fhash") != b.fhash and b.fhash not in known_new_for_b:
                    st["orig_bundles"].pop(ob_key, None)
                orig_rec = _record_orig_bundle(st, pkg, b.name, b.fhash, b.fcrc, b.fsize)

                with open(dp, "rb") as f:
                    env = UnityPy.load(f.read())
                res_key = next((k for k in env.file.files.keys() if k.endswith(".resource")), None)
                if not res_key:
                    sf_key = next(k for k, v in env.file.files.items() if hasattr(v, "objects"))
                    res_key = f"{sf_key}.resource"
                cab_key = next(k for k, v in env.file.files.items() if hasattr(v, "objects"))
                env.file.files[res_key] = _ResourceBlob(mp4_bytes, flags=0)

                patched_vc = False
                for o in env.objects:
                    if o.type.name == "VideoClip":
                        tr = o.read_typetree()
                        tr["m_FrameRate"] = float(fps)
                        tr["m_FrameCount"] = int(frame_cnt)
                        tr["m_AudioChannelCount"] = aud_ch if enable_audio else []
                        tr["m_AudioSampleRate"] = aud_sr if enable_audio else []
                        tr["m_ExternalResources"] = {
                            "m_Source": f"archive:/{cab_key}/{res_key}",
                            "m_Offset": 0,
                            "m_Size": len(mp4_bytes),
                        }
                        o.save_typetree(tr)
                        patched_vc = True
                    elif o.type.name == "VideoPlayer":
                        tr = o.read_typetree()
                        tr["m_AudioOutputMode"] = 2 if enable_audio else 0
                        if enable_audio:
                            tr["m_ControlledAudioTrackCount"] = max(1, int(tr.get("m_ControlledAudioTrackCount", 1)))
                            tr["m_EnabledAudioTracks"] = [True]
                            tr["m_DirectAudioVolumes"] = [1.0]
                            tr["m_DirectAudioMutes"] = [False]
                        o.save_typetree(tr)
                if not patched_vc:
                    continue

                new_bytes = bytes(env.file.save(packer="lz4"))
                nfh, nfc, nfs = _write_cache_bundle(pc, new_bytes)
                patches.append((b, nfh, nfc, nfs))
                eid = f"startup_vid_{sl['id']}"
                cached_vid = _cache_media_source(data_root, eid, mp4_bytes, ".mp4")
                st["entries"] = [e for e in st["entries"] if e.get("id") != eid]
                st["entries"].append(
                    {
                        "id": eid,
                        "kind": "startup_video",
                        "slot_id": sl["id"],
                        "label": sl["label"],
                        "source_desc": mp4_name,
                        "cache_path": cached_vid,
                        "pkg": pkg,
                        "bundle_name": b.name,
                        "orig_fhash": orig_rec["orig_fhash"],
                        "new_fhash": nfh,
                        "updated_at": _now_str(),
                    }
                )
                for e in st["entries"]:
                    if e.get("pkg") == pkg and e.get("bundle_name") == b.name:
                        e["new_fhash"] = nfh
                applied.append(sl["id"])
                log(f"[首页启动视频] 已替换「{sl['label']}」<- {mp4_name} ({nfs:,} B)")

            if patches:
                new_m_raw = ym.patch_manifest_bytes(raw_m, patches)
                ge.atomic_write_bytes(mp, new_m_raw)
                ge.atomic_write_bytes(hp, ym.compute_md5(new_m_raw).encode("ascii"))

        if not applied:
            raise MediaUiError("未能替换任何目标启动视频（请确认对应资源包已缓存）")
        save_media_ui_state(data_root, st)

        # Login screen plays video visuals (`welcome_loop` / `Login_Loop_1`) separately from its dedicated BGM
        # (`game_audios_bgm_bgm_login` & `game_audios_bgm_sound_bgm_login`, used ONLY on the login screen).
        # When `enable_audio` is checked and any login slot was replaced, extract the MP4's audio track via native
        # Windows Media Foundation and sync both login BGM bundles automatically (zero impact on lobby/battle)!
        login_slot_ids = {"welcome_loop", "v250321", "startup_main", "login_def1"}
        synced_login_bgm = False
        bgm_sync_note = ""
        if enable_audio and any(sid in login_slot_ids for sid in applied):
            try:
                bgm_res = replace_bgm_audio(
                    norm,
                    data_root,
                    ["game_audios_bgm_bgm_login", "game_audios_bgm_sound_bgm_login"],
                    mp4_path,
                    log=log,
                )
                synced_login_bgm = bool(bgm_res.get("applied"))
                if synced_login_bgm:
                    bgm_sync_note = f"已同步提取视频原声替换登录 BGM ({bgm_res.get('duration', 0):.1f}s，仅影响登录页)"
            except Exception as exc:
                bgm_sync_note = f"该 MP4 未检测到可提取音轨（登录 BGM 保持原样）：{exc}"
                log(f"[首页启动视频] {bgm_sync_note}")

        return {
            "applied": applied,
            "mp4_name": mp4_name,
            "synced_login_bgm": synced_login_bgm,
            "bgm_sync_note": bgm_sync_note,
        }


def replace_startup_image(
    game_root: str,
    data_root: str,
    slot_id: str,
    png_bytes: bytes,
    *,
    label: str = "",
    log: LogFn = print,
) -> Dict[str, Any]:
    """Replace startup LOGO, loading runner spritesheet (`seer_walk`), or loading bar sprites."""
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        sl = next((x for x in STARTUP_IMAGE_SLOTS if x["id"] == slot_id), None)
        if not sl:
            raise MediaUiError(f"未知启动图片槽位: {slot_id}")

        pkg = sl["pkg"]
        ver, mp, hp, raw_m, pm = ym.load_package_manifest(norm, pkg)
        _, pc = ym.package_dirs(norm, pkg)
        b = pm.bundle_by_name.get(sl["bundle"])
        if not b:
            raise MediaUiError(f"未找到包 {pkg}/{sl['bundle']}")
        _, dp, _ = ym.bundle_cache_paths(pc, b.fhash)
        if not os.path.isfile(dp):
            dp = sfx._ensure_cached_bundle_path(norm, pkg, b.name)

        st = load_media_ui_state(data_root)
        # Share pristine art_ui_common backup with mintmark_studio if already recorded there
        from . import mintmark_studio as _mms

        mms_orig = (_mms.load_mintmark_state(data_root).get("orig_bundles") or {}).get(f"{pkg}:{b.name}")
        if pkg == DEF_PKG and b.name == "art_ui_common" and mms_orig and os.path.isfile(ge.original_bundle_backup_path(data_root, pkg, mms_orig["orig_fhash"])):
            orig_rec = _record_orig_bundle(
                st, pkg, b.name, mms_orig["orig_fhash"], mms_orig["orig_fcrc"], int(mms_orig["orig_fsize"])
            )
        else:
            ge.preserve_original_bundle(data_root, pkg, b.fhash, dp)
            orig_rec = _record_orig_bundle(st, pkg, b.name, b.fhash, b.fcrc, b.fsize)

        with open(dp, "rb") as f:
            cur_bytes = f.read()
        new_bytes, _ = uap.patch_sprites_and_textures_in_bundle(
            cur_bytes, {sl["item"]: png_bytes}, fit_mode=sl.get("fit_mode", "stretch")
        )
        nfh, nfc, nfs = _write_cache_bundle(pc, new_bytes)
        new_m_raw = ym.patch_manifest_bytes(raw_m, [(b, nfh, nfc, nfs)])
        ge.atomic_write_bytes(mp, new_m_raw)
        ge.atomic_write_bytes(hp, ym.compute_md5(new_m_raw).encode("ascii"))

        eid = f"startup_img_{sl['id']}"
        cached_img = _cache_media_source(data_root, eid, png_bytes, ".png")
        src_desc = label.strip() or "自定义PNG图片"
        st["entries"] = [e for e in st["entries"] if e.get("id") != eid]
        st["entries"].append(
            {
                "id": eid,
                "kind": "startup_image",
                "slot_id": sl["id"],
                "item": sl["item"],
                "label": sl["label"],
                "source_desc": src_desc,
                "cache_path": cached_img,
                "pkg": pkg,
                "bundle_name": b.name,
                "orig_fhash": orig_rec["orig_fhash"],
                "new_fhash": nfh,
                "updated_at": _now_str(),
            }
        )
        for e in st["entries"]:
            if e.get("pkg") == pkg and e.get("bundle_name") == b.name:
                e["new_fhash"] = nfh
        save_media_ui_state(data_root, st)
        log(f"[启动与加载样式] 已替换「{sl['label']}」<- {src_desc} ({nfs:,} B)")
        return {"id": eid, "slot_id": sl["id"], "new_fhash": nfh}


# ---------------------------------------------------------------------------
# 2. Game BGM Studio (`DefaultPackage/game_audios_bgm_*`)
# ---------------------------------------------------------------------------
def list_game_bgms(
    game_root: str,
    data_root: str,
    *,
    query: str = "",
    scene_filter: str = "",
    only_featured: bool = False,
    only_modified: bool = False,
    limit: int = 80,
) -> Dict[str, Any]:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise MediaUiError("请先选择有效的游戏目录")
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, dc = ym.package_dirs(norm, DEF_PKG)
    st = load_media_ui_state(data_root)
    mod_by_bname = {
        str(e.get("bundle_name") or ""): e for e in (st.get("entries") or []) if e.get("kind") == "game_bgm"
    }
    feat_map = {f["bundle"]: f for f in FEATURED_BGMS}
    feat_order = {f["bundle"]: idx for idx, f in enumerate(FEATURED_BGMS)}
    map_bgms = t2.parse_map_bgm_names(norm)

    # Build quick lookup from bundle index -> first asset path
    first_asset: Dict[int, str] = {}
    for ap, bid in dm.assets:
        if bid not in first_asset:
            first_asset[bid] = ap

    q = str(query or "").strip().lower()
    sf = str(scene_filter or "").strip()
    all_bgms: List[Dict[str, Any]] = []
    for b in dm.bundles:
        if "audios_bgm" not in b.name.lower():
            continue
        fmeta = feat_map.get(b.name)
        is_feat = fmeta is not None
        is_mod = b.name in mod_by_bname
        if only_featured and not is_feat:
            continue
        if only_modified and not is_mod:
            continue
        ap = first_asset.get(b.index, "")
        short_nm = os.path.basename(ap) if ap else b.name
        stem_low = os.path.splitext(short_nm)[0].lower()
        mnames = map_bgms.get(stem_low) or []
        map_hint = " / ".join(mnames[:3]) + (f" 等{len(mnames)}张图" if len(mnames) > 3 else "") if mnames else ""

        if fmeta:
            title = fmeta["title"]
            scene = fmeta["scene"]
        elif map_hint:
            title = f"{map_hint}（{short_nm}）"
            scene = "经典地图"
        else:
            title = short_nm
            if any(k in b.name.lower() for k in ("fight", "boss", "pvp", "battle", "duel", "topfight")):
                scene = "对战音乐"
            else:
                scene = "地图/活动 BGM"

        if sf and scene != sf:
            continue
        if (
            q
            and q not in b.name.lower()
            and q not in title.lower()
            and q not in scene.lower()
            and q not in short_nm.lower()
            and not any(q in mn.lower() for mn in mnames)
        ):
            continue
        cached = os.path.isfile(ym.bundle_cache_paths(dc, b.fhash)[1])
        all_bgms.append(
            {
                "bundle": b.name,
                "title": title,
                "scene": scene,
                "map_names": mnames[:6],
                "file_name": short_nm,
                "asset_path": ap,
                "fsize": int(b.fsize),
                "cached": cached,
                "featured": is_feat,
                "order": feat_order.get(b.name, 5000 if mnames else 9999),
                "modified": is_mod,
                "mod_desc": (mod_by_bname.get(b.name) or {}).get("source_desc", ""),
            }
        )

    all_bgms.sort(key=lambda x: (0 if x["modified"] else 1, x["order"], x["bundle"]))
    total = len(all_bgms)
    return {
        "total": total,
        "items": all_bgms[: max(1, min(300, int(limit or 80)))],
    }


def extract_bgm_wav(game_root: str, bundle_name: str) -> bytes:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise MediaUiError("游戏目录无效")
    bn = str(bundle_name or "").strip()
    if "audios_bgm" not in bn.lower():
        raise MediaUiError("仅支持试听 BGM 音频包")
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, dc = ym.package_dirs(norm, DEF_PKG)
    b = dm.bundle_by_name.get(bn)
    if not b:
        raise MediaUiError(f"未找到音频包 {bn}")
    _, dp, _ = ym.bundle_cache_paths(dc, b.fhash)
    if not os.path.isfile(dp):
        dp = sfx._ensure_cached_bundle_path(norm, DEF_PKG, b.name)
    with open(dp, "rb") as f:
        env = UnityPy.load(f.read())
    for o in env.objects:
        if o.type.name == "AudioClip":
            ac = o.read()
            samps = ac.samples
            if samps:
                return bytes(next(iter(samps.values())))
    raise MediaUiError(f"{bn} 中未提取到可播放音频")


def replace_bgm_audio(
    game_root: str,
    data_root: str,
    bundle_names: Sequence[str],
    audio_path: str,
    *,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Replace one or more BGM bundles (`DefaultPackage/game_audios_bgm_*`) with any local MP3/WAV/M4A/OGG/FLAC."""
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        if not os.path.isfile(audio_path):
            raise MediaUiError(f"音频文件不存在: {audio_path}")
        bnames = [str(x).strip() for x in bundle_names if str(x).strip() and "audios_bgm" in str(x).lower()]
        bnames = list(dict.fromkeys(bnames))
        if not bnames:
            raise MediaUiError("请至少选择一首目标 BGM")

        pcm, sr, ch, dur = sfx.decode_audio_file_to_pcm16(audio_path)
        if not pcm or dur <= 0.05:
            raise MediaUiError("所选音频文件解码后为空")
        fsb5_bytes = lhs.build_pcm16_fsb5(pcm, sr, ch)
        aud_name = os.path.basename(audio_path)

        ver, dmp, dhp, raw_dm, dm = ym.load_package_manifest(norm, DEF_PKG)
        _, dc = ym.package_dirs(norm, DEF_PKG)
        st = load_media_ui_state(data_root)
        feat_map = {f["bundle"]: f["title"] for f in FEATURED_BGMS}

        patches: List[Tuple[ym.BundleRecord, str, str, int]] = []
        applied: List[str] = []
        for bn in bnames:
            b = dm.bundle_by_name.get(bn)
            if not b:
                continue
            _, dp, _ = ym.bundle_cache_paths(dc, b.fhash)
            if not os.path.isfile(dp):
                dp = sfx._ensure_cached_bundle_path(norm, DEF_PKG, b.name)
            ge.preserve_original_bundle(data_root, DEF_PKG, b.fhash, dp)
            orig_rec = _record_orig_bundle(st, DEF_PKG, b.name, b.fhash, b.fcrc, b.fsize)

            with open(dp, "rb") as f:
                env = UnityPy.load(f.read())
            cab_key = next(k for k, v in env.file.files.items() if hasattr(v, "objects"))
            res_key = next((k for k in env.file.files.keys() if k.endswith(".resource") or k.endswith(".resS")), None)
            if not res_key:
                res_key = f"{cab_key}.resource"
            env.file.files[res_key] = _ResourceBlob(fsb5_bytes, flags=0)

            patched_ac = False
            for o in env.objects:
                if o.type.name == "AudioClip":
                    tr = o.read_typetree()
                    tr["m_Channels"] = int(ch)
                    tr["m_Frequency"] = int(sr)
                    tr["m_BitsPerSample"] = 16
                    tr["m_Length"] = float(dur)
                    tr["m_CompressionFormat"] = 0  # PCM16 inside FSB5
                    tr["m_Resource"] = {
                        "m_Source": f"archive:/{cab_key}/{res_key}",
                        "m_Offset": 0,
                        "m_Size": len(fsb5_bytes),
                    }
                    o.save_typetree(tr)
                    patched_ac = True
                    break
            if not patched_ac:
                continue

            new_bytes = bytes(env.file.save(packer="lz4"))
            nfh, nfc, nfs = _write_cache_bundle(dc, new_bytes)
            patches.append((b, nfh, nfc, nfs))
            eid = f"bgm_{bn}"
            cached_aud = ""
            if os.path.isfile(audio_path):
                try:
                    ext_a = os.path.splitext(audio_path)[1] or ".wav"
                    with open(audio_path, "rb") as _af:
                        cached_aud = _cache_media_source(data_root, eid, _af.read(), ext_a)
                except Exception:
                    cached_aud = audio_path
            st["entries"] = [e for e in st["entries"] if e.get("id") != eid]
            st["entries"].append(
                {
                    "id": eid,
                    "kind": "game_bgm",
                    "label": feat_map.get(bn, bn),
                    "source_desc": f"{aud_name} ({dur:.1f}s)",
                    "cache_path": cached_aud,
                    "pkg": DEF_PKG,
                    "bundle_name": bn,
                    "orig_fhash": orig_rec["orig_fhash"],
                    "new_fhash": nfh,
                    "updated_at": _now_str(),
                }
            )
            applied.append(bn)
            log(f"[BGM替换] 已将「{feat_map.get(bn, bn)}」替换为 {aud_name} ({sr}Hz {ch}ch {dur:.1f}s, {nfs:,} B)")

        if not patches:
            raise MediaUiError("未找到可替换的目标 BGM 包")
        new_dm_raw = ym.patch_manifest_bytes(raw_dm, patches)
        ge.atomic_write_bytes(dmp, new_dm_raw)
        ge.atomic_write_bytes(dhp, ym.compute_md5(new_dm_raw).encode("ascii"))
        save_media_ui_state(data_root, st)
        return {"applied": applied, "audio_name": aud_name, "duration": round(dur, 2)}


# ---------------------------------------------------------------------------
# 3. Battle / MainPanel / Login UI Theme Workbench
# ---------------------------------------------------------------------------
def _classify_ui_sprite(pack_id: str, name: str) -> str:
    low = name.lower()
    if pack_id == "battle":
        if "bg" in low and ("battle_bg" == low or "loding" in low or "loading" in low):
            return "背景与进战加载"
        if any(k in low for k in ("hp", "blood", "buff", "debuff", "shield", "state", "bar")):
            return "血条与状态"
        if any(k in low for k in ("btn", "skill", "pp", "pet", "bag", "catch", "retreat", "auto", "diwu", "fifth")):
            return "技能与操作按钮"
        if any(k in low for k in ("clock", "crit", "chujue", "turn", "round", "failed", "win", "lose")):
            return "回合时钟与特效标"
        if any(k in low for k in ("restraint", "arrow", "attr", "type", "head")):
            return "克制与头像框"
        return "其他界面框架"
    if pack_id == "mainpanel":
        if any(k in low for k in ("dilan", "di", "bg", "frame", "panel", "banner")):
            return "底栏与框架"
        if any(k in low for k in ("btn", "icon")):
            return "主界面按钮与图标"
        return "其他部件"
    if pack_id in t2.TIER2_UI_PACK_TARGETS:
        return t2.classify_tier2_ui_sprite(pack_id, name)
    return "界面部件"


def inspect_ui_pack(
    game_root: str,
    data_root: str,
    pack_id: str,
    *,
    query: str = "",
    group: str = "",
) -> Dict[str, Any]:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise MediaUiError("请先选择有效的游戏目录")
    meta = UI_PACK_TARGETS.get(pack_id)
    if not meta:
        raise MediaUiError(f"不支持的 UI 包标识: {pack_id}")
    _, _, _, _, pm = ym.load_package_manifest(norm, meta["pkg"])
    _, pc = ym.package_dirs(norm, meta["pkg"])
    b = pm.bundle_by_name.get(meta["bundle"])
    if not b:
        raise MediaUiError(f"未找到资源包 {meta['pkg']}/{meta['bundle']}")
    _, dp, _ = ym.bundle_cache_paths(pc, b.fhash)
    if not os.path.isfile(dp):
        dp = sfx._ensure_cached_bundle_path(norm, meta["pkg"], b.name)
    info = uap.inspect_bundle_cached(dp, b.fhash)

    st = load_media_ui_state(data_root)
    mod_items = {
        str(e.get("item") or ""): e
        for e in (st.get("entries") or [])
        if e.get("kind") == "ui_sprite" and e.get("pack_id") == pack_id
    }

    allowed_set = set(meta.get("allowed_items") or [])
    furn_names = t2.parse_furniture_names(norm) if pack_id == "fitment" else {}

    all_items: List[Dict[str, Any]] = []
    seen_names: set[str] = set()
    # Include standalone textures first (like battle_bg / battle_loding_leftBg / battle_loding_rightBg)
    for tm in info["standalone_textures"]:
        nm = tm["name"]
        if nm in ("UIMask", "Background", "InputFieldBackground"):
            continue
        if allowed_set and nm not in allowed_set:
            continue
        seen_names.add(nm)
        grp = _classify_ui_sprite(pack_id, nm)
        disp = f"{furn_names[nm]} (#{nm})" if nm in furn_names else nm
        all_items.append(
            {
                "item": nm,
                "display_name": disp,
                "kind": "texture2d",
                "width": tm["width"],
                "height": tm["height"],
                "group": grp,
                "modified": nm in mod_items,
                "mod_desc": (mod_items.get(nm) or {}).get("source_desc", ""),
            }
        )
    for nm, sp in sorted(info["sprites"].items()):
        if nm in seen_names or nm in ("UIMask", "Background", "InputFieldBackground"):
            continue
        if allowed_set and nm not in allowed_set:
            continue
        if sp["width"] < 8 or sp["height"] < 8:
            continue
        seen_names.add(nm)
        grp = _classify_ui_sprite(pack_id, nm)
        disp = f"{furn_names[nm]} (#{nm})" if nm in furn_names else nm
        all_items.append(
            {
                "item": nm,
                "display_name": disp,
                "kind": sp["kind"],
                "width": sp["width"],
                "height": sp["height"],
                "group": grp,
                "modified": nm in mod_items,
                "mod_desc": (mod_items.get(nm) or {}).get("source_desc", ""),
            }
        )

    groups_count: Dict[str, int] = {}
    for it in all_items:
        groups_count[it["group"]] = groups_count.get(it["group"], 0) + 1

    q = str(query or "").strip().lower()
    g_flt = str(group or "").strip()
    filtered = [
        it
        for it in all_items
        if (not g_flt or it["group"] == g_flt)
        and (
            not q
            or q in it["item"].lower()
            or q in str(it.get("display_name") or "").lower()
            or q in it["group"].lower()
        )
    ]
    # Put modified items first, then larger/key elements
    filtered.sort(key=lambda x: (0 if x["modified"] else 1, -(x["width"] * x["height"]), x["item"]))

    quick = []
    by_nm = {it["item"]: it for it in all_items}
    for qi in meta.get("quick_items") or []:
        if qi["item"] in by_nm:
            quick.append({**qi, **by_nm[qi["item"]]})

    return {
        "pack_id": pack_id,
        "title": meta["title"],
        "bundle": meta["bundle"],
        "total": len(all_items),
        "matched": len(filtered),
        "groups": [{"name": k, "count": v} for k, v in sorted(groups_count.items())],
        "quick_items": quick,
        "items": filtered[:160],
    }


def extract_ui_pack_item_png(
    game_root: str, pack_id: str, item_name: str, *, data_root: Optional[str] = None
) -> bytes:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise MediaUiError("游戏目录无效")
    meta = UI_PACK_TARGETS.get(pack_id)
    if not meta:
        raise MediaUiError(f"不支持的 UI 包标识: {pack_id}")
    _, _, _, _, pm = ym.load_package_manifest(norm, meta["pkg"])
    _, pc = ym.package_dirs(norm, meta["pkg"])
    b = pm.bundle_by_name.get(meta["bundle"])
    if not b:
        raise MediaUiError(f"未找到资源包 {meta['bundle']}")
    _, dp, _ = ym.bundle_cache_paths(pc, b.fhash)
    if not os.path.isfile(dp):
        dp = sfx._ensure_cached_bundle_path(norm, meta["pkg"], b.name)
    return uap.extract_sprite_or_texture_png_cached(
        dp,
        b.fhash,
        item_name,
        data_root=data_root,
        bundle_tag=f"{meta['pkg']}:{b.name}",
        allow_bulk=True,
    )


def replace_ui_pack_item(
    game_root: str,
    data_root: str,
    pack_id: str,
    item_name: str,
    png_bytes: bytes,
    *,
    extra_items: Optional[Sequence[str]] = None,
    fit_mode: str = "stretch",
    label: str = "",
    log: LogFn = print,
) -> Dict[str, Any]:
    """Surgically replace one or more UI Sprites / Texture2Ds inside a UI / battle-effect bundle."""
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        meta = UI_PACK_TARGETS.get(pack_id)
        if not meta:
            raise MediaUiError(f"不支持的 UI 包标识: {pack_id}")
        pkg = meta["pkg"]
        bn = meta["bundle"]
        ver, mp, hp, raw_m, pm = ym.load_package_manifest(norm, pkg)
        _, pc = ym.package_dirs(norm, pkg)
        b = pm.bundle_by_name.get(bn)
        if not b:
            raise MediaUiError(f"未找到资源包 {pkg}/{bn}")
        _, dp, _ = ym.bundle_cache_paths(pc, b.fhash)
        if not os.path.isfile(dp):
            dp = sfx._ensure_cached_bundle_path(norm, pkg, bn)

        st = load_media_ui_state(data_root)
        # If game_ui_battle already has an official backup from skill_fx_studio (battle video audio),
        # record the true pristine official hash instead of the audio-patched hash!
        sfx_bva = (sfx.load_skill_fx_state(data_root).get("battle_video_audio") or {}) if bn == "game_ui_battle" else {}
        if sfx_bva.get("orig_fhash") and os.path.isfile(ge.original_bundle_backup_path(data_root, pkg, sfx_bva["orig_fhash"])):
            orig_rec = _record_orig_bundle(
                st, pkg, bn, sfx_bva["orig_fhash"], sfx_bva["orig_fcrc"], int(sfx_bva["orig_fsize"])
            )
        else:
            ge.preserve_original_bundle(data_root, pkg, b.fhash, dp)
            orig_rec = _record_orig_bundle(st, pkg, bn, b.fhash, b.fcrc, b.fsize)

        target_items = [item_name]
        for x in (extra_items or []):
            xs = str(x or "").strip()
            if xs and xs not in target_items:
                target_items.append(xs)

        with open(dp, "rb") as f:
            cur_bytes = f.read()
        rep_map = {nm: png_bytes for nm in target_items}
        new_bytes, patched = uap.patch_sprites_and_textures_in_bundle(cur_bytes, rep_map, fit_mode=fit_mode)
        nfh, nfc, nfs = _write_cache_bundle(pc, new_bytes)
        new_m_raw = ym.patch_manifest_bytes(raw_m, [(b, nfh, nfc, nfs)])
        ge.atomic_write_bytes(mp, new_m_raw)
        ge.atomic_write_bytes(hp, ym.compute_md5(new_m_raw).encode("ascii"))

        # Keep skill_fx_studio's battle_video_audio new_fhash synced if it's active on game_ui_battle!
        if bn == "game_ui_battle" and sfx_bva.get("new_fhash"):
            sfx_st = sfx.load_skill_fx_state(data_root)
            if sfx_st.get("battle_video_audio"):
                sfx_st["battle_video_audio"]["new_fhash"] = nfh
                sfx.save_skill_fx_state(data_root, sfx_st)

        # Sync sibling entries sharing the exact same (pkg, bundle_name) so live-status stays accurate!
        for _se in st["entries"]:
            if _se.get("pkg") == pkg and _se.get("bundle_name") == bn:
                _se["new_fhash"] = nfh

        src_desc = label.strip() or "自定义PNG贴图"
        short_title = meta["title"].split("（")[0]
        for nm in patched:
            eid = f"ui_{pack_id}_{nm}"
            cached_ui = _cache_media_source(data_root, eid, png_bytes, ".png")
            st["entries"] = [e for e in st["entries"] if e.get("id") != eid]
            st["entries"].append(
                {
                    "id": eid,
                    "kind": "ui_sprite",
                    "pack_id": pack_id,
                    "item": nm,
                    "fit_mode": fit_mode,
                    "label": f"{short_title} · {nm}",
                    "source_desc": src_desc,
                    "cache_path": cached_ui,
                    "pkg": pkg,
                    "bundle_name": bn,
                    "orig_fhash": orig_rec["orig_fhash"],
                    "new_fhash": nfh,
                    "updated_at": _now_str(),
                }
            )
        for e in st["entries"]:
            if e.get("pkg") == pkg and e.get("bundle_name") == bn:
                e["new_fhash"] = nfh
        save_media_ui_state(data_root, st)
        log(f"[界面换肤] 已替换 {meta['bundle']} / {', '.join(patched)} <- {src_desc} ({nfs:,} B)")
        return {"id": f"ui_{pack_id}_{item_name}", "pack_id": pack_id, "item": item_name, "patched": patched, "new_fhash": nfh}


# ---------------------------------------------------------------------------
# 3a. Pet Exclusive HeadFrames & Battle Sign/Buff Icon Catalog (`signIcon_fight` + `effectIcon`)
# ---------------------------------------------------------------------------
_BFX_META_CACHE: Dict[Tuple[str, float], Dict[str, Any]] = {}
_BFX_META_LOCK = threading.Lock()


def _cfg_read_str(buf: bytes, pos: int) -> Tuple[str, int]:
    n = struct.unpack_from("<H", buf, pos)[0]
    pos += 2
    return buf[pos : pos + n].decode("utf-8", errors="replace"), pos + n


def _cfg_read_str_arr(buf: bytes, pos: int) -> Tuple[List[str], int]:
    flag = buf[pos]
    pos += 1
    if not flag:
        return [], pos
    cnt = struct.unpack_from("<I", buf, pos)[0]
    pos += 4
    arr: List[str] = []
    for _ in range(cnt):
        s, pos = _cfg_read_str(buf, pos)
        arr.append(s)
    return arr, pos


def _cfg_read_int_arr(buf: bytes, pos: int) -> Tuple[List[int], int]:
    flag = buf[pos]
    pos += 1
    if not flag:
        return [], pos
    cnt = struct.unpack_from("<I", buf, pos)[0]
    pos += 4
    arr = list(struct.unpack_from(f"<{cnt}I", buf, pos))
    return arr, pos + 4 * cnt


def _parse_sign_icon_fight_bytes(raw: bytes) -> Dict[int, Dict[str, Any]]:
    pos = 2
    count = struct.unpack_from("<I", raw, pos)[0]
    pos += 4
    recs: Dict[int, Dict[str, Any]] = {}
    for _ in range(count):
        des, pos = _cfg_read_str(raw, pos)
        num_des, pos = _cfg_read_str(raw, pos)
        pos += 4
        s4, pos = _cfg_read_str(raw, pos)
        name, pos = _cfg_read_str(raw, pos)
        head_frames, pos = _cfg_read_str_arr(raw, pos)
        rec_id = struct.unpack_from("<I", raw, pos)[0]
        pos += 4
        pos += 4
        monsters_arr, pos = _cfg_read_str_arr(raw, pos)
        pos += 8
        sub_des, pos = _cfg_read_str_arr(raw, pos)
        sub_icons, pos = _cfg_read_str_arr(raw, pos)
        sub_names, pos = _cfg_read_str_arr(raw, pos)
        s_tail, pos = _cfg_read_str(raw, pos)

        direct_pids: List[int] = []
        for m in monsters_arr:
            parts = m.split("_")
            if len(parts) >= 2 and parts[1].isdigit() and int(parts[1]) > 0:
                direct_pids.append(int(parts[1]))
            elif len(parts) == 1 and parts[0].isdigit() and int(parts[0]) > 0:
                direct_pids.append(int(parts[0]))

        sub_des_map: Dict[str, str] = {}
        for sd in sub_des:
            if "_" in sd:
                k, v = sd.split("_", 1)
                sub_des_map[k] = v
        sub_name_map: Dict[str, str] = {}
        for sn in sub_names:
            if "_" in sn:
                k, v = sn.split("_", 1)
                sub_name_map[k] = v

        recs[int(rec_id)] = {
            "id": int(rec_id),
            "name": name or s_tail or f"印记 #{rec_id}",
            "des": des,
            "num_des": num_des,
            "head_frames": head_frames,
            "direct_pids": sorted(set(direct_pids)),
            "sub_des_map": sub_des_map,
            "sub_name_map": sub_name_map,
            "sub_des_list": list(sub_des_map.values()),
        }
    return recs


def _parse_effect_icon_bytes(raw: bytes) -> List[Dict[str, Any]]:
    pos = 2
    cnt = struct.unpack_from("<I", raw, pos)[0]
    pos += 4
    out: List[Dict[str, Any]] = []
    for _ in range(cnt):
        eid = struct.unpack_from("<I", raw, pos)[0]
        pos += 4
        des_color, pos = _cfg_read_str(raw, pos)
        _s_tag, pos = _cfg_read_str(raw, pos)
        s_title, pos = _cfg_read_str(raw, pos)
        _tips, pos = _cfg_read_str_arr(raw, pos)
        pos += 16
        _arr1, pos = _cfg_read_int_arr(raw, pos)
        pos += 8
        pet_ids, pos = _cfg_read_int_arr(raw, pos)
        _extra1, pos = _cfg_read_int_arr(raw, pos)
        buff_tags, pos = _cfg_read_str_arr(raw, pos)
        pos += 4
        des_plain, pos = _cfg_read_str(raw, pos)
        pos += 8
        if pet_ids:
            out.append(
                {
                    "id": int(eid),
                    "title": s_title,
                    "des": des_color or des_plain,
                    "tags": buff_tags,
                    "pet_ids": [int(p) for p in pet_ids if int(p) > 0],
                }
            )
    return out


_GENERIC_BUFF_NAMES = {
    "抗性", "精灵护盾", "精灵护罩", "神耀能量", "精灵狂暴", "免疫", "护盾",
    "屏障", "异常免疫", "蓄力", "力量", "回能", "失能", "回体", "失体", "刻", "痕",
}


def _load_battle_effect_meta(norm: str, pet_name_map: Dict[int, str]) -> Dict[int, Dict[str, Any]]:
    _, _, _, _, pmc = ym.load_package_manifest(norm, CFG_PKG)
    _, cc = ym.package_dirs(norm, CFG_PKG)
    _, cdp, _ = ym.bundle_cache_paths(cc, pmc.bundles[0].fhash)
    mtime = os.path.getmtime(cdp) if os.path.isfile(cdp) else 0.0
    key = (norm, mtime)
    with _BFX_META_LOCK:
        if key in _BFX_META_CACHE:
            return _BFX_META_CACHE[key]

    with open(cdp, "rb") as f:
        cenv = UnityPy.load(f.read())
    raw_si = b""
    raw_ei = b""
    for o in cenv.objects:
        if o.type.name != "TextAsset":
            continue
        d = o.read()
        nm = str(getattr(d, "m_Name", "") or "")
        if nm == "signIcon_fight":
            _, _, raw_si = sfx._extract_textasset_script(o.get_raw_data())
        elif nm == "effectIcon":
            _, _, raw_ei = sfx._extract_textasset_script(o.get_raw_data())

    recs = _parse_sign_icon_fight_bytes(raw_si) if raw_si else {}
    ei_list = _parse_effect_icon_bytes(raw_ei) if raw_ei else []

    # Enrich each signIcon_fight record with associated pets (direct monsters_arr first, then effectIcon soulmark match)
    for rid, rec in recs.items():
        pids = list(rec["direct_pids"])
        match_source = "official" if pids else ""
        if not pids and ei_list:
            cand_names = [
                n
                for n in [rec["name"]] + list(rec["sub_name_map"].values())
                if len(n) >= 2 and n not in _GENERIC_BUFF_NAMES
            ]
            matched: List[int] = []
            seen_m: set[int] = set()
            for er in ei_list:
                txt = er["des"]
                tags = er["tags"]
                hit = False
                for cn in cand_names:
                    if cn in tags or f"]{cn}[/color]" in txt or (len(cn) >= 3 and cn in txt):
                        hit = True
                        break
                if hit:
                    for p in er["pet_ids"]:
                        if p not in seen_m and (not pet_name_map or p in pet_name_map):
                            seen_m.add(p)
                            matched.append(p)
            # Cap overly broad matches to keep associations relevant
            if 0 < len(matched) <= 12:
                pids = matched
                match_source = "soulmark"

        rec["pets"] = [
            {"id": p, "name": pet_name_map.get(p, f"精灵 #{p}")}
            for p in pids[:8]
        ]
        rec["match_source"] = match_source

    with _BFX_META_LOCK:
        _BFX_META_CACHE.clear()
        _BFX_META_CACHE[key] = recs
    return recs


def inspect_battle_effects_pack(
    game_root: str,
    data_root: str,
    pack_id: str,
    pet_name_map: Optional[Dict[int, str]] = None,
    *,
    query: str = "",
    only_with_pet: bool = False,
    only_modified: bool = False,
    limit: int = 80,
    offset: int = 0,
) -> Dict[str, Any]:
    """Inspect pet-exclusive head frames (`headframe`), sign buffs (`signbuff`), or general battle effect icons
    enriched with exact associated Pet IDs, Pet names, sign titles, stage names, and effect descriptions."""
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise MediaUiError("请先选择有效的游戏目录")
    meta = UI_PACK_TARGETS.get(pack_id)
    if not meta:
        raise MediaUiError(f"不支持的战斗特效包标识: {pack_id}")

    _, _, _, _, pm = ym.load_package_manifest(norm, meta["pkg"])
    _, pc = ym.package_dirs(norm, meta["pkg"])
    b = pm.bundle_by_name.get(meta["bundle"])
    if not b:
        raise MediaUiError(f"未找到资源包 {meta['pkg']}/{meta['bundle']}")
    _, dp, _ = ym.bundle_cache_paths(pc, b.fhash)
    if not os.path.isfile(dp):
        dp = sfx._ensure_cached_bundle_path(norm, meta["pkg"], b.name)
    info = uap.inspect_bundle_cached(dp, b.fhash)

    sign_meta = _load_battle_effect_meta(norm, pet_name_map or {}) if pack_id in ("headframe", "signbuff") else {}
    st = load_media_ui_state(data_root)
    mod_items = {
        str(e.get("item") or ""): e
        for e in (st.get("entries") or [])
        if e.get("kind") == "ui_sprite" and e.get("pack_id") == pack_id
    }

    # Group sprites by base sign ID so users can optionally sync-replace all stages of one pet's headFrame!
    raw_sprites = info["sprites"]
    siblings_by_base: Dict[int, List[str]] = {}
    for nm in sorted(raw_sprites.keys()):
        m_base = re.match(r"^(\d+)", nm)
        if m_base:
            siblings_by_base.setdefault(int(m_base.group(1)), []).append(nm)

    q = str(query or "").strip().lower()
    enriched: List[Dict[str, Any]] = []
    with_pet_total = 0

    for nm, sp in raw_sprites.items():
        if sp["width"] < 8 or sp["height"] < 8:
            continue
        m_base = re.match(r"^(\d+)(?:[_\s]+(\d+))?", nm)
        base_id = int(m_base.group(1)) if m_base else -1
        stage = m_base.group(2) if (m_base and m_base.group(2) is not None) else ""
        srec = sign_meta.get(base_id) if base_id >= 0 else None

        sign_name = srec["name"] if srec else nm
        stage_label = ""
        desc = ""
        pets: List[Dict[str, Any]] = []
        if srec:
            pets = list(srec["pets"])
            if stage:
                sn = srec["sub_name_map"].get(stage, "")
                stage_label = f"{sn} (阶段 {stage})" if sn else f"阶段 {stage}"
                desc = srec["sub_des_map"].get(stage) or srec["des"] or (srec["sub_des_list"][0] if srec["sub_des_list"] else "")
            else:
                stage_label = "基础态" if len(siblings_by_base.get(base_id, [])) > 1 else ""
                desc = srec["des"] or (srec["sub_des_list"][0] if srec["sub_des_list"] else "")

        if pets:
            with_pet_total += 1
        is_mod = nm in mod_items
        if only_with_pet and not pets:
            continue
        if only_modified and not is_mod:
            continue
        if q:
            hay = " ".join(
                [
                    nm,
                    str(base_id),
                    sign_name,
                    stage_label,
                    desc,
                    " ".join(f"{p['name']} {p['id']}" for p in pets),
                ]
            ).lower()
            if q not in hay:
                continue

        sibs = siblings_by_base.get(base_id, [nm]) if base_id >= 0 else [nm]
        enriched.append(
            {
                "item": nm,
                "base_id": base_id,
                "stage": stage,
                "stage_label": stage_label,
                "sign_name": sign_name,
                "desc": desc,
                "pets": pets,
                "sibling_items": sibs,
                "width": sp["width"],
                "height": sp["height"],
                "modified": is_mod,
                "mod_desc": (mod_items.get(nm) or {}).get("source_desc", ""),
            }
        )

    # Sort: modified first, then pet-linked items (newest/highest base_id first), then generic items
    enriched.sort(key=lambda x: (0 if x["modified"] else 1, 0 if x["pets"] else 1, -x["base_id"], x["item"]))
    total_matched = len(enriched)
    lim = max(1, min(200, int(limit or 80)))
    off = max(0, int(offset or 0))
    return {
        "pack_id": pack_id,
        "title": meta["title"],
        "bundle": meta["bundle"],
        "total": len(raw_sprites),
        "with_pet_total": with_pet_total,
        "matched": total_matched,
        "offset": off,
        "limit": lim,
        "items": enriched[off : off + lim],
    }


# ---------------------------------------------------------------------------
# 3b. Real In-Game Battle Arena Background (`Scene_SC_PVE` + Env Material/Tex)
# ---------------------------------------------------------------------------
BATTLE_SCENE_TEX_SLOTS: Dict[str, str] = {
    "beijing_02": "远景星空天幕 / 2D 壁纸画布（beijing_02）",
    "Scene_SC_PVE_D_01": "3D 金属擂台地板与立柱（Scene_SC_PVE_D_01 · UV展开图）",
    "Scene_SC_PVE_D_02": "3D 悬浮旋转星体（Scene_SC_PVE_D_02 · UV展开图）",
}


def _fit_bg_rgba(img_bytes: bytes, target_w: int, target_h: int, mode: str = "cover") -> Image.Image:
    im = Image.open(io.BytesIO(img_bytes)).convert("RGBA")
    if im.size == (target_w, target_h):
        return im
    if mode == "stretch":
        return im.resize((target_w, target_h), Image.LANCZOS)
    if mode == "contain":
        canvas = Image.new("RGBA", (target_w, target_h), (8, 12, 22, 255))
        copy = im.copy()
        copy.thumbnail((target_w, target_h), Image.LANCZOS)
        ox = (target_w - copy.width) // 2
        oy = (target_h - copy.height) // 2
        canvas.paste(copy, (ox, oy), copy)
        return canvas
    # default: cover (center-crop preserving exact aspect ratio, zero distortion & zero black bars)
    scale = max(target_w / float(max(1, im.width)), target_h / float(max(1, im.height)))
    nw = max(target_w, int(round(im.width * scale)))
    nh = max(target_h, int(round(im.height * scale)))
    resized = im.resize((nw, nh), Image.LANCZOS)
    left = max(0, (nw - target_w) // 2)
    top = max(0, (nh - target_h) // 2)
    return resized.crop((left, top, left + target_w, top + target_h))


def _quat_forward(rot: Dict[str, Any]) -> Tuple[float, float, float]:
    qx = float(rot.get("x", 0.0))
    qy = float(rot.get("y", 0.0))
    qz = float(rot.get("z", 0.0))
    qw = float(rot.get("w", 1.0))
    fx = 2.0 * (qx * qz + qw * qy)
    fy = 2.0 * (qy * qz - qw * qx)
    fz = 1.0 - 2.0 * (qx * qx + qy * qy)
    norm = math.sqrt(fx * fx + fy * fy + fz * fz) or 1.0
    return fx / norm, fy / norm, fz / norm


def _set_kv_list(pairs: List[Any], key: str, value: Any) -> List[Any]:
    out = []
    found = False
    for k, v in pairs:
        if k == key:
            out.append((k, value))
            found = True
        else:
            out.append((k, v))
    if not found:
        out.append((key, value))
    return out


_ORPHAN_SCENE_CACHE: Dict[str, Tuple[float, Dict[str, Dict[str, Any]]]] = {}


def _is_battle_scene_live_2d_wallpaper(pm: ym.ParsedManifest, pc: str) -> bool:
    """Fast (<1ms) check on 58KB Scene_SC_PVE bundle to see if 2D wallpaper mode is active."""
    b = pm.bundle_by_name.get(BATTLE_SCENE_BUNDLE)
    if not b:
        return False
    _, dp, _ = ym.bundle_cache_paths(pc, b.fhash)
    if not os.path.isfile(dp):
        return False
    try:
        env = UnityPy.load(dp)
        for o in env.objects:
            if o.type.name == "RenderSettings":
                tr = o.read_typetree()
                if tr.get("m_Fog") is False:
                    return True
    except Exception:
        pass
    return False


def _recover_orphan_battle_scene_origs(
    data_root: str, pm: ym.ParsedManifest
) -> Dict[str, Dict[str, Any]]:
    """Scan local original_bundles/DefaultPackage to recover backups for the 3 battle-scene bundles if state missed them."""
    base = os.path.join(data_root, "backup", "original_bundles", DEF_PKG)
    if not os.path.isdir(base):
        return {}
    try:
        mtime = os.path.getmtime(base)
    except OSError:
        mtime = 0.0
    cached = _ORPHAN_SCENE_CACHE.get(base)
    if cached and cached[0] == mtime:
        return dict(cached[1])

    cur_hashes = {
        bn: (pm.bundle_by_name[bn].fhash if bn in pm.bundle_by_name else "")
        for bn in (BATTLE_SCENE_BUNDLE, BATTLE_ENV_MAT_BUNDLE, BATTLE_ENV_TEX_BUNDLE)
    }
    found: Dict[str, Dict[str, Any]] = {}
    for root, _, files in os.walk(base):
        if "__data" not in files:
            continue
        fp = os.path.join(root, "__data")
        fhash = os.path.basename(root)
        if len(fhash) != 32:
            continue
        try:
            sz = os.path.getsize(fp)
        except OSError:
            continue
        # Fast size-band filter before UnityPy inspection
        want_scn = (f"{DEF_PKG}:{BATTLE_SCENE_BUNDLE}" not in found) and (20_000 <= sz <= 200_000) and (fhash != cur_hashes[BATTLE_SCENE_BUNDLE])
        want_mat = (f"{DEF_PKG}:{BATTLE_ENV_MAT_BUNDLE}" not in found) and (8_000 <= sz <= 120_000) and (fhash != cur_hashes[BATTLE_ENV_MAT_BUNDLE])
        want_tex = (f"{DEF_PKG}:{BATTLE_ENV_TEX_BUNDLE}" not in found) and (2_000_000 <= sz <= 16_000_000) and (fhash != cur_hashes[BATTLE_ENV_TEX_BUNDLE])
        if not (want_scn or want_mat or want_tex):
            continue
        try:
            env = UnityPy.load(fp)
        except Exception:
            continue
        matched_bn = ""
        if want_scn:
            has_fog_true = False
            has_bg_cam = False
            for o in env.objects:
                if o.type.name == "RenderSettings":
                    try:
                        if o.read_typetree().get("m_Fog") is True:
                            has_fog_true = True
                    except Exception:
                        pass
                elif o.type.name == "GameObject":
                    try:
                        if o.read().m_Name == "BgCamera":
                            has_bg_cam = True
                    except Exception:
                        pass
            if has_fog_true and has_bg_cam:
                matched_bn = BATTLE_SCENE_BUNDLE
        if not matched_bn and want_mat:
            mat_names = set()
            for o in env.objects:
                if o.type.name == "Material":
                    try:
                        mat_names.add(str(o.read().m_Name))
                    except Exception:
                        pass
            if "Scene_SC_PVE_D_01" in mat_names or "SC_Default_Sky_1" in mat_names:
                matched_bn = BATTLE_ENV_MAT_BUNDLE
        if not matched_bn and want_tex:
            tex_names = set()
            for o in env.objects:
                if o.type.name == "Texture2D":
                    try:
                        tex_names.add(str(o.read().m_Name))
                    except Exception:
                        pass
            if "beijing_02" in tex_names and "Scene_SC_PVE_D_01" in tex_names:
                matched_bn = BATTLE_ENV_TEX_BUNDLE
        if matched_bn:
            try:
                with open(fp, "rb") as f:
                    raw = f.read()
                found[f"{DEF_PKG}:{matched_bn}"] = {
                    "orig_fhash": fhash,
                    "orig_fcrc": ym.compute_crc32_hex(raw),
                    "orig_fsize": len(raw),
                }
            except Exception:
                pass
        if len(found) == 3:
            break

    _ORPHAN_SCENE_CACHE[base] = (mtime, dict(found))
    return found


def get_battle_scene_bg_status(game_root: str, data_root: str) -> Dict[str, Any]:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise MediaUiError("请先选择有效的游戏目录")
    _, _, _, _, pm = ym.load_package_manifest(norm, DEF_PKG)
    _, pc = ym.package_dirs(norm, DEF_PKG)
    st = load_media_ui_state(data_root)
    entry = next((e for e in (st.get("entries") or []) if e.get("id") == "battle_scene_bg"), None)
    orig_map = dict(st.get("orig_bundles") or {})
    scene_bundles = (BATTLE_SCENE_BUNDLE, BATTLE_ENV_MAT_BUNDLE, BATTLE_ENV_TEX_BUNDLE)
    ready = True
    has_orig_backup = False
    live_diff = False
    for bn in scene_bundles:
        b = pm.bundle_by_name.get(bn)
        if not b or not os.path.isfile(ym.bundle_cache_paths(pc, b.fhash)[1]):
            ready = False
        oi = orig_map.get(f"{DEF_PKG}:{bn}")
        if oi and oi.get("orig_fhash"):
            bak = ge.original_bundle_backup_path(data_root, DEF_PKG, oi["orig_fhash"])
            if os.path.isfile(bak):
                has_orig_backup = True
            if b and b.fhash != oi["orig_fhash"]:
                live_diff = True
    if not live_diff and entry is None:
        if _is_battle_scene_live_2d_wallpaper(pm, pc):
            live_diff = True
            rec = _recover_orphan_battle_scene_origs(data_root, pm)
            if rec:
                has_orig_backup = True
    modified = (entry is not None) or live_diff
    mode = (entry or {}).get("mode") or ("wallpaper_2d" if modified else "default_3d")
    return {
        "ready": ready,
        "modified": modified,
        "has_orig_backup": has_orig_backup,
        "mode": mode,
        "fit_mode": (entry or {}).get("fit_mode", "cover"),
        "tex_name": (entry or {}).get("tex_name", "beijing_02"),
        "source_desc": (entry or {}).get("source_desc", ""),
        "updated_at": (entry or {}).get("updated_at", ""),
        "slots": [{"name": k, "label": v} for k, v in BATTLE_SCENE_TEX_SLOTS.items()],
    }


def extract_battle_scene_tex_png(
    game_root: str, tex_name: str = "beijing_02", *, data_root: Optional[str] = None
) -> bytes:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise MediaUiError("游戏目录无效")
    if tex_name not in BATTLE_SCENE_TEX_SLOTS:
        tex_name = "beijing_02"
    _, _, _, _, pm = ym.load_package_manifest(norm, DEF_PKG)
    _, pc = ym.package_dirs(norm, DEF_PKG)
    b = pm.bundle_by_name.get(BATTLE_ENV_TEX_BUNDLE)
    if not b:
        raise MediaUiError(f"未找到战斗环境贴图包 {BATTLE_ENV_TEX_BUNDLE}")
    _, dp, _ = ym.bundle_cache_paths(pc, b.fhash)
    if not os.path.isfile(dp):
        dp = sfx._ensure_cached_bundle_path(norm, DEF_PKG, BATTLE_ENV_TEX_BUNDLE)
    return uap.extract_sprite_or_texture_png_cached(
        dp,
        b.fhash,
        tex_name,
        data_root=data_root,
        bundle_tag=f"{DEF_PKG}:{BATTLE_ENV_TEX_BUNDLE}",
        allow_bulk=False,
    )


def replace_battle_scene_bg(
    game_root: str,
    data_root: str,
    image_bytes: bytes,
    *,
    mode: str = "wallpaper_2d",
    fit_mode: str = "cover",
    tex_name: str = "beijing_02",
    label: str = "",
    log: LogFn = print,
) -> Dict[str, Any]:
    """Replace the REAL in-game battle background in `Scene_SC_PVE.unity`.

    Modes:
    - `wallpaper_2d` (recommended): Turns `Scene_SC_PVE`'s Layer-9 `Quad` into a full-screen 16:9
      unlit self-emissive canvas perfectly aligned to `BgCamera`, hides the 3D metal pillars (`Model`)
      & floating dust (`VFX`), disables linear fog (`m_Fog = False`), and writes crisp 1920x1080 RGBA32
      artwork into `beijing_02`. Pets/SWFPets/VFX/HUD rendered by Overlay `MainCamera` sit cleanly on top!
    - `sky_3d`: Restores `Scene_SC_PVE` & materials to official 3D arena and replaces only the chosen
      environment texture (`beijing_02` / `Scene_SC_PVE_D_01` / `Scene_SC_PVE_D_02`).
    """
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        if mode not in ("wallpaper_2d", "sky_3d"):
            mode = "wallpaper_2d"
        if fit_mode not in ("cover", "contain", "stretch"):
            fit_mode = "cover"
        if mode == "wallpaper_2d" or tex_name not in BATTLE_SCENE_TEX_SLOTS:
            tex_name = "beijing_02"

        _, mp, hp, raw_m, pm = ym.load_package_manifest(norm, DEF_PKG)
        _, pc = ym.package_dirs(norm, DEF_PKG)
        st = load_media_ui_state(data_root)

        def _ensure_orig(bn: str) -> Tuple[ym.BundleRecord, str, Dict[str, Any]]:
            b = pm.bundle_by_name.get(bn)
            if not b:
                raise MediaUiError(f"未在 DefaultPackage 中找到战斗场景资源包：{bn}")
            _, dp, _ = ym.bundle_cache_paths(pc, b.fhash)
            if not os.path.isfile(dp):
                dp = sfx._ensure_cached_bundle_path(norm, DEF_PKG, bn)
            ge.preserve_original_bundle(data_root, DEF_PKG, b.fhash, dp)
            orig_rec = _record_orig_bundle(st, DEF_PKG, bn, b.fhash, b.fcrc, b.fsize)
            bak = ge.original_bundle_backup_path(data_root, DEF_PKG, orig_rec["orig_fhash"])
            src_path = bak if os.path.isfile(bak) else dp
            return b, src_path, orig_rec

        b_tex, src_tex, orig_tex = _ensure_orig(BATTLE_ENV_TEX_BUNDLE)
        b_mat, src_mat, orig_mat = _ensure_orig(BATTLE_ENV_MAT_BUNDLE)
        b_scn, src_scn, orig_scn = _ensure_orig(BATTLE_SCENE_BUNDLE)
        # Persist original bundle records BEFORE patching manifest so recovery is guaranteed even if interrupted
        save_media_ui_state(data_root, st)

        patches: List[Tuple[ym.BundleRecord, str, str, int]] = []
        touched_bundles: List[str] = []

        # 1. Patch environment Texture2D (`beijing_02` or 3D arena texture)
        with open(src_tex, "rb") as f:
            tex_env = UnityPy.load(f.read())
        patched_tex = False
        for o in tex_env.objects:
            if o.type.name == "Texture2D":
                d = o.read()
                if str(d.m_Name or "") == tex_name:
                    if mode == "wallpaper_2d":
                        tw, th = 1920, 1080
                        new_im = _fit_bg_rgba(image_bytes, tw, th, mode=fit_mode)
                        d.set_image(new_im, target_format=TextureFormat.RGBA32)
                        # Clamp wrap mode prevents edge bleeding on full-screen Quad
                        if hasattr(d, "m_TextureSettings") and d.m_TextureSettings is not None:
                            d.m_TextureSettings.m_WrapU = 1
                            d.m_TextureSettings.m_WrapV = 1
                            d.m_TextureSettings.m_FilterMode = 1
                        d.save()
                    else:
                        tw, th = max(1, int(d.m_Width)), max(1, int(d.m_Height))
                        new_im = _fit_bg_rgba(image_bytes, tw, th, mode=fit_mode)
                        uap._safe_save_texture2d(d, new_im)
                    patched_tex = True
                    break
        if not patched_tex:
            raise MediaUiError(f"战斗环境贴图包中未找到贴图 {tex_name}")
        new_tex_bytes = bytes(tex_env.file.save(packer="lz4"))
        nfh_tex, nfc_tex, nfs_tex = _write_cache_bundle(pc, new_tex_bytes)
        patches.append((b_tex, nfh_tex, nfc_tex, nfs_tex))
        touched_bundles.append(BATTLE_ENV_TEX_BUNDLE)

        if mode == "wallpaper_2d":
            # 2. Patch `SC_Default_Sky_1` in material bundle to pure self-emissive URP/Lit referencing `beijing_02`
            with open(src_mat, "rb") as f:
                mat_env = UnityPy.load(f.read())
            lit_shader = None
            sky_obj = None
            for o in mat_env.objects:
                if o.type.name != "Material":
                    continue
                tr = o.read_typetree()
                nm = str(tr.get("m_Name") or "")
                if nm == "Scene_SC_PVE_D_01_E_1":
                    lit_shader = tr.get("m_Shader")
                elif nm == "SC_Default_Sky_1":
                    sky_obj = (o, tr)
            if not sky_obj or not lit_shader:
                raise MediaUiError("战斗材质包结构异常，未能定位 SC_Default_Sky_1 或 URP/Lit 着色器")
            o_sky, tr_sky = sky_obj
            saved_props = tr_sky.get("m_SavedProperties") or {}
            orig_tex_envs = saved_props.get("m_TexEnvs") or []
            beijing_pptr = None
            for k, v in orig_tex_envs:
                if k == "_FrontTex" and isinstance(v, dict) and (v.get("m_Texture") or {}).get("m_PathID"):
                    beijing_pptr = v["m_Texture"]
                    break
            if not beijing_pptr:
                beijing_pptr = {"m_FileID": 2, "m_PathID": 3145959381942488436}

            tex_slot = {"m_Texture": beijing_pptr, "m_Scale": {"x": 1.0, "y": 1.0}, "m_Offset": {"x": 0.0, "y": 0.0}}
            empty_slot = {"m_Texture": {"m_FileID": 0, "m_PathID": 0}, "m_Scale": {"x": 1.0, "y": 1.0}, "m_Offset": {"x": 0.0, "y": 0.0}}
            tr_sky["m_Shader"] = lit_shader
            tr_sky["m_ValidKeywords"] = ["_EMISSION"]
            tr_sky["m_InvalidKeywords"] = []
            tr_sky["m_CustomRenderQueue"] = -1
            tr_sky["stringTagMap"] = [("RenderType", "Opaque")]
            saved_props["m_TexEnvs"] = [
                ("_BaseMap", tex_slot),
                ("_BumpMap", empty_slot),
                ("_DetailAlbedoMap", empty_slot),
                ("_DetailMask", empty_slot),
                ("_DetailNormalMap", empty_slot),
                ("_EmissionMap", tex_slot),
                ("_MainTex", tex_slot),
                ("_MetallicGlossMap", empty_slot),
                ("_OcclusionMap", empty_slot),
                ("_ParallaxMap", empty_slot),
                ("_SpecGlossMap", empty_slot),
                ("unity_Lightmaps", empty_slot),
                ("unity_LightmapsInd", empty_slot),
                ("unity_ShadowMasks", empty_slot),
            ]
            fl = list(saved_props.get("m_Floats") or [])
            for k, val in (
                ("_Cull", 0.0),
                ("_Surface", 0.0),
                ("_Metallic", 0.0),
                ("_Smoothness", 0.0),
                ("_SpecularHighlights", 0.0),
                ("_EnvironmentReflections", 0.0),
                ("_ReceiveShadows", 0.0),
                ("_AlphaClip", 0.0),
            ):
                fl = _set_kv_list(fl, k, val)
            saved_props["m_Floats"] = fl
            cl = list(saved_props.get("m_Colors") or [])
            for k, val in (
                ("_BaseColor", {"r": 0.0, "g": 0.0, "b": 0.0, "a": 1.0}),
                ("_Color", {"r": 0.0, "g": 0.0, "b": 0.0, "a": 1.0}),
                ("_EmissionColor", {"r": 1.0, "g": 1.0, "b": 1.0, "a": 1.0}),
                ("_SpecColor", {"r": 0.0, "g": 0.0, "b": 0.0, "a": 1.0}),
            ):
                cl = _set_kv_list(cl, k, val)
            saved_props["m_Colors"] = cl
            tr_sky["m_SavedProperties"] = saved_props
            o_sky.save_typetree(tr_sky)

            new_mat_bytes = bytes(mat_env.file.save(packer="lz4"))
            nfh_mat, nfc_mat, nfs_mat = _write_cache_bundle(pc, new_mat_bytes)
            patches.append((b_mat, nfh_mat, nfc_mat, nfs_mat))
            touched_bundles.append(BATTLE_ENV_MAT_BUNDLE)

            # 3. Patch `Scene_SC_PVE.unity`: align Layer-9 `Quad` to `BgCamera`, hide 3D `Model` & `VFX`, turn off Fog
            with open(src_scn, "rb") as f:
                scn_env = UnityPy.load(f.read())
            go_objs: Dict[int, Tuple[Any, Dict[str, Any]]] = {}
            tf_by_go: Dict[int, Tuple[Any, Dict[str, Any]]] = {}
            cam_by_go: Dict[int, Dict[str, Any]] = {}
            mb_by_pid: Dict[int, Tuple[Any, Dict[str, Any]]] = {}
            rs_obj = None
            for o in scn_env.objects:
                t = o.type.name
                if t == "GameObject":
                    tr = o.read_typetree()
                    go_objs[o.path_id] = (o, tr)
                elif t in ("Transform", "RectTransform"):
                    tr = o.read_typetree()
                    gpid = int((tr.get("m_GameObject") or {}).get("m_PathID", 0))
                    if gpid:
                        tf_by_go[gpid] = (o, tr)
                elif t == "Camera":
                    tr = o.read_typetree()
                    gpid = int((tr.get("m_GameObject") or {}).get("m_PathID", 0))
                    if gpid:
                        cam_by_go[gpid] = tr
                elif t == "MonoBehaviour":
                    try:
                        mb_by_pid[o.path_id] = (o, o.read_typetree())
                    except Exception:
                        pass
                elif t == "RenderSettings":
                    rs_obj = (o, o.read_typetree())

            bg_cam_pid = next((pid for pid, (_, g) in go_objs.items() if g.get("m_Name") == "BgCamera"), None)
            quad_pid = next((pid for pid, (_, g) in go_objs.items() if g.get("m_Name") == "Quad"), None)
            if not bg_cam_pid or not quad_pid or bg_cam_pid not in tf_by_go or quad_pid not in tf_by_go:
                raise MediaUiError("Scene_SC_PVE 场景结构异常，未找到 BgCamera 或 Quad 节点")

            _, cam_tf = tf_by_go[bg_cam_pid]
            cam_pos = cam_tf.get("m_LocalPosition") or {"x": 0.0, "y": 3.05, "z": -12.74}
            cam_rot = cam_tf.get("m_LocalRotation") or {"x": 0.0469028, "y": 0.0, "z": 0.0, "w": 0.9988995}
            fov_deg = float((cam_by_go.get(bg_cam_pid) or {}).get("field of view", 30.0) or 30.0)
            fx, fy, fz = _quat_forward(cam_rot)
            dist = 20.0
            view_h = 2.0 * dist * math.tan(math.radians(fov_deg * 0.5)) * 1.01
            view_w = view_h * (16.0 / 9.0)

            o_quad_go, tr_quad_go = go_objs[quad_pid]
            tr_quad_go["m_IsActive"] = True
            o_quad_go.save_typetree(tr_quad_go)

            o_quad_tf, tr_quad_tf = tf_by_go[quad_pid]
            tr_quad_tf["m_LocalPosition"] = {
                "x": float(cam_pos.get("x", 0.0)) + dist * fx,
                "y": float(cam_pos.get("y", 0.0)) + dist * fy,
                "z": float(cam_pos.get("z", 0.0)) + dist * fz,
            }
            tr_quad_tf["m_LocalRotation"] = dict(cam_rot)
            tr_quad_tf["m_LocalScale"] = {"x": view_w, "y": view_h, "z": 1.0}
            o_quad_tf.save_typetree(tr_quad_tf)

            # Hide 3D arena pillars/floor (`Model`) and floating particles (`VFX`) so 2D wallpaper is 100% unobstructed
            for hide_name in ("Model", "VFX"):
                for gpid, (ogo, trg) in go_objs.items():
                    if trg.get("m_Name") == hide_name and trg.get("m_IsActive"):
                        trg["m_IsActive"] = False
                        ogo.save_typetree(trg)

            # Disable parallax/offset script on `Scenes` root so Quad stays pixel-locked to BgCamera
            for gpid, (_, trg) in go_objs.items():
                if trg.get("m_Name") == "Scenes":
                    for comp in trg.get("m_Component") or []:
                        cpid = int((comp.get("component") or {}).get("m_PathID", 0))
                        if cpid in mb_by_pid:
                            omb, trmb = mb_by_pid[cpid]
                            trmb["m_Enabled"] = 0
                            omb.save_typetree(trmb)

            # Turn off scene fog so custom artwork renders with 100% vivid original colors
            if rs_obj is not None:
                ors, trrs = rs_obj
                trrs["m_Fog"] = False
                ors.save_typetree(trrs)

            new_scn_bytes = bytes(scn_env.file.save(packer="lz4"))
            nfh_scn, nfc_scn, nfs_scn = _write_cache_bundle(pc, new_scn_bytes)
            patches.append((b_scn, nfh_scn, nfc_scn, nfs_scn))
            touched_bundles.append(BATTLE_SCENE_BUNDLE)
        else:
            # sky_3d mode: make sure scene & material bundles are clean official originals
            for b_obj, orig_rec in ((b_mat, orig_mat), (b_scn, orig_scn)):
                if b_obj.fhash != orig_rec["orig_fhash"]:
                    ofh, ofc, ofs = orig_rec["orig_fhash"], orig_rec["orig_fcrc"], int(orig_rec["orig_fsize"])
                    bak = ge.original_bundle_backup_path(data_root, DEF_PKG, ofh)
                    if os.path.isfile(bak):
                        bdir, dp_out, ip_out = ym.bundle_cache_paths(pc, ofh)
                        os.makedirs(bdir, exist_ok=True)
                        ge.atomic_copy_file(bak, dp_out)
                        ge.atomic_write_bytes(ip_out, ym.build_cache_info_bytes(ofc, ofs))
                    patches.append((b_obj, ofh, ofc, ofs))

        new_m_raw = ym.patch_manifest_bytes(raw_m, patches)
        ge.atomic_write_bytes(mp, new_m_raw)
        ge.atomic_write_bytes(hp, ym.compute_md5(new_m_raw).encode("ascii"))

        src_desc = label.strip() or "自定义对战背景图"
        cached_bg = _cache_media_source(data_root, "battle_scene_bg", image_bytes, ".png")
        mode_cn = "全屏2D壁纸" if mode == "wallpaper_2d" else f"3D擂台·{tex_name}"
        st["entries"] = [e for e in st["entries"] if e.get("id") != "battle_scene_bg"]
        st["entries"].append(
            {
                "id": "battle_scene_bg",
                "kind": "battle_scene_bg",
                "mode": mode,
                "fit_mode": fit_mode,
                "tex_name": tex_name,
                "label": f"实机对战擂台背景（{mode_cn}）",
                "source_desc": src_desc,
                "cache_path": cached_bg,
                "pkg": DEF_PKG,
                "bundle_name": BATTLE_ENV_TEX_BUNDLE,
                "bundle_names": touched_bundles,
                "orig_fhash": orig_tex["orig_fhash"],
                "new_fhash": nfh_tex,
                "updated_at": _now_str(),
            }
        )
        save_media_ui_state(data_root, st)
        log(f"[实机对战背景] 已写入 {mode_cn} <- {src_desc}（同步更新 {len(touched_bundles)} 个场景资源包，重启游戏生效）")
        return {
            "id": "battle_scene_bg",
            "mode": mode,
            "fit_mode": fit_mode,
            "tex_name": tex_name,
            "touched_bundles": touched_bundles,
            "source_desc": src_desc,
        }


# ---------------------------------------------------------------------------
# 3c. Lobby Main Background Studio (`game_spine_mainpanel` BG1/BG2/BG3 + MSS_BGM_1/2/3)
# ---------------------------------------------------------------------------
def _fit_lobby_bg_canvas(img_bytes: bytes, fit_mode: str = "pc_16_9") -> Image.Image:
    """Render user wallpaper onto exact 1724x798 lobby Spine canvas.
    - `pc_16_9` (recommended): Fits 16:9 image cleanly into center 1420x798 (0% crop on 16:9 PC!) and
      soft-fills outer 152px left/right margins with blurred stretched artwork so 21:9 screens also look seamless.
    - `cover`: Fills full 1724x798 edge-to-edge preserving aspect ratio.
    - `stretch`: Stretches directly to 1724x798.
    """
    from PIL import ImageFilter

    tw, th = 1724, 798
    im = Image.open(io.BytesIO(img_bytes)).convert("RGBA")
    if fit_mode == "stretch":
        out = im.resize((tw, th), Image.LANCZOS)
    elif fit_mode == "cover":
        out = _fit_bg_rgba(img_bytes, tw, th, mode="cover")
    else:
        bg_blur = _fit_bg_rgba(img_bytes, tw, th, mode="cover").filter(ImageFilter.GaussianBlur(radius=18))
        fg = _fit_bg_rgba(img_bytes, 1420, th, mode="cover")
        ox = (tw - fg.width) // 2
        bg_blur.paste(fg, (ox, 0))
        out = bg_blur
    r, g, b, _ = out.split()
    return Image.merge("RGBA", (r, g, b, Image.new("L", out.size, 255)))


def _patch_textasset_raw_bytes(obj: Any, new_payload: bytes) -> None:
    """Safely rewrite a UnityPy TextAsset's script bytes preserving header & 4-byte alignment."""
    raw = obj.get_raw_data()
    name_len = struct.unpack_from("<I", raw, 0)[0]
    name_end = 4 + name_len
    pad1 = (4 - (name_end % 4)) % 4
    script_off = name_end + pad1
    header = raw[:script_off]
    pad2 = (4 - (len(new_payload) % 4)) % 4
    out = header + struct.pack("<I", len(new_payload)) + new_payload + (b"\x00" * pad2)
    obj.set_raw_data(out)


def get_lobby_bgs_overview(game_root: str, data_root: str) -> Dict[str, Any]:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise MediaUiError("请先选择有效的游戏目录")
    _, _, _, _, pm = ym.load_package_manifest(norm, DEF_PKG)
    _, pc = ym.package_dirs(norm, DEF_PKG)
    st = load_media_ui_state(data_root)
    entries = st.get("entries") or []
    by_id = {str(e.get("id") or ""): e for e in entries}

    b_sp = pm.bundle_by_name.get(LOBBY_SPINE_BUNDLE)
    sp_cached = bool(b_sp and os.path.isfile(ym.bundle_cache_paths(pc, b_sp.fhash)[1]))
    slots_out: List[Dict[str, Any]] = []
    for sl in LOBBY_BG_SLOTS:
        eid = f"lobby_bg_{sl['id']}"
        e = by_id.get(eid)
        bgm_b = pm.bundle_by_name.get(sl["bgm_bundle"])
        bgm_cached = bool(bgm_b and os.path.isfile(ym.bundle_cache_paths(pc, bgm_b.fhash)[1]))
        bgm_mod = f"bgm_{sl['bgm_bundle']}" in by_id
        slots_out.append(
            {
                **sl,
                "cached": sp_cached,
                "bgm_cached": bgm_cached,
                "bgm_modified": bgm_mod,
                "bgm_mod_desc": (by_id.get(f"bgm_{sl['bgm_bundle']}") or {}).get("source_desc", ""),
                "modified": e is not None,
                "mode": (e or {}).get("mode", "official"),
                "source_slot": (e or {}).get("source_slot", ""),
                "source_desc": (e or {}).get("source_desc", ""),
                "updated_at": (e or {}).get("updated_at", ""),
            }
        )
    vid_entry = by_id.get("lobby_bg_video")
    b_mp = pm.bundle_by_name.get(LOBBY_UI_BUNDLE)
    mp_cached = bool(b_mp and os.path.isfile(ym.bundle_cache_paths(pc, b_mp.fhash)[1]))
    video_wallpaper = {
        "ready": mp_cached,
        "active": vid_entry is not None,
        "source_desc": (vid_entry or {}).get("source_desc", ""),
        "fit_mode": (vid_entry or {}).get("fit_mode", "cover"),
        "sync_bgm": bool((vid_entry or {}).get("sync_bgm", True)),
        "width": int((vid_entry or {}).get("width", 1920) or 1920),
        "height": int((vid_entry or {}).get("height", 1080) or 1080),
        "size_mb": round(float((vid_entry or {}).get("mp4_size", 0) or 0) / 1048576.0, 2),
        "updated_at": (vid_entry or {}).get("updated_at", ""),
    }
    return {"ready": sp_cached, "slots": slots_out, "video_wallpaper": video_wallpaper}


def _parse_mp4_dims(mp4_bytes: bytes) -> Tuple[int, int]:
    """Quickly scan MP4 tkhd boxes for video display width/height (fallback 1920x1080)."""
    best_w, best_h = 0, 0
    pos = 0
    n = len(mp4_bytes)
    while True:
        idx = mp4_bytes.find(b"tkhd", pos)
        if idx < 4 or idx + 84 >= n:
            break
        pos = idx + 4
        try:
            ver = mp4_bytes[idx + 4]
            off_w = idx + 4 + (88 if ver == 1 else 76)
            if off_w + 8 <= n:
                w16, h16 = struct.unpack_from(">II", mp4_bytes, off_w)
                w = w16 >> 16
                h = h16 >> 16
                if 160 <= w <= 7680 and 120 <= h <= 4320 and w * h > best_w * best_h:
                    best_w, best_h = w, h
        except Exception:
            pass
    if best_w and best_h:
        return best_w, best_h
    return 1920, 1080


def _ensure_serialized_type_from(dst_sf: Any, src_sf: Any, src_obj: Any) -> int:
    src_st = src_sf.types[src_obj.type_id]
    for idx, dt in enumerate(dst_sf.types):
        if dt.class_id == src_st.class_id and getattr(dt, "script_type_index", -1) == getattr(src_st, "script_type_index", -1):
            return idx
    dst_sf.types.append(src_st)
    return len(dst_sf.types) - 1


def _clone_object_into(dst_sf: Any, src_obj: Any, new_pid: int, type_idx: int) -> Any:
    raw = bytes(src_obj.get_raw_data())
    new_obj = copy.copy(src_obj)
    new_obj.assets_file = dst_sf
    new_obj.path_id = new_pid
    new_obj.type_id = type_idx
    new_obj.serialized_type = dst_sf.types[type_idx]
    new_obj.set_raw_data(raw)
    dst_sf.objects[new_pid] = new_obj
    return new_obj


def _find_mainpanel_root_rt(sf: Any) -> Tuple[int, Any]:
    """Locate MainPanel.prefab root GameObject & RectTransform inside game_ui_mainpanel."""
    ab_obj = next((o for o in sf.objects.values() if o.type.name == "AssetBundle"), None)
    root_go_pid = 0
    if ab_obj is not None:
        for k, v in ab_obj.read_typetree().get("m_Container", []):
            if str(k).lower() == "assets/game/ui/mainpanel/mainpanel.prefab":
                root_go_pid = int((v.get("asset") or {}).get("m_PathID", 0))
                break
    if not root_go_pid:
        for o in sf.objects.values():
            if o.type.name == "GameObject":
                tr = o.read_typetree()
                if tr.get("m_Name") == "MainPanel":
                    root_go_pid = int(o.path_id)
                    break
    if not root_go_pid or root_go_pid not in sf.objects:
        raise MediaUiError("未能定位 game_ui_mainpanel 中的 MainPanel.prefab 根节点")
    go_tr = sf.objects[root_go_pid].read_typetree()
    for c in go_tr.get("m_Component", []):
        cp = int((c.get("component") or {}).get("m_PathID", 0))
        if cp in sf.objects and sf.objects[cp].type.name == "RectTransform":
            return cp, sf.objects[cp]
    raise MediaUiError("MainPanel.prefab 缺少根 RectTransform 组件")


def _strip_lobby_video_from_env(env: Any) -> bool:
    """Surgically remove SeerSkinLobbyVideo objects, MainPanel child ref, PreloadTable entries & .resource."""
    sf = next((v for v in env.file.files.values() if hasattr(v, "objects")), None)
    if sf is None:
        return False
    vid_set = set(_LOBBY_VID_ALL_PIDS)
    had_any = any(pid in sf.objects for pid in vid_set)

    # 1. Remove RectTransform child reference from MainPanel
    try:
        _, mp_rt_obj = _find_mainpanel_root_rt(sf)
        tr_mp_rt = mp_rt_obj.read_typetree()
        old_ch = list(tr_mp_rt.get("m_Children") or [])
        new_ch = [c for c in old_ch if int(c.get("m_PathID", 0)) != _LOBBY_VID_PID_RECT]
        if len(new_ch) != len(old_ch):
            tr_mp_rt["m_Children"] = new_ch
            mp_rt_obj.save_typetree(tr_mp_rt)
            had_any = True
    except Exception:
        pass

    # 2. Remove PreloadTable entries and adjust container indices
    ab_obj = next((o for o in sf.objects.values() if o.type.name == "AssetBundle"), None)
    if ab_obj is not None:
        tr_ab = ab_obj.read_typetree()
        pt = list(tr_ab.get("m_PreloadTable") or [])
        remove_indices = [i for i, p in enumerate(pt) if int(p.get("m_PathID", 0)) in vid_set]
        if remove_indices:
            rem_set = set(remove_indices)
            new_pt = [p for i, p in enumerate(pt) if i not in rem_set]
            for ck, cv in tr_ab.get("m_Container") or []:
                idx0 = int(cv.get("preloadIndex", 0))
                sz0 = int(cv.get("preloadSize", 0))
                before_cnt = sum(1 for r in remove_indices if r < idx0)
                inside_cnt = sum(1 for r in remove_indices if idx0 <= r < idx0 + sz0)
                cv["preloadIndex"] = max(0, idx0 - before_cnt)
                cv["preloadSize"] = max(0, sz0 - inside_cnt)
            tr_ab["m_PreloadTable"] = new_pt
            ab_obj.save_typetree(tr_ab)
            had_any = True

    # 3. Delete injected objects & .resource stream
    for pid in vid_set:
        if pid in sf.objects:
            del sf.objects[pid]
    res_key = f"{sf.name}.resource"
    if res_key in env.file.files:
        del env.file.files[res_key]
        had_any = True
    return had_any


def extract_lobby_bg_video_mp4(game_root: str, data_root: Optional[str] = None) -> bytes:
    """Return currently active Lobby MP4 video bytes (from patched game_ui_mainpanel or cache)."""
    norm = ge.normalize_game_root(game_root)
    if norm:
        try:
            _, _, _, _, pm = ym.load_package_manifest(norm, DEF_PKG)
            _, pc = ym.package_dirs(norm, DEF_PKG)
            b = pm.bundle_by_name.get(LOBBY_UI_BUNDLE)
            if b:
                _, dp, _ = ym.bundle_cache_paths(pc, b.fhash)
                if os.path.isfile(dp):
                    with open(dp, "rb") as f:
                        env = UnityPy.load(f.read())
                    for k, v in env.file.files.items():
                        if k.endswith(".resource"):
                            raw = bytes(v.bytes) if hasattr(v, "bytes") else bytes(v.save())
                            if b"ftyp" in raw[:64]:
                                return raw
        except Exception:
            pass
    if data_root:
        st = load_media_ui_state(data_root)
        ent = next((e for e in (st.get("entries") or []) if e.get("id") == "lobby_bg_video"), None)
        cp = str((ent or {}).get("cache_path") or "")
        if cp and os.path.isfile(cp):
            with open(cp, "rb") as f:
                return f.read()
    raise MediaUiError("当前未设置主页 MP4 动态视频壁纸")


def replace_lobby_bg_video(
    game_root: str,
    data_root: str,
    mp4_path: str,
    *,
    fit_mode: str = "cover",
    sync_bgm: bool = True,
    label: str = "",
    log: LogFn = print,
) -> Dict[str, Any]:
    """Inject a full-screen looping MP4 VideoPlayer + RenderTexture + RawImage into `game_ui_mainpanel/MainPanel.prefab`.

    Architecture:
    - Clones Unity 2022.3 native `VideoPlayer`, `VideoClip`, `RenderTexture` SerializedTypes & template objects
      directly from the player's own `StartupPackage/startuppackage_startup` (100% self-contained, zero private assets).
    - Inserts `SeerSkinLobbyVideo` right behind `bgMask` / `groupPet` / all lobby HUD buttons (`m_Children[1]`) so
      signboard pets, clicks, and every lobby button float cleanly in front of the 1080p looping video.
    - Sets `m_AudioOutputMode = 0` (visual-only) to guarantee zero audio bleed when leaving lobby; when `sync_bgm=True`,
      extracts the MP4 audio track via native Windows Media Foundation and syncs `MSS_BGM_1/2/3` cleanly!
    - Coexists peacefully with custom lobby UI sprites inside `game_ui_mainpanel` and supports surgical restore & auto-reload.
    """
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        if not mp4_path or not os.path.isfile(mp4_path):
            raise MediaUiError(f"MP4 文件不存在: {mp4_path}")
        with open(mp4_path, "rb") as f:
            mp4_bytes = f.read()
        if b"ftyp" not in mp4_bytes[:64]:
            raise MediaUiError("所选文件不是有效的 MP4 视频（缺少 ftyp 头，请选用 H.264 编码的 .mp4）")

        fit_clean = fit_mode if fit_mode in ("cover", "contain", "stretch") else "cover"
        aspect_enum = {"cover": 4, "contain": 3, "stretch": 5}[fit_clean]  # FitOutside / FitInside / Stretch

        vid_w, vid_h = _parse_mp4_dims(mp4_bytes)
        fps, frame_cnt, _, _ = _parse_mp4_quick_stats(mp4_bytes)

        # 1. Load player's own StartupPackage/startuppackage_startup as native Unity VideoPlayer/VideoClip/RenderTexture template
        _, _, _, _, st_pm = ym.load_package_manifest(norm, STARTUP_PKG)
        _, st_pc = ym.package_dirs(norm, STARTUP_PKG)
        b_st = st_pm.bundle_by_name.get("startuppackage_startup")
        if not b_st:
            raise MediaUiError("未在 StartupPackage 中找到 startuppackage_startup 模板包")
        _, dp_st, _ = ym.bundle_cache_paths(st_pc, b_st.fhash)
        if not os.path.isfile(dp_st):
            # Fallback to StreamingAssets builtin bundle
            alt_st = os.path.join(norm, "Seer_Data", "StreamingAssets", "yoo", STARTUP_PKG, f"{b_st.fhash}.bundle")
            if os.path.isfile(alt_st):
                dp_st = alt_st
            else:
                dp_st = sfx._ensure_cached_bundle_path(norm, STARTUP_PKG, b_st.name)
        with open(dp_st, "rb") as f:
            env_st = UnityPy.load(f.read())
        sf_st = next((v for v in env_st.file.files.values() if hasattr(v, "objects")), None)
        if sf_st is None:
            raise MediaUiError("startuppackage_startup 结构异常")
        tmpl_vp = next((o for o in sf_st.objects.values() if o.type.name == "VideoPlayer"), None)
        tmpl_vc = next((o for o in sf_st.objects.values() if o.type.name == "VideoClip"), None)
        tmpl_rt = next((o for o in sf_st.objects.values() if o.type.name == "RenderTexture"), None)
        if not (tmpl_vp and tmpl_vc and tmpl_rt):
            raise MediaUiError("startuppackage_startup 中缺少 VideoPlayer/VideoClip/RenderTexture 模板对象")

        # 2. Load DefaultPackage/game_ui_mainpanel and preserve pristine backup
        _, mp, hp, raw_m, pm = ym.load_package_manifest(norm, DEF_PKG)
        _, pc = ym.package_dirs(norm, DEF_PKG)
        b_mp = pm.bundle_by_name.get(LOBBY_UI_BUNDLE)
        if not b_mp:
            raise MediaUiError(f"未找到大厅主界面资源包 {LOBBY_UI_BUNDLE}")
        _, dp_mp, _ = ym.bundle_cache_paths(pc, b_mp.fhash)
        if not os.path.isfile(dp_mp):
            dp_mp = sfx._ensure_cached_bundle_path(norm, DEF_PKG, LOBBY_UI_BUNDLE)

        st = load_media_ui_state(data_root)
        ge.preserve_original_bundle(data_root, DEF_PKG, b_mp.fhash, dp_mp)
        orig_rec = _record_orig_bundle(st, DEF_PKG, b_mp.name, b_mp.fhash, b_mp.fcrc, b_mp.fsize)

        with open(dp_mp, "rb") as f:
            env_mp = UnityPy.load(f.read())
        sf_mp = next((v for v in env_mp.file.files.values() if hasattr(v, "objects")), None)
        if sf_mp is None:
            raise MediaUiError("game_ui_mainpanel 结构异常")

        # Clean any previous injected Lobby video cleanly before re-injecting
        _strip_lobby_video_from_env(env_mp)

        mp_root_rt_pid, mp_root_rt_obj = _find_mainpanel_root_rt(sf_mp)

        # Find local GameObject, RectTransform, CanvasRenderer, and RawImage MonoBehaviour templates inside game_ui_mainpanel
        rawimg_script_pid = 0
        for o in sf_mp.objects.values():
            if o.type.name == "MonoScript":
                try:
                    if o.read_typetree().get("m_ClassName") == "RawImage":
                        rawimg_script_pid = int(o.path_id)
                        break
                except Exception:
                    pass
        tmpl_rawimg = None
        if rawimg_script_pid:
            for o in sf_mp.objects.values():
                if o.type.name == "MonoBehaviour":
                    try:
                        tr = o.read_typetree()
                        if int((tr.get("m_Script") or {}).get("m_PathID", 0)) == rawimg_script_pid and "m_Texture" in tr:
                            tmpl_rawimg = o
                            break
                    except Exception:
                        pass
        tmpl_go = next((o for o in sf_mp.objects.values() if o.type.name == "GameObject"), None)
        tmpl_rect = mp_root_rt_obj
        tmpl_cr = next((o for o in sf_mp.objects.values() if o.type.name == "CanvasRenderer"), None)
        if not (tmpl_go and tmpl_rect and tmpl_cr and tmpl_rawimg):
            raise MediaUiError("game_ui_mainpanel 缺少必要的 UI 模板组件 (GameObject/RectTransform/CanvasRenderer/RawImage)")

        t_vp = _ensure_serialized_type_from(sf_mp, sf_st, tmpl_vp)
        t_vc = _ensure_serialized_type_from(sf_mp, sf_st, tmpl_vc)
        t_rt = _ensure_serialized_type_from(sf_mp, sf_st, tmpl_rt)

        obj_go = _clone_object_into(sf_mp, tmpl_go, _LOBBY_VID_PID_GO, tmpl_go.type_id)
        obj_rect = _clone_object_into(sf_mp, tmpl_rect, _LOBBY_VID_PID_RECT, tmpl_rect.type_id)
        obj_cr = _clone_object_into(sf_mp, tmpl_cr, _LOBBY_VID_PID_CR, tmpl_cr.type_id)
        obj_ri = _clone_object_into(sf_mp, tmpl_rawimg, _LOBBY_VID_PID_RAWIMG, tmpl_rawimg.type_id)
        obj_vp = _clone_object_into(sf_mp, tmpl_vp, _LOBBY_VID_PID_VP, t_vp)
        obj_rt = _clone_object_into(sf_mp, tmpl_rt, _LOBBY_VID_PID_RT, t_rt)
        obj_vc = _clone_object_into(sf_mp, tmpl_vc, _LOBBY_VID_PID_VC, t_vc)

        # Configure GameObject
        tr_go = obj_go.read_typetree()
        tr_go["m_Name"] = "SeerSkinLobbyVideo"
        tr_go["m_Layer"] = 5
        tr_go["m_IsActive"] = True
        tr_go["m_Component"] = [
            {"component": {"m_FileID": 0, "m_PathID": _LOBBY_VID_PID_RECT}},
            {"component": {"m_FileID": 0, "m_PathID": _LOBBY_VID_PID_CR}},
            {"component": {"m_FileID": 0, "m_PathID": _LOBBY_VID_PID_RAWIMG}},
            {"component": {"m_FileID": 0, "m_PathID": _LOBBY_VID_PID_VP}},
        ]
        obj_go.save_typetree(tr_go)

        # Configure full-screen stretch RectTransform
        tr_rect = obj_rect.read_typetree()
        tr_rect["m_GameObject"] = {"m_FileID": 0, "m_PathID": _LOBBY_VID_PID_GO}
        tr_rect["m_Father"] = {"m_FileID": 0, "m_PathID": mp_root_rt_pid}
        tr_rect["m_Children"] = []
        tr_rect["m_LocalRotation"] = {"x": 0.0, "y": 0.0, "z": 0.0, "w": 1.0}
        tr_rect["m_LocalPosition"] = {"x": 0.0, "y": 0.0, "z": 0.0}
        tr_rect["m_LocalScale"] = {"x": 1.0, "y": 1.0, "z": 1.0}
        tr_rect["m_AnchorMin"] = {"x": 0.0, "y": 0.0}
        tr_rect["m_AnchorMax"] = {"x": 1.0, "y": 1.0}
        tr_rect["m_AnchoredPosition"] = {"x": 0.0, "y": 0.0}
        tr_rect["m_SizeDelta"] = {"x": 0.0, "y": 0.0}
        tr_rect["m_Pivot"] = {"x": 0.5, "y": 0.5}
        obj_rect.save_typetree(tr_rect)

        # Configure CanvasRenderer
        tr_cr = obj_cr.read_typetree()
        tr_cr["m_GameObject"] = {"m_FileID": 0, "m_PathID": _LOBBY_VID_PID_GO}
        tr_cr["m_CullTransparentMesh"] = True
        obj_cr.save_typetree(tr_cr)

        # Configure RawImage (pure unlit default UI material, raycast off so clicks pass through!)
        tr_ri = obj_ri.read_typetree()
        tr_ri["m_GameObject"] = {"m_FileID": 0, "m_PathID": _LOBBY_VID_PID_GO}
        tr_ri["m_Enabled"] = 1
        tr_ri["m_Material"] = {"m_FileID": 0, "m_PathID": 0}
        tr_ri["m_Color"] = {"r": 1.0, "g": 1.0, "b": 1.0, "a": 1.0}
        tr_ri["m_RaycastTarget"] = 0
        tr_ri["m_Maskable"] = 1
        tr_ri["m_Texture"] = {"m_FileID": 0, "m_PathID": _LOBBY_VID_PID_RT}
        tr_ri["m_UVRect"] = {"x": 0.0, "y": 0.0, "width": 1.0, "height": 1.0}
        obj_ri.save_typetree(tr_ri)

        # Configure 1920x1080 RenderTexture
        tr_rt = obj_rt.read_typetree()
        tr_rt["m_Name"] = "SeerSkinLobbyVideoRT"
        tr_rt["m_Width"] = 1920
        tr_rt["m_Height"] = 1080
        obj_rt.save_typetree(tr_rt)

        # Attach MP4 stream and configure VideoClip
        cab_key = sf_mp.name
        res_key = f"{cab_key}.resource"
        env_mp.file.files[res_key] = _ResourceBlob(mp4_bytes, flags=0)

        tr_vc = obj_vc.read_typetree()
        tr_vc["m_Name"] = "SeerSkinLobbyVideoClip"
        tr_vc["m_OriginalPath"] = "Assets/Game/Videos/SeerSkinLobbyVideo.mp4"
        tr_vc["m_ProxyWidth"] = int(vid_w)
        tr_vc["m_ProxyHeight"] = int(vid_h)
        tr_vc["Width"] = int(vid_w)
        tr_vc["Height"] = int(vid_h)
        tr_vc["m_FrameRate"] = float(fps)
        tr_vc["m_FrameCount"] = int(frame_cnt)
        tr_vc["m_AudioChannelCount"] = []
        tr_vc["m_AudioSampleRate"] = []
        tr_vc["m_ExternalResources"] = {
            "m_Source": f"archive:/{cab_key}/{res_key}",
            "m_Offset": 0,
            "m_Size": len(mp4_bytes),
        }
        obj_vc.save_typetree(tr_vc)

        # Configure VideoPlayer (visual-only loop on RenderTexture; audio synced cleanly via MSS_BGM)
        tr_vp = obj_vp.read_typetree()
        tr_vp["m_GameObject"] = {"m_FileID": 0, "m_PathID": _LOBBY_VID_PID_GO}
        tr_vp["m_Enabled"] = 1
        tr_vp["m_VideoClip"] = {"m_FileID": 0, "m_PathID": _LOBBY_VID_PID_VC}
        tr_vp["m_TargetTexture"] = {"m_FileID": 0, "m_PathID": _LOBBY_VID_PID_RT}
        tr_vp["m_RenderMode"] = 2
        tr_vp["m_AspectRatio"] = aspect_enum
        tr_vp["m_DataSource"] = 0
        tr_vp["m_AudioOutputMode"] = 0
        tr_vp["m_TargetAudioSources"] = []
        tr_vp["m_DirectAudioVolumes"] = []
        tr_vp["m_EnabledAudioTracks"] = []
        tr_vp["m_DirectAudioMutes"] = []
        tr_vp["m_ControlledAudioTrackCount"] = 0
        tr_vp["m_PlayOnAwake"] = True
        tr_vp["m_Looping"] = True
        tr_vp["m_WaitForFirstFrame"] = True
        tr_vp["m_VideoShaders"] = []
        obj_vp.save_typetree(tr_vp)

        # Mount SeerSkinLobbyVideo at MainPanel.m_Children[1] (above aniBG, below bgMask / groupPet / HUD buttons)
        tr_mp_rt = mp_root_rt_obj.read_typetree()
        ch_list = list(tr_mp_rt.get("m_Children") or [])
        insert_idx = 1 if len(ch_list) >= 1 else 0
        ch_list.insert(insert_idx, {"m_FileID": 0, "m_PathID": _LOBBY_VID_PID_RECT})
        tr_mp_rt["m_Children"] = ch_list
        mp_root_rt_obj.save_typetree(tr_mp_rt)

        # Register injected objects in AssetBundle PreloadTable for mainpanel.prefab
        ab_obj = next((o for o in sf_mp.objects.values() if o.type.name == "AssetBundle"), None)
        if ab_obj is not None:
            tr_ab = ab_obj.read_typetree()
            pt = list(tr_ab.get("m_PreloadTable") or [])
            insert_at = None
            for ck, cv in tr_ab.get("m_Container") or []:
                if str(ck).lower() == "assets/game/ui/mainpanel/mainpanel.prefab":
                    insert_at = int(cv.get("preloadIndex", 0)) + int(cv.get("preloadSize", 0))
                    cv["preloadSize"] = int(cv.get("preloadSize", 0)) + len(_LOBBY_VID_ALL_PIDS)
                    break
            if insert_at is not None:
                for ck, cv in tr_ab.get("m_Container") or []:
                    if str(ck).lower() != "assets/game/ui/mainpanel/mainpanel.prefab" and int(cv.get("preloadIndex", 0)) >= insert_at:
                        cv["preloadIndex"] = int(cv.get("preloadIndex", 0)) + len(_LOBBY_VID_ALL_PIDS)
                for k_i, pid in enumerate(_LOBBY_VID_ALL_PIDS):
                    pt.insert(insert_at + k_i, {"m_FileID": 0, "m_PathID": pid})
                tr_ab["m_PreloadTable"] = pt
                ab_obj.save_typetree(tr_ab)

        new_bytes = bytes(env_mp.file.save(packer="lz4"))
        nfh, nfc, nfs = _write_cache_bundle(pc, new_bytes)
        new_m_raw = ym.patch_manifest_bytes(raw_m, [(b_mp, nfh, nfc, nfs)])
        ge.atomic_write_bytes(mp, new_m_raw)
        ge.atomic_write_bytes(hp, ym.compute_md5(new_m_raw).encode("ascii"))

        eid = "lobby_bg_video"
        cached_vid = _cache_media_source(data_root, eid, mp4_bytes, ".mp4")
        src_desc = label.strip() or os.path.basename(mp4_path)
        st["entries"] = [e for e in st["entries"] if e.get("id") != eid]
        st["entries"].append(
            {
                "id": eid,
                "kind": "lobby_bg_video",
                "fit_mode": fit_clean,
                "sync_bgm": bool(sync_bgm),
                "width": int(vid_w),
                "height": int(vid_h),
                "mp4_size": len(mp4_bytes),
                "label": "主页全屏动态 MP4 视频壁纸",
                "source_desc": src_desc,
                "cache_path": cached_vid,
                "pkg": DEF_PKG,
                "bundle_name": LOBBY_UI_BUNDLE,
                "orig_fhash": orig_rec["orig_fhash"],
                "new_fhash": nfh,
                "updated_at": _now_str(),
            }
        )
        for e in st["entries"]:
            if e.get("pkg") == DEF_PKG and e.get("bundle_name") == LOBBY_UI_BUNDLE:
                e["new_fhash"] = nfh
        save_media_ui_state(data_root, st)
        log(f"[主页视频壁纸] 已注入全屏循环 MP4 <- {src_desc} ({vid_w}×{vid_h}, {nfs:,} B)")

        # Optionally extract MP4 audio track and sync all 3 lobby BGM slots (MSS_BGM_1/2/3)
        synced_bgms: List[str] = []
        bgm_note = ""
        if sync_bgm:
            try:
                bgm_targets = [sl["bgm_bundle"] for sl in LOBBY_BG_SLOTS]
                bgm_res = replace_bgm_audio(norm, data_root, bgm_targets, mp4_path, log=log)
                synced_bgms = list(bgm_res.get("applied") or [])
                if synced_bgms:
                    log(f"[主页视频壁纸] 已自动提取视频原声并同步替换 {len(synced_bgms)} 首大厅主页 BGM（离开大厅自动切回游戏原声，绝不串音）")
            except Exception as exc:
                bgm_note = f"（该视频无音轨或解码跳过：{exc}，画面已正常生效）"
                log(f"[主页视频壁纸] 原声同步跳过：{exc}")

        return {
            "id": eid,
            "source_desc": src_desc,
            "width": vid_w,
            "height": vid_h,
            "fit_mode": fit_clean,
            "synced_bgm_count": len(synced_bgms),
            "bgm_note": bgm_note,
            "new_fhash": nfh,
        }


def extract_lobby_bg_preview_png(
    game_root: str, slot_id: str, *, data_root: Optional[str] = None
) -> bytes:
    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise MediaUiError("游戏目录无效")
    sl = next((x for x in LOBBY_BG_SLOTS if x["id"] == slot_id), None)
    if not sl:
        raise MediaUiError(f"未知主页背景槽位: {slot_id}")

    _, _, _, _, pm = ym.load_package_manifest(norm, DEF_PKG)
    _, pc = ym.package_dirs(norm, DEF_PKG)

    mod_entry = None
    if data_root:
        st = load_media_ui_state(data_root)
        mod_entry = next((e for e in (st.get("entries") or []) if e.get("id") == f"lobby_bg_{slot_id}"), None)

    if mod_entry and mod_entry.get("mode") == "custom_image":
        b_sp = pm.bundle_by_name.get(LOBBY_SPINE_BUNDLE)
        if b_sp:
            _, dp, _ = ym.bundle_cache_paths(pc, b_sp.fhash)
            if os.path.isfile(dp):
                return uap.extract_sprite_or_texture_png_cached(
                    dp, b_sp.fhash, sl["prefix"], data_root=data_root, bundle_tag=f"{DEF_PKG}:{LOBBY_SPINE_BUNDLE}", allow_bulk=False
                )

    thumb_item = sl["thumb_item"]
    if mod_entry and mod_entry.get("mode") == "official_swap" and mod_entry.get("source_slot"):
        src_sl = next((x for x in LOBBY_BG_SLOTS if x["id"] == mod_entry["source_slot"]), None)
        if src_sl:
            thumb_item = src_sl["thumb_item"]

    b_th = pm.bundle_by_name.get(LOBBY_THUMB_BUNDLE)
    if not b_th:
        raise MediaUiError(f"未找到主页缩略图包 {LOBBY_THUMB_BUNDLE}")
    _, dp_th, _ = ym.bundle_cache_paths(pc, b_th.fhash)
    if not os.path.isfile(dp_th):
        dp_th = sfx._ensure_cached_bundle_path(norm, DEF_PKG, LOBBY_THUMB_BUNDLE)
    return uap.extract_sprite_or_texture_png_cached(
        dp_th, b_th.fhash, thumb_item, data_root=data_root, bundle_tag=f"{DEF_PKG}:{LOBBY_THUMB_BUNDLE}", allow_bulk=True
    )


def _restore_single_lobby_bg_slot_in_env(cur_env: Any, orig_env: Any, prefix: str) -> None:
    """Surgically copy original BG{n} objects & AssetBundle container entries from `orig_env` into `cur_env`."""
    low_skel = f"assets/game/spine/mainpanel/{prefix.lower()}_skeletondata.asset"
    low_atlas = f"assets/game/spine/mainpanel/{prefix.lower()}_atlas.asset"

    orig_container: Dict[str, Any] = {}
    orig_objs: Dict[Tuple[str, str], Any] = {}
    for o in orig_env.objects:
        if o.type.name == "AssetBundle":
            for k, v in o.read_typetree().get("m_Container", []):
                if k in (low_skel, low_atlas):
                    orig_container[k] = v
        elif o.type.name in ("TextAsset", "Texture2D", "MonoBehaviour"):
            try:
                nm = str(getattr(o.read(), "m_Name", "") or "")
            except Exception:
                try:
                    nm = str(o.read_typetree().get("m_Name") or "")
                except Exception:
                    nm = ""
            if nm in (prefix, f"{prefix}.atlas", f"{prefix}_SkeletonData", f"{prefix}_Atlas"):
                orig_objs[(o.type.name, nm)] = o

    for o in cur_env.objects:
        if o.type.name == "AssetBundle" and orig_container:
            tr = o.read_typetree()
            new_c = []
            for k, v in tr.get("m_Container", []):
                new_c.append((k, orig_container[k]) if k in orig_container else (k, v))
            tr["m_Container"] = new_c
            o.save_typetree(tr)
        elif o.type.name in ("TextAsset", "Texture2D", "MonoBehaviour"):
            try:
                nm = str(getattr(o.read(), "m_Name", "") or "")
            except Exception:
                try:
                    nm = str(o.read_typetree().get("m_Name") or "")
                except Exception:
                    nm = ""
            orig_o = orig_objs.get((o.type.name, nm))
            if orig_o is not None:
                o.set_raw_data(orig_o.get_raw_data())


def replace_lobby_bg_custom(
    game_root: str,
    data_root: str,
    slot_id: str,
    image_bytes: bytes,
    *,
    fit_mode: str = "pc_16_9",
    label: str = "",
    log: LogFn = print,
) -> Dict[str, Any]:
    """Replace one of the 3 lobby Spine backgrounds (BG1/BG2/BG3) with a crisp custom 1724x798 image."""
    import json as _json

    with _LOCK:
        norm = _ensure_game_writable(game_root)
        sl = next((x for x in LOBBY_BG_SLOTS if x["id"] == slot_id), None)
        if not sl:
            raise MediaUiError(f"未知主页背景槽位: {slot_id}")
        prefix = sl["prefix"]

        _, mp, hp, raw_m, pm = ym.load_package_manifest(norm, DEF_PKG)
        _, pc = ym.package_dirs(norm, DEF_PKG)
        b = pm.bundle_by_name.get(LOBBY_SPINE_BUNDLE)
        if not b:
            raise MediaUiError(f"未找到大厅主页背景包 {LOBBY_SPINE_BUNDLE}")
        _, dp, _ = ym.bundle_cache_paths(pc, b.fhash)
        if not os.path.isfile(dp):
            dp = sfx._ensure_cached_bundle_path(norm, DEF_PKG, LOBBY_SPINE_BUNDLE)

        st = load_media_ui_state(data_root)
        ge.preserve_original_bundle(data_root, DEF_PKG, b.fhash, dp)
        orig_rec = _record_orig_bundle(st, DEF_PKG, b.name, b.fhash, b.fcrc, b.fsize)
        bak = ge.original_bundle_backup_path(data_root, DEF_PKG, orig_rec["orig_fhash"])

        with open(dp, "rb") as f:
            env = UnityPy.load(f.read())
        if os.path.isfile(bak):
            with open(bak, "rb") as f:
                orig_env = UnityPy.load(f.read())
            _restore_single_lobby_bg_slot_in_env(env, orig_env, prefix)

        new_im = _fit_lobby_bg_canvas(image_bytes, fit_mode=fit_mode)
        atlas_txt = (
            f"\n{prefix}.png\n"
            f"size:1724,798\n"
            f"filter:Linear,Linear\n"
            f"pma:true\n"
            f"bg\n"
            f"bounds:0,0,1724,798\n"
            f"offsets:0,0,1724,798\n"
        ).encode("utf-8")
        skel_json = _json.dumps(
            {
                "skeleton": {
                    "hash": f"seerskin_{slot_id}",
                    "spine": "4.0.64",
                    "x": -862,
                    "y": -399,
                    "width": 1724,
                    "height": 798,
                },
                "bones": [{"name": "root"}],
                "slots": [{"name": "bg", "bone": "root", "attachment": "bg"}],
                "skins": [
                    {
                        "name": "default",
                        "attachments": {
                            "bg": {
                                "bg": {
                                    "width": 1724,
                                    "height": 798,
                                }
                            }
                        },
                    }
                ],
                "animations": {"animation": {}},
            },
            ensure_ascii=False,
        ).encode("utf-8")

        got_tex = got_atlas = got_skel = False
        for o in env.objects:
            if o.type.name == "Texture2D":
                d = o.read()
                if str(d.m_Name or "") == prefix:
                    d.set_image(new_im, target_format=TextureFormat.RGBA32)
                    if hasattr(d, "m_TextureSettings") and d.m_TextureSettings is not None:
                        d.m_TextureSettings.m_WrapU = 1
                        d.m_TextureSettings.m_WrapV = 1
                        d.m_TextureSettings.m_FilterMode = 1
                    d.save()
                    got_tex = True
            elif o.type.name == "TextAsset":
                d = o.read()
                nm = str(d.m_Name or "")
                if nm == f"{prefix}.atlas":
                    _patch_textasset_raw_bytes(o, atlas_txt)
                    got_atlas = True
                elif nm == prefix:
                    _patch_textasset_raw_bytes(o, skel_json)
                    got_skel = True

        if not (got_tex and got_atlas and got_skel):
            raise MediaUiError(f"未能完整定位 {prefix} 的 Spine 资产 ({got_tex}/{got_atlas}/{got_skel})")

        new_bytes = bytes(env.file.save(packer="lz4"))
        nfh, nfc, nfs = _write_cache_bundle(pc, new_bytes)
        new_m_raw = ym.patch_manifest_bytes(raw_m, [(b, nfh, nfc, nfs)])
        ge.atomic_write_bytes(mp, new_m_raw)
        ge.atomic_write_bytes(hp, ym.compute_md5(new_m_raw).encode("ascii"))

        eid = f"lobby_bg_{slot_id}"
        cached_lbg = _cache_media_source(data_root, eid, image_bytes, ".png")
        src_desc = label.strip() or "自定义主页壁纸"
        st["entries"] = [e for e in st["entries"] if e.get("id") != eid]
        st["entries"].append(
            {
                "id": eid,
                "kind": "lobby_bg",
                "slot_id": slot_id,
                "prefix": prefix,
                "mode": "custom_image",
                "fit_mode": fit_mode,
                "label": f"主页背景 · {sl['name']}",
                "source_desc": src_desc,
                "cache_path": cached_lbg,
                "pkg": DEF_PKG,
                "bundle_name": LOBBY_SPINE_BUNDLE,
                "orig_fhash": orig_rec["orig_fhash"],
                "new_fhash": nfh,
                "updated_at": _now_str(),
            }
        )
        for e in st["entries"]:
            if e.get("pkg") == DEF_PKG and e.get("bundle_name") == LOBBY_SPINE_BUNDLE:
                e["new_fhash"] = nfh
        save_media_ui_state(data_root, st)
        log(f"[主页背景] 已将「{sl['name']}」替换为自定义高清壁纸 <- {src_desc} ({nfs:,} B)")
        return {"id": eid, "slot_id": slot_id, "mode": "custom_image", "source_desc": src_desc}


def swap_lobby_bg_official(
    game_root: str,
    data_root: str,
    target_slot_id: str,
    source_slot_id: str,
    *,
    sync_bgm: bool = True,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Swap one lobby Spine background (e.g. free Default BG1) to another official animated background (BG2/BG3)
    and optionally sync its dedicated BGM (`MSS_BGM_2` / `MSS_BGM_3`)."""
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        t_sl = next((x for x in LOBBY_BG_SLOTS if x["id"] == target_slot_id), None)
        s_sl = next((x for x in LOBBY_BG_SLOTS if x["id"] == source_slot_id), None)
        if not t_sl or not s_sl:
            raise MediaUiError("请选择有效的主页背景槽位")
        if t_sl["id"] == s_sl["id"]:
            raise MediaUiError("目标与源主页背景相同，无需互换")

        _, mp, hp, raw_m, pm = ym.load_package_manifest(norm, DEF_PKG)
        _, pc = ym.package_dirs(norm, DEF_PKG)
        b = pm.bundle_by_name.get(LOBBY_SPINE_BUNDLE)
        if not b:
            raise MediaUiError(f"未找到大厅主页背景包 {LOBBY_SPINE_BUNDLE}")
        _, dp, _ = ym.bundle_cache_paths(pc, b.fhash)
        if not os.path.isfile(dp):
            dp = sfx._ensure_cached_bundle_path(norm, DEF_PKG, LOBBY_SPINE_BUNDLE)

        st = load_media_ui_state(data_root)
        ge.preserve_original_bundle(data_root, DEF_PKG, b.fhash, dp)
        orig_rec = _record_orig_bundle(st, DEF_PKG, b.name, b.fhash, b.fcrc, b.fsize)
        bak = ge.original_bundle_backup_path(data_root, DEF_PKG, orig_rec["orig_fhash"])

        with open(dp, "rb") as f:
            env = UnityPy.load(f.read())

        src_skel_key = f"assets/game/spine/mainpanel/{s_sl['prefix'].lower()}_skeletondata.asset"
        tgt_skel_key = f"assets/game/spine/mainpanel/{t_sl['prefix'].lower()}_skeletondata.asset"
        src_container_val = None
        src_skel_json = None
        src_atlas_assets = None
        ref_env = UnityPy.load(open(bak, "rb").read()) if os.path.isfile(bak) else env
        for o in ref_env.objects:
            if o.type.name == "AssetBundle":
                for k, v in o.read_typetree().get("m_Container", []):
                    if k == src_skel_key:
                        src_container_val = v
            elif o.type.name == "MonoBehaviour":
                try:
                    tr = o.read_typetree()
                    if tr.get("m_Name") == f"{s_sl['prefix']}_SkeletonData":
                        src_skel_json = tr.get("skeletonJSON")
                        src_atlas_assets = tr.get("atlasAssets")
                except Exception:
                    pass
        if not src_container_val or not src_skel_json:
            raise MediaUiError(f"未在 {LOBBY_SPINE_BUNDLE} 中找到源动态背景 {s_sl['prefix']}")

        for o in env.objects:
            if o.type.name == "AssetBundle":
                tr = o.read_typetree()
                tr["m_Container"] = [
                    (k, src_container_val) if k == tgt_skel_key else (k, v)
                    for k, v in tr.get("m_Container", [])
                ]
                o.save_typetree(tr)
            elif o.type.name == "MonoBehaviour":
                try:
                    tr = o.read_typetree()
                    if tr.get("m_Name") == f"{t_sl['prefix']}_SkeletonData":
                        tr["skeletonJSON"] = src_skel_json
                        tr["atlasAssets"] = src_atlas_assets
                        o.save_typetree(tr)
                except Exception:
                    pass

        patches: List[Tuple[ym.BundleRecord, str, str, int]] = []
        new_sp_bytes = bytes(env.file.save(packer="lz4"))
        nfh, nfc, nfs = _write_cache_bundle(pc, new_sp_bytes)
        patches.append((b, nfh, nfc, nfs))

        bgm_synced = False
        if sync_bgm:
            bt_bgm = pm.bundle_by_name.get(t_sl["bgm_bundle"])
            bs_bgm = pm.bundle_by_name.get(s_sl["bgm_bundle"])
            if bt_bgm and bs_bgm:
                _, dp_t, _ = ym.bundle_cache_paths(pc, bt_bgm.fhash)
                _, dp_s, _ = ym.bundle_cache_paths(pc, bs_bgm.fhash)
                if not os.path.isfile(dp_t):
                    dp_t = sfx._ensure_cached_bundle_path(norm, DEF_PKG, bt_bgm.name)
                if not os.path.isfile(dp_s):
                    dp_s = sfx._ensure_cached_bundle_path(norm, DEF_PKG, bs_bgm.name)
                ge.preserve_original_bundle(data_root, DEF_PKG, bt_bgm.fhash, dp_t)
                orig_t_bgm = _record_orig_bundle(st, DEF_PKG, bt_bgm.name, bt_bgm.fhash, bt_bgm.fcrc, bt_bgm.fsize)
                s_env = UnityPy.load(open(dp_s, "rb").read())
                t_env = UnityPy.load(open(dp_t, "rb").read())
                s_res_bytes = None
                s_ac_meta = None
                for k, v in s_env.file.files.items():
                    if k.endswith(".resource"):
                        s_res_bytes = bytes(v.bytes) if hasattr(v, "bytes") else bytes(v.save())
                        break
                for o in s_env.objects:
                    if o.type.name == "AudioClip":
                        s_ac_meta = o.read_typetree()
                        break
                if s_res_bytes and s_ac_meta:
                    t_res_key = next((k for k in t_env.file.files.keys() if k.endswith(".resource")), None)
                    t_cab_key = next(k for k, v in t_env.file.files.items() if hasattr(v, "objects"))
                    if not t_res_key:
                        t_res_key = f"{t_cab_key}.resource"
                    t_env.file.files[t_res_key] = _ResourceBlob(s_res_bytes, flags=0)
                    for o in t_env.objects:
                        if o.type.name == "AudioClip":
                            tr = o.read_typetree()
                            for fld in ("m_CompressionFormat", "m_Channels", "m_Frequency", "m_BitsPerSample", "m_Length", "m_LoadType"):
                                if fld in s_ac_meta:
                                    tr[fld] = s_ac_meta[fld]
                            tr["m_Resource"] = {
                                "m_Source": f"archive:/{t_cab_key}/{t_res_key}",
                                "m_Offset": 0,
                                "m_Size": len(s_res_bytes),
                            }
                            o.save_typetree(tr)
                            break
                    new_bgm_bytes = bytes(t_env.file.save(packer="lz4"))
                    nfh_b, nfc_b, nfs_b = _write_cache_bundle(pc, new_bgm_bytes)
                    patches.append((bt_bgm, nfh_b, nfc_b, nfs_b))
                    bgm_eid = f"bgm_{bt_bgm.name}"
                    st["entries"] = [e for e in st["entries"] if e.get("id") != bgm_eid]
                    st["entries"].append(
                        {
                            "id": bgm_eid,
                            "kind": "game_bgm",
                            "label": t_sl["bgm_title"],
                            "source_desc": f"同步自 {s_sl['name']} 专属 BGM",
                            "source_bgm_bundle": bs_bgm.name,
                            "pkg": DEF_PKG,
                            "bundle_name": bt_bgm.name,
                            "orig_fhash": orig_t_bgm["orig_fhash"],
                            "new_fhash": nfh_b,
                            "updated_at": _now_str(),
                        }
                    )
                    bgm_synced = True

        new_m_raw = ym.patch_manifest_bytes(raw_m, patches)
        ge.atomic_write_bytes(mp, new_m_raw)
        ge.atomic_write_bytes(hp, ym.compute_md5(new_m_raw).encode("ascii"))

        eid = f"lobby_bg_{target_slot_id}"
        st["entries"] = [e for e in st["entries"] if e.get("id") != eid]
        st["entries"].append(
            {
                "id": eid,
                "kind": "lobby_bg",
                "slot_id": target_slot_id,
                "prefix": t_sl["prefix"],
                "mode": "official_swap",
                "source_slot": source_slot_id,
                "label": f"主页背景 · {t_sl['name']}",
                "source_desc": f"动态换用「{s_sl['name']}」" + (" + 专属BGM" if bgm_synced else ""),
                "pkg": DEF_PKG,
                "bundle_name": LOBBY_SPINE_BUNDLE,
                "orig_fhash": orig_rec["orig_fhash"],
                "new_fhash": nfh,
                "updated_at": _now_str(),
            }
        )
        for e in st["entries"]:
            if e.get("pkg") == DEF_PKG and e.get("bundle_name") == LOBBY_SPINE_BUNDLE:
                e["new_fhash"] = nfh
        save_media_ui_state(data_root, st)
        log(f"[主页背景] 已将「{t_sl['name']}」动态切换为「{s_sl['name']}」" + ("（并同步专属 BGM）" if bgm_synced else ""))
        return {"id": eid, "target_slot": target_slot_id, "source_slot": source_slot_id, "bgm_synced": bgm_synced}


# ---------------------------------------------------------------------------
# 4. Surgical Single-Entry & Byte-Exact Full Restore
# ---------------------------------------------------------------------------
def restore_media_ui_entry(
    game_root: str,
    data_root: str,
    entry_id: Optional[str] = None,
    *,
    preserve_battle_audio: bool = True,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Restore a single media/BGM/UI entry (surgically on shared bundles) or ALL entries byte-exact."""
    with _LOCK:
        norm = _ensure_game_writable(game_root)
        st = load_media_ui_state(data_root)
        entries = list(st.get("entries") or [])
        orig_map = st.get("orig_bundles") or {}
        if entry_id is None:
            targets = list(entries)
            keep: List[Dict[str, Any]] = []
        else:
            targets = [e for e in entries if e.get("id") == entry_id]
            keep = [e for e in entries if e.get("id") != entry_id]

        # Recover orphaned battle_scene_bg backups (e.g. if an earlier write updated bundles before saving state)
        if (entry_id in (None, "battle_scene_bg")) and not any(e.get("id") == "battle_scene_bg" for e in targets):
            scene_bns = (BATTLE_SCENE_BUNDLE, BATTLE_ENV_MAT_BUNDLE, BATTLE_ENV_TEX_BUNDLE)
            if not any(f"{DEF_PKG}:{bn}" in orig_map for bn in scene_bns):
                try:
                    _, _, _, _, pm_def = ym.load_package_manifest(norm, DEF_PKG)
                    recovered = _recover_orphan_battle_scene_origs(data_root, pm_def)
                    if recovered:
                        orig_map.update(recovered)
                except Exception:
                    pass
            orphan_bns = [bn for bn in scene_bns if f"{DEF_PKG}:{bn}" in orig_map]
            if orphan_bns:
                targets.append(
                    {
                        "id": "battle_scene_bg",
                        "kind": "battle_scene_bg",
                        "pkg": DEF_PKG,
                        "bundle_name": BATTLE_SCENE_BUNDLE,
                        "bundle_names": orphan_bns,
                    }
                )

        if not targets:
            return {"restored": 0, "remaining": len(keep)}

        by_pkg: Dict[str, List[Dict[str, Any]]] = {}
        for e in targets:
            by_pkg.setdefault(str(e.get("pkg") or DEF_PKG), []).append(e)

        keep_pkg_bundles: set[Tuple[Any, Any]] = set()
        for ke in keep:
            kpkg = ke.get("pkg") or DEF_PKG
            kbns = ke.get("bundle_names") or ([ke.get("bundle_name")] if ke.get("bundle_name") else [])
            for kbn in kbns:
                keep_pkg_bundles.add((kpkg, kbn))
        # Also keep art_ui_common surgical if mintmark_studio has active quality-frame edits on it
        from . import mintmark_studio as _mms

        for mme in (_mms.load_mintmark_state(data_root).get("entries") or []):
            if mme.get("kind") == "mintmark_frame" and mme.get("bundle_name") == "art_ui_common":
                keep_pkg_bundles.add((DEF_PKG, "art_ui_common"))
        reapply_battle_audio = False
        sfx_bva = sfx.load_skill_fx_state(data_root).get("battle_video_audio") or {}

        for pkg, elist in by_pkg.items():
            _, mp, hp, raw_m, pm = ym.load_package_manifest(norm, pkg)
            _, pc = ym.package_dirs(norm, pkg)
            by_bn: Dict[str, List[Dict[str, Any]]] = {}
            for e in elist:
                bnames = list(e.get("bundle_names") or [])
                if not bnames and e.get("bundle_name"):
                    bnames = [str(e["bundle_name"])]
                for bn in bnames:
                    if bn:
                        by_bn.setdefault(str(bn), []).append(e)

            patches: List[Tuple[ym.BundleRecord, str, str, int]] = []
            for bn, blist in by_bn.items():
                cur_b = pm.bundle_by_name.get(bn)
                if not cur_b:
                    continue
                orig_info = orig_map.get(f"{pkg}:{bn}")
                if not orig_info:
                    continue
                if (pkg, bn) not in keep_pkg_bundles:
                    # Guard: if an official weekly update already replaced this bundle with a newer official hash
                    # (neither matching our patched new_fhash nor our old orig_fhash), DO NOT roll the live game
                    # back to an outdated previous-week official bundle — just drop the stale record cleanly!
                    ofh, ofc, ofs = orig_info["orig_fhash"], orig_info["orig_fcrc"], int(orig_info["orig_fsize"])
                    known_patched = {str(e.get("new_fhash") or "") for e in blist if e.get("new_fhash")}
                    if cur_b.fhash not in known_patched and cur_b.fhash != ofh:
                        orig_map.pop(f"{pkg}:{bn}", None)
                        log(f"[影音与界面定制] {bn} 已被官服最新更新覆盖，已保留当前最新官版并清理旧记录")
                        continue
                    # Full byte-exact restore of this bundle
                    bak = ge.original_bundle_backup_path(data_root, pkg, ofh)
                    if os.path.isfile(bak):
                        bdir, dp, ip = ym.bundle_cache_paths(pc, ofh)
                        os.makedirs(bdir, exist_ok=True)
                        ge.atomic_copy_file(bak, dp)
                        ge.atomic_write_bytes(ip, ym.build_cache_info_bytes(ofc, ofs))
                    patches.append((cur_b, ofh, ofc, ofs))
                    if pkg == DEF_PKG and bn == "game_ui_battle" and preserve_battle_audio and sfx_bva.get("new_fhash"):
                        reapply_battle_audio = True
                else:
                    # Shared bundle still has other active entries -> surgically restore targeted items/images
                    bak = ge.original_bundle_backup_path(data_root, pkg, orig_info["orig_fhash"])
                    _, cur_dp, _ = ym.bundle_cache_paths(pc, cur_b.fhash)
                    if os.path.isfile(bak) and os.path.isfile(cur_dp):
                        with open(bak, "rb") as f:
                            bak_bytes = f.read()
                        with open(cur_dp, "rb") as f:
                            cur_bytes = f.read()
                        rep_imgs: Dict[str, bytes] = {}
                        lobby_prefixes: List[str] = []
                        sfx_clips: List[str] = []
                        strip_lobby_vid = False
                        for e in blist:
                            if e.get("kind") in ("ui_sprite", "ui_canvas_sprite", "ui_any_sprite", "startup_image") and e.get("item"):
                                nm = str(e["item"])
                                rep_imgs[nm] = uap.extract_sprite_or_texture_png(bak_bytes, nm)
                            elif e.get("kind") == "lobby_bg" and e.get("prefix"):
                                lobby_prefixes.append(str(e["prefix"]))
                            elif e.get("kind") == "lobby_bg_video":
                                strip_lobby_vid = True
                            elif e.get("kind") == "game_sfx" and e.get("clip_name"):
                                sfx_clips.append(str(e["clip_name"]))
                        cur_working = cur_bytes
                        changed_shared = False
                        if rep_imgs:
                            cur_working, _ = uap.patch_sprites_and_textures_in_bundle(cur_working, rep_imgs, fit_mode="stretch")
                            changed_shared = True
                        if strip_lobby_vid:
                            v_env = UnityPy.load(cur_working)
                            if _strip_lobby_video_from_env(v_env):
                                cur_working = bytes(v_env.file.save(packer="lz4"))
                                changed_shared = True
                        if lobby_prefixes:
                            cur_env = UnityPy.load(cur_working)
                            orig_env = UnityPy.load(bak_bytes)
                            for pfx in lobby_prefixes:
                                _restore_single_lobby_bg_slot_in_env(cur_env, orig_env, pfx)
                            cur_working = bytes(cur_env.file.save(packer="lz4"))
                            changed_shared = True
                        if sfx_clips:
                            cur_working = t2.restore_sfx_clips_in_bundle_bytes(cur_working, bak_bytes, sfx_clips)
                            changed_shared = True
                        if changed_shared:
                            nfh, nfc, nfs = _write_cache_bundle(pc, cur_working)
                            patches.append((cur_b, nfh, nfc, nfs))
                            for ke in keep:
                                if ke.get("pkg") == pkg and ke.get("bundle_name") == bn:
                                    ke["new_fhash"] = nfh
                            if pkg == DEF_PKG and bn == "game_ui_battle" and sfx_bva.get("new_fhash"):
                                sfx_st = sfx.load_skill_fx_state(data_root)
                                if sfx_st.get("battle_video_audio"):
                                    sfx_st["battle_video_audio"]["new_fhash"] = nfh
                                    sfx.save_skill_fx_state(data_root, sfx_st)

            if patches:
                new_m_raw = ym.patch_manifest_bytes(raw_m, patches)
                ge.atomic_write_bytes(mp, new_m_raw)
                ge.atomic_write_bytes(hp, ym.compute_md5(new_m_raw).encode("ascii"))
                for cur_b, _, _, _ in patches:
                    if (pkg, cur_b.name) not in keep_pkg_bundles:
                        orig_map.pop(f"{pkg}:{cur_b.name}", None)

        st["entries"] = keep
        st["orig_bundles"] = orig_map if keep else {}
        save_media_ui_state(data_root, st)

        if reapply_battle_audio:
            try:
                sfx.set_battle_video_audio_enabled(norm, data_root, True, log=log)
            except Exception:
                pass

        log(f"[影音与界面定制] 已还原 {len(targets)} 项修改（剩余 {len(keep)} 项）")
        return {"restored": len(targets), "remaining": len(keep)}


def inspect_media_ui_live_status(game_root: str, data_root: str) -> Dict[str, Any]:
    """Inspect whether media/BGM/UI/lobby edits are still live in current manifests."""
    st = load_media_ui_state(data_root)
    entries = list(st.get("entries") or [])
    if not entries:
        return {"active_count": 0, "inactive_count": 0, "inactive_ids": []}
    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {"active_count": 0, "inactive_count": len(entries), "inactive_ids": [e.get("id") for e in entries]}
    pkg_maps: Dict[str, Tuple[ym.ParsedManifest, str]] = {}
    for pkg in (DEF_PKG, STARTUP_PKG):
        try:
            _, _, _, _, m = ym.load_package_manifest(norm, pkg)
            _, c = ym.package_dirs(norm, pkg)
            pkg_maps[pkg] = (m, c)
        except Exception:
            pass

    active_n = 0
    inactive_ids: List[str] = []
    for e in entries:
        pkg = str(e.get("pkg") or DEF_PKG)
        bn = str(e.get("bundle_name") or "")
        pm_pair = pkg_maps.get(pkg)
        live = False
        if pm_pair and bn:
            m, c = pm_pair
            b = m.bundle_by_name.get(bn)
            nfh = str(e.get("new_fhash") or "")
            if b and nfh and b.fhash == nfh:
                _, dp, _ = ym.bundle_cache_paths(c, b.fhash)
                live = os.path.isfile(dp)
        if live:
            active_n += 1
        else:
            inactive_ids.append(str(e.get("id") or ""))
    return {"active_count": active_n, "inactive_count": len(inactive_ids), "inactive_ids": inactive_ids}


def reload_inactive_media_ui(
    game_root: str,
    data_root: str,
    *,
    force: bool = False,
    entry_ids: Optional[Sequence[str]] = None,
    log: LogFn = print,
) -> Dict[str, Any]:
    """Auto-reapply inactive media/BGM/lobby/UI edits after a weekly game update."""
    st = load_media_ui_state(data_root)
    entries = list(st.get("entries") or [])
    if not entries:
        return {"reloaded": 0, "failed": []}
    if entry_ids:
        want_ids = {str(x).strip() for x in entry_ids if str(x).strip()}
        targets = [e for e in entries if str(e.get("id") or "") in want_ids]
    else:
        live_info = inspect_media_ui_live_status(game_root, data_root)
        inactive_set = set(live_info.get("inactive_ids") or [])
        targets = entries if force else [e for e in entries if str(e.get("id") or "") in inactive_set]
    if not targets:
        return {"reloaded": 0, "failed": []}

    norm = _ensure_game_writable(game_root)
    # Refresh stale orig_bundles if Friday update replaced official bundles with new hashes
    orig_map = st.setdefault("orig_bundles", {})
    for pkg in (DEF_PKG, STARTUP_PKG):
        try:
            _, _, _, _, m = ym.load_package_manifest(norm, pkg)
            for ob_key in list(orig_map.keys()):
                if not ob_key.startswith(pkg + ":"):
                    continue
                bn = ob_key.split(":", 1)[1]
                cur_b = m.bundle_by_name.get(bn)
                if not cur_b:
                    continue
                ob = orig_map[ob_key]
                known_new = {str(e.get("new_fhash") or "") for e in entries if e.get("bundle_name") == bn}
                if cur_b.fhash != ob.get("orig_fhash") and cur_b.fhash not in known_new:
                    orig_map.pop(ob_key, None)
        except Exception:
            pass
    save_media_ui_state(data_root, st)

    reloaded = 0
    failed: List[str] = []
    synced_bgm_ids = set()

    # 1) Official lobby BG swaps first (may also sync their paired BGM automatically!)
    for e in targets:
        if e.get("kind") == "lobby_bg" and e.get("mode") == "official_swap":
            slot_id = str(e.get("slot_id") or "")
            src_slot = str(e.get("source_slot") or "")
            if slot_id and src_slot:
                try:
                    t_sl = next((x for x in LOBBY_BG_SLOTS if x["id"] == slot_id), None)
                    want_bgm = "专属BGM" in str(e.get("source_desc") or "")
                    swap_lobby_bg_official(norm, data_root, slot_id, src_slot, sync_bgm=want_bgm, log=log)
                    reloaded += 1
                    if want_bgm and t_sl:
                        synced_bgm_ids.add(f"bgm_{t_sl['bgm_bundle']}")
                        reloaded += 1
                except Exception as exc:
                    failed.append(f"{e.get('label', slot_id)}: {exc}")

    # 2) Remaining entries (custom images / UI sprites / videos / BGMs / battle scene)
    for e in targets:
        eid = str(e.get("id") or "")
        k = e.get("kind")
        if k == "lobby_bg" and e.get("mode") == "official_swap":
            continue
        if eid in synced_bgm_ids:
            continue
        cp = str(e.get("cache_path") or "").strip()
        try:
            if k == "lobby_bg" and e.get("mode") == "custom_image":
                if cp and os.path.isfile(cp):
                    with open(cp, "rb") as _f:
                        replace_lobby_bg_custom(
                            norm, data_root, str(e["slot_id"]), _f.read(),
                            fit_mode=str(e.get("fit_mode") or "pc_16_9"),
                            label=str(e.get("source_desc") or ""), log=log,
                        )
                    reloaded += 1
                else:
                    failed.append(f"{e.get('label', eid)}: 缺少缓存图片，请重新上传一次")
            elif k == "lobby_bg_video":
                if cp and os.path.isfile(cp):
                    replace_lobby_bg_video(
                        norm, data_root, cp,
                        fit_mode=str(e.get("fit_mode") or "cover"),
                        sync_bgm=False,
                        label=str(e.get("source_desc") or ""), log=log,
                    )
                    reloaded += 1
                else:
                    failed.append(f"{e.get('label', eid)}: 缺少缓存视频，请重新选择 MP4")
            elif k == "ui_sprite" and e.get("pack_id") and e.get("item"):
                png_b: Optional[bytes] = None
                if cp and os.path.isfile(cp):
                    with open(cp, "rb") as _f:
                        png_b = _f.read()
                elif e.get("new_fhash"):
                    # Legacy fallback: extract patched sprite from previous cache bundle if still on disk
                    try:
                        _, pc = ym.package_dirs(norm, str(e.get("pkg") or DEF_PKG))
                        _, old_dp, _ = ym.bundle_cache_paths(pc, str(e["new_fhash"]))
                        if os.path.isfile(old_dp):
                            with open(old_dp, "rb") as _bf:
                                png_b = uap.extract_sprite_or_texture_png(_bf.read(), str(e["item"]))
                    except Exception:
                        png_b = None
                if png_b:
                    replace_ui_pack_item(
                        norm, data_root, str(e["pack_id"]), str(e["item"]), png_b,
                        fit_mode=str(e.get("fit_mode") or "stretch"),
                        label=str(e.get("source_desc") or ""), log=log,
                    )
                    reloaded += 1
                else:
                    failed.append(f"{e.get('label', eid)}: 缺少缓存贴图，请重新替换一次")
            elif k == "startup_image" and e.get("slot_id"):
                if cp and os.path.isfile(cp):
                    with open(cp, "rb") as _f:
                        replace_startup_image(norm, data_root, str(e["slot_id"]), _f.read(), label=str(e.get("source_desc") or ""), log=log)
                    reloaded += 1
                else:
                    failed.append(f"{e.get('label', eid)}: 缺少缓存图片，请重新替换一次")
            elif k == "startup_video" and e.get("slot_id"):
                if cp and os.path.isfile(cp):
                    replace_startup_video(
                        norm,
                        data_root,
                        cp,
                        slot_ids=[str(e["slot_id"])],
                        enable_audio=False,
                        source_desc_override=str(e.get("source_desc") or ""),
                        log=log,
                    )
                    reloaded += 1
                else:
                    failed.append(f"{e.get('label', eid)}: 缺少缓存视频，请重新替换一次")
            elif k == "game_bgm" and e.get("bundle_name"):
                if cp and os.path.isfile(cp):
                    replace_bgm_audio(norm, data_root, [str(e["bundle_name"])], cp, log=log)
                    reloaded += 1
                else:
                    # Fallback 1: reuse previously built BGM bundle still sitting in DefaultPackage/CacheBundleFiles!
                    reused = False
                    old_fh = str(e.get("new_fhash") or "")
                    if old_fh:
                        try:
                            _, mp_d, hp_d, raw_d, dm_d = ym.load_package_manifest(norm, DEF_PKG)
                            _, dc_d = ym.package_dirs(norm, DEF_PKG)
                            tb = dm_d.bundle_by_name.get(str(e["bundle_name"]))
                            _, old_dp, old_ip = ym.bundle_cache_paths(dc_d, old_fh)
                            if tb and os.path.isfile(old_dp):
                                with open(old_dp, "rb") as _bf:
                                    old_bytes = _bf.read()
                                nfh_b, nfc_b, nfs_b = _write_cache_bundle(dc_d, old_bytes)
                                new_raw_d = ym.patch_manifest_bytes(raw_d, [(tb, nfh_b, nfc_b, nfs_b)])
                                ge.atomic_write_bytes(mp_d, new_raw_d)
                                ge.atomic_write_bytes(hp_d, ym.compute_md5(new_raw_d).encode("ascii"))
                                st_cur = load_media_ui_state(data_root)
                                for it_b in st_cur.get("entries") or []:
                                    if it_b.get("id") == eid:
                                        it_b["new_fhash"] = nfh_b
                                        it_b["updated_at"] = _now_str()
                                save_media_ui_state(data_root, st_cur)
                                log(f"[BGM 热更重载] 已从本地缓存恢复 {e.get('label', eid)}")
                                reloaded += 1
                                reused = True
                        except Exception:
                            reused = False
                    if not reused:
                        failed.append(f"{e.get('label', eid)}: 缺少缓存音频，请重新替换一次")
            elif k == "battle_scene_bg":
                if cp and os.path.isfile(cp):
                    with open(cp, "rb") as _f:
                        replace_battle_scene_bg(
                            norm, data_root, _f.read(),
                            mode=str(e.get("mode") or "wallpaper_2d"),
                            fit_mode=str(e.get("fit_mode") or "cover"),
                            tex_name=str(e.get("tex_name") or ""),
                            label=str(e.get("source_desc") or ""), log=log,
                        )
                    reloaded += 1
                else:
                    failed.append(f"{e.get('label', eid)}: 缺少缓存背景图，请重新替换一次")
            elif k == "game_sfx" and e.get("bundle_name") and e.get("clip_name"):
                if cp and os.path.isfile(cp):
                    t2.replace_sfx_clip(
                        norm, data_root, str(e["bundle_name"]), str(e["clip_name"]), cp, log=log
                    )
                    reloaded += 1
                else:
                    failed.append(f"{e.get('label', eid)}: 缺少缓存音效，请重新替换一次")
            elif k == "standalone_bg" and e.get("bundle_name"):
                if cp and os.path.isfile(cp):
                    with open(cp, "rb") as _f:
                        t2.replace_standalone_bg(
                            norm, data_root, str(e["bundle_name"]), _f.read(),
                            fit_mode=str(e.get("fit_mode") or "cover"),
                            label=str(e.get("source_desc") or ""), log=log,
                        )
                    reloaded += 1
                else:
                    failed.append(f"{e.get('label', eid)}: 缺少缓存壁纸，请重新替换一次")
            elif k == "ui_any_sprite" and e.get("bundle_name") and (e.get("item") or e.get("item_name")):
                from . import ai_asset_radar as ar
                if cp and os.path.isfile(cp):
                    ar.replace_any_ui_sprite(
                        norm,
                        data_root,
                        str(e["bundle_name"]),
                        str(e.get("item") or e.get("item_name")),
                        cp,
                        fit_mode=str(e.get("fit_mode") or "contain"),
                        label=str(e.get("source_desc") or ""),
                        log=log,
                    )
                    reloaded += 1
                else:
                    failed.append(f"{e.get('label', eid)}: 缺少缓存贴图，请重新替换一次")
            elif k == "ui_canvas_sprite" and e.get("bundle_name") and e.get("item"):
                from . import ui_layout_composer as ulc
                if cp and os.path.isfile(cp):
                    with open(cp, "rb") as _f:
                        ulc.replace_any_ui_sprite(
                            norm, data_root, str(e["bundle_name"]), str(e["item"]), _f.read(),
                            fit_mode=str(e.get("fit_mode") or "stretch"),
                            label=str(e.get("source_desc") or ""), log=log,
                        )
                    reloaded += 1
                else:
                    failed.append(f"{e.get('label', eid)}: 缺少缓存贴图，请重新替换一次")
        except Exception as exc:
            failed.append(f"{e.get('label', eid)}: {exc}")

    return {"reloaded": reloaded, "failed": failed}
