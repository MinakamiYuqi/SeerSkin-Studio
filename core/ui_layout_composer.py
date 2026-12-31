"""Visual WYSIWYG Unity UGUI Prefab Layout Composer for SeerSkin Studio.

Parses real Unity UI Prefabs (`RectTransform` + `Image` + `Text`/`TMP_Text` + `CanvasGroup`)
and resolves cross-bundle `CAB-*` external Sprite references to reconstruct pixel-accurate
interactive mockups of in-game screens (PetBag, Peak Jihad First/BP, Battle UI, Main Lobby).

Users can hover any visual region on the assembled game screen to inspect its exact
source bundle / sprite / dimensions and click directly to replace or restore it.
"""

from __future__ import annotations

import math
import os
import re
import threading
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import UnityPy

from . import game_env as ge
from . import skill_fx_studio as sfx
from . import ui_atlas_patcher as uap
from . import yoo_manifest as ym

DEF_PKG = "DefaultPackage"
LogFn = Callable[[str], None]

_CACHE_LOCK = threading.Lock()
_EXT_BUNDLE_SPRITES_CACHE: Dict[Tuple[str, str], Tuple[str, Dict[int, Dict[str, Any]]]] = {}
_SCENE_LAYOUT_CACHE: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
_PET_TYPE_NAMES_CACHE: Dict[Tuple[str, str], Dict[str, Tuple[str, int]]] = {}


def _load_pet_type_names(game_root: str) -> Dict[str, Tuple[str, int]]:
    """Parse ConfigPackage/skillTypes.bytes -> {type_id_str: (cn_name, is_double)}."""
    import struct as _struct

    norm = ge.normalize_game_root(game_root)
    if not norm:
        return {}
    try:
        _, _, _, _, cm = ym.load_package_manifest(norm, "ConfigPackage")
        _, cc = ym.package_dirs(norm, "ConfigPackage")
        r0 = next((r for r in cm.asset_records if r.asset_path.endswith("skillTypes.bytes")), None)
        if not r0:
            return {}
        b = cm.bundles[r0.bundle_id]
        ck = (os.path.abspath(norm), b.fhash)
        with _CACHE_LOCK:
            hit = _PET_TYPE_NAMES_CACHE.get(ck)
            if hit is not None:
                return hit
        _, dp, _ = ym.bundle_cache_paths(cc, b.fhash)
        if not os.path.isfile(dp):
            return {}
        with open(dp, "rb") as f:
            u = UnityPy.load(f.read())
        ta = next((o for o in u.objects if o.type.name == "TextAsset" and getattr(o.read(), "m_Name", "") == "skillTypes"), None)
        if ta is None:
            return {}
        raw = ta.get_raw_data()
        nlen = _struct.unpack_from("<I", raw, 0)[0]
        pos = 4 + ((nlen + 3) & ~3)
        slen = _struct.unpack_from("<I", raw, pos)[0]
        data = raw[pos + 4 : pos + 4 + slen]
        off = 2
        cnt = _struct.unpack_from("<I", data, off)[0]
        off += 4
        res: Dict[str, Tuple[str, int]] = {}
        for _ in range(cnt):
            al = _struct.unpack_from("<H", data, off)[0]
            off += 2 + al
            cl = _struct.unpack_from("<H", data, off)[0]
            off += 2
            cn = data[off : off + cl].decode("utf-8", errors="ignore").strip()
            off += cl
            has_e = data[off]
            off += 1
            if has_e:
                ec = _struct.unpack_from("<I", data, off)[0]
                off += 4
                for __ in range(ec):
                    el = _struct.unpack_from("<H", data, off)[0]
                    off += 2 + el
            tid, is_dou = _struct.unpack_from("<II", data, off)
            off += 8
            if cn:
                res[str(tid)] = (cn, int(is_dou))
        res.setdefault("prop", ("属性技能", 0))
        res.setdefault("0", ("未知/无属性", 0))
        res.setdefault("300", ("特殊属性", 0))
        with _CACHE_LOCK:
            _PET_TYPE_NAMES_CACHE[ck] = res
        return res
    except Exception:
        return {}

# Predefined high-value in-game UI scenes
UI_VISUAL_SCENES: Dict[str, Dict[str, Any]] = {
    "petbag_main": {
        "id": "petbag_main",
        "title": "🎒 精灵背包 · 主界面（实机拼图）",
        "desc": "1:1 还原精灵背包主界面（含全屏星空背景、底部透视网格辅助线、左侧出战/待命栏、精灵仓库/自动恢复按钮、居中示例精灵与右侧属性/技能/6 大页签），点哪改哪！",
        "bundle": "game_ui_petbag",
        "prefab": "MainPanel",
        "canvas_w": 1344,
        "canvas_h": 640,
        "exclude_nodes": {
            "MainPanelStoragePart",
            "DragPetItem",
            "MainPanelLeftPetPart",
            "ScalePanel",
            "clickBg",
            "turmaList",
            "tipLevel",
            "lock",
            "imgLock",
            "img_lock",
            "ban",
            "imgBan",
            "img_ban",
            "grpBan",
            "grpNum",
            "imgForm",
            "redPoint",
            "imgRedPoint",
            "imgWarning",
            "warning",
            "2_2",
            "grpNull",
            "grpNoSEffect",
            "grpResistance",
            "btnFire",
            "btnCloseStorage",
            "btnReleaseStorage",
            "btnCure",
            "btnFollowCancle",
            "txtCostNum_normal",
            "imgSelect",
            "grpSexNone",
            "grpSexGirl",
        },
        "backdrop": {"bundle": "art_ui_background_imgnewcommonbg", "item": "imgNewCommonBg", "label": "精灵背包全屏星空大背景"},
        "sample_pet_overlay": {"pid": "5000", "x": 572, "y": 318, "h": 250},
    },
    "petbag_storage": {
        "id": "petbag_storage",
        "title": "📦 精灵背包 · 精灵仓库视图",
        "desc": "1:1 还原精灵仓库界面（含底部透视网格线、关闭仓库/精灵遣返按钮、仓库双页签与右侧 4 页签详情面板），点哪改哪！",
        "bundle": "game_ui_petbag",
        "prefab": "MainPanel",
        "canvas_w": 1344,
        "canvas_h": 640,
        "exclude_nodes": {
            "MainPanelMiddlePart",
            "MainPanelRightPart",
            "DragPetItem",
            "MainPanelLeftPetPart",
            "ScalePanel",
            "clickBg",
            "turmaList",
            "tipLevel",
            "grpReleaseInfo",
            "grpReleaseStorage",
            "grpInfoLeft",
            "lock",
            "imgLock",
            "redPoint",
            "2_2",
            "grpBan",
            "grpNum",
            "imgForm",
            "grpNull",
            "grpStorageNull",
            "grpNoSEffect",
            "txtTipsMc",
            "txtCostNum_normal",
            "btnPetStorage",
            "btnCure",
            "grpAutoCure",
            "btnXingtai",
            "toggle2",
            "toggle4",
            "imgSelect",
        },
        "backdrop": {"bundle": "art_ui_background_imgnewcommonbg", "item": "imgNewCommonBg", "label": "精灵背包全屏星空大背景"},
    },
    "peak_first": {
        "id": "peak_first",
        "title": "🏛️ 巅峰圣战 · 首页主界面（实机拼图）",
        "desc": "1:1 还原新版巅峰圣战首页（支持实播神光赛季动态视频 game_videos_dianfeng 与一键换 MP4、静态底图 dfbg、底部全部入口按钮），点哪改哪！",
        "bundle": "game_ui_peakjihadfirstpage",
        "prefab": "PeakjihadfirstpagePanelNew",
        "canvas_w": 1344,
        "canvas_h": 640,
        "exclude_nodes": {"redPoint", "imgRedPoint", "redDot", "img_red", "Reddot", "prefabReddot_128800", "prefabReddot_128801"},
        "backdrop": {"bundle": "art_ui_background_dfbg", "item": "dfbg", "label": "巅峰首页静态底图 (dfbg)"},
        "video_backdrop": {"slot_id": "peak_first_video", "label": "巅峰首页动态循环背景视频 (game_videos_dianfeng)"},
    },
    "peak_sports": {
        "id": "peak_sports",
        "title": "🏆 巅峰圣战 · 竞技模式主界面（实机拼图）",
        "desc": "1:1 还原巅峰竞技模式界面（自动跟随游戏当前最新年费大背景 + 动态 Spine 立绘 + 左侧 12 格出战阵容 + 右侧段位/匹配/买药），点段位可改全部 7 阶段位图标！",
        "bundle": "game_ui_peakjihadfirstpage",
        "prefab": "PeakjihadSportsMode",
        "canvas_w": 1344,
        "canvas_h": 640,
        "exclude_nodes": {
            "prefabSuitAndTitleView",
            "btnMatch",
            "btnLianxi",
            "redPoint",
            "imgRedPoint",
            "redDot",
            "Reddot",
        },
        "auto_detect_yearvip": True,
        "backdrop": {"bundle": "game_bg_static_yearvip2026", "item": "bg", "label": "巅峰竞技模式年费大背景"},
        "spine_overlay": {
            "bundle": "defaultpackage_share_assets_game_spine_yearvip2026.bundle",
            "tex_item": "2026yearsbg",
            "label": "当期年费动态立绘 Spine",
            "x_ratio": 0.48,
            "y_ratio": 0.56,
            "scale": 0.44,
        },
    },
    "peak_6v6_bp": {
        "id": "peak_6v6_bp",
        "title": "⚔️ 竞技模式 · 6v6 禁选 BP 界面（实机拼图）",
        "desc": "1:1 还原竞技模式 6v6「禁止对手精灵」禁选 BP 界面（含全景背景、双方信息卡、中间倒计时与 12v12 精灵位），点哪改哪！",
        "bundle": "game_ui_peakjihad6v6banpickmodepanel",
        "prefab": "Peakjihad6v6banpickmode",
        "canvas_w": 1344,
        "canvas_h": 640,
        "exclude_nodes": {"redPoint", "imgRedPoint", "redDot"},
        "backdrop": {"bundle": "art_ui_background_peakjihad_common_panel_bg", "item": "peakjihad_common_panel_bg", "label": "巅峰 6v6 BP 全景大背景"},
        "bp_demo_pets": {
            "left": [
                {"pid": "5000", "name": "圣灵谱尼", "type": "223", "cost": "2"},
                {"pid": "3311", "name": "圣光灵神", "type": "65", "cost": "2"},
                {"pid": "4318", "name": "布蕾里克", "type": "46", "cost": ""},
                {"pid": "4717", "name": "原始黑洞·尤纳斯", "type": "226", "cost": "3"},
                {"pid": "4354", "name": "狂沙之主·萨特", "type": "109", "cost": "3"},
                {"pid": "3432", "name": "柯尔霍德", "type": "45", "cost": "3"},
                {"pid": "4950", "name": "帝皇之戎", "type": "61", "cost": ""},
                {"pid": "4676", "name": "神觉·米斯蒂克", "type": "14", "cost": ""},
                {"pid": "4511", "name": "不破帝·南霜", "type": "45", "cost": ""},
                {"pid": "4605", "name": "无限·欧根尼克", "type": "79", "cost": ""},
                {"pid": "3491", "name": "梦天睡神·修普诺斯", "type": "42", "cost": ""},
                {"pid": "4364", "name": "尤莉米特", "type": "49", "cost": ""},
            ],
            "right": [
                {"pid": "3613", "name": "芳馨·茉蕊儿", "type": "1", "cost": ""},
                {"pid": "5000", "name": "圣灵谱尼", "type": "223", "cost": "2"},
                {"pid": "4500", "name": "武心婵", "type": "88", "cost": ""},
                {"pid": "4732", "name": "闪光皮神", "type": "128", "cost": ""},
                {"pid": "4661", "name": "无为觉者", "type": "8", "cost": ""},
                {"pid": "3711", "name": "圣光莫妮卡", "type": "88", "cost": ""},
                {"pid": "4358", "name": "杰特洛", "type": "30", "cost": ""},
                {"pid": "4677", "name": "星辰万象·天启星魂", "type": "123", "cost": "2"},
                {"pid": "3739", "name": "玛洛迪斯", "type": "82", "cost": "3"},
                {"pid": "3407", "name": "格劳恩斯", "type": "33", "cost": ""},
                {"pid": "4354", "name": "狂沙之主·萨特", "type": "109", "cost": "3"},
                {"pid": "3432", "name": "柯尔霍德", "type": "45", "cost": "3"},
            ],
        },
    },
    "peak_bp": {
        "id": "peak_bp",
        "title": "⚔️ 专家模式 · 禁选 BP 界面（实机拼图）",
        "desc": "1:1 还原巅峰专家模式 BP 禁选界面（含全景场地背景、红蓝双方特效底光、右侧边栏与头像槽），点哪改哪！",
        "bundle": "game_ui_peakjihadexpertmodebanpickpanel",
        "prefab": "PeakJihadExpertModeBanPickPanelMain",
        "canvas_w": 1344,
        "canvas_h": 640,
        "exclude_nodes": {"redPoint", "imgRedPoint", "txtOther"},
    },
    "battle_main": {
        "id": "battle_main",
        "title": "⚔️ 实机对战界面（新版完整 HUD + 3D 擂台拼图）",
        "desc": "1:1 还原 16:9 实机对战 HUD 与实时动态 3D 金属擂台（含深海蓝金属光效与星体自转，点血条/克制区/头像框/技能槽均可实时切换与替换！）。",
        "bundle": "game_ui_battle",
        "prefab": "NewMainFightUI",
        "canvas_w": 1344,
        "canvas_h": 640,
        "exclude_nodes": {
            "BattleReport",
            "BattlePetInfoView",
            "autoFightMask",
            "SettingPop",
            "battleEmoticon",
            "SkillTip",
            "ItemPop",
            "PetPop",
            "grpFightStory",
            "BattleCondition",
            "waitpng",
            "fieldEffect",
            "grpItemContainer",
            "grpPetContainer",
            "grpMsg",
            "imge_lockSkillmask",
            "Vfx_Selected",
            "imge_item_mask",
            "zhuangtai",
            "imgArrow1",
            "imgArrow2",
            "imgArrow3",
            "lock",
            "imgLock",
            "img_lock",
            "arrow_white",
            "grpHP2",
        },
        "battle_scene_backdrop": True,
        "battle_arena_3d": True,
        "battle_demo_pets": {
            "left": {"pid": "840", "name": "牛牛", "lv": "lv.100", "x": 396, "y": 388, "h": 200, "flip_x": False},
            "right": {"pid": "35", "name": "吉尔", "lv": "lv.100", "x": 948, "y": 388, "h": 200, "flip_x": True},
        },
        "hp_frame_preview_options": [
            {"id": "", "label": "默认初始血条"},
            {"id": "art_ui_hpframe_2::2", "label": "蝶翼光影血条框 (hpFrame 2)"},
            {"id": "art_ui_hpframe_3::3", "label": "金羽星芒血条框 (hpFrame 3)"},
            {"id": "art_ui_hpframe_1::1", "label": "基础定制血条框 (hpFrame 1)"},
        ],
    },
    "mainpanel": {
        "id": "mainpanel",
        "title": "🏠 大厅主界面（完整高清动态实机拼图）",
        "desc": "1:1 还原飞船大厅实机画面（自动联动「主页动态背景」高清动态 BG1/悦动星辰/古堡晚宴或自定义壁纸 + 左侧全部活动入口 + 右侧量子回廊/刻印之轮/精灵招募/巅峰圣战 + 底部功能栏），点哪改哪！",
        "bundle": "game_ui_mainpanel",
        "prefab": "MainPanel",
        "extra_prefabs": ["Toolbar 1"],
        "canvas_w": 1344,
        "canvas_h": 640,
        "exclude_nodes": {
            "redPoint",
            "imgRedPoint",
            "redDot",
            "img_red",
            "Reddot",
            "bgMask",
            "grpMap",
            "grpShoot",
            "zy",
            "noobBanner",
            "braveBanner",
            "grpBraveBannerGuide",
            "grpBtn",
            "btn_nono",
            "btn_starship",
            "btn_ship",
            "btn_home",
            "btnDownload",
            "btnWebGLDownload",
            "btnNonoLock",
            "txtTime",
            "title_2",
            "Vfx",
            "Vfx_1",
            "imgPet_1",
            "biaoqingdaojishi",
            "btnbiaoqing",
            "btn_expand",
            "PetSpeaker",
            "grpGuide",
            "btnShare",
        },
        "lobby_bg_backdrop": True,
        "lobby_spine_backdrop": True,
        "lobby_left_icons": [
            {"item": "center", "label": "活动中心", "col": 0, "row": 0, "size": 58},
            {"item": "autocard", "label": "群星牌", "col": 1, "row": 0, "size": 76, "hide_text": True},
            {"item": "new_guide", "label": "航行指南", "col": 0, "row": 1, "size": 58},
            {"item": "somua", "label": "苏摩庄园", "col": 1, "row": 1, "size": 76, "hide_text": True},
            {"item": "petLevel", "label": "精灵获得", "col": 0, "row": 2, "size": 58},
            {"item": "petTour", "label": "传奇扭蛋机", "col": 0, "row": 3, "size": 58},
            {"item": "skinStore", "label": "皮肤商城", "col": 0, "row": 4, "size": 58},
        ],
    },
    "login_screen": {
        "id": "login_screen",
        "title": "🌊 游戏登录页（周更动态封面实机拼图）",
        "desc": "1:1 还原每周更新的游戏登录界面（底层实时循环播放当前周更动态封面视频 game_videos_welcome_loop + 左上赛尔号 LOGO + 右侧切换用户/公告/客服 + 底部选服条/开始游戏/12+适龄标），点哪改哪！",
        "bundle": "game_ui_login",
        "prefab": "LoginContent",
        "canvas_w": 1280,
        "canvas_h": 720,
        "exclude_nodes": {
            "LoginAccountPanel",
            "mask",
            "mask_1",
            "txtNo_2",
            "grpLastService_1",
            "grpLastService_2",
            "redPoint",
            "imgRedPoint",
            "redDot",
            "red",
        },
        "video_backdrop": {
            "slot_id": "welcome_loop",
            "label": "登录页周更主动态封面 (game_videos_welcome_loop)",
            "live_play": True,
        },
        "login_logo_overlay": {
            "bundle": "startuppackage_assets_game_startup_v250321",
            "item": "LOGO_V250321",
            "label": "赛尔号登录封面 LOGO (LOGO_V250321)",
            "x": 28.0,
            "y": 24.0,
            "w": 176.0,
            "h": 68.0,
        },
    },
}

