"""Friendly AI Copilot Sticker Engine:
- Built-in curated whitelist of 28 friendly, non-toxic official Seer emojis (`art_ui_expression`),
  carefully audited to exclude peak-jihad sarcastic / taunting emojis. Zero extra EXE bloat!
- Optional custom local sticker folder (e.g. user's local nekowhale-stickers GIF folder or any
  custom GIF/PNG/WebP pack), with automatic metadata JSON detection for rich emotion tagging.
"""

from __future__ import annotations

from collections import deque
import json
import os
import random
import threading
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

_STICKER_EXTS = (".gif", ".png", ".webp", ".jpg", ".jpeg")

# 28 manually audited friendly official Seer emojis (served offline via `/api/pa/emoji_preview/<id>`).
# Deliberately EXCLUDES taunting/sarcastic emojis (162 怕不怕, 167 吃我一拳, 180 就你, 208 让你两只手,
# 251 挑衅, 272 谦卑, 274 无敌, 285 不行, 295 很生气, 328 吃我一剑, etc.)!
OFFICIAL_FRIENDLY_STICKERS: Tuple[Dict[str, Any], ...] = (
    {"id": "168", "name": "西塔伦-OK", "emotion": "搞定", "tags": ["ok", "搞定", "没问题", "收到", "完成", "好的", "可以"]},
    {"id": "169", "name": "茉蕊儿-吃月饼", "emotion": "开心", "tags": ["开心", "吃饭", "惬意", "吃瓜", "美食", "愉快"]},
    {"id": "200", "name": "伊优-耍酷", "emotion": "得意", "tags": ["得意", "帅", "拿捏", "厉害", "酷", "轻松", "成功"]},
    {"id": "202", "name": "小火猴-招手", "emotion": "你好", "tags": ["你好", "嗨", "打招呼", "欢迎", "早安", "来啦"]},
    {"id": "215", "name": "沉醉学习", "emotion": "思考", "tags": ["思考", "学习", "研究", "查资料", "分析", "排查", "认真"]},
    {"id": "228", "name": "Pick You", "emotion": "推荐", "tags": ["推荐", "选中", "就是它", "安排", "pick"]},
    {"id": "244", "name": "沧岚-害羞", "emotion": "害羞", "tags": ["害羞", "不好意思", "脸红", "夸奖", "谦虚"]},
    {"id": "245", "name": "沧岚-睡着了", "emotion": "晚安", "tags": ["晚安", "睡觉", "休息", "困了", "摸鱼"]},
    {"id": "249", "name": "达尔-疑惑", "emotion": "疑惑", "tags": ["疑惑", "疑问", "好奇", "奇怪", "嗯", "问号"]},
    {"id": "250", "name": "雷伊-点赞", "emotion": "点赞", "tags": ["点赞", "棒", "好评", "支持", "赞", "优秀", "成功"]},
    {"id": "252", "name": "蒂朵-打call", "emotion": "加油", "tags": ["加油", "打call", "应援", "冲", "欢呼", "太棒了"]},
    {"id": "265", "name": "安卡-干杯", "emotion": "庆祝", "tags": ["庆祝", "干杯", "恭喜", "完工", "快乐"]},
    {"id": "268", "name": "炎龙铠甲-燃起来了", "emotion": "热血", "tags": ["燃", "开干", "冲", "热血", "出发", "启动"]},
    {"id": "269", "name": "帝皇铠甲-稳了", "emotion": "稳了", "tags": ["稳了", "靠谱", "拿捏", "搞定", "放心", "包在我身上"]},
    {"id": "287", "name": "阿克希亚-送你花", "emotion": "感谢", "tags": ["感谢", "谢谢", "送花", "礼貌", "喜欢", "贴心"]},
    {"id": "288", "name": "阿克希亚-喝茶", "emotion": "淡定", "tags": ["喝茶", "悠闲", "等一下", "淡定", "慢用", "休息"]},
    {"id": "289", "name": "琉梦-犯困", "emotion": "犯困", "tags": ["犯困", "累了", "打哈欠", "休息", "辛苦"]},
    {"id": "291", "name": "奥菲莉娅-开学快乐", "emotion": "开心", "tags": ["开心", "快乐", "庆祝", "新开始", "好耶"]},
    {"id": "293", "name": "梅赫维特-灵机一动", "emotion": "灵感", "tags": ["灵感", "找到了", "破案", "好点子", "灵机一动", "发现"]},
    {"id": "294", "name": "知识输入中", "emotion": "加载", "tags": ["知识", "加载", "扫描", "读取", "检索", "整理"]},
    {"id": "322", "name": "海瑟薇-膝枕", "emotion": "安慰", "tags": ["安慰", "摸摸头", "抱抱", "贴贴", "没关系", "抱歉", "温柔"]},
    {"id": "323", "name": "海瑟薇-探头", "emotion": "冒泡", "tags": ["冒泡", "探头", "在吗", "偷看", "好奇", "看看"]},
    {"id": "327", "name": "灵神-闪亮登场", "emotion": "登场", "tags": ["登场", "闪亮", "发布", "搞定", "大功告成", "炫酷"]},
    {"id": "329", "name": "敬你一杯", "emotion": "庆祝", "tags": ["敬你", "干杯", "庆祝", "辛苦了", "合作愉快"]},
    {"id": "330", "name": "米修莉-打招呼", "emotion": "你好", "tags": ["打招呼", "你好", "欢迎", "拜拜", "挥手", "喵"]},
    {"id": "343", "name": "来点音乐", "emotion": "音乐", "tags": ["音乐", "bgm", "听歌", "点歌", "旋律", "歌"]},
    {"id": "1_8", "name": "经典大笑", "emotion": "哈哈", "tags": ["哈哈", "大笑", "搞笑", "乐", "笑"]},
    {"id": "1_12", "name": "经典害羞", "emotion": "害羞", "tags": ["害羞", "可爱", "谢谢", "腼腆"]},
)