_SKIP_SPRITE_NAMES = {"UIMask", "Background", "InputFieldBackground", "Knob", "Checkmark", "DropdownArrow", "whiteMask"}


def is_allowed_ui_bundle(bundle_name: str) -> bool:
    low = str(bundle_name or "").strip().lower()
    if not low:
        return False
    return (
        low.startswith("game_ui_")
        or low.startswith("art_ui_")
        or low.startswith("game_bg_static_")
        or low.startswith("game_spinedata_")
        or low.startswith("game_spine_")
        or low.startswith("defaultpackage_share_assets_game_ui_")
        or low.startswith("defaultpackage_assets_art_ui_")
        or low.startswith("defaultpackage_share_assets_game_spine_")
        or low.startswith("startuppackage_")
        or low == "game_prefabs_sceneobjects"
    )


_SHARE_ATLAS_HOST_CACHE: Dict[Tuple[str, str], str] = {}


def _resolve_share_atlas_bundle(
    dm: ym.ParsedManifest,
    dc: str,
    bundle_name: str,
) -> str:
    """Resolve YooAsset `defaultpackage_share_assets_game_ui_*_images.bundle` shell bundles
    (which hold only Sprite headers pointing via External m_SpriteAtlas to the real host bundle
    like `game_ui_petbag`) back to their actual SpriteAtlas host bundle."""
    low = str(bundle_name or "").strip().lower()
    if "_share_" not in low:
        return bundle_name
    b = dm.bundle_by_name.get(bundle_name)
    if not b:
        return bundle_name
    ck = (bundle_name, b.fhash)
    with _CACHE_LOCK:
        hit = _SHARE_ATLAS_HOST_CACHE.get(ck)
        if hit is not None:
            return hit

    resolved = bundle_name
    _, dp, _ = ym.bundle_cache_paths(dc, b.fhash)
    if os.path.isfile(dp):
        try:
            with open(dp, "rb") as f:
                u = UnityPy.load(f.read())
            has_tex_or_atlas = any(o.type.name in ("Texture2D", "SpriteAtlas") for o in u.objects)
            if not has_tex_or_atlas:
                sf = next((v for v in u.file.files.values() if hasattr(v, "objects")), None)
                ext_cabs = {os.path.basename(e.path).lower() for e in (getattr(sf, "externals", None) or [])}
                # Fast convention check: defaultpackage_share_assets_game_ui_<mod>_images.bundle -> game_ui_<mod>
                m = re.match(r"^defaultpackage_share_assets_(game_ui_[a-z0-9_]+)_images\.bundle$", low)
                cand_names: List[str] = []
                if m:
                    cand_names.append(m.group(1))
                # Also check any bundle in manifest that depends on this share bundle
                for rec in dm.asset_records:
                    if b.index in rec.depend_ids and 0 <= rec.bundle_id < len(dm.bundles):
                        cn = dm.bundles[rec.bundle_id].name
                        if cn not in cand_names and cn != bundle_name:
                            cand_names.append(cn)
                for cn in cand_names:
                    cb = dm.bundle_by_name.get(cn)
                    if not cb:
                        continue
                    _, cdp, _ = ym.bundle_cache_paths(dc, cb.fhash)
                    if not os.path.isfile(cdp):
                        continue
                    try:
                        with open(cdp, "rb") as cf:
                            cu = UnityPy.load(cf.read())
                        csf = next((v for v in cu.file.files.values() if hasattr(v, "objects")), None)
                        if csf and (not ext_cabs or csf.name.lower() in ext_cabs):
                            if any(o.type.name == "SpriteAtlas" for o in cu.objects):
                                resolved = cn
                                break
                    except Exception:
                        pass
        except Exception:
            pass

    with _CACHE_LOCK:
        _SHARE_ATLAS_HOST_CACHE[ck] = resolved
    return resolved


def _load_bundle_cab_and_sprites(
    game_root: str,
    dm: ym.ParsedManifest,
    dc: str,
    bundle_name: str,
) -> Tuple[str, Dict[int, Dict[str, Any]]]:
    """Return (cab_name_lower, {sprite_path_id: {name, w, h, border, ppu, atlas_bundle}}) with hash-keyed cache."""
    b = dm.bundle_by_name.get(bundle_name)
    if not b:
        return "", {}
    ck = (bundle_name, b.fhash)
    with _CACHE_LOCK:
        hit = _EXT_BUNDLE_SPRITES_CACHE.get(ck)
        if hit is not None:
            return hit

    _, dp, _ = ym.bundle_cache_paths(dc, b.fhash)
    if not os.path.isfile(dp):
        return "", {}

    host_bn = _resolve_share_atlas_bundle(dm, dc, bundle_name)
    cab_name = ""
    sp_map: Dict[int, Dict[str, Any]] = {}
    try:
        with open(dp, "rb") as f:
            u = UnityPy.load(f.read())
        for k, v in u.file.files.items():
            if hasattr(v, "objects"):
                cab_name = k.lower()
                break
        for o in u.objects:
            if o.type.name == "Sprite":
                try:
                    d = o.read()
                    r = d.m_Rect
                    bd = getattr(d, "m_Border", None)
                    border = [
                        round(float(getattr(bd, "x", 0.0)), 1),
                        round(float(getattr(bd, "y", 0.0)), 1),
                        round(float(getattr(bd, "z", 0.0)), 1),
                        round(float(getattr(bd, "w", 0.0)), 1),
                    ] if bd is not None else [0.0, 0.0, 0.0, 0.0]
                    sp_map[int(o.path_id)] = {
                        "name": str(getattr(d, "m_Name", "") or ""),
                        "w": int(round(float(r.width))),
                        "h": int(round(float(r.height))),
                        "border": border,
                        "ppu": round(float(getattr(d, "m_PixelsToUnits", 100.0) or 100.0), 2),
                        "atlas_bundle": host_bn if host_bn != bundle_name else "",
                    }
                except Exception:
                    pass
    except Exception:
        pass

    res = (cab_name, sp_map)
    with _CACHE_LOCK:
        if len(_EXT_BUNDLE_SPRITES_CACHE) > 256:
            _EXT_BUNDLE_SPRITES_CACHE.clear()
        _EXT_BUNDLE_SPRITES_CACHE[ck] = res
    return res


def _friendly_node_label(node_name: str, sprite_name: str, child_texts: List[str]) -> str:
    txt = " ".join(t.strip() for t in child_texts if t and t.strip())
    txt = re.sub(r"<[^>]+>", "", txt).strip()
    if txt and len(txt) <= 22 and not txt.isdigit():
        return f"「{txt}」({sprite_name})"
    nl = node_name.lower()
    sl = sprite_name.lower()
    hints = [
        ("bg", "背景底图"),
        ("dilan", "底部功能栏"),
        ("hp", "血条"),
        ("skill", "技能槽"),
        ("diwu", "第五技能"),
        ("mark", "刻印槽"),
        ("storage", "仓库"),
        ("bag", "背包"),
        ("btn", "按钮"),
        ("icon", "图标"),
        ("frame", "边框"),
        ("title", "标题栏"),
        ("tab", "页签"),
        ("toggle", "页签按钮"),
        ("red", "红方阵营"),
        ("blue", "蓝方阵营"),
        ("hongdi", "红方光效"),
        ("landi", "蓝方光效"),
    ]
    for kw, cn in hints:
        if kw in nl or kw in sl:
            return f"{cn} · {sprite_name}"
    return f"{node_name} · {sprite_name}" if node_name.lower() != sl else sprite_name


def _quat_to_z_deg(q: Dict[str, Any]) -> float:
    try:
        x = float(q.get("x", 0.0))
        y = float(q.get("y", 0.0))
        z = float(q.get("z", 0.0))
        w = float(q.get("w", 1.0))
        siny = 2.0 * (w * z + x * y)
        cosy = 1.0 - 2.0 * (y * y + z * z)
        return math.degrees(math.atan2(siny, cosy))
    except Exception:
        return 0.0