_RECENT_LOCK = threading.Lock()
_RECENT_IDS: deque[str] = deque(maxlen=10)
_CUSTOM_META_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}


def default_sticker_config() -> Dict[str, Any]:
    return {
        "enabled": True,
        "source": "auto",  # "auto" (prefer custom if dir valid, else official) | "official" | "custom"
        "custom_dir": "",
    }


def _try_load_nekowhale_meta(folder: str) -> Dict[str, Dict[str, Any]]:
    """Auto-detect optional metadata JSON (e.g. dsh-nekowhale-stickers `nekowhale.json` / `meta.json`)."""
    parent = os.path.dirname(folder)
    grand = os.path.dirname(parent)
    candidates = [
        os.path.join(folder, "meta.json"),
        os.path.join(folder, "stickers.json"),
        os.path.join(folder, "index.json"),
        os.path.join(parent, "meta.json"),
        os.path.join(parent, "nekowhale.json"),
        os.path.join(grand, "profiles", "web", "node_modules", "dsh-nekowhale-stickers", "meta", "nekowhale.json"),
        os.path.join(os.path.expanduser("~"), ".dsh", "profiles", "web", "node_modules", "dsh-nekowhale-stickers", "meta", "nekowhale.json"),
    ]
    by_key: Dict[str, Dict[str, Any]] = {}
    for fp in candidates:
        if not fp or not os.path.isfile(fp):
            continue
        try:
            with open(fp, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            continue
        rows = data if isinstance(data, list) else (data.get("stickers") or data.get("items") or [])
        if not isinstance(rows, list):
            continue
        for r in rows:
            if not isinstance(r, dict):
                continue
            h = str(r.get("hash") or "").strip().lower()
            stem = str(r.get("stem") or r.get("name") or "").strip().lower()
            info = {
                "name": str(r.get("name") or r.get("stem") or ""),
                "emotion": str(r.get("emotion") or ""),
                "tags": [str(t).lower() for t in (r.get("tags") or []) if str(t).strip()],
            }
            if h:
                by_key[h] = info
            if stem:
                by_key[stem] = info
        if by_key:
            break
    return by_key


def scan_custom_sticker_dir(custom_dir: str) -> List[Dict[str, Any]]:
    folder = str(custom_dir or "").strip()
    if not folder or not os.path.isdir(folder):
        return []
    abs_dir = os.path.abspath(folder)
    try:
        mtime = os.path.getmtime(abs_dir)
    except OSError:
        mtime = 0.0
    cached = _CUSTOM_META_CACHE.get(abs_dir)
    if cached and cached[0] == mtime:
        return cached[1]

    meta_map = _try_load_nekowhale_meta(abs_dir)
    items: List[Dict[str, Any]] = []
    try:
        names = sorted(os.listdir(abs_dir))
    except OSError:
        return []

    for fn in names:
        ext = os.path.splitext(fn)[1].lower()
        if ext not in _STICKER_EXTS:
            continue
        fp = os.path.join(abs_dir, fn)
        if not os.path.isfile(fp):
            continue
        stem = os.path.splitext(fn)[0]
        stem_l = stem.lower()
        # Match nekowhale `<hash>_128.gif` or `<stem>.gif`
        prefix_hash = stem_l.split("_", 1)[0]
        meta = meta_map.get(prefix_hash) or meta_map.get(stem_l) or {}
        name = meta.get("name") or stem
        emotion = meta.get("emotion") or ""
        tags = list(meta.get("tags") or [])
        if stem_l not in tags:
            tags.append(stem_l)
        items.append(
            {
                "id": f"custom:{fn}",
                "filename": fn,
                "name": name,
                "emotion": emotion,
                "tags": tags,
                "url": f"/api/ai_sticker/custom/{quote(fn)}",
                "source": "custom",
            }
        )

    _CUSTOM_META_CACHE[abs_dir] = (mtime, items)
    return items


def resolve_custom_sticker_file(custom_dir: str, filename: str) -> Optional[str]:
    folder = str(custom_dir or "").strip()
    fn = os.path.basename(str(filename or "").strip())
    if not folder or not fn or not os.path.isdir(folder):
        return None
    ext = os.path.splitext(fn)[1].lower()
    if ext not in _STICKER_EXTS:
        return None
    real_dir = os.path.realpath(folder)
    real_fp = os.path.realpath(os.path.join(real_dir, fn))
    try:
        if os.path.commonpath([real_dir, real_fp]) != real_dir:
            return None
    except ValueError:
        return None
    return real_fp if os.path.isfile(real_fp) else None


def pick_friendly_sticker(
    emotion_query: str,
    sticker_cfg: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Pick one friendly sticker matching `emotion_query` while avoiding recent repeats."""
    cfg = dict(default_sticker_config())
    if isinstance(sticker_cfg, dict):
        cfg.update(sticker_cfg)
    if not cfg.get("enabled", True):
        return None

    source = str(cfg.get("source") or "auto").strip().lower()
    custom_dir = str(cfg.get("custom_dir") or "").strip()

    pool: List[Dict[str, Any]] = []
    if source in ("auto", "custom") and custom_dir:
        pool = scan_custom_sticker_dir(custom_dir)

    if not pool and source in ("auto", "official"):
        pool = [
            {
                "id": f"official:{it['id']}",
                "emoji_id": it["id"],
                "name": it["name"],
                "emotion": it["emotion"],
                "tags": list(it["tags"]),
                "url": f"/api/pa/emoji_preview/{it['id']}",
                "source": "official",
            }
            for it in OFFICIAL_FRIENDLY_STICKERS
        ]

    if not pool:
        return None

    q = str(emotion_query or "").strip().lower()
    tokens = [t for t in q.replace("，", " ").replace(",", " ").split() if t]

    with _RECENT_LOCK:
        recent_set = set(_RECENT_IDS)

    scored: List[Tuple[int, Dict[str, Any]]] = []
    for it in pool:
        sc = 0
        emo = str(it.get("emotion") or "").lower()
        nm = str(it.get("name") or "").lower()
        tags = [str(t).lower() for t in (it.get("tags") or [])]
        if q:
            if q == emo or q in tags:
                sc += 12
            elif q in nm:
                sc += 8
            for tok in tokens:
                if tok == emo or tok in tags:
                    sc += 6
                elif tok in nm or any(tok in tg for tg in tags):
                    sc += 3
        if it["id"] in recent_set:
            sc -= 5
        scored.append((sc, it))

    best_score = max(s for s, _ in scored)
    if best_score > 0:
        top = [it for s, it in scored if s >= best_score - 2]
    else:
        # Fallback: non-recent random friendly sticker
        fresh = [it for _, it in scored if it["id"] not in recent_set]
        top = fresh or [it for _, it in scored]

    chosen = random.choice(top)
    with _RECENT_LOCK:
        _RECENT_IDS.append(chosen["id"])

    return {
        "id": chosen["id"],
        "name": chosen["name"],
        "emotion": chosen.get("emotion") or "",
        "url": chosen["url"],
        "source": chosen["source"],
    }