def extract_ui_scene_layout(
    game_root: str,
    data_root: str,
    scene_id: str,
) -> Dict[str, Any]:
    """Reconstruct exact UGUI visual layers for a predefined in-game UI screen."""
    from . import media_ui_studio as mus

    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise mus.MediaUiError("请先选择有效的游戏目录")
    sc = UI_VISUAL_SCENES.get(scene_id)
    if not sc:
        raise mus.MediaUiError(f"不支持的实机拼图场景: {scene_id}")

    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, dc = ym.package_dirs(norm, DEF_PKG)
    b = dm.bundle_by_name.get(sc["bundle"])
    if not b:
        raise mus.MediaUiError(f"未找到界面包 {sc['bundle']}")
    _, dp, _ = ym.bundle_cache_paths(dc, b.fhash)
    if not os.path.isfile(dp):
        dp = sfx._ensure_cached_bundle_path(norm, DEF_PKG, b.name)

    # Check cached raw layout (independent of modified state flags, which we overlay freshly)
    cache_key = (os.path.abspath(norm), scene_id, b.fhash)
    with _CACHE_LOCK:
        cached_base = _SCENE_LAYOUT_CACHE.get(cache_key)

    if cached_base is None:
        # 1. Build FileID -> (bundle_name, sprite_map) for all manifest dependencies of this bundle
        dep_bnames = set()
        for rec in dm.asset_records:
            if rec.bundle_id == b.index:
                for did in rec.depend_ids:
                    if 0 <= did < len(dm.bundles):
                        dep_bnames.add(dm.bundles[did].name)

        cab_to_info: Dict[str, Tuple[str, Dict[int, Dict[str, Any]]]] = {}
        for dbn in dep_bnames:
            if not is_allowed_ui_bundle(dbn):
                continue
            cab, spm = _load_bundle_cab_and_sprites(norm, dm, dc, dbn)
            if cab and spm:
                cab_to_info[cab] = (dbn, spm)

        # Load local sprites + prefab object graph
        with open(dp, "rb") as f:
            u = UnityPy.load(f.read())
        sf = next(v for v in u.file.files.values() if hasattr(v, "objects"))

        fileid_to_bundle: Dict[int, Tuple[str, Dict[int, Dict[str, Any]]]] = {}
        local_sprites: Dict[int, Dict[str, Any]] = {}
        for o in u.objects:
            if o.type.name == "Sprite":
                try:
                    d = o.read()
                    r = d.m_Rect
                    bd = getattr(d, "m_Border", None)
                    border = [
                        round(float(getattr(bd, "x", 0.0)), 1),
                        round(float(getattr(bd, "y", 0.0)), 1),
                        round(float(getattr(bd, "z", 0.0)), 1),
                        round(float(getattr(bd, "w", 0.0)), 1),
                    ] if bd is not None else [0.0, 0.0, 0.0, 0.0]
                    local_sprites[int(o.path_id)] = {
                        "name": str(getattr(d, "m_Name", "") or ""),
                        "w": int(round(float(r.width))),
                        "h": int(round(float(r.height))),
                        "border": border,
                        "ppu": round(float(getattr(d, "m_PixelsToUnits", 100.0) or 100.0), 2),
                    }
                except Exception:
                    pass
        fileid_to_bundle[0] = (b.name, local_sprites)
        for idx, ext in enumerate(sf.externals, 1):
            cab = os.path.basename(ext.path).lower()
            if cab in cab_to_info:
                fileid_to_bundle[idx] = cab_to_info[cab]

        gos: Dict[int, Dict[str, Any]] = {}
        rts: Dict[int, Dict[str, Any]] = {}
        cgroups: Dict[int, float] = {}  # go_pid -> alpha
        imgs: Dict[int, Dict[str, Any]] = {}
        texts: Dict[int, Dict[str, Any]] = {}
        layout_groups: Dict[int, Dict[str, Any]] = {}  # go_pid -> {type, pad, spacing, align, cell_size, ...}
        scripts_by_pid: Dict[int, str] = {}

        for o in u.objects:
            if o.type.name == "MonoScript":
                try:
                    scripts_by_pid[int(o.path_id)] = str(getattr(o.read(), "m_Name", "") or "")
                except Exception:
                    pass

        for o in u.objects:
            tn = o.type.name
            if tn == "GameObject":
                gos[int(o.path_id)] = o.read_typetree()
            elif tn == "RectTransform":
                rts[int(o.path_id)] = o.read_typetree()
            elif tn == "CanvasGroup":
                try:
                    tr = o.read_typetree()
                    gpid = int(tr["m_GameObject"]["m_PathID"])
                    cgroups[gpid] = float(tr.get("m_Alpha", 1.0))
                except Exception:
                    pass
            elif tn == "MonoBehaviour":
                try:
                    tr = o.read_typetree()
                    if "m_Sprite" in tr and "m_Color" in tr:
                        gpid = int(tr["m_GameObject"]["m_PathID"])
                        imgs[gpid] = tr
                    elif "m_Padding" in tr and ("m_Spacing" in tr or "m_CellSize" in tr) and int(tr.get("m_Enabled", 1)):
                        gpid = int(tr["m_GameObject"]["m_PathID"])
                        sc_ref = tr.get("m_Script") or {}
                        sc_nm = scripts_by_pid.get(int(sc_ref.get("m_PathID", 0)), "")
                        if "m_CellSize" in tr:
                            ltype = "grid"
                        elif "Vertical" in sc_nm:
                            ltype = "vertical"
                        else:
                            ltype = "horizontal"
                        layout_groups[gpid] = {
                            "type": ltype,
                            "pad": tr.get("m_Padding") or {},
                            "spacing": tr.get("m_Spacing", 0.0),
                            "align": int(tr.get("m_ChildAlignment", 0)),
                            "cell_size": tr.get("m_CellSize"),
                            "constraint": int(tr.get("m_Constraint", 0)),
                            "constraint_count": int(tr.get("m_ConstraintCount", 1)),
                            "reverse": bool(tr.get("m_ReverseArrangement", 0)),
                            "expand_w": bool(tr.get("m_ChildForceExpandWidth", 0)),
                            "control_w": bool(tr.get("m_ChildControlWidth", 0)),
                        }
                    elif ("m_text" in tr or "m_Text" in tr) and ("m_fontSize" in tr or "m_FontData" in tr):
                        gpid = int(tr["m_GameObject"]["m_PathID"])
                        raw_txt = str(tr.get("m_text") if "m_text" in tr else tr.get("m_Text") or "")
                        clean_txt = re.sub(r"<[^>]+>", "", raw_txt).strip()
                        if clean_txt:
                            fs = float(tr.get("m_fontSize") or (tr.get("m_FontData") or {}).get("m_FontSize") or 18)
                            col = tr.get("m_fontColor") or tr.get("m_Color") or {"r": 1, "g": 1, "b": 1, "a": 1}
                            mg = tr.get("m_margin")
                            margin = None
                            if isinstance(mg, dict) and any(abs(float(mg.get(k, 0.0) or 0.0)) > 0.1 for k in ("x", "y", "z", "w")):
                                margin = (
                                    float(mg.get("x", 0.0) or 0.0),
                                    float(mg.get("y", 0.0) or 0.0),
                                    float(mg.get("z", 0.0) or 0.0),
                                    float(mg.get("w", 0.0) or 0.0),
                                )
                            # Extract true horizontal alignment from Unity Text / TextMeshPro
                            t_align = "center"
                            if "m_FontData" in tr:
                                u_al = int((tr.get("m_FontData") or {}).get("m_Alignment", 4))
                                t_align = ("left", "center", "right")[u_al % 3]
                            else:
                                ha = int(tr.get("m_HorizontalAlignment") or 0)
                                if not ha:
                                    ha = int(tr.get("m_textAlignment", 514)) & 0xFF
                                if ha == 1:
                                    t_align = "left"
                                elif ha == 4:
                                    t_align = "right"
                                else:
                                    t_align = "center"
                            texts[gpid] = {
                                "text": clean_txt,
                                "font_size": round(fs, 1),
                                "color": [
                                    round(float(col.get("r", 1)), 3),
                                    round(float(col.get("g", 1)), 3),
                                    round(float(col.get("b", 1)), 3),
                                    round(float(col.get("a", 1)), 3),
                                ],
                                "enabled": int(tr.get("m_Enabled", 1)),
                                "margin": margin,
                                "align": t_align,
                            }
                except Exception:
                    pass

        # Locate target root prefab RectTransform
        target_prefab = sc["prefab"]
        root_rt_pid = None
        for rt_pid, rt in rts.items():
            if int(rt.get("m_Father", {}).get("m_PathID", 0)) == 0:
                gpid = int(rt["m_GameObject"]["m_PathID"])
                if gos.get(gpid, {}).get("m_Name") == target_prefab:
                    root_rt_pid = rt_pid
                    break
        if root_rt_pid is None:
            raise mus.MediaUiError(f"在 {sc['bundle']} 中未找到根节点 {target_prefab}")

        cw = float(sc["canvas_w"])
        ch = float(sc["canvas_h"])
        excl = set(sc.get("exclude_nodes") or ())

        # Helper to collect immediate child texts for friendly labeling
        def _collect_direct_texts(rt_pid: int, depth: int = 0) -> List[str]:
            if depth > 2:
                return []
            r = rts.get(rt_pid)
            if not r:
                return []
            gp = int(r["m_GameObject"]["m_PathID"])
            go = gos.get(gp, {})
            if not go.get("m_IsActive", 1):
                return []
            res_t: List[str] = []
            if gp in texts and texts[gp]["enabled"]:
                res_t.append(texts[gp]["text"])
            for ch_ref in r.get("m_Children") or []:
                res_t.extend(_collect_direct_texts(int(ch_ref["m_PathID"]), depth + 1))
            return res_t

        layers: List[Dict[str, Any]] = []

        # Auto-detect live Year VIP backdrop & Spine from PeakjihadSportsMode prefab manifest deps (future-proof for 2027+!)
        eff_backdrop = dict(sc["backdrop"]) if sc.get("backdrop") else None
        eff_spine = dict(sc["spine_overlay"]) if sc.get("spine_overlay") else None
        if sc.get("auto_detect_yearvip"):
            prefab_deps: List[str] = []
            pf_low = str(sc["prefab"]).lower()
            for rec in dm.asset_records:
                if rec.bundle_id == b.index and pf_low in rec.asset_path.lower():
                    prefab_deps = [dm.bundles[d].name for d in rec.depend_ids if 0 <= d < len(dm.bundles)]
                    break
            # 1) Static backdrop: prefer latest yearvip(\d{4}) static bg (so stale 2026 dep left on Prefab never overrides 2027+)
            det_bg = ""
            cands_bg = []
            for b_it in dm.bundles:
                m_yr = re.match(r"^game_bg_static_yearvip(\d{4})$", b_it.name.lower())
                if m_yr:
                    cands_bg.append((int(m_yr.group(1)), b_it.name))
            if cands_bg:
                cands_bg.sort(reverse=True)
                det_bg = cands_bg[0][1]
            if not det_bg:
                det_bg = next((d for d in prefab_deps if d.lower().startswith("game_bg_static_")), "")
            if det_bg and eff_backdrop:
                m_yr = re.search(r"(\d{4})", det_bg)
                yr_tag = f"{m_yr.group(1)} 年费" if m_yr else "当期年费"
                eff_backdrop["bundle"] = det_bg
                # Prefer yearvipXXXX_bg if present inside the bundle (avoid picking reward popup bg!)
                if m_yr:
                    eff_backdrop["item"] = f"yearvip{m_yr.group(1)}_bg"
                eff_backdrop["label"] = f"巅峰竞技模式 · {yr_tag}大背景 ({det_bg})"

            # 2) Dynamic Spine overlay: prefer prefab's direct yearvip/yearsbg spine dep, else latest yearvip(\d{4}) spine bundle
            det_sp = next(
                (
                    d for d in prefab_deps
                    if d.lower().startswith("game_spinedata_") and ("year" in d.lower() or "vip" in d.lower())
                ),
                "",
            )
            if not det_sp:
                det_sp = next(
                    (
                        d for d in prefab_deps
                        if d.lower().startswith("defaultpackage_share_assets_game_spine_")
                        or d.lower().startswith("game_spinedata_")
                    ),
                    "",
                )
            if not det_sp:
                cands_sp = []
                for b_it in dm.bundles:
                    m_yr = re.search(r"(?:game_spine_yearvip|game_spinedata_)(\d{4})", b_it.name.lower())
                    if m_yr:
                        cands_sp.append((int(m_yr.group(1)), b_it.name))
                if cands_sp:
                    cands_sp.sort(reverse=True)
                    det_sp = cands_sp[0][1]
            if det_sp and eff_spine:
                eff_spine["bundle"] = det_sp
                m_yr = re.search(r"(\d{4})", det_sp)
                yr_num = int(m_yr.group(1)) if m_yr else 0
                yr_tag = f"{yr_num} 年费" if yr_num else "当期年费"
                # 2027+ yearsbg Spine is a full-screen animated background (with `bg` region + floating fish/particles)
                if yr_num >= 2027 or "yearsbg" in det_sp.lower():
                    eff_spine["coverMode"] = True
                    eff_spine["x_ratio"] = 0.5
                    eff_spine["y_ratio"] = 0.5
                # Auto-detect primary Texture2D name inside the spine bundle (e.g. 2026yearsbg / 2027yearsbg)
                b_sp_rec = dm.bundle_by_name.get(det_sp)
                if b_sp_rec:
                    _, dp_sp, _ = ym.bundle_cache_paths(dc, b_sp_rec.fhash)
                    if os.path.isfile(dp_sp):
                        try:
                            info_sp = uap.inspect_bundle_cached(dp_sp, b_sp_rec.fhash)
                            if info_sp.get("standalone_textures"):
                                eff_spine["tex_item"] = info_sp["standalone_textures"][0]["name"]
                        except Exception:
                            pass
                eff_spine["label"] = f"{yr_tag}动态立绘 Spine ({eff_spine['tex_item']})"

        # Optional explicit backdrop (e.g. PetBag starry sky `imgNewCommonBg` or auto-detected Year VIP bg)
        if eff_backdrop:
            bd = eff_backdrop
            bd_b = dm.bundle_by_name.get(bd["bundle"])
            bw, bh = int(cw), int(ch)
            bd_item = bd["item"]
            if bd_b:
                _, bd_sp = _load_bundle_cab_and_sprites(norm, dm, dc, bd["bundle"])
                if bd_sp:
                    matched = next((s for s in bd_sp.values() if s["name"].lower() == bd_item.lower()), None)
                    picked_s = matched or max(bd_sp.values(), key=lambda s: s["w"] * s["h"])
                    bd_item = picked_s["name"]
                    bw, bh = picked_s["w"], picked_s["h"]
            layers.append(
                {
                    "id": f"bd_{bd['bundle']}_{bd_item}",
                    "kind": "image",
                    "node_name": bd_item,
                    "node_path": f"Backdrop/{bd_item}",
                    "label": bd["label"],
                    "x": 0.0,
                    "y": 0.0,
                    "w": cw,
                    "h": ch,
                    "rot_deg": 0.0,
                    "scale_x": 1.0,
                    "scale_y": 1.0,
                    "color": [1.0, 1.0, 1.0, 1.0],
                    "image_type": 0,
                    "border": [0.0, 0.0, 0.0, 0.0],
                    "bundle": bd["bundle"],
                    "item": bd_item,
                    "src_w": bw,
                    "src_h": bh,
                    "editable": True,
                    "is_backdrop": True,
                }
            )

        def _compute_layout_child_rects(
            lg: Dict[str, Any],
            child_pids: List[int],
            px: float,
            py: float,
            pw: float,
            ph: float,
        ) -> Dict[int, Tuple[float, float, float, float]]:
            """Compute exact Unity Horizontal/Vertical/Grid LayoutGroup child rects (top-down canvas coords)."""
            active_kids: List[Tuple[int, float, float]] = []
            for cpid in child_pids:
                cr = rts.get(cpid)
                if not cr:
                    continue
                cgp = int(cr["m_GameObject"]["m_PathID"])
                cgo = gos.get(cgp, {})
                if not cgo.get("m_IsActive", 1):
                    continue
                if str(cgo.get("m_Name") or "") in excl:
                    continue
                cw_k = float(cr["m_SizeDelta"]["x"])
                ch_k = float(cr["m_SizeDelta"]["y"])
                if lg["type"] == "grid" and lg.get("cell_size"):
                    cw_k = float(lg["cell_size"].get("x", cw_k))
                    ch_k = float(lg["cell_size"].get("y", ch_k))
                if cw_k <= 0 or ch_k <= 0:
                    continue
                active_kids.append((cpid, cw_k, ch_k))
            if not active_kids:
                return {}
            if lg.get("reverse"):
                active_kids.reverse()

            pad = lg.get("pad") or {}
            pl = float(pad.get("m_Left", 0))
            pr = float(pad.get("m_Right", 0))
            pt = float(pad.get("m_Top", 0))
            pb = float(pad.get("m_Bottom", 0))
            align = int(lg.get("align", 0))
            v_align = align // 3  # 0=Upper, 1=Middle, 2=Lower
            h_align = align % 3   # 0=Left, 1=Center, 2=Right
            inner_w = max(0.0, pw - pl - pr)
            inner_h = max(0.0, ph - pt - pb)
            out_rects: Dict[int, Tuple[float, float, float, float]] = {}

            if lg["type"] == "horizontal":
                sp = float(lg.get("spacing", 0.0) or 0.0)
                tot_w = sum(k[1] for k in active_kids) + sp * max(0, len(active_kids) - 1)
                extra_each = 0.0
                if lg.get("expand_w") and not lg.get("control_w") and inner_w > tot_w and len(active_kids) > 1:
                    extra_each = (inner_w - tot_w) / len(active_kids)
                    cur_x = px + pl
                elif h_align == 1:
                    cur_x = px + pl + (inner_w - tot_w) * 0.5
                elif h_align == 2:
                    cur_x = px + pw - pr - tot_w
                else:
                    cur_x = px + pl
                for cpid, kw, kh in active_kids:
                    if v_align == 1:
                        cy = py + pt + (inner_h - kh) * 0.5
                    elif v_align == 2:
                        cy = py + ph - pb - kh
                    else:
                        cy = py + pt
                    slot_x = cur_x + (extra_each * 0.5 if extra_each > 0.0 else 0.0)
                    out_rects[cpid] = (slot_x, cy, kw, kh)
                    cur_x += kw + sp + extra_each
            elif lg["type"] == "vertical":
                sp = float(lg.get("spacing", 0.0) or 0.0)
                tot_h = sum(k[2] for k in active_kids) + sp * max(0, len(active_kids) - 1)
                if v_align == 1:
                    cur_y = py + pt + (inner_h - tot_h) * 0.5
                elif v_align == 2:
                    cur_y = py + ph - pb - tot_h
                else:
                    cur_y = py + pt
                for cpid, kw, kh in active_kids:
                    if h_align == 1:
                        cx = px + pl + (inner_w - kw) * 0.5
                    elif h_align == 2:
                        cx = px + pw - pr - kw
                    else:
                        cx = px + pl
                    out_rects[cpid] = (cx, cur_y, kw, kh)
                    cur_y += kh + sp
            elif lg["type"] == "grid":
                sp_obj = lg.get("spacing")
                spx = float(sp_obj.get("x", 0.0)) if isinstance(sp_obj, dict) else float(sp_obj or 0.0)
                spy = float(sp_obj.get("y", 0.0)) if isinstance(sp_obj, dict) else float(sp_obj or 0.0)
                cell_w, cell_h = active_kids[0][1], active_kids[0][2]
                cols = int(lg.get("constraint_count", 0)) if int(lg.get("constraint", 0)) == 1 else max(1, int((inner_w + spx) // max(1.0, cell_w + spx)))
                cols = max(1, cols)
                rows = (len(active_kids) + cols - 1) // cols
                tot_w = cols * cell_w + (cols - 1) * spx
                tot_h = rows * cell_h + (rows - 1) * spy
                sx0 = px + pl + ((inner_w - tot_w) * 0.5 if h_align == 1 else (inner_w - tot_w) if h_align == 2 else 0.0)
                sy0 = py + pt + ((inner_h - tot_h) * 0.5 if v_align == 1 else (inner_h - tot_h) if v_align == 2 else 0.0)
                for idx_k, (cpid, kw, kh) in enumerate(active_kids):
                    r_i = idx_k // cols
                    c_i = idx_k % cols
                    out_rects[cpid] = (sx0 + c_i * (cell_w + spx), sy0 + r_i * (cell_h + spy), kw, kh)
            return out_rects

        def _detect_variant_group(src_bn: str, sp_nm: str, node_nm: str) -> str:
            bnl = src_bn.lower()
            spl = sp_nm.lower()
            nnl = node_nm.lower()
            if bnl == "art_ui_peakjihad_level":
                return "peak_rank_badge"
            if bnl == "art_ui_pettype":
                return "pet_type_icons"
            if bnl == "game_ui_battle":
                if any(k in spl or k in nnl for k in ("imghp", "hpdi", "hpeffect", "petheadbg", "imgpetinfobg")):
                    return "battle_hp_frame"
                if any(k in spl or k in nnl for k in ("diwu", "fifthskill", "lockedskill5")):
                    return "fifth_skill_seal"
                if any(k in spl or k in nnl for k in ("jineng", "normalskill", "lockedskill_")):
                    return "normal_skill_seal"
                if "head_frame" in nnl or "head_kuang" in spl:
                    return "battle_head_frame"
                if any(k in spl or k in nnl for k in ("arrow_white", "arrowleft", "arrowright", "restraint", "kezhi")):
                    return "battle_restraint"
                if spl.startswith("challenger_") or nnl == "flag":
                    return "battle_host_flag"
            if bnl == "art_ui_battleeffect_headframe":
                return "battle_head_frame"
            if bnl == "game_ui_petbag" and spl in ("sex_male", "sex_female", "sex_sexless"):
                return "petbag_sex_icons"
            if bnl == "game_ui_mainpanel":
                if spl in {
                    "center", "autocard", "new_guide", "somua", "petlevel", "pettour", "pettour 1",
                    "skinstore", "dailytask", "battlepassnew", "diamondcard", "markwheel",
                    "originrecall", "newseer", "yearsback", "feedback", "starlight", "privateshop",
                }:
                    return "lobby_left_icons"
            return ""

        pet_type_names = _load_pet_type_names(norm)

        def _walk(
            rt_pid: int,
            px: float,
            py: float,
            pw: float,
            ph: float,
            parent_alpha: float,
            path_prefix: str,
            is_root: bool = False,
            override_rect: Optional[Tuple[float, float, float, float]] = None,
            parent_flip_x: bool = False,
            parent_flip_y: bool = False,
        ) -> None:
            rt = rts.get(rt_pid)
            if not rt:
                return
            gp = int(rt["m_GameObject"]["m_PathID"])
            go = gos.get(gp, {})
            nname = str(go.get("m_Name") or "")
            force_show_battle_flag = (
                scene_id == "battle_main"
                and nname == "flag"
                and "grpHP" in path_prefix
                and "MyInfoPanel" in path_prefix
            )
            if not is_root and not go.get("m_IsActive", 1) and not force_show_battle_flag:
                return
            if not is_root and nname in excl:
                return

            alpha = parent_alpha * cgroups.get(gp, 1.0)
            if alpha <= 0.02:
                return

            piv_x, piv_y = 0.5, 0.5
            if is_root:
                # Root fills design canvas
                rx, ry, rw, rh = 0.0, 0.0, cw, ch
                sx, sy, rot = 1.0, 1.0, 0.0
                cur_flip_x = False
                cur_flip_y = False
            elif override_rect is not None:
                rx, ry, rw, rh = override_rect
                piv_x = float((rt.get("m_Pivot") or {}).get("x", 0.5))
                piv_y = float((rt.get("m_Pivot") or {}).get("y", 0.5))
                ls = rt.get("m_LocalScale") or {"x": 1.0, "y": 1.0}
                sx = float(ls.get("x", 1.0))
                sy = float(ls.get("y", 1.0))
                if abs(sx) < 0.001 or abs(sy) < 0.001:
                    return
                rot = _quat_to_z_deg(rt.get("m_LocalRotation") or {})
                cur_flip_x = parent_flip_x ^ (sx < 0)
                cur_flip_y = parent_flip_y ^ (sy < 0)
            else:
                amin_x = float(rt["m_AnchorMin"]["x"])
                amin_y = float(rt["m_AnchorMin"]["y"])
                amax_x = float(rt["m_AnchorMax"]["x"])
                amax_y = float(rt["m_AnchorMax"]["y"])
                apos_x = float(rt["m_AnchoredPosition"]["x"])
                apos_y = float(rt["m_AnchoredPosition"]["y"])
                sdel_x = float(rt["m_SizeDelta"]["x"])
                sdel_y = float(rt["m_SizeDelta"]["y"])
                piv_x = float(rt["m_Pivot"]["x"])
                piv_y = float(rt["m_Pivot"]["y"])
                ls = rt.get("m_LocalScale") or {"x": 1.0, "y": 1.0}
                sx = float(ls.get("x", 1.0))
                sy = float(ls.get("y", 1.0))
                if abs(sx) < 0.001 or abs(sy) < 0.001:
                    return
                rot = _quat_to_z_deg(rt.get("m_LocalRotation") or {})
                cur_flip_x = parent_flip_x ^ (sx < 0)
                cur_flip_y = parent_flip_y ^ (sy < 0)

                rw = (amax_x - amin_x) * pw + sdel_x
                rh = (amax_y - amin_y) * ph + sdel_y
                piv_ux = (amin_x + (amax_x - amin_x) * piv_x) * pw + apos_x
                piv_uy = (amin_y + (amax_y - amin_y) * piv_y) * ph + apos_y
                left_u = piv_ux - piv_x * rw
                bot_u = piv_uy - piv_y * rh
                if parent_flip_x:
                    # Mirror child horizontal box around parent horizontal center when parent has scale_x < 0!
                    # Handle Unity negative-pivot mirrored text (e.g. OtherInfoPanel/grpHP/txtHp_1 has piv_x=-0.5, apos_x=+26.2)
                    if nname == "txtHp_1" and piv_x < 0:
                        rx = px + 18.0
                    else:
                        rx = px + (pw - (left_u + rw))
                else:
                    rx = px + left_u
                if parent_flip_y:
                    # Mirror child vertical box around parent vertical center when parent has scale_y < 0 (e.g. PetBag 出战精灵)!
                    ry = py + bot_u
                else:
                    ry = py + (ph - (bot_u + rh))

            cur_path = f"{path_prefix}/{nname}" if path_prefix else nname

            # PetBag right-side menu tabs: only `toggle1` (信息) is selected; hide `unselect` on toggle1 and hide `select` on toggle2..6 so icons & labels never double-draw!
            if scene_id in ("petbag_main", "petbag_storage") and "grpMenu/" in cur_path:
                if "grpMenu/toggle1/unselect" in cur_path:
                    return
                if any(f"grpMenu/toggle{k}/select" in cur_path for k in (2, 3, 4, 5, 6)):
                    return
                # In storage view, toggle2 (培养) & toggle4 (刻印) are hidden so remaining 4 tabs stack cleanly like in-game!
                if scene_id == "petbag_storage":
                    if cur_path.endswith("grpMenu/toggle3"):
                        ry -= 74.0
                    elif cur_path.endswith("grpMenu/toggle5"):
                        ry -= 147.0
                    elif cur_path.endswith("grpMenu/toggle6"):
                        ry -= 154.0

            # Peak 6v6 BP bottom ratio toggle: default state is "开启" selected, "关闭" unselected (matches real in-game!)
            if scene_id == "peak_6v6_bp":
                if cur_path.endswith("grpBpRatioButton/open/unselect") or cur_path.endswith("grpBpRatioButton/close/select"):
                    return

            # Emit Image layer if valid & visible
            im = imgs.get(gp)
            if im and int(im.get("m_Enabled", 1)) and rw > 2 and rh > 2:
                sp_ref = im.get("m_Sprite") or {}
                fid = int(sp_ref.get("m_FileID", 0))
                spid = int(sp_ref.get("m_PathID", 0))
                col = im.get("m_Color") or {"r": 1, "g": 1, "b": 1, "a": 1}
                ca = float(col.get("a", 1.0)) * alpha
                if spid != 0 and ca > 0.03 and fid in fileid_to_bundle:
                    src_bn, sp_dict = fileid_to_bundle[fid]
                    sp_info = sp_dict.get(spid)
                    if sp_info and sp_info["name"] and sp_info["name"] not in _SKIP_SPRITE_NAMES:
                        cr = float(col.get("r", 1.0))
                        cg = float(col.get("g", 1.0))
                        cb = float(col.get("b", 1.0))
                        vis_w = abs(rw * sx)
                        vis_h = abs(rh * sy)
                        # Exact Unity pivot-aware localScale bounding box (handles scale_x < 0 with piv_x != 0.5, e.g. 6v6 other/infobg2!)
                        if sx >= 0:
                            vis_x = rx + piv_x * rw * (1.0 - sx)
                        else:
                            vis_x = rx + piv_x * rw - (1.0 - piv_x) * vis_w
                        if sy >= 0:
                            vis_y = ry + (1.0 - piv_y) * rh * (1.0 - sy)
                        else:
                            vis_y = ry + (1.0 - piv_y) * rh - piv_y * vis_h
                        if vis_x + vis_w > -20 and vis_x < cw + 20 and vis_y + vis_h > -20 and vis_y < ch + 20:
                            ctexts = _collect_direct_texts(rt_pid, 0)
                            eff_bn = sp_info.get("atlas_bundle") or src_bn
                            eff_item = sp_info["name"]
                            eff_w = sp_info["w"]
                            eff_h = sp_info["h"]
                            # In real battle HUD, `MyInfoPanel/imgGender` & `OtherInfoPanel/imgGender` display the pet's element/type icon (`art_ui_pettype`), NOT gender!
                            if scene_id == "battle_main" and nname == "imgGender":
                                is_other = "OtherInfoPanel" in cur_path
                                eff_bn = "art_ui_pettype"
                                eff_item = "3" if is_other else "1"  # 吉尔=火(3), 牛牛=草(1)
                                eff_w, eff_h = 40, 40
                                vis_x -= 2.0
                                vis_y -= 2.0
                                vis_w = 22.0
                                vis_h = 22.0
                            elif force_show_battle_flag:
                                eff_bn = "game_ui_battle"
                                eff_item = "challenger_2"
                                eff_w, eff_h = 45, 45
                                vis_y = max(2.0, vis_y)
                            vgrp = _detect_variant_group(eff_bn, eff_item, nname)
                            if eff_bn == "art_ui_pettype":
                                t_cn = (pet_type_names.get(eff_item) or (eff_item, 0))[0]
                                lyr_lbl = f"「{t_cn}」属性图标 ({eff_item})"
                            elif force_show_battle_flag:
                                lyr_lbl = "🚩 实机血条房主小旗子 (challenger_2)"
                            else:
                                lyr_lbl = _friendly_node_label(nname, eff_item, ctexts)
                            ppu_mult = float(im.get("m_PixelsPerUnitMultiplier", 1.0) or 1.0)
                            pres_asp = bool(im.get("m_PreserveAspect", 0))
                            # Square icon containers with tight-cropped atlas sprites (e.g. lobby bottom icons new_jingling/new_jidi)
                            if (
                                not pres_asp
                                and int(im.get("m_Type", 0)) == 0
                                and vis_w <= 150
                                and vis_h <= 150
                                and abs(vis_w - vis_h) <= max(vis_w, vis_h) * 0.25
                                and eff_w > 0
                                and eff_h > 0
                            ):
                                pres_asp = True
                            # PetBag perspective floor grid (`personalInformationMe_ground_backline`, real PNG 2016x345):
                            # In real game it occupies ONLY the bottom ~1/3 floor perspective band (y≈424..640), NOT full 640px height!
                            ground_fade_top = False
                            if scene_id in ("petbag_main", "petbag_storage") and eff_item == "personalInformationMe_ground_backline":
                                vis_x = 0.0
                                vis_w = cw
                                vis_h = round(ch * 0.335, 1)
                                vis_y = round(ch - vis_h, 1)
                                ground_fade_top = True
                            layers.append(
                                {
                                    "id": f"l_{len(layers)}_{eff_item}",
                                    "kind": "image",
                                    "node_name": nname,
                                    "node_path": cur_path,
                                    "label": lyr_lbl,
                                    "x": round(vis_x, 1),
                                    "y": round(vis_y, 1),
                                    "w": round(vis_w, 1),
                                    "h": round(vis_h, 1),
                                    "rot_deg": round(rot, 1),
                                    "scale_x": round(-abs(sx) if cur_flip_x else abs(sx), 3),
                                    "scale_y": round(-abs(sy) if cur_flip_y else abs(sy), 3),
                                    "color": [round(cr, 3), round(cg, 3), round(cb, 3), round(ca, 3)],
                                    "image_type": int(im.get("m_Type", 0)),
                                    "border": sp_info["border"] if (eff_bn == src_bn or sp_info.get("atlas_bundle")) else [0.0, 0.0, 0.0, 0.0],
                                    "ppu": float(sp_info.get("ppu", 100.0) or 100.0),
                                    "ppu_mult": round(ppu_mult, 3),
                                    "preserve_aspect": pres_asp,
                                    "ground_fade_top": ground_fade_top,
                                    "bundle": eff_bn,
                                    "item": eff_item,
                                    "src_w": eff_w,
                                    "src_h": eff_h,
                                    "variant_group": vgrp,
                                    "editable": is_allowed_ui_bundle(eff_bn),
                                }
                            )

            # Emit Text layer for readability (including ContentSizeFitter buttons with sizeDelta=0 & TMP m_margin!)
            tx = texts.get(gp)
            if tx and tx["enabled"] and tx["text"]:
                ta = tx["color"][3] * alpha
                est_fs = float(tx.get("font_size") or 16.0)
                t_rw = rw if rw > 4 else max(48.0, min(220.0, len(tx["text"]) * est_fs * 1.05 + 8.0))
                t_rh = rh if rh > 4 else max(20.0, est_fs * 1.35)
                # Use exact Unity m_Pivot for ContentSizeFitter (sizeDelta=0) text expansion!
                t_rx = rx if rw > 4 else (rx - piv_x * t_rw)
                t_ry = ry if rh > 4 else (ry - (1.0 - piv_y) * t_rh)
                t_align = str(tx.get("align") or "center")
                if rw <= 4:
                    if piv_x <= 0.12:
                        t_align = "left"
                    elif piv_x >= 0.88:
                        t_align = "right"
                    else:
                        t_align = "center"
                mg = tx.get("margin")
                if mg and rw > 4 and rh > 4:
                    ml, mt, mr, mb = mg
                    eff_w_m = t_rw - ml - mr
                    eff_h_m = t_rh - mt - mb
                    if eff_w_m >= 12.0:
                        t_rx += ml
                        t_rw = eff_w_m
                    if eff_h_m >= 12.0:
                        t_ry += mt
                        t_rh = eff_h_m
                if nname == "txtPetName" and rw <= 4 and "OtherInfoPanel" in cur_path:
                    t_rx = rx - t_rw - 74.0
                    t_align = "right"
                elif nname == "txtNo":
                    t_rw = cw * 0.72
                    t_rx = (cw - t_rw) * 0.5
                    t_rh = 36.0
                    t_align = "center"
                elif scene_id == "petbag_storage" and nname == "Placeholder" and "SearchInput" in cur_path:
                    # Keep placeholder clear of right-side clear button (`btndelete` X)
                    t_rx = max(460.0, t_rx - 10.0)
                    t_rw = min(t_rw, 146.0)
                elif scene_id == "petbag_main" and cur_path.endswith("grp3/grp3/txt"):
                    # Match exact horizontal alignment with 特防:/体力: right below it (Prefab had 0.6px drift + full-width colon)
                    t_rx = 995.0
                elif scene_id == "peak_6v6_bp":
                    if nname in ("name1", "name2"):
                        t_ry = 98.0
                    elif nname in ("id1", "id2"):
                        t_ry = 146.5
                    elif nname == "level1":
                        # Right-align cleanly beside myStarIcon (x=549.3) inside purple box
                        t_rx = 547.0 - t_rw
                        t_ry = 142.5
                        t_align = "right"
                    elif nname == "level2":
                        # Left-align cleanly beside enemyStarIcon (x=764..794) inside purple box
                        t_rx = 796.0
                        t_ry = 142.5
                        t_align = "left"
                    elif nname == "wenzi_1":
                        t_ry = 536.0
                        t_rh = 34.0
                        t_align = "center"
                    elif nname == "wenzi":
                        t_align = "center"
                    elif nname == "timeTx":
                        t_ry = 334.0
                        t_align = "center"
                if ta > 0.08 and t_rx + t_rw > 0 and t_rx < cw and t_ry + t_rh > 0 and t_ry < ch:
                    txt_show = tx["text"]
                    if nname == "txtServerID":
                        txt_show = "1704"
                    elif nname == "txtServerName":
                        txt_show = ""
                    elif nname in ("id1", "id2") or re.fullmatch(r"\d{7,11}", txt_show.strip()):
                        txt_show = "67676767"
                    elif re.fullmatch(r"UID[:：]\s*\d{6,12}", txt_show.strip(), re.IGNORECASE):
                        txt_show = "UID:67676767"
                    elif scene_id == "petbag_main" and cur_path.endswith("grp3/grp3/txt") and txt_show == "防御：":
                        txt_show = "防御:"
                    if txt_show:
                        layers.append(
                            {
                                "id": f"t_{len(layers)}",
                                "kind": "text",
                                "node_name": nname,
                                "node_path": cur_path,
                                "text": txt_show,
                                "font_size": 11.5 if nname == "txtNo" else tx["font_size"],
                                "color": [tx["color"][0], tx["color"][1], tx["color"][2], round(ta, 3)],
                                "x": round(t_rx, 1),
                                "y": round(t_ry, 1),
                                "w": round(t_rw, 1),
                                "h": round(t_rh, 1),
                                "align": t_align,
                                "editable": False,
                            }
                        )

            child_pids = [int(ch_ref["m_PathID"]) for ch_ref in (rt.get("m_Children") or [])]
            lg = layout_groups.get(gp)
            lg_rects = _compute_layout_child_rects(lg, child_pids, rx, ry, rw, rh) if lg else {}
            for cpid in child_pids:
                _walk(cpid, rx, ry, rw, rh, alpha, cur_path, False, override_rect=lg_rects.get(cpid), parent_flip_x=cur_flip_x, parent_flip_y=cur_flip_y)

        _walk(root_rt_pid, 0.0, 0.0, cw, ch, 1.0, "", True)
        for extra_pf in sc.get("extra_prefabs") or ():
            for rt_pid2, rt2 in rts.items():
                if int(rt2.get("m_Father", {}).get("m_PathID", 0)) == 0:
                    gpid2 = int(rt2["m_GameObject"]["m_PathID"])
                    if gos.get(gpid2, {}).get("m_Name") == extra_pf:
                        _walk(rt_pid2, 0.0, 0.0, cw, ch, 1.0, "", True)
                        break

        # Synthesize runtime-instantiated Lobby left-column activity icons (matches in-game main lobby)
        if sc.get("lobby_left_icons"):
            sp_by_name = {s["name"]: s for s in local_sprites.values() if s.get("name")}
            base_x = 18.0
            base_y = 132.0
            col_step = 90.0
            row_step = 66.0
            for ico in sc["lobby_left_icons"]:
                sp_i = sp_by_name.get(ico["item"])
                if not sp_i:
                    continue
                sz = float(ico.get("size", 58))
                cx_i = base_x + ico["col"] * col_step + 38.0
                cy_i = base_y + ico["row"] * row_step + 26.0
                layers.append(
                    {
                        "id": f"l_left_{ico['item']}",
                        "kind": "image",
                        "node_name": f"ActivityIcon_{ico['item']}",
                        "node_path": f"LobbyLeft/{ico['label']}",
                        "label": f"「{ico['label']}」({ico['item']})",
                        "x": round(cx_i - sz * 0.5, 1),
                        "y": round(cy_i - sz * 0.5, 1),
                        "w": sz,
                        "h": sz,
                        "rot_deg": 0.0,
                        "scale_x": 1.0,
                        "scale_y": 1.0,
                        "color": [1.0, 1.0, 1.0, 1.0],
                        "image_type": 0,
                        "border": [0.0, 0.0, 0.0, 0.0],
                        "ppu": 100.0,
                        "ppu_mult": 1.0,
                        "preserve_aspect": True,
                        "bundle": sc["bundle"],
                        "item": ico["item"],
                        "src_w": sp_i["w"],
                        "src_h": sp_i["h"],
                        "variant_group": "lobby_left_icons",
                        "editable": True,
                    }
                )
                if not ico.get("hide_text"):
                    layers.append(
                        {
                            "id": f"t_left_{ico['item']}",
                            "kind": "text",
                            "node_name": f"ActivityLabel_{ico['item']}",
                            "node_path": f"LobbyLeft/{ico['label']}/txt",
                            "text": ico["label"],
                            "font_size": 14.5,
                            "color": [1.0, 1.0, 1.0, 0.96],
                            "x": round(cx_i - 44.0, 1),
                            "y": round(cy_i + sz * 0.36, 1),
                            "w": 88.0,
                            "h": 18.0,
                            "editable": False,
                        }
                    )

        # Synthesize runtime-assigned PetBag / Storage section header (`基础属性`) if missing from Prefab texts
        has_baseattr = any(l.get("kind") == "text" and "基础属性" in str(l.get("text") or "") for l in layers)
        if not has_baseattr:
            if scene_id == "petbag_main":
                layers.append({
                    "id": "t_pb_baseattr", "kind": "text", "node_name": "txtBaseAttr", "node_path": "PetBag/BaseAttr",
                    "text": "基础属性", "font_size": 16.5, "color": [0.78, 0.88, 1.0, 0.95],
                    "x": 836.0, "y": 170.0, "w": 84.0, "h": 20.0, "editable": False,
                })
            elif scene_id == "petbag_storage":
                layers.append({
                    "id": "t_st_baseattr", "kind": "text", "node_name": "txtBaseAttr", "node_path": "Storage/BaseAttr",
                    "text": "基础属性", "font_size": 16.5, "color": [0.78, 0.88, 1.0, 0.95],
                    "x": 814.0, "y": 200.0, "w": 84.0, "h": 20.0, "editable": False,
                })

        # Synthesize Login Screen top-left Seer LOGO overlay from StartupPackage
        if sc.get("login_logo_overlay"):
            lo = sc["login_logo_overlay"]
            layers.append(
                {
                    "id": f"l_login_logo_{lo['item']}",
                    "kind": "image",
                    "node_name": lo["item"],
                    "node_path": f"LoginLogo/{lo['item']}",
                    "label": lo["label"],
                    "x": float(lo["x"]),
                    "y": float(lo["y"]),
                    "w": float(lo["w"]),
                    "h": float(lo["h"]),
                    "rot_deg": 0.0,
                    "scale_x": 1.0,
                    "scale_y": 1.0,
                    "color": [1.0, 1.0, 1.0, 1.0],
                    "image_type": 0,
                    "border": [0.0, 0.0, 0.0, 0.0],
                    "ppu": 100.0,
                    "ppu_mult": 1.0,
                    "preserve_aspect": True,
                    "bundle": lo["bundle"],
                    "item": lo["item"],
                    "src_w": 228,
                    "src_h": 88,
                    "variant_group": "",
                    "editable": True,
                }
            )

        # Synthesize Peak 6v6 BP 12v12 Pet Head Grid (`PeakJihadPetHeadItemSkin` exact cell=112x136, spacing=10x6)
        if scene_id == "peak_6v6_bp" and sc.get("bp_demo_pets"):
            sp_by_name = {s["name"]: s for s in local_sprites.values() if s.get("name")}
            sp_head_bg = sp_by_name.get("PeakJihad6V6BanPickMode_headBg")
            sp_attr_bg = sp_by_name.get("peakjihad6v6banpickmode_imgattrbg")
            sp_cost_bg = sp_by_name.get("peakjihad6v6banpickmode_iconbg")
            if sp_head_bg:
                sides = [
                    ("left", 127.0, 186.0, sc["bp_demo_pets"].get("left") or []),
                    ("right", 735.0, 186.0, sc["bp_demo_pets"].get("right") or []),
                ]
                for side_tag, gx0, gy0, plist in sides:
                    for idx_p, pet in enumerate(plist[:12]):
                        row_i = idx_p // 4
                        col_i = idx_p % 4
                        cx0 = gx0 + col_i * 122.0
                        cy0 = gy0 + row_i * 142.0
                        pid_s = str(pet["pid"])
                        pname_full = str(pet["name"])
                        pname_short = (pname_full[:4] + "...") if len(pname_full) > 5 else pname_full
                        ptype_s = str(pet.get("type") or "1")
                        pcost_s = str(pet.get("cost") or "")
                        # 1) Real editable card frame (`PeakJihad6V6BanPickMode_headBg`), carries bp_pet_pid for canvas avatar clipping
                        layers.append({
                            "id": f"l_bp_{side_tag}_{idx_p}_bg",
                            "kind": "image",
                            "node_name": f"PetCard_{side_tag}_{idx_p}",
                            "node_path": f"Peakjihad6v6banpickmode/{side_tag}Grid/Pet_{idx_p}/bg",
                            "label": "「6v6 精灵卡片底框」(PeakJihad6V6BanPickMode_headBg)",
                            "x": round(cx0 + 1.0, 1),
                            "y": round(cy0, 1),
                            "w": 111.0,
                            "h": 136.0,
                            "rot_deg": 0.0,
                            "scale_x": 1.0,
                            "scale_y": 1.0,
                            "color": [1.0, 1.0, 1.0, 1.0],
                            "image_type": 0,
                            "border": [0.0, 0.0, 0.0, 0.0],
                            "ppu": 100.0,
                            "ppu_mult": 1.0,
                            "preserve_aspect": False,
                            "bundle": sc["bundle"],
                            "item": "PeakJihad6V6BanPickMode_headBg",
                            "src_w": sp_head_bg["w"],
                            "src_h": sp_head_bg["h"],
                            "variant_group": "",
                            "editable": True,
                            "bp_pet_pid": pid_s,
                            "bp_head_rect": [round(cx0 + 6.0, 1), round(cy0 + 5.0, 1), 100.0, 100.0],
                        })
                        # 2) Top-right attribute corner ribbon (`peakjihad6v6banpickmode_imgattrbg`)
                        if sp_attr_bg:
                            layers.append({
                                "id": f"l_bp_{side_tag}_{idx_p}_attrbg",
                                "kind": "image",
                                "node_name": "imgAttrBg",
                                "node_path": f"Peakjihad6v6banpickmode/{side_tag}Grid/Pet_{idx_p}/imgAttrBg",
                                "label": "「6v6 卡片属性角标底」(peakjihad6v6banpickmode_imgattrbg)",
                                "x": round(cx0 + 69.0, 1),
                                "y": round(cy0 + 5.0, 1),
                                "w": 37.0,
                                "h": 23.0,
                                "rot_deg": 0.0,
                                "scale_x": 1.0,
                                "scale_y": 1.0,
                                "color": [1.0, 1.0, 1.0, 1.0],
                                "image_type": 0,
                                "border": [0.0, 0.0, 0.0, 0.0],
                                "ppu": 100.0,
                                "ppu_mult": 1.0,
                                "preserve_aspect": False,
                                "bundle": sc["bundle"],
                                "item": "peakjihad6v6banpickmode_imgattrbg",
                                "src_w": sp_attr_bg["w"],
                                "src_h": sp_attr_bg["h"],
                                "variant_group": "",
                                "editable": True,
                                "bp_pet_overlay": True,
                            })
                        # 3) Top-right element/type icon (`art_ui_pettype/<type_id>`)
                        t_cn = (pet_type_names.get(ptype_s) or (ptype_s, 0))[0]
                        layers.append({
                            "id": f"l_bp_{side_tag}_{idx_p}_type",
                            "kind": "image",
                            "node_name": "imgAttr",
                            "node_path": f"Peakjihad6v6banpickmode/{side_tag}Grid/Pet_{idx_p}/imgAttr",
                            "label": f"「{t_cn}」属性图标 ({ptype_s})",
                            "x": round(cx0 + 82.0, 1),
                            "y": round(cy0 + 5.0, 1),
                            "w": 23.0,
                            "h": 23.0,
                            "rot_deg": 0.0,
                            "scale_x": 1.0,
                            "scale_y": 1.0,
                            "color": [1.0, 1.0, 1.0, 1.0],
                            "image_type": 0,
                            "border": [0.0, 0.0, 0.0, 0.0],
                            "ppu": 100.0,
                            "ppu_mult": 1.0,
                            "preserve_aspect": True,
                            "bundle": "art_ui_pettype",
                            "item": ptype_s,
                            "src_w": 40,
                            "src_h": 40,
                            "variant_group": "pet_type_icons",
                            "editable": True,
                            "bp_pet_overlay": True,
                        })
                        # 4) Bottom-left tier/cost hexagon badge (`peakjihad6v6banpickmode_iconbg`) + digit
                        if pcost_s and sp_cost_bg:
                            layers.append({
                                "id": f"l_bp_{side_tag}_{idx_p}_costbg",
                                "kind": "image",
                                "node_name": "mostIconBg",
                                "node_path": f"Peakjihad6v6banpickmode/{side_tag}Grid/Pet_{idx_p}/mostGroup/img",
                                "label": "「6v6 精灵等级/星级角标」(peakjihad6v6banpickmode_iconbg)",
                                "x": round(cx0 + 4.0, 1),
                                "y": round(cy0 + 78.0, 1),
                                "w": 29.0,
                                "h": 32.0,
                                "rot_deg": 0.0,
                                "scale_x": 1.0,
                                "scale_y": 1.0,
                                "color": [1.0, 1.0, 1.0, 1.0],
                                "image_type": 0,
                                "border": [0.0, 0.0, 0.0, 0.0],
                                "ppu": 100.0,
                                "ppu_mult": 1.0,
                                "preserve_aspect": True,
                                "bundle": sc["bundle"],
                                "item": "peakjihad6v6banpickmode_iconbg",
                                "src_w": sp_cost_bg["w"],
                                "src_h": sp_cost_bg["h"],
                                "variant_group": "",
                                "editable": True,
                                "bp_pet_overlay": True,
                            })
                            layers.append({
                                "id": f"t_bp_{side_tag}_{idx_p}_cost",
                                "kind": "text",
                                "node_name": "most",
                                "node_path": f"Peakjihad6v6banpickmode/{side_tag}Grid/Pet_{idx_p}/mostGroup/most",
                                "text": pcost_s,
                                "font_size": 18.0,
                                "color": [0.99, 0.87, 0.52, 1.0],
                                "x": round(cx0 + 4.0, 1),
                                "y": round(cy0 + 81.0, 1),
                                "w": 29.0,
                                "h": 26.0,
                                "align": "center",
                                "editable": False,
                                "bp_pet_overlay": True,
                            })
                        # 5) Bottom pet name label (`txtName`)
                        layers.append({
                            "id": f"t_bp_{side_tag}_{idx_p}_name",
                            "kind": "text",
                            "node_name": "txtName",
                            "node_path": f"Peakjihad6v6banpickmode/{side_tag}Grid/Pet_{idx_p}/txtName",
                            "text": pname_short,
                            "font_size": 14.5,
                            "color": [0.80, 0.90, 1.0, 0.96],
                            "x": round(cx0 + 5.0, 1),
                            "y": round(cy0 + 107.0, 1),
                            "w": 102.0,
                            "h": 24.0,
                            "align": "center",
                            "editable": False,
                            "bp_pet_overlay": True,
                        })

        cached_base = {
            "scene_id": scene_id,
            "title": sc["title"],
            "desc": sc["desc"],
            "bundle": sc["bundle"],
            "prefab": sc["prefab"],
            "canvas_w": int(cw),
            "canvas_h": int(ch),
            "battle_scene_backdrop": bool(sc.get("battle_scene_backdrop")),
            "battle_arena_3d": bool(sc.get("battle_arena_3d")),
            "battle_demo_pets": sc.get("battle_demo_pets"),
            "bp_demo_pets": sc.get("bp_demo_pets"),
            "lobby_bg_backdrop": bool(sc.get("lobby_bg_backdrop")),
            "lobby_spine_backdrop": bool(sc.get("lobby_spine_backdrop")),
            "video_backdrop": sc.get("video_backdrop"),
            "spine_overlay": eff_spine,
            "hp_frame_preview_options": sc.get("hp_frame_preview_options"),
            "sample_pet_overlay": sc.get("sample_pet_overlay"),
            "layers": layers,
        }
        with _CACHE_LOCK:
            if len(_SCENE_LAYOUT_CACHE) > 24:
                _SCENE_LAYOUT_CACHE.clear()
            _SCENE_LAYOUT_CACHE[cache_key] = cached_base

    # Overlay live modified flags from media_ui_state.json (fast, never stale)
    st = mus.load_media_ui_state(data_root)
    mod_by_bi: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for e in st.get("entries") or []:
        bn_e = str(e.get("bundle_name") or "")
        it_e = str(e.get("item") or "")
        if bn_e and it_e:
            mod_by_bi[(bn_e, it_e)] = e

    out_layers = []
    unique_editable = set()
    for lyr in cached_base["layers"]:
        copy_l = dict(lyr)
        if copy_l.get("kind") == "image":
            me = mod_by_bi.get((copy_l["bundle"], copy_l["item"]))
            copy_l["modified"] = me is not None
            copy_l["entry_id"] = (me or {}).get("id", "")
            copy_l["mod_desc"] = (me or {}).get("source_desc", "")
            if copy_l.get("editable"):
                unique_editable.add((copy_l["bundle"], copy_l["item"]))
        out_layers.append(copy_l)

    # Determine live lobby dynamic background state for `mainpanel` linkage
    lobby_bg_live_info = None
    if cached_base.get("lobby_spine_backdrop"):
        bg1_entry = next((e for e in (st.get("entries") or []) if e.get("id") == "lobby_bg_bg1"), None)
        vid_entry = next((e for e in (st.get("entries") or []) if e.get("id") == "lobby_bg_video"), None)
        active_prefix = "BG1"
        active_mode = "official"
        active_label = "默认背景（飞船大厅 · BG1 高清动态）"
        if vid_entry:
            active_mode = "video_mp4"
            active_label = f"🎬 动态 MP4 视频壁纸 ({vid_entry.get('source_desc') or 'MP4'})"
        elif bg1_entry:
            active_mode = str(bg1_entry.get("mode") or "official")
            if active_mode == "official_swap" and bg1_entry.get("source_slot"):
                src_sl = next((x for x in mus.LOBBY_BG_SLOTS if x["id"] == bg1_entry["source_slot"]), None)
                if src_sl:
                    active_prefix = src_sl["prefix"]
                    active_label = f"{src_sl['name']} ({active_prefix} 高清动态 · 已联动)"
            elif active_mode == "custom_image":
                active_label = f"自定义高清壁纸 ({bg1_entry.get('source_desc') or 'BG1'})"
        lobby_bg_live_info = {
            "active_prefix": active_prefix,
            "mode": active_mode,
            "label": active_label,
            "video_active": vid_entry is not None,
            "video_desc": (vid_entry or {}).get("source_desc", ""),
            "options": [
                {"id": "BG1", "label": "默认背景 · 飞船大厅 (BG1)"},
                {"id": "BG2", "label": "悦动星辰 · 演唱会舞台 (BG2)"},
                {"id": "BG3", "label": "古堡晚宴 · 古堡壁炉厅 (BG3)"},
            ],
        }

    return {
        **cached_base,
        "lobby_bg_live_info": lobby_bg_live_info,
        "layers": out_layers,
        "editable_unique_count": len(unique_editable),
    }


def _resolve_bundle_pkg(bundle_name: str) -> str:
    return "StartupPackage" if str(bundle_name or "").strip().lower().startswith("startuppackage_") else DEF_PKG


def extract_any_ui_sprite_png(
    game_root: str,
    bundle_name: str,
    item_name: str,
    *,
    data_root: Optional[str] = None,
    prefer_original: bool = False,
) -> bytes:
    """Fast 3-layer cached PNG extraction for any allowed UI bundle & sprite/texture name."""
    from . import media_ui_studio as mus

    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise mus.MediaUiError("游戏目录无效")
    bn = str(bundle_name or "").strip()
    it = str(item_name or "").strip()
    if not is_allowed_ui_bundle(bn) or not it:
        raise mus.MediaUiError(f"不支持提取的 UI 资源: {bn}/{it}")
    pkg = _resolve_bundle_pkg(bn)
    _, _, _, _, dm = ym.load_package_manifest(norm, pkg)
    _, dc = ym.package_dirs(norm, pkg)
    if pkg == DEF_PKG and "_share_" in bn.lower():
        bn = _resolve_share_atlas_bundle(dm, dc, bn)
    b = dm.bundle_by_name.get(bn)
    if not b:
        raise mus.MediaUiError(f"未找到资源包 {bn}")

    use_dp = ""
    use_hash = b.fhash
    if prefer_original and data_root:
        try:
            st = mus.load_media_ui_state(data_root)
            ob = (st.get("orig_bundles") or {}).get(f"{pkg}:{b.name}")
            if isinstance(ob, dict) and ob.get("orig_fhash"):
                bk = ge.original_bundle_backup_path(data_root, pkg, str(ob["orig_fhash"]))
                if os.path.isfile(bk):
                    use_dp = bk
                    use_hash = str(ob["orig_fhash"])
        except Exception:
            pass

    if not use_dp:
        _, use_dp, _ = ym.bundle_cache_paths(dc, b.fhash)
        if not os.path.isfile(use_dp):
            use_dp = sfx._ensure_cached_bundle_path(norm, pkg, b.name)
    return uap.extract_sprite_or_texture_png_cached(
        use_dp,
        use_hash,
        it,
        data_root=data_root,
        bundle_tag=f"{pkg}:{b.name}",
        allow_bulk=True,
    )


def replace_any_ui_sprite(
    game_root: str,
    data_root: str,
    bundle_name: str,
    item_name: str,
    png_bytes: bytes,
    *,
    fit_mode: str = "stretch",
    label: str = "",
    log: LogFn = print,
) -> Dict[str, Any]:
    """Surgically replace any UI sprite/texture clicked on the visual composer canvas."""
    from . import media_ui_studio as mus

    with mus._LOCK:
        norm = mus._ensure_game_writable(game_root)
        bn = str(bundle_name or "").strip()
        it = str(item_name or "").strip()
        if not is_allowed_ui_bundle(bn) or not it:
            raise mus.MediaUiError(f"不支持修改的 UI 资源: {bn}/{it}")

        pkg = _resolve_bundle_pkg(bn)
        if pkg == DEF_PKG and "_share_" in bn.lower():
            _, _, _, _, _dm_tmp = ym.load_package_manifest(norm, pkg)
            _, _dc_tmp = ym.package_dirs(norm, pkg)
            bn = _resolve_share_atlas_bundle(_dm_tmp, _dc_tmp, bn)

        # If this matches a named STARTUP_IMAGE_SLOTS entry (e.g. LOGO_V250321), delegate cleanly!
        for sl in mus.STARTUP_IMAGE_SLOTS:
            if sl.get("pkg") == pkg and sl.get("bundle") == bn and sl.get("item") == it:
                return mus.replace_startup_image(norm, data_root, sl["id"], png_bytes, label=label, log=log)

        # If this bundle belongs to a named UI_PACK_TARGETS pack, delegate so state stays unified!
        for pid, meta in mus.UI_PACK_TARGETS.items():
            if meta.get("pkg") == pkg and meta.get("bundle") == bn:
                allowed = meta.get("allowed_items")
                if not allowed or it in allowed:
                    return mus.replace_ui_pack_item(
                        norm, data_root, pid, it, png_bytes, fit_mode=fit_mode, label=label, log=log
                    )

        _, dmp, dhp, raw_dm, dm = ym.load_package_manifest(norm, pkg)
        _, dc = ym.package_dirs(norm, pkg)
        b = dm.bundle_by_name.get(bn)
        if not b:
            raise mus.MediaUiError(f"未找到资源包 {bn}")
        _, dp, _ = ym.bundle_cache_paths(dc, b.fhash)
        if not os.path.isfile(dp):
            dp = sfx._ensure_cached_bundle_path(norm, pkg, b.name)
        ge.preserve_original_bundle(data_root, pkg, b.fhash, dp)

        st = mus.load_media_ui_state(data_root)
        orig_rec = mus._record_orig_bundle(st, pkg, b.name, b.fhash, b.fcrc, b.fsize)

        with open(dp, "rb") as f:
            cur_bytes = f.read()
        new_bytes, patched = uap.patch_sprites_and_textures_in_bundle(
            cur_bytes, {it: png_bytes}, fit_mode=fit_mode or "stretch"
        )
        nfh, nfc, nfs = mus._write_cache_bundle(dc, new_bytes)
        new_dm_raw = ym.patch_manifest_bytes(raw_dm, [(b, nfh, nfc, nfs)])
        ge.atomic_write_bytes(dmp, new_dm_raw)
        ge.atomic_write_bytes(dhp, ym.compute_md5(new_dm_raw).encode("ascii"))

        for _se in st["entries"]:
            if _se.get("pkg") == pkg and _se.get("bundle_name") == bn:
                _se["new_fhash"] = nfh

        eid = f"uic_{bn}__{it}"
        cached_png = mus._cache_media_source(data_root, eid, png_bytes, ".png")
        src_desc = label.strip() or "自定义贴图"
        st["entries"] = [e for e in st["entries"] if e.get("id") != eid]
        st["entries"].append(
            {
                "id": eid,
                "kind": "ui_canvas_sprite",
                "label": f"界面拼图 · {it} ({bn})",
                "source_desc": src_desc,
                "cache_path": cached_png,
                "fit_mode": fit_mode or "stretch",
                "pkg": pkg,
                "bundle_name": bn,
                "item": it,
                "orig_fhash": orig_rec["orig_fhash"],
                "new_fhash": nfh,
                "updated_at": mus._now_str(),
            }
        )
        mus.save_media_ui_state(data_root, st)
        log(f"[可视化拼图换肤] 已替换 {bn}/{it} <- {src_desc}")
        return {"id": eid, "bundle": bn, "item": it, "new_fhash": nfh, "patched": patched}


# ---------------------------------------------------------------------------
# Slot Variants (All Possible Assets Appearing in the Same UI Slot) & Spine Overlay
# ---------------------------------------------------------------------------
_PEAK_RANK_LABELS: Dict[str, str] = {
    "1": "学徒段位徽章",
    "2": "猛将段位徽章",
    "3": "天骄段位徽章",
    "4": "王者段位徽章",
    "5": "圣皇段位徽章",
    "6": "宇宙圣皇徽章（百星）",
    "1001": "特殊/纪念段位徽章 (#1001)",
}

_FIFTH_SEAL_LABELS: Dict[str, str] = {
    "diwu 1": "第五技能金色底板（常规态）",
    "diwubg": "第五技能底座光圈",
    "Diwumask": "第五技能禁用灰暗遮罩（PP 耗尽不可用态）",
    "battle_lockedskill5_imge_lockskillmask_1": "第五技能封印遮罩 #1（通用锁链）",
    "battle_lockedskill5_imge_lockskillmask_2": "第五技能封印遮罩 #2（嬴政专属封印）",
    "battle_lockedskill5_imge_lockskillmask_3": "第五技能封印遮罩 #3",
    "battle_lockedskill5_imge_lockskillmask_4": "第五技能封印遮罩 #4",
    "battle_lockedskill5_imge_lockskillmask_5": "第五技能封印遮罩 #5",
    "battle_lockedskill5_imge_lockskillmask_6": "第五技能封印遮罩 #6",
}

_NORMAL_SEAL_LABELS: Dict[str, str] = {
    "jineng 1": "常规技能蓝色卡片底板",
    "jineng1_Vfx": "常规技能选中流光特效",
    "battle_lockedskill_imge_lockskillmask_1": "常规技能封印遮罩 #1",
    "battle_lockedskill_imge_lockskillmask_2": "常规技能封印遮罩 #2",
    "battle_lockedskill_imge_lockskillmask_3": "常规技能封印遮罩 #3",
    "battle_lockedskill_imge_lockskillmask_4": "常规技能封印遮罩 #4",
}

_HP_FRAME_SKIN_ITEMS: List[Tuple[str, str, str]] = [
    ("game_ui_battle", "imgHp1", "默认初始血条（红蓝经典单条）"),
    ("art_ui_hpframe_1", "1", "血条皮肤 #1（基础蓝边装饰框）"),
    ("art_ui_hpframe_2", "2", "血条皮肤 #2（蝶翼紫粉光影血条）"),
    ("art_ui_hpframe_3", "3", "血条皮肤 #3（金羽星芒血条）"),
]

_HP_FRAME_SUB_GROUPS: List[Dict[str, Any]] = [
    {
        "sub_id": "sub_hp_bar",
        "title": "⚡ 特殊机制次级血条（如混元天尊 · 可叠加在任意血条皮肤下）",
        "desc": "仅混元天尊等特殊机制精灵显示在主血条下方；点击「👁️ 预览」可实时开关次级黄条叠加效果，并适配当前任意血条皮肤！",
        "items": [
            ("game_ui_battle", "imgHp4 1", "混元次级血条 · 黄色填充条"),
            ("game_ui_battle", "imgHpdi4", "混元次级血条 · 底槽"),
        ],
    },
    {
        "sub_id": "hpframe3_parts",
        "title": "🧩 血条皮肤 #3 附带拆分挂件贴图（归属金羽星芒皮肤，非独立血条）",
        "desc": "以下为「金羽星芒血条 (#3)」的独立拆件挂图，可单独替换或导出：",
        "items": [
            ("art_ui_hpframe_3", "3_1", "皮肤 #3 拆分挂件 · 末端金星 (3_1)"),
            ("art_ui_hpframe_3", "3-2", "皮肤 #3 拆分挂件 · 末端蝶翼 (3-2)"),
        ],
    },
]

_BATTLE_HOST_FLAG_ITEMS: List[Tuple[str, str, str]] = [
    ("game_ui_battle", "challenger_2", "🚩 实机血条房主小旗子（游戏实际生效 · challenger_2）"),
    ("game_ui_battle", "challenger_0", "🛡️ 同包备用/历史盾牌旗（challenger_0）"),
    ("game_ui_battle", "challenger_1", "⚔️ 同包备用/历史小剑旗（challenger_1）"),
]

_BATTLE_RESTRAINT_ITEMS: List[Tuple[str, str, str]] = [
    ("game_ui_battle", "battle_imge_restraint_arrow_imge_4", "🔴 红色克制箭头（高倍克制 >>）"),
    ("game_ui_battle", "battle_imge_restraint_arrow_imge_3", "🟠 橙色克制箭头（克制 >>）"),
    ("game_ui_battle", "battle_imge_restraint_arrow_imge_1", "🩵 青蓝普通箭头（普通 >>）"),
    ("game_ui_battle", "battle_imge_restraint_arrow_imge_0", "🔵 浅蓝微弱箭头（微弱 >>）"),
    ("game_ui_battle", "battle_imge_restraint_arrow_imge_2", "🔵 深蓝微弱箭头（低倍微弱 >>）"),
    ("game_ui_battle", "arrow_white", "⚪ 顶部白灰方向底箭（arrow_white）"),
    ("game_ui_battle", "battle_imge_restraint_words_imge_24", "🔴 4倍 克制（红字标）"),
    ("game_ui_battle", "battle_imge_restraint_words_imge_23", "🔴 2.75倍 克制（红字标）"),
    ("game_ui_battle", "battle_imge_restraint_words_imge_22", "🔴 2.625倍 克制（红字标）"),
    ("game_ui_battle", "battle_imge_restraint_words_imge_21", "🔴 2.5倍 克制（红字标）"),
    ("game_ui_battle", "battle_imge_restraint_words_imge_20", "🔴 2.375倍 克制（红字标）"),
    ("game_ui_battle", "battle_imge_restraint_words_imge_19", "🔴 2.25倍 克制（红字标）"),
    ("game_ui_battle", "battle_imge_restraint_words_imge_18", "🔴 2.125倍 克制（红字标）"),
    ("game_ui_battle", "battle_imge_restraint_words_imge_17", "🟠 2倍 克制（橙字标）"),
    ("game_ui_battle", "battle_imge_restraint_words_imge_16", "🟠 1.5倍 克制（橙字标）"),
    ("game_ui_battle", "battle_imge_restraint_words_imge_15", "🟠 1.375倍 克制（橙字标）"),
    ("game_ui_battle", "battle_imge_restraint_words_imge_14", "🟠 1.25倍 克制（橙字标）"),
    ("game_ui_battle", "battle_imge_restraint_words_imge_13", "🟠 1.125倍 克制（橙字标）"),
    ("game_ui_battle", "battle_imge_restraint_words_imge_12", "🩵 1倍 普通（蓝字标）"),
    ("game_ui_battle", "battle_imge_restraint_words_imge_11", "🔵 0.875倍 微弱（蓝字标）"),
    ("game_ui_battle", "battle_imge_restraint_words_imge_10", "🔵 0.813倍 微弱（蓝字标）"),
    ("game_ui_battle", "battle_imge_restraint_words_imge_9", "🔵 0.75倍 微弱（蓝字标）"),
    ("game_ui_battle", "battle_imge_restraint_words_imge_8", "🔵 0.688倍 微弱（蓝字标）"),
    ("game_ui_battle", "battle_imge_restraint_words_imge_7", "🔵 0.625倍 微弱（蓝字标）"),
    ("game_ui_battle", "battle_imge_restraint_words_imge_6", "🔵 0.563倍 微弱（蓝字标）"),
    ("game_ui_battle", "battle_imge_restraint_words_imge_5", "🔵 0.5倍 微弱（蓝字标）"),
    ("game_ui_battle", "battle_imge_restraint_words_imge_4", "🔵 0.438倍 微弱（蓝字标）"),
    ("game_ui_battle", "battle_imge_restraint_words_imge_3", "🔵 0.375倍 微弱（蓝字标）"),
    ("game_ui_battle", "battle_imge_restraint_words_imge_3_", "🔵 0.325倍 微弱（蓝字标）"),
    ("game_ui_battle", "battle_imge_restraint_words_imge_2", "🔵 0.25倍 微弱（蓝字标）"),
    ("game_ui_battle", "battle_imge_restraint_words_imge_1", "🔵 0.125倍 微弱（蓝字标）"),
    ("game_ui_battle", "battle_imge_restraint_words_imge_0", "⚪ 0倍 无效（灰蓝标）"),
    ("game_ui_battle", "kezhibg", "克制弹窗底条（kezhibg）"),
]

_LOBBY_LEFT_ICON_ITEMS: List[Tuple[str, str, str]] = [
    ("game_ui_mainpanel", "center", "活动中心图标"),
    ("game_ui_mainpanel", "autocard", "群星牌入口图标"),
    ("game_ui_mainpanel", "new_guide", "航行指南图标"),
    ("game_ui_mainpanel", "somua", "苏摩庄园入口图标"),
    ("game_ui_mainpanel", "petLevel", "精灵获得图标"),
    ("game_ui_mainpanel", "petTour", "传奇扭蛋机图标（蓝）"),
    ("game_ui_mainpanel", "petTour 1", "传奇扭蛋机图标（橙）"),
    ("game_ui_mainpanel", "skinStore", "皮肤商城图标"),
    ("game_ui_mainpanel", "markWheel", "刻印轮盘入口图标"),
    ("game_ui_mainpanel", "dailyTask", "日常任务图标"),
    ("game_ui_mainpanel", "battlepassnew", "星际通行证图标"),
    ("game_ui_mainpanel", "diamondCard", "钻石月卡图标"),
    ("game_ui_mainpanel", "originrecall", "起源回忆图标"),
    ("game_ui_mainpanel", "newSeer", "新兵/赛尔福利图标"),
    ("game_ui_mainpanel", "newBrave_head", "勇者/谱尼入口图标"),
    ("game_ui_mainpanel", "starlight", "星光/三主宠图标"),
    ("game_ui_mainpanel", "yearsback", "回归/签到日历图标"),
    ("game_ui_mainpanel", "privateShop", "特惠商城图标"),
    ("game_ui_mainpanel", "feedback", "意见反馈图标"),
]


def get_variant_group_items(game_root: str, data_root: str, group_id: str) -> Dict[str, Any]:
    """Return all possible variant assets that can appear in the same UI slot."""
    from . import media_ui_studio as mus

    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise mus.MediaUiError("请先选择有效的游戏目录")
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, dc = ym.package_dirs(norm, DEF_PKG)
    st = mus.load_media_ui_state(data_root)
    mod_by_bi = {
        (str(e.get("bundle_name") or ""), str(e.get("item") or "")): e
        for e in (st.get("entries") or [])
        if e.get("bundle_name") and e.get("item")
    }

    gid = str(group_id or "").strip()
    title = "同位置全部可能出现的变体"
    desc = ""
    jump_action = None
    candidates: List[Tuple[str, str, str]] = []  # (bundle, item, label)

    if gid == "peak_rank_badge":
        title = "🏆 巅峰段位徽章 · 同位置全部 7 阶段位图标"
        desc = "👆 点击任意卡片可在上方画布实时切换该段位预览，点击「换图」即可直接替换！"
        _, spm = _load_bundle_cab_and_sprites(norm, dm, dc, "art_ui_peakjihad_level")
        order = ["1", "2", "3", "4", "5", "6", "1001"]
        names = sorted(
            {s["name"] for s in spm.values() if s["name"]},
            key=lambda n: (order.index(n) if n in order else 999, n),
        )
        for nm in names:
            candidates.append(("art_ui_peakjihad_level", nm, _PEAK_RANK_LABELS.get(nm, f"段位徽章 #{nm}")))
    elif gid == "battle_hp_frame":
        title = "❤️ 官方可替换血条皮肤"
        desc = "👆 共 4 款独立血条样式（默认 + 3 款官方可替换皮肤），点击「👁️ 预览」即时切换；默认血条基础图层可直接在上方的命中层列表里换图。"
        candidates = list(_HP_FRAME_SKIN_ITEMS)
    elif gid == "fifth_skill_seal":
        title = "🔥 第五技能底板 & 全部 6 款专属封印遮罩"
        desc = "👆 点击任意封印遮罩卡片可在上方第五技能槽实时叠加预览（含嬴政专属封印等），点击「换图」直接替换！"
        for it_nm, lbl in _FIFTH_SEAL_LABELS.items():
            candidates.append(("game_ui_battle", it_nm, lbl))
    elif gid == "normal_skill_seal":
        title = "⚡ 常规技能底板 & 全部 4 款封印遮罩"
        desc = "👆 点击任意封印遮罩卡片可在上方常规技能槽实时叠加预览，点击「换图」直接替换！"
        for it_nm, lbl in _NORMAL_SEAL_LABELS.items():
            candidates.append(("game_ui_battle", it_nm, lbl))
    elif gid == "battle_restraint":
        title = "⚔️ 克制倍数箭头 & 全部红/橙/蓝克制与微弱标（含大红克制）"
        desc = "👆 点击任意克制箭头或红字/橙字/蓝字倍数标，可在上方顶部克制区实时切换预览并直接替换！"
        candidates = list(_BATTLE_RESTRAINT_ITEMS)
    elif gid == "battle_host_flag":
        title = "🚩 血条房主小旗子（改 challenger_2 即全局生效）"
        desc = "👆 游戏实机左右双方房主都共用同一张「challenger_2」（45×45）；另外两款带盾/剑的是同图集里的备用/历史素材，直接替换第 1 项 challenger_2 即可在实战中生效！"
        candidates = list(_BATTLE_HOST_FLAG_ITEMS)
    elif gid == "lobby_left_icons":
        title = "✨ 大厅左侧全部常驻 & 活动入口图标"
        desc = "👆 点击任意图标可在上方画布预览替换，支持一键自定义活动中心/群星牌/苏摩庄园/皮肤商城等图标！"
        candidates = list(_LOBBY_LEFT_ICON_ITEMS)
    elif gid == "petbag_sex_icons":
        title = "⚧️ 精灵性别图标（全部 3 款 · 雄性 / 雌性 / 无性别）"
        desc = "精灵背包信息栏顶部按精灵性别切换显示以下 3 款图标，点「👁️ 预览」可实时切换试看，点「🖼️ 替换」直接回填进 game_ui_petbag 图集！"
        candidates = [
            ("game_ui_petbag", "sex_male", "♂ 雄性图标 (sex_male)"),
            ("game_ui_petbag", "sex_female", "♀ 雌性图标 (sex_female)"),
            ("game_ui_petbag", "sex_sexless", "⚪ 无性别图标 (sex_sexless)"),
        ]
    elif gid == "battle_head_frame":
        title = "🖼️ 战斗头像框 & 214 款精灵专属头像框"
        desc = "说明：左侧金色方框为默认头像外框（119×119），右侧白色柔光（50×50）是右上角「波」魂印徽章的底光托盘；点第 3 项可直接拉取 214 款专属头像框实时试戴预览！"
        candidates = [
            ("game_ui_battle", "battle_sp_head_kuang", "默认金色战斗头像框（外框）"),
            ("game_ui_battle", "battle_sp_head_kuang 1", "右上角魂印圆标底光（波标托底）"),
        ]
        jump_action = {"label": "📂 打开专属头像框专页 (214款)", "sub": "headframe", "has_headframe_drawer": True}
    elif gid == "pet_type_icons":
        title = "🔥 全部精灵 & 技能属性图标（art_ui_pettype）"
        desc = "血条顶栏、第五技能、常规技能与精灵背包共用这套属性图集！可搜中文属性名或序号（如 混沌 / 圣灵 / 草 / 火 / 属性）实时切换预览并直接换图。"
        jump_action = {"label": "📂 打开属性图标专页 (142款)", "sub": "pettype"}
        pt_names = _load_pet_type_names(norm)
        b_pt = dm.bundle_by_name.get("art_ui_pettype")
        if b_pt:
            _, dp_pt, _ = ym.bundle_cache_paths(dc, b_pt.fhash)
            if os.path.isfile(dp_pt):
                info_pt = uap.inspect_bundle_cached(dp_pt, b_pt.fhash)
                all_keys = list((info_pt.get("sprites") or {}).keys())

                def _pt_sort_key(k: str) -> Tuple[int, int, str]:
                    if k == "prop":
                        return (0, 0, k)
                    cn_i, is_d = pt_names.get(k, ("", 0))
                    is_num = k.isdigit()
                    num_v = int(k) if is_num else 99999
                    # Single-element types first (0), then dual-element (1), then misc (2)
                    grp_ord = (0 if is_d == 0 else 1) if cn_i else 2
                    return (grp_ord, num_v, k)

                for k in sorted(all_keys, key=_pt_sort_key):
                    cn_i, is_d = pt_names.get(k, ("", 0))
                    lbl = f"{cn_i} (#{k})" if cn_i else f"属性图标 #{k}"
                    candidates.append(("art_ui_pettype", k, lbl))

    # Cache inspected bundle dimensions
    insp_cache: Dict[str, Dict[str, Any]] = {}

    def _build_item_list(cands: List[Tuple[str, str, str]]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for bn, it, lbl in cands:
            b = dm.bundle_by_name.get(bn)
            if not b:
                continue
            _, dp, _ = ym.bundle_cache_paths(dc, b.fhash)
            if not os.path.isfile(dp):
                continue
            info = insp_cache.get(bn)
            if info is None:
                info = uap.inspect_bundle_cached(dp, b.fhash)
                insp_cache[bn] = info
            w, h = 0, 0
            if it in info["sprites"]:
                w, h = info["sprites"][it]["width"], info["sprites"][it]["height"]
            else:
                for tm in info["standalone_textures"]:
                    if tm["name"] == it:
                        w, h = tm["width"], tm["height"]
                        break
            if w <= 0 or h <= 0:
                continue
            me = mod_by_bi.get((bn, it))
            out.append(
                {
                    "bundle": bn,
                    "item": it,
                    "label": lbl,
                    "src_w": w,
                    "src_h": h,
                    "modified": me is not None,
                    "entry_id": (me or {}).get("id", ""),
                    "mod_desc": (me or {}).get("source_desc", ""),
                }
            )
        return out

    pt_names_meta = _load_pet_type_names(norm) if gid == "pet_type_icons" else {}
    items = _build_item_list(candidates)
    if gid == "pet_type_icons":
        for it_obj in items:
            cn_i, is_d = pt_names_meta.get(it_obj["item"], ("", 0))
            it_obj["type_cn"] = cn_i
            it_obj["is_double"] = bool(is_d)
    sub_groups_out: List[Dict[str, Any]] = []
    if gid == "battle_hp_frame":
        for sg in _HP_FRAME_SUB_GROUPS:
            sg_items = _build_item_list(sg["items"])
            if sg_items:
                sub_groups_out.append(
                    {
                        "sub_id": sg["sub_id"],
                        "title": sg["title"],
                        "desc": sg["desc"],
                        "items": sg_items,
                    }
                )

    return {
        "group_id": gid,
        "title": title,
        "desc": desc,
        "jump_action": jump_action,
        "searchable": gid == "pet_type_icons",
        "items": items,
        "sub_groups": sub_groups_out,
    }


def extract_spine_bundle_asset(
    game_root: str,
    bundle_name: str,
    kind: str,
    *,
    prefix: str = "",
) -> Tuple[bytes, str]:
    """Safely extract `.skel`/`.json`, `.atlas`, or `.png` from a Spine UI bundle
    (e.g. 2026年费立绘 or `game_spine_mainpanel` BG1/BG2/BG3)."""
    import io as _io
    import struct as _struct
    from . import media_ui_studio as mus

    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise mus.MediaUiError("游戏目录无效")
    bn = str(bundle_name or "").strip()
    low_bn = bn.lower()
    if not (
        low_bn.startswith("defaultpackage_share_assets_game_spine_")
        or low_bn.startswith("game_spinedata_")
        or low_bn == "game_spine_mainpanel"
    ):
        raise mus.MediaUiError(f"不支持提取 Spine 的资源包: {bn}")
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, dc = ym.package_dirs(norm, DEF_PKG)
    b = dm.bundle_by_name.get(bn)
    if not b:
        raise mus.MediaUiError(f"未找到 Spine 包 {bn}")
    _, dp, _ = ym.bundle_cache_paths(dc, b.fhash)
    if not os.path.isfile(dp):
        dp = sfx._ensure_cached_bundle_path(norm, DEF_PKG, b.name)

    with open(dp, "rb") as f:
        u = UnityPy.load(f.read())

    k = str(kind or "").strip().lower()
    pfx = str(prefix or "").strip()
    pfx_l = pfx.lower()

    if k in ("skel", "atlas"):
        for o in u.objects:
            if o.type.name == "TextAsset":
                raw_ta = o.get_raw_data()
                nlen = _struct.unpack_from("<I", raw_ta, 0)[0]
                nm = raw_ta[4 : 4 + nlen].decode("utf-8", errors="ignore")
                nml = nm.lower()
                matched = False
                if k == "atlas":
                    if pfx_l:
                        matched = nml == f"{pfx_l}.atlas" or nml == f"{pfx_l}.atlas.txt"
                    else:
                        matched = ".atlas" in nml
                else:
                    if pfx_l:
                        matched = nml == pfx_l or nml == f"{pfx_l}.skel" or nml == f"{pfx_l}.json"
                    else:
                        matched = ".skel" in nml or (".atlas" not in nml and ".json" in nml)
                if matched:
                    pos = 4 + ((nlen + 3) & ~3)
                    slen = _struct.unpack_from("<I", raw_ta, pos)[0]
                    payload = raw_ta[pos + 4 : pos + 4 + slen]
                    if k == "atlas":
                        ctype = "text/plain; charset=utf-8"
                    else:
                        is_json = payload.lstrip()[:1] == b"{"
                        ctype = "application/json; charset=utf-8" if is_json else "application/octet-stream"
                    return payload, ctype
        raise mus.MediaUiError(f"{bn} 中未找到 {pfx or ''} {k}")
    elif k == "png":
        for o in u.objects:
            if o.type.name == "Texture2D":
                d = o.read()
                if pfx_l and str(getattr(d, "m_Name", "") or "").lower() != pfx_l:
                    continue
                img = d.image
                buf = _io.BytesIO()
                img.save(buf, format="PNG")
                return buf.getvalue(), "image/png"
        raise mus.MediaUiError(f"{bn} 中未找到 Texture2D {pfx}")
    raise mus.MediaUiError(f"不支持的资源类型: {k}")


# ---------------------------------------------------------------------------
# Real-Time 3D Battle Arena (`Scene_SC_PVE`) Mesh & Camera Extractor (Zero External Deps)
# ---------------------------------------------------------------------------
_ARENA_3D_CACHE: Dict[Tuple[str, str, str], Dict[str, Any]] = {}


def _mat4_mul(a: List[float], b: List[float]) -> List[float]:
    out = [0.0] * 16
    for r in range(4):
        for c in range(4):
            out[r * 4 + c] = (
                a[r * 4 + 0] * b[0 * 4 + c]
                + a[r * 4 + 1] * b[1 * 4 + c]
                + a[r * 4 + 2] * b[2 * 4 + c]
                + a[r * 4 + 3] * b[3 * 4 + c]
            )
    return out


def _trs_to_mat4(pos: Dict[str, Any], rot: Dict[str, Any], scl: Dict[str, Any]) -> List[float]:
    """Row-major 4x4 TRS matrix in Unity left-handed coordinates."""
    px, py, pz = float(pos.get("x", 0.0)), float(pos.get("y", 0.0)), float(pos.get("z", 0.0))
    qx, qy, qz, qw = float(rot.get("x", 0.0)), float(rot.get("y", 0.0)), float(rot.get("z", 0.0)), float(rot.get("w", 1.0))
    sx, sy, sz = float(scl.get("x", 1.0)), float(scl.get("y", 1.0)), float(scl.get("z", 1.0))
    xx, yy, zz = qx * qx, qy * qy, qz * qz
    xy, xz, yz = qx * qy, qx * qz, qy * qz
    wx, wy, wz = qw * qx, qw * qy, qw * qz
    return [
        (1.0 - 2.0 * (yy + zz)) * sx, 2.0 * (xy - wz) * sy, 2.0 * (xz + wy) * sz, px,
        2.0 * (xy + wz) * sx, (1.0 - 2.0 * (xx + zz)) * sy, 2.0 * (yz - wx) * sz, py,
        2.0 * (xz - wy) * sx, 2.0 * (yz + wx) * sy, (1.0 - 2.0 * (xx + yy)) * sz, pz,
        0.0, 0.0, 0.0, 1.0,
    ]


def _transform_point(m: List[float], x: float, y: float, z: float) -> Tuple[float, float, float]:
    return (
        m[0] * x + m[1] * y + m[2] * z + m[3],
        m[4] * x + m[5] * y + m[6] * z + m[7],
        m[8] * x + m[9] * y + m[10] * z + m[11],
    )


def _transform_dir(m: List[float], x: float, y: float, z: float) -> Tuple[float, float, float]:
    nx = m[0] * x + m[1] * y + m[2] * z
    ny = m[4] * x + m[5] * y + m[6] * z
    nz = m[8] * x + m[9] * y + m[10] * z
    ln = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
    return nx / ln, ny / ln, nz / ln


def extract_battle_arena_3d_scene(game_root: str) -> Dict[str, Any]:
    """Extract real 3D meshes, transforms & MainCamera from `Scene_SC_PVE` for live WebGL preview."""
    import array as _array
    import base64 as _b64
    from . import media_ui_studio as mus

    norm = ge.normalize_game_root(game_root)
    if not norm:
        raise mus.MediaUiError("游戏目录无效")
    _, _, _, _, dm = ym.load_package_manifest(norm, DEF_PKG)
    _, dc = ym.package_dirs(norm, DEF_PKG)

    # Check if user switched battle scene to custom 2D wallpaper mode
    if mus._is_battle_scene_live_2d_wallpaper(dm, dc):
        return {"mode": "wallpaper_2d"}

    b_pve = dm.bundle_by_name.get(mus.BATTLE_SCENE_BUNDLE)
    b_mod = dm.bundle_by_name.get("defaultpackage_share_assets_art_environmental_model.bundle")
    b_mat = dm.bundle_by_name.get(mus.BATTLE_ENV_MAT_BUNDLE)
    b_tex = dm.bundle_by_name.get(mus.BATTLE_ENV_TEX_BUNDLE)
    if not (b_pve and b_mod and b_mat and b_tex):
        return {"mode": "skybox_only"}

    ck = (os.path.abspath(norm), b_pve.fhash, b_mod.fhash)
    with _CACHE_LOCK:
        hit = _ARENA_3D_CACHE.get(ck)
        if hit is not None:
            return hit

    def _ensure_p(b_rec: ym.BundleRecord) -> str:
        _, p_loc, _ = ym.bundle_cache_paths(dc, b_rec.fhash)
        if not os.path.isfile(p_loc):
            p_loc = sfx._ensure_cached_bundle_path(norm, DEF_PKG, b_rec.name)
        return p_loc

    p_pve = _ensure_p(b_pve)
    p_mod = _ensure_p(b_mod)
    p_mat = _ensure_p(b_mat)
    p_tex = _ensure_p(b_tex)

    # 1. Texture PathID -> Texture Name
    with open(p_tex, "rb") as f:
        env_tex = UnityPy.load(f.read())
    tex_by_pid: Dict[int, str] = {}
    for o in env_tex.objects:
        if o.type.name == "Texture2D":
            try:
                tex_by_pid[int(o.path_id)] = str(o.read().m_Name or "")
            except Exception:
                pass

    # 2. Material PathID -> full Unity shader properties (colors, emission, rim/fresnel, smoothness)
    with open(p_mat, "rb") as f:
        env_mat = UnityPy.load(f.read())
    mat_by_pid: Dict[int, Dict[str, Any]] = {}

    def _rgba(cmap: Dict[str, Any], key: str, default: List[float]) -> List[float]:
        c = cmap.get(key)
        if not isinstance(c, dict):
            return list(default)
        return [
            round(float(c.get("r", default[0])), 4),
            round(float(c.get("g", default[1])), 4),
            round(float(c.get("b", default[2])), 4),
            round(float(c.get("a", default[3] if len(default) > 3 else 1.0)), 4),
        ]

    for o in env_mat.objects:
        if o.type.name == "Material":
            try:
                tr = o.read_typetree()
                mname = str(tr.get("m_Name") or "")
                sp = tr.get("m_SavedProperties") or {}
                raw_texs = sp.get("m_TexEnvs", [])
                raw_cols = sp.get("m_Colors", [])
                raw_flts = sp.get("m_Floats", [])
                cmap = dict(raw_cols) if isinstance(raw_cols, list) else dict(raw_cols or {})
                fmap = dict(raw_flts) if isinstance(raw_flts, list) else dict(raw_flts or {})
                tname = ""
                for k, v in (raw_texs if isinstance(raw_texs, list) else raw_texs.items()):
                    pid = int((v.get("m_Texture") or {}).get("m_PathID", 0))
                    if pid in tex_by_pid:
                        tname = tex_by_pid[pid]
                        break
                base_col = _rgba(cmap, "_BaseColor", _rgba(cmap, "_Color", [1.0, 1.0, 1.0, 1.0]))
                emit_col = _rgba(cmap, "_EmissionColor", [0.0, 0.0, 0.0, 1.0])[:3]
                has_rim = "Color_77598873" in cmap
                rim_col = _rgba(cmap, "Color_77598873", [0.0, 0.0, 0.0, 0.0])[:3]
                tint_col = _rgba(cmap, "Color_C1B9B7CF", [1.0, 1.0, 1.0, 0.0])[:3]
                deep_col = _rgba(cmap, "Color_3818A654", [0.0, 0.05, 0.25, 0.0])[:3]
                rim_pow = round(float(fmap.get("Vector1_56C34E02", 3.0) or 3.0), 3)
                smooth = round(float(fmap.get("_Smoothness", 0.2) or 0.2), 3)
                metal = round(float(fmap.get("_Metallic", 0.0) or 0.0), 3)

                if not tname and has_rim:
                    sh_mode = "energy_ring"
                elif has_rim and "_D_02" in tname:
                    sh_mode = "planet"
                elif "_E" in mname and (max(emit_col) > 0.5):
                    sh_mode = "emissive"
                else:
                    sh_mode = "lit"

                mat_by_pid[int(o.path_id)] = {
                    "name": mname,
                    "tex": tname,
                    "mode": sh_mode,
                    "base_color": base_col,
                    "emission": emit_col,
                    "rim_color": rim_col,
                    "tint_color": tint_col,
                    "deep_color": deep_col,
                    "rim_power": rim_pow,
                    "smoothness": smooth,
                    "metallic": metal,
                    "emissive": sh_mode in ("emissive", "planet", "energy_ring"),
                }
            except Exception:
                pass

    # 3. Parse Scene_SC_PVE Transforms, Camera, RenderSettings, Rotation MonoBehaviours, MeshFilter, MeshRenderer
    with open(p_pve, "rb") as f:
        env_pve = UnityPy.load(f.read())
    gos: Dict[int, Dict[str, Any]] = {}
    trs: Dict[int, Dict[str, Any]] = {}
    cams: List[Dict[str, Any]] = []
    mfs: Dict[int, int] = {}
    mrs: List[Dict[str, Any]] = []
    rot_speeds: Dict[int, List[float]] = {}
    scene_lighting: Dict[str, Any] = {
        "fog_color": [0.14, 0.305, 0.368],
        "ambient_equator": [0.252, 0.392, 0.491],
        "ambient_ground": [0.049, 0.049, 0.198],
    }
    for o in env_pve.objects:
        tn = o.type.name
        if tn == "GameObject":
            gos[int(o.path_id)] = o.read_typetree()
        elif tn == "Transform":
            trs[int(o.path_id)] = o.read_typetree()
        elif tn == "Camera":
            cams.append(o.read_typetree())
        elif tn == "MeshFilter":
            tr = o.read_typetree()
            mfs[int(tr["m_GameObject"]["m_PathID"])] = int((tr.get("m_Mesh") or {}).get("m_PathID", 0))
        elif tn == "MeshRenderer":
            mrs.append(o.read_typetree())
        elif tn == "RenderSettings":
            try:
                rs = o.read_typetree()
                for rk, sk in (("m_FogColor", "fog_color"), ("m_AmbientEquatorColor", "ambient_equator"), ("m_AmbientGroundColor", "ambient_ground")):
                    cv = rs.get(rk)
                    if isinstance(cv, dict):
                        scene_lighting[sk] = [round(float(cv.get("r", 0.1)), 4), round(float(cv.get("g", 0.2)), 4), round(float(cv.get("b", 0.3)), 4)]
            except Exception:
                pass
        elif tn == "MonoBehaviour":
            try:
                mb = o.read_typetree()
                if "X" in mb and "Y" in mb and "Z" in mb:
                    gp = int((mb.get("m_GameObject") or {}).get("m_PathID", 0))
                    rx, ry, rz = float(mb.get("X", 0.0)), float(mb.get("Y", 0.0)), float(mb.get("Z", 0.0))
                    if abs(rx) + abs(ry) + abs(rz) > 1e-6:
                        prev_s = rot_speeds.get(gp, [0.0, 0.0, 0.0])
                        # Keep the stronger axis speed if multiple rotation helpers exist on same planet
                        rot_speeds[gp] = [
                            rx if abs(rx) > abs(prev_s[0]) else prev_s[0],
                            ry if abs(ry) > abs(prev_s[1]) else prev_s[1],
                            rz if abs(rz) > abs(prev_s[2]) else prev_s[2],
                        ]
            except Exception:
                pass

    tr_by_go = {int(t["m_GameObject"]["m_PathID"]): (pid, t) for pid, t in trs.items()}

    def _world_mat(go_pid: int) -> List[float]:
        chain = []
        cur = tr_by_go.get(go_pid)
        while cur:
            _, t = cur
            chain.append(_trs_to_mat4(t["m_LocalPosition"], t["m_LocalRotation"], t["m_LocalScale"]))
            fpid = int((t.get("m_Father") or {}).get("m_PathID", 0))
            cur = (fpid, trs[fpid]) if fpid in trs else None
        m = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
        for step in reversed(chain):
            m = _mat4_mul(m, step)
        return m

    def _is_go_active(go_pid: int) -> bool:
        cur = tr_by_go.get(go_pid)
        while cur:
            _, t = cur
            gp = int(t["m_GameObject"]["m_PathID"])
            if not gos.get(gp, {}).get("m_IsActive", 1):
                return False
            fpid = int((t.get("m_Father") or {}).get("m_PathID", 0))
            cur = (fpid, trs[fpid]) if fpid in trs else None
        return True

    cam_info = {"pos": [0.0, 2.31, -12.74], "fov": 34.86, "pitch_deg": 0.0}
    for c in cams:
        gp = int(c["m_GameObject"]["m_PathID"])
        gn = str(gos.get(gp, {}).get("m_Name") or "")
        if gn == "MainCamera":
            wm = _world_mat(gp)
            cam_info = {
                "pos": [round(wm[3], 4), round(wm[7], 4), round(wm[11], 4)],
                "fov": round(float(c.get("field of view", 34.86)), 3),
                "pitch_deg": 0.0,
            }
            break

    # 4. Load required Meshes & Multi-SubMesh material assignments
    needed_pids = set()
    active_draws: List[Tuple[str, int, List[float], List[Dict[str, Any]], List[float]]] = []
    for mr in mrs:
        gp = int(mr["m_GameObject"]["m_PathID"])
        if not _is_go_active(gp) or not mr.get("m_Enabled", 1):
            continue
        mpid = mfs.get(gp, 0)
        if not mpid:
            continue
        sub_mats: List[Dict[str, Any]] = []
        for mref in mr.get("m_Materials") or []:
            mp = int(mref.get("m_PathID", 0))
            minfo = mat_by_pid.get(mp)
            if minfo and (minfo["tex"] or minfo["mode"] == "energy_ring"):
                sub_mats.append(minfo)
        if not sub_mats:
            continue
        needed_pids.add(mpid)
        active_draws.append((str(gos.get(gp, {}).get("m_Name") or ""), mpid, _world_mat(gp), sub_mats, rot_speeds.get(gp, [0.0, 0.0, 0.0])))

    with open(p_mod, "rb") as f:
        env_mod = UnityPy.load(f.read())
    parsed_meshes: Dict[int, Tuple[List[Tuple[float, float, float]], List[Tuple[float, float]], List[Tuple[float, float, float]], List[List[int]]]] = {}
    for o in env_mod.objects:
        if o.type.name == "Mesh" and int(o.path_id) in needed_pids:
            try:
                obj_txt = o.read().export()
                vs: List[Tuple[float, float, float]] = []
                vts: List[Tuple[float, float]] = []
                vns: List[Tuple[float, float, float]] = []
                sub_groups: List[List[int]] = []
                cur_idxs: List[int] = []
                seen_sub = False
                for ln in obj_txt.splitlines():
                    if ln.startswith("v "):
                        p = ln.split()
                        # UnityPy OBJ negates X to convert LH->RH; negate X back to restore true Unity LH coords!
                        vs.append((-float(p[1]), float(p[2]), float(p[3])))
                    elif ln.startswith("vt "):
                        p = ln.split()
                        vts.append((float(p[1]), float(p[2])))
                    elif ln.startswith("vn "):
                        p = ln.split()
                        vns.append((-float(p[1]), float(p[2]), float(p[3])))
                    elif ln.startswith("g "):
                        if seen_sub and cur_idxs:
                            sub_groups.append(cur_idxs)
                            cur_idxs = []
                        if re.search(r"_\d+$", ln.strip()):
                            seen_sub = True
                    elif ln.startswith("f "):
                        p = ln.split()[1:]
                        if len(p) >= 3:
                            i0 = int(p[0].split("/")[0]) - 1
                            i1 = int(p[1].split("/")[0]) - 1
                            i2 = int(p[2].split("/")[0]) - 1
                            cur_idxs.extend((i0, i2, i1))
                if cur_idxs:
                    sub_groups.append(cur_idxs)
                if vs and sub_groups:
                    parsed_meshes[int(o.path_id)] = (vs, vts, vns, sub_groups)
            except Exception:
                pass

    # 5. Bake world transforms (centered around planet pivot when animated) and pack compact base64 buffers
    draws_out: List[Dict[str, Any]] = []
    for gname, mpid, wmat, sub_mats, rspd in active_draws:
        pm_data = parsed_meshes.get(mpid)
        if not pm_data:
            continue
        vs, vts, vns, sub_groups = pm_data
        v_cnt = len(vs)
        if v_cnt > 65535:
            continue
        has_rot = (abs(rspd[0]) + abs(rspd[1]) + abs(rspd[2])) > 1e-6
        piv_x, piv_y, piv_z = _transform_point(wmat, 0.0, 0.0, 0.0) if has_rot else (0.0, 0.0, 0.0)
        f_arr = _array.array("f")
        has_vt = len(vts) == v_cnt
        has_vn = len(vns) == v_cnt
        for i in range(v_cnt):
            wx, wy, wz = _transform_point(wmat, vs[i][0], vs[i][1], vs[i][2])
            if has_rot:
                wx -= piv_x
                wy -= piv_y
                wz -= piv_z
            if has_vn:
                nx, ny, nz = _transform_dir(wmat, vns[i][0], vns[i][1], vns[i][2])
            else:
                nx, ny, nz = 0.0, 1.0, 0.0
            u_c, v_c = vts[i] if has_vt else (0.0, 0.0)
            f_arr.extend((wx, wy, wz, nx, ny, nz, u_c, v_c))
        verts_b64 = _b64.b64encode(f_arr.tobytes()).decode("ascii")

        for s_idx, s_idxs in enumerate(sub_groups):
            if not s_idxs:
                continue
            minfo = sub_mats[min(s_idx, len(sub_mats) - 1)]
            i_arr = _array.array("H", s_idxs)
            draws_out.append(
                {
                    "name": f"{gname}_s{s_idx}" if len(sub_groups) > 1 else gname,
                    "tex": minfo["tex"],
                    "mode": minfo["mode"],
                    "emissive": bool(minfo["emissive"]),
                    "base_color": minfo["base_color"],
                    "emission": minfo["emission"],
                    "rim_color": minfo["rim_color"],
                    "tint_color": minfo["tint_color"],
                    "deep_color": minfo["deep_color"],
                    "rim_power": minfo["rim_power"],
                    "smoothness": minfo["smoothness"],
                    "metallic": minfo["metallic"],
                    "pivot": [round(piv_x, 4), round(piv_y, 4), round(piv_z, 4)],
                    "rot_speed": [round(rspd[0], 5), round(rspd[1], 5), round(rspd[2], 5)],
                    "vcount": v_cnt,
                    "icount": len(s_idxs),
                    "verts_b64": verts_b64,
                    "idx_b64": _b64.b64encode(i_arr.tobytes()).decode("ascii"),
                }
            )

    res = {
        "mode": "arena_3d",
        "camera": cam_info,
        "lighting": scene_lighting,
        "skybox_tex": "beijing_02",
        "draws": draws_out,
    }
    with _CACHE_LOCK:
        if len(_ARENA_3D_CACHE) > 4:
            _ARENA_3D_CACHE.clear()
        _ARENA_3D_CACHE[ck] = res
    return res
