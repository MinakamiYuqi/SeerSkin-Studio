"""Peak Battle Replay Analytics & Esports Poster Renderer (战报统计 & 暗夜星云高清战报海报).

100% read-only against the game directory:
  - `compute_replay_analytics(...)`: Aggregates win rates, host/challenger split,
    end-reason breakdown, recent 15-match form, pet MVP / ban / opponent threat stats,
    and favorite suits from local + archived replays.
  - `render_replay_poster_png(...)`: Renders a crisp 1080px-wide esports-grade
    match report poster PNG using Pillow with real pet head portraits, nature/EV tags,
    HP bars, kill badges, BAN strip, and highlight turns.
"""

from __future__ import annotations

import io
import math
import os
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from . import replay_manager as rm
from .skin_engine import SkinEngine

# ---------------------------------------------------------------------------
# Typography & Safe Text Helpers (Windows Microsoft YaHei with clean fallback)
# ---------------------------------------------------------------------------
_FONT_BOLD_CANDIDATES: Tuple[str, ...] = (
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
)
_FONT_REG_CANDIDATES: Tuple[str, ...] = (
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
)
_FONT_CACHE: Dict[Tuple[bool, int], ImageFont.FreeTypeFont] = {}

_EV_SHORT_LABELS: Tuple[Tuple[str, str], ...] = (
    ("atk", "攻"),
    ("sp_atk", "特攻"),
    ("spd", "速"),
    ("hp", "体"),
    ("def", "防"),
    ("sp_def", "特防"),
)


def _load_font(size: int, *, bold: bool = False) -> ImageFont.ImageFont:
    key = (bool(bold), int(size))
    hit = _FONT_CACHE.get(key)
    if hit is not None:
        return hit
    cands = _FONT_BOLD_CANDIDATES if bold else _FONT_REG_CANDIDATES
    for fp in cands:
        if os.path.isfile(fp):
            try:
                f = ImageFont.truetype(fp, size=int(size))
                _FONT_CACHE[key] = f
                return f
            except Exception:
                continue
    return ImageFont.load_default()


def _sanitize_text(text: str) -> str:
    """Strip non-BMP emoji / control characters that render as tofu boxes in YaHei."""
    if not text:
        return ""
    out: List[str] = []
    for ch in str(text):
        cp = ord(ch)
        if cp < 0x20:
            if ch in ("\t",):
                out.append(" ")
            continue
        # Strip astral-plane emoji (U+10000+) & variation selectors / ZWJ
        if cp >= 0x10000 or cp in (0xFE0E, 0xFE0F, 0x200D):
            continue
        # Strip Misc Symbols / Dingbats that YaHei often lacks
        if 0x2600 <= cp <= 0x27BF and ch not in ("★", "☆", "✓", "✕"):
            continue
        out.append(ch)
    return "".join(out).strip()


def _text_bbox(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont) -> Tuple[int, int]:
    if not text:
        return 0, 0
    box = draw.textbbox((0, 0), text, font=font)
    return int(box[2] - box[0]), int(box[3] - box[1])


def _truncate_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.ImageFont,
    max_width: int,
    suffix: str = "…",
) -> str:
    s = _sanitize_text(text)
    if not s or max_width <= 8:
        return ""
    w, _ = _text_bbox(draw, s, font)
    if w <= max_width:
        return s
    lo, hi = 0, len(s)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        tw, _ = _text_bbox(draw, s[:mid] + suffix, font)
        if tw <= max_width:
            lo = mid
        else:
            hi = mid - 1
    return (s[:lo] + suffix) if lo > 0 else suffix


def _draw_text_centered(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    text: str,
    font: ImageFont.ImageFont,
    fill: Tuple[int, ...],
) -> None:
    s = _sanitize_text(text)
    if not s:
        return
    box = draw.textbbox((0, 0), s, font=font)
    tw = box[2] - box[0]
    th = box[3] - box[1]
    x = cx - tw / 2.0 - box[0]
    y = cy - th / 2.0 - box[1]
    draw.text((x, y), s, font=font, fill=fill)


def _draw_text_vc(
    draw: ImageDraw.ImageDraw,
    x: float,
    cy: float,
    text: str,
    font: ImageFont.ImageFont,
    fill: Tuple[int, ...],
    *,
    align_right: bool = False,
) -> int:
    s = _sanitize_text(text)
    if not s:
        return 0
    box = draw.textbbox((0, 0), s, font=font)
    tw = box[2] - box[0]
    th = box[3] - box[1]
    dx = (x - tw - box[0]) if align_right else (x - box[0])
    dy = cy - th / 2.0 - box[1]
    draw.text((dx, dy), s, font=font, fill=fill)
    return int(tw)


def _safe_filename_key(raw: str) -> str:
    s = re.sub(r"[^0-9A-Za-z_\-]+", "_", str(raw or "").strip()).strip("_")
    return s[:96] or "match"


def _pct(num: int, den: int) -> float:
    return round(num * 100.0 / den, 1) if den > 0 else 0.0


def _classify_end_reason(end_reason: str, is_complete: bool) -> str:
    if not is_complete:
        return "other"
    er = str(end_reason or "")
    if "全灭" in er:
        return "full_ko"
    if "50回合" in er or "回合判定" in er:
        return "round_limit"
    if "认输" in er or "提前结算" in er:
        return "surrender"
    return "other"


# ---------------------------------------------------------------------------
# Public API 1: Replay Analytics
# ---------------------------------------------------------------------------
def compute_replay_analytics(
    game_root: str,
    data_root: str,
    *,
    focus_uid: int = 0,
) -> Dict[str, Any]:
    """Compute comprehensive PvP analytics across all archived & cached replays."""
    listing = rm.list_replays(game_root, data_root)
    matches: List[Dict[str, Any]] = listing.get("matches") or []

    # 1. Discover all players & match frequencies (matches are already newest-first)
    player_counts: Dict[int, Dict[str, Any]] = {}
    for m in matches:
        for side_key in ("self_player", "opp_player"):
            p = m.get(side_key) or {}
            uid = int(p.get("uid") or 0)
            if uid <= 0:
                continue
            nick = str(p.get("nick") or "").strip() or f"UID {uid}"
            rec = player_counts.get(uid)
            if rec is None:
                player_counts[uid] = {"uid": uid, "nick": nick, "matches": 1}
            else:
                rec["matches"] += 1
                if rec["nick"].startswith("UID ") and not nick.startswith("UID "):
                    rec["nick"] = nick

    players = sorted(player_counts.values(), key=lambda x: (-x["matches"], x["uid"]))

    target_uid = int(focus_uid or 0)
    if target_uid <= 0 and players:
        target_uid = int(players[0]["uid"])
    focus_nick = (player_counts.get(target_uid) or {}).get("nick") or (f"UID {target_uid}" if target_uid else "")

    # 2. Aggregate metrics from focus_uid's perspective
    total_matches = 0
    wins = 0
    losses = 0
    unknown = 0

    host_m = host_w = host_l = 0
    chal_m = chal_w = chal_l = 0

    rounds_sum = 0
    rounds_cnt = 0
    end_reasons = {"full_ko": 0, "round_limit": 0, "surrender": 0, "other": 0}
    recent_form: List[Dict[str, Any]] = []

    my_pets: Dict[str, Dict[str, Any]] = {}
    my_banned: Dict[str, Dict[str, Any]] = {}
    opp_banned: Dict[str, Dict[str, Any]] = {}
    opp_pets: Dict[str, Dict[str, Any]] = {}
    suits: Dict[str, Dict[str, Any]] = {}

    for m in matches:
        sp = m.get("self_player") or {}
        op = m.get("opp_player") or {}
        sp_uid = int(sp.get("uid") or 0)
        op_uid = int(op.get("uid") or 0)

        if target_uid > 0:
            if sp_uid == target_uid:
                me_p, opp_p = sp, op
            elif op_uid == target_uid:
                me_p, opp_p = op, sp
            else:
                continue
        else:
            me_p, opp_p = sp, op

        me_uid = int(me_p.get("uid") or 0)
        winner_uid = int(m.get("winner_uid") or 0)
        is_complete = bool(m.get("is_complete"))
        rounds = int(m.get("rounds") or 0)

        total_matches += 1
        if winner_uid > 0 and me_uid > 0:
            if winner_uid == me_uid:
                result = "win"
                wins += 1
            else:
                result = "loss"
                losses += 1
        else:
            result = "unknown"
            unknown += 1

        is_host = bool(me_p.get("is_host", False))
        if is_host:
            host_m += 1
            if result == "win":
                host_w += 1
            elif result == "loss":
                host_l += 1
        else:
            chal_m += 1
            if result == "win":
                chal_w += 1
            elif result == "loss":
                chal_l += 1

        if rounds > 0:
            rounds_sum += rounds
            rounds_cnt += 1

        er_bucket = _classify_end_reason(str(m.get("end_reason") or ""), is_complete)
        end_reasons[er_bucket] += 1

        me_alive = int(me_p.get("alive_count") or 0)
        opp_alive = int(opp_p.get("alive_count") or 0)

        if len(recent_form) < 15:
            recent_form.append(
                {
                    "key": str(m.get("key") or ""),
                    "result": result,
                    "score_text": f"{me_alive} : {opp_alive}",
                    "opp_nick": str(opp_p.get("nick") or f"UID {opp_p.get('uid', 0)}"),
                    "opp_stars": int(opp_p.get("stars") or 0),
                    "rounds": rounds,
                    "time_str": str(m.get("time_str") or ""),
                }
            )

        # My 6-pet picks & combat stats
        seen_me_pids = set()
        for pet in me_p.get("picked") or []:
            pid = str(pet.get("pid") or "").strip()
            if not pid or pid in seen_me_pids:
                continue
            seen_me_pids.add(pid)
            nm = str(pet.get("name") or f"#{pid}")
            rec = my_pets.setdefault(
                pid,
                {
                    "pid": pid,
                    "name": nm,
                    "picks": 0,
                    "decided": 0,
                    "wins": 0,
                    "kills": 0,
                    "survives": 0,
                    "total_damage": 0,
                },
            )
            rec["picks"] += 1
            if result == "win":
                rec["decided"] += 1
                rec["wins"] += 1
            elif result == "loss":
                rec["decided"] += 1
            rec["kills"] += int(pet.get("kills") or 0)
            if bool(pet.get("alive", True)):
                rec["survives"] += 1
            rec["total_damage"] += int(pet.get("total_damage") or 0)

        # Bans
        for pet in me_p.get("banned") or []:
            pid = str(pet.get("pid") or "").strip()
            if not pid:
                continue
            rec = my_banned.setdefault(pid, {"pid": pid, "name": str(pet.get("name") or f"#{pid}"), "count": 0})
            rec["count"] += 1

        for pet in opp_p.get("banned") or []:
            pid = str(pet.get("pid") or "").strip()
            if not pid:
                continue
            rec = opp_banned.setdefault(pid, {"pid": pid, "name": str(pet.get("name") or f"#{pid}"), "count": 0})
            rec["count"] += 1

        # Opponent picked pets
        seen_opp_pids = set()
        for pet in opp_p.get("picked") or []:
            pid = str(pet.get("pid") or "").strip()
            if not pid or pid in seen_opp_pids:
                continue
            seen_opp_pids.add(pid)
            rec = opp_pets.setdefault(
                pid,
                {"pid": pid, "name": str(pet.get("name") or f"#{pid}"), "count": 0, "decided": 0, "my_wins": 0},
            )
            rec["count"] += 1
            if result == "win":
                rec["decided"] += 1
                rec["my_wins"] += 1
            elif result == "loss":
                rec["decided"] += 1

        # Favorite suits
        sname = str(me_p.get("suit_name") or "").strip()
        if sname:
            srec = suits.setdefault(sname, {"name": sname, "count": 0, "decided": 0, "wins": 0})
            srec["count"] += 1
            if result == "win":
                srec["decided"] += 1
                srec["wins"] += 1
            elif result == "loss":
                srec["decided"] += 1

    decided_matches = wins + losses
    host_decided = host_w + host_l
    chal_decided = chal_w + chal_l

    my_pet_mvp: List[Dict[str, Any]] = []
    for rec in my_pets.values():
        picks = rec["picks"]
        wr = _pct(rec["wins"], rec["decided"])
        my_pet_mvp.append(
            {
                "pid": rec["pid"],
                "name": rec["name"],
                "picks": picks,
                "wins": rec["wins"],
                "win_rate": wr,
                "kills": rec["kills"],
                "avg_kills": round(rec["kills"] / picks, 2) if picks > 0 else 0.0,
                "survives": rec["survives"],
                "survive_rate": _pct(rec["survives"], picks),
                "total_damage": rec["total_damage"],
            }
        )
    my_pet_mvp.sort(key=lambda x: (-x["picks"], -x["win_rate"], -x["kills"], -x["total_damage"]))

    my_most_banned_list = sorted(my_banned.values(), key=lambda x: (-x["count"], x["pid"]))[:10]
    opp_most_banned_list = sorted(opp_banned.values(), key=lambda x: (-x["count"], x["pid"]))[:10]

    opp_freq_list: List[Dict[str, Any]] = []
    for rec in opp_pets.values():
        opp_freq_list.append(
            {
                "pid": rec["pid"],
                "name": rec["name"],
                "count": rec["count"],
                "my_wins": rec["my_wins"],
                "my_win_rate": _pct(rec["my_wins"], rec["decided"]),
            }
        )
    opp_freq_list.sort(key=lambda x: (-x["count"], x["my_win_rate"], x["pid"]))

    fav_suits: List[Dict[str, Any]] = []
    for rec in suits.values():
        fav_suits.append(
            {
                "name": rec["name"],
                "count": rec["count"],
                "wins": rec["wins"],
                "win_rate": _pct(rec["wins"], rec["decided"]),
            }
        )
    fav_suits.sort(key=lambda x: (-x["count"], -x["win_rate"], x["name"]))

    return {
        "focus_uid": target_uid,
        "focus_nick": focus_nick,
        "players": players,
        "total_matches": total_matches,
        "decided_matches": decided_matches,
        "wins": wins,
        "losses": losses,
        "unknown": unknown,
        "win_rate": _pct(wins, decided_matches),
        "host_stats": {
            "matches": host_m,
            "wins": host_w,
            "losses": host_l,
            "win_rate": _pct(host_w, host_decided),
        },
        "challenger_stats": {
            "matches": chal_m,
            "wins": chal_w,
            "losses": chal_l,
            "win_rate": _pct(chal_w, chal_decided),
        },
        "avg_rounds": round(rounds_sum / rounds_cnt, 1) if rounds_cnt > 0 else 0.0,
        "end_reasons": end_reasons,
        "recent_form": recent_form,
        "my_pet_mvp": my_pet_mvp[:15],
        "my_most_banned": my_most_banned_list,
        "opp_most_banned": opp_most_banned_list,
        "opp_frequent_pets": opp_freq_list[:12],
        "favorite_suits": fav_suits[:5],
    }


# ---------------------------------------------------------------------------
# Drawing Primitives (Dark Nebula Esports Aesthetics)
# ---------------------------------------------------------------------------
def _make_vertical_gradient(
    w: int,
    h: int,
    top_rgb: Tuple[int, int, int],
    mid_rgb: Tuple[int, int, int],
    bot_rgb: Tuple[int, int, int],
) -> Image.Image:
    grad = Image.new("RGBA", (1, h))
    px = grad.load()
    mid_y = max(1, int(h * 0.42))
    for y in range(h):
        if y <= mid_y:
            t = y / float(mid_y)
            c = tuple(int(top_rgb[i] + (mid_rgb[i] - top_rgb[i]) * t) for i in range(3))
        else:
            t = (y - mid_y) / float(max(1, h - 1 - mid_y))
            c = tuple(int(mid_rgb[i] + (bot_rgb[i] - mid_rgb[i]) * t) for i in range(3))
        px[0, y] = (c[0], c[1], c[2], 255)
    return grad.resize((w, h), Image.Resampling.BILINEAR)


def _add_radial_glow(
    base: Image.Image,
    cx: int,
    cy: int,
    radius: int,
    rgb: Tuple[int, int, int],
    peak_alpha: int = 85,
) -> None:
    d = radius * 2
    overlay = Image.new("RGBA", (d, d), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    steps = 16
    for i in range(steps, 0, -1):
        frac = i / float(steps)
        r = int(radius * frac)
        alpha = int(peak_alpha * ((1.0 - frac) ** 1.8) * 1.45)
        if alpha <= 0:
            continue
        od.ellipse((radius - r, radius - r, radius + r, radius + r), fill=(rgb[0], rgb[1], rgb[2], min(255, alpha)))
    overlay = overlay.filter(ImageFilter.GaussianBlur(radius=max(6, radius // 8)))
    base.alpha_composite(overlay, (cx - radius, cy - radius))


def _draw_starfield(base: Image.Image, seed_val: int = 42) -> None:
    w, h = base.size
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    x = (seed_val * 1103515245 + 12345) & 0x7FFFFFFF
    count = max(55, int(h / 26))
    for _ in range(count):
        x = (x * 1103515245 + 12345) & 0x7FFFFFFF
        px = x % w
        x = (x * 1103515245 + 12345) & 0x7FFFFFFF
        py = x % h
        x = (x * 1103515245 + 12345) & 0x7FFFFFFF
        r = 1 if (x % 4) else 2
        alpha = 32 + (x % 75)
        tint = (196, 224, 255, alpha) if (x % 3) else (225, 200, 255, alpha)
        draw.ellipse((px - r, py - r, px + r, py + r), fill=tint)
    base.alpha_composite(layer)


def _rounded_rect_card(
    base: Image.Image,
    box: Tuple[int, int, int, int],
    radius: int,
    fill: Tuple[int, int, int, int],
    outline: Optional[Tuple[int, int, int, int]] = None,
    width: int = 1,
) -> None:
    x0, y0, x1, y1 = box
    w, h = max(1, x1 - x0), max(1, y1 - y0)
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.rounded_rectangle((0, 0, w - 1, h - 1), radius=radius, fill=fill, outline=outline, width=width)
    base.alpha_composite(layer, (x0, y0))


def _draw_horizontal_gradient_rect(
    base: Image.Image,
    box: Tuple[int, int, int, int],
    radius: int,
    left_rgba: Tuple[int, int, int, int],
    right_rgba: Tuple[int, int, int, int],
    outline: Optional[Tuple[int, int, int, int]] = None,
    width: int = 1,
) -> None:
    x0, y0, x1, y1 = box
    w, h = max(1, x1 - x0), max(1, y1 - y0)
    strip = Image.new("RGBA", (w, 1))
    spx = strip.load()
    for i in range(w):
        t = i / float(max(1, w - 1))
        spx[i, 0] = tuple(int(left_rgba[k] + (right_rgba[k] - left_rgba[k]) * t) for k in range(4))
    grad = strip.resize((w, h), Image.Resampling.NEAREST)
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius=radius, fill=255)
    grad.putalpha(Image.composite(grad.getchannel("A"), Image.new("L", (w, h), 0), mask))
    base.alpha_composite(grad, (x0, y0))
    if outline is not None and width > 0:
        ol = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(ol).rounded_rectangle((0, 0, w - 1, h - 1), radius=radius, fill=None, outline=outline, width=width)
        base.alpha_composite(ol, (x0, y0))


def _make_vector_icon(kind: str, size: int, color: Tuple[int, int, int]) -> Image.Image:
    """2x supersampled crisp vector icon (zero emoji tofu risk)."""
    s = size * 2
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    c = (color[0], color[1], color[2], 255)
    if kind == "crown":
        pts = [
            (s * 0.12, s * 0.72),
            (s * 0.08, s * 0.30),
            (s * 0.33, s * 0.50),
            (s * 0.50, s * 0.18),
            (s * 0.67, s * 0.50),
            (s * 0.92, s * 0.30),
            (s * 0.88, s * 0.72),
        ]
        d.polygon(pts, fill=c)
        d.rounded_rectangle((s * 0.12, s * 0.76, s * 0.88, s * 0.88), radius=max(2, s // 14), fill=c)
    elif kind == "flag":
        d.rectangle((s * 0.20, s * 0.14, s * 0.29, s * 0.88), fill=c)
        d.polygon([(s * 0.29, s * 0.16), (s * 0.88, s * 0.34), (s * 0.29, s * 0.56)], fill=c)
    elif kind == "sword":
        w_line = max(3, s // 10)
        d.line([(s * 0.18, s * 0.82), (s * 0.82, s * 0.18)], fill=c, width=w_line)
        d.line([(s * 0.18, s * 0.18), (s * 0.82, s * 0.82)], fill=c, width=w_line)
        d.ellipse((s * 0.42, s * 0.42, s * 0.58, s * 0.58), fill=c)
    elif kind == "kill":
        pts = [
            (s * 0.50, s * 0.08),
            (s * 0.63, s * 0.37),
            (s * 0.94, s * 0.50),
            (s * 0.63, s * 0.63),
            (s * 0.50, s * 0.92),
            (s * 0.37, s * 0.63),
            (s * 0.06, s * 0.50),
            (s * 0.37, s * 0.37),
        ]
        d.polygon(pts, fill=c)
    elif kind == "defeat":
        w_line = max(3, s // 8)
        d.ellipse((s * 0.12, s * 0.12, s * 0.88, s * 0.88), outline=c, width=w_line)
        d.line([(s * 0.28, s * 0.28), (s * 0.72, s * 0.72)], fill=c, width=w_line)
        d.line([(s * 0.72, s * 0.28), (s * 0.28, s * 0.72)], fill=c, width=w_line)
    else:
        d.polygon([(s * 0.5, s * 0.1), (s * 0.9, s * 0.5), (s * 0.5, s * 0.9), (s * 0.1, s * 0.5)], fill=c)
    return im.resize((size, size), Image.Resampling.LANCZOS)


def _format_ev_tag(evs: Optional[Dict[str, Any]]) -> str:
    if not isinstance(evs, dict):
        return ""
    pairs = [(int(evs.get(k) or 0), lbl) for k, lbl in _EV_SHORT_LABELS]
    pairs = [p for p in pairs if p[0] >= 40]
    pairs.sort(key=lambda x: -x[0])
    if not pairs:
        return ""
    top = pairs[:2]
    if len(top) == 2 and top[0][0] >= 160 and top[1][0] >= 160:
        return f"{top[0][1]}{top[1][1]}"
    if len(top) == 2:
        return f"{top[0][1]}{top[1][1]}"
    return f"主{top[0][1]}"


def _load_pet_avatar(
    engine: SkinEngine,
    game_root: str,
    pid: str,
    name: str,
    size: int,
    *,
    radius: int = 16,
    dim_dead: bool = False,
    border_rgb: Optional[Tuple[int, int, int]] = None,
    cache: Optional[Dict[str, Optional[Image.Image]]] = None,
) -> Image.Image:
    raw_im: Optional[Image.Image] = None
    if cache is not None and pid in cache:
        raw_im = cache[pid]
    else:
        try:
            png = engine.get_head_png(game_root, str(pid)) if game_root and pid else None
            if png:
                raw_im = Image.open(io.BytesIO(png)).convert("RGBA")
        except Exception:
            raw_im = None
        if cache is not None:
            cache[pid] = raw_im

    tile = Image.new("RGBA", (size, size), (22, 31, 62, 255))
    if raw_im is not None:
        # Center-crop square and resize crisply
        rw, rh = raw_im.size
        side = min(rw, rh)
        left = (rw - side) // 2
        top = (rh - side) // 2
        cropped = raw_im.crop((left, top, left + side, top + side)).resize((size, size), Image.Resampling.LANCZOS)
        tile.alpha_composite(cropped)
    else:
        td = ImageDraw.Draw(tile)
        _draw_horizontal_gradient_rect(
            tile, (0, 0, size, size), radius=0, left_rgba=(37, 52, 102, 255), right_rgba=(67, 46, 114, 255)
        )
        ch = (_sanitize_text(name) or str(pid) or "?")[:2]
        _draw_text_centered(td, size / 2, size / 2, ch, _load_font(max(16, size // 3), bold=True), (218, 232, 255, 255))

    if dim_dead:
        tile = ImageEnhance.Color(tile).enhance(0.28)
        tile = ImageEnhance.Brightness(tile).enhance(0.55)

    # Apply rounded corners
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius=radius, fill=255)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(tile, (0, 0), mask)

    if border_rgb is not None:
        bd = ImageDraw.Draw(out)
        bd.rounded_rectangle(
            (1, 1, size - 2, size - 2),
            radius=radius,
            outline=(border_rgb[0], border_rgb[1], border_rgb[2], 220),
            width=2,
        )
    return out


def _select_highlights(detail: Dict[str, Any], max_items: int = 8) -> List[Dict[str, Any]]:
    timeline = detail.get("timeline") or []
    candidates: List[Dict[str, Any]] = []

    for r_item in timeline:
        rnd = int(r_item.get("round") or 0)
        events = r_item.get("events") or []
        skill_evs = [e for e in events if e.get("kind") == "skill"]
        # Record which (side, pet_name) scored a KO in this round so we don't duplicate it as a plain heavy hit
        ko_killers: set[Tuple[str, str]] = set()
        for ev in skill_evs:
            if not ev.get("ko"):
                continue
            side = str(ev.get("side") or "")
            side_lbl = "己方" if side == "self" else "对手"
            pet_name = str(ev.get("pet_name") or "精灵")
            killer = next((x for x in skill_evs if x.get("side") != side), None)
            if killer:
                k_side_key = str(killer.get("side") or "")
                k_side = "己方" if k_side_key == "self" else "对手"
                k_pet = str(killer.get("pet_name") or "精灵")
                k_sk = str(killer.get("skill_name") or "")
                k_dmg = int(killer.get("damage") or 0)
                ko_killers.add((k_side_key, k_pet))
                sk_part = f"【{k_sk}】" if k_sk else "出手"
                dmg_part = f"（伤害 {k_dmg:,}）" if k_dmg > 0 else ""
                text = f"{k_side} {k_pet} 施放{sk_part}击破 {side_lbl} {pet_name}{dmg_part}"
                candidates.append(
                    {
                        "round": rnd,
                        "kind": "ko",
                        "tag": "击破",
                        "score": 1000 + k_dmg,
                        "side": k_side_key,
                        "text": text,
                    }
                )
            else:
                candidates.append(
                    {
                        "round": rnd,
                        "kind": "ko",
                        "tag": "阵亡",
                        "score": 900,
                        "side": side,
                        "text": f"{side_lbl} {pet_name} 体力归零阵亡",
                    }
                )

        for ev in skill_evs:
            if ev.get("ko"):
                continue
            side = str(ev.get("side") or "")
            pet_name = str(ev.get("pet_name") or "精灵")
            if (side, pet_name) in ko_killers:
                continue
            side_lbl = "己方" if side == "self" else "对手"
            opp_lbl = "对手" if side == "self" else "己方"
            sk_name = str(ev.get("skill_name") or "")
            dmg = int(ev.get("damage") or 0)
            red = int(ev.get("red_dmg") or 0)
            pink = int(ev.get("pink_dmg") or 0)
            is_crit = bool(ev.get("is_crit"))

            if dmg >= 420 or (is_crit and dmg >= 220):
                sk_part = f"【{sk_name}】" if sk_name else "攻击"
                if red > 0 and pink > 0:
                    dmg_desc = f"红伤 {red:,} + 粉伤 {pink:,}"
                elif pink > 0:
                    dmg_desc = f"固伤/真伤 {pink:,}"
                else:
                    dmg_desc = f"伤害 {dmg:,}"
                tag = "暴击" if is_crit else "重创"
                candidates.append(
                    {
                        "round": rnd,
                        "kind": "crit" if is_crit else "dmg",
                        "tag": tag,
                        "score": (580 if is_crit else 420) + dmg,
                        "side": side,
                        "text": f"{side_lbl} {pet_name} {sk_part}命中 {opp_lbl}，造成 {dmg_desc}",
                    }
                )

    if not candidates:
        # Fallback: pick first few meaningful skill exchanges
        for r_item in timeline[:max_items]:
            rnd = int(r_item.get("round") or 0)
            for ev in r_item.get("events") or []:
                if ev.get("kind") == "skill" and ev.get("skill_name"):
                    side_lbl = "己方" if ev.get("side") == "self" else "对手"
                    candidates.append(
                        {
                            "round": rnd,
                            "kind": "move",
                            "tag": "交锋",
                            "score": 100 + int(ev.get("damage") or 0),
                            "side": str(ev.get("side") or ""),
                            "text": f"{side_lbl} {ev.get('pet_name', '')} 施放【{ev.get('skill_name', '')}】",
                        }
                    )
                    break

    # Mark final KO as 绝杀 if match is complete
    ko_indices = [i for i, c in enumerate(candidates) if c["kind"] == "ko"]
    if ko_indices and detail.get("is_complete"):
        last_ko = candidates[ko_indices[-1]]
        last_ko["tag"] = "绝杀"
        last_ko["kind"] = "final_ko"
        last_ko["score"] += 2000

    # Deduplicate same round + text
    seen = set()
    uniq: List[Dict[str, Any]] = []
    for c in candidates:
        sig = (c["round"], c["text"])
        if sig not in seen:
            seen.add(sig)
            uniq.append(c)

    if len(uniq) <= max_items:
        return uniq

    # Pick top-scored items while preserving chronological order
    top_set = set(id(x) for x in sorted(uniq, key=lambda x: (-x["score"], x["round"]))[:max_items])
    return [x for x in uniq if id(x) in top_set][:max_items]


def _draw_section_header(
    canvas: Image.Image,
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    width: int,
    title: str,
    subtitle: str,
    accent_rgb: Tuple[int, int, int],
) -> None:
    # Left glowing vertical accent bar
    _draw_horizontal_gradient_rect(
        canvas,
        (x, y + 4, x + 6, y + 32),
        radius=3,
        left_rgba=(accent_rgb[0], accent_rgb[1], accent_rgb[2], 255),
        right_rgba=(min(255, accent_rgb[0] + 55), min(255, accent_rgb[1] + 55), min(255, accent_rgb[2] + 55), 255),
    )
    f_title = _load_font(24, bold=True)
    f_sub = _load_font(15, bold=False)
    tw = _draw_text_vc(draw, x + 18, y + 18, title, f_title, (240, 246, 255, 255))
    if subtitle:
        _draw_text_vc(draw, x + 28 + tw, y + 20, subtitle, f_sub, (148, 168, 210, 220))
    # Subtle gradient hairline
    line_y = y + 42
    _draw_horizontal_gradient_rect(
        canvas,
        (x, line_y, x + width, line_y + 2),
        radius=1,
        left_rgba=(accent_rgb[0], accent_rgb[1], accent_rgb[2], 140),
        right_rgba=(accent_rgb[0], accent_rgb[1], accent_rgb[2], 12),
    )


def _draw_player_card(
    canvas: Image.Image,
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    w: int,
    h: int,
    player: Dict[str, Any],
    *,
    is_self: bool,
    is_complete: bool,
) -> None:
    accent = (56, 189, 248) if is_self else (251, 113, 133)
    border = (accent[0], accent[1], accent[2], 125)
    _rounded_rect_card(canvas, (x, y, x + w, y + h), radius=18, fill=(20, 29, 60, 232), outline=border, width=2)
    # Top colored highlight bar
    _draw_horizontal_gradient_rect(
        canvas,
        (x + 2, y + 2, x + w - 2, y + 7),
        radius=3,
        left_rgba=(accent[0], accent[1], accent[2], 235),
        right_rgba=(accent[0], accent[1], accent[2], 45),
    )

    # Side tag + Role badge (Host 1P vs Challenger 2P) + Stars
    pad_l = 18 if is_self else 34
    bx = x + pad_l
    by = y + 20
    f_badge = _load_font(14, bold=True)
    side_lbl = "己方" if is_self else "对手"
    _rounded_rect_card(
        canvas,
        (bx, by, bx + 52, by + 26),
        radius=13,
        fill=(accent[0], accent[1], accent[2], 50),
        outline=(accent[0], accent[1], accent[2], 170),
        width=1,
    )
    _draw_text_centered(draw, bx + 26, by + 13, side_lbl, f_badge, (224, 242, 255, 255))
    bx += 60

    is_host = bool(player.get("is_host", False))
    role_text = "房主 1P" if is_host else "挑战方 2P"
    role_rgb = (250, 204, 21) if is_host else (167, 139, 250)
    role_w = 96 if is_host else 108
    _rounded_rect_card(
        canvas,
        (bx, by, bx + role_w, by + 26),
        radius=13,
        fill=(role_rgb[0], role_rgb[1], role_rgb[2], 36),
        outline=(role_rgb[0], role_rgb[1], role_rgb[2], 150),
        width=1,
    )
    ic = _make_vector_icon("flag" if is_host else "sword", 14, role_rgb)
    canvas.alpha_composite(ic, (bx + 9, by + 6))
    _draw_text_vc(draw, bx + 27, by + 13, role_text, f_badge, (254, 249, 224, 255) if is_host else (235, 225, 255, 255))
    bx += role_w + 8

    stars = int(player.get("stars") or 0)
    if stars > 0:
        st_txt = f"★ {stars}星"
        st_w = _text_bbox(draw, st_txt, f_badge)[0] + 18
        _rounded_rect_card(
            canvas,
            (bx, by, bx + st_w, by + 26),
            radius=13,
            fill=(245, 158, 11, 38),
            outline=(251, 191, 36, 155),
            width=1,
        )
        _draw_text_centered(draw, bx + st_w / 2, by + 13, st_txt, f_badge, (253, 224, 71, 255))

    # Win/Loss corner stamp
    if is_complete:
        won = bool(player.get("is_winner"))
        st_rgb = (250, 204, 21) if won else (148, 163, 184)
        st_txt = "胜" if won else "败"
        _rounded_rect_card(
            canvas,
            (x + w - 54, y + 18, x + w - 18, y + 54),
            radius=12,
            fill=(st_rgb[0], st_rgb[1], st_rgb[2], 45),
            outline=(st_rgb[0], st_rgb[1], st_rgb[2], 190),
            width=2,
        )
        _draw_text_centered(draw, x + w - 36, y + 36, st_txt, _load_font(18, bold=True), (254, 240, 138, 255) if won else (203, 213, 225, 255))

    # Nickname
    f_nick = _load_font(26, bold=True)
    nick = _truncate_text(draw, str(player.get("nick") or f"UID {player.get('uid', 0)}"), f_nick, w - pad_l - 66)
    _draw_text_vc(draw, x + pad_l, y + 72, nick, f_nick, (248, 250, 255, 255))

    # Suit & Title row
    f_meta = _load_font(15, bold=False)
    suit = str(player.get("suit_name") or "").strip() or "未识别/散件套装"
    title = str(player.get("title_name") or "").strip() or "无称号"
    suit_line = _truncate_text(draw, f"套装：{suit}", f_meta, w - pad_l - 22)
    title_line = _truncate_text(draw, f"称号：{title}", f_meta, w - pad_l - 22)
    _draw_text_vc(draw, x + pad_l, y + 106, suit_line, f_meta, (165, 195, 238, 235))
    _draw_text_vc(draw, x + pad_l, y + 130, title_line, f_meta, (186, 175, 235, 225))


def _draw_pet_card(
    canvas: Image.Image,
    draw: ImageDraw.ImageDraw,
    engine: SkinEngine,
    game_root: str,
    x: int,
    y: int,
    w: int,
    h: int,
    pet: Dict[str, Any],
    cfg: Optional[Dict[str, Any]],
    *,
    accent_rgb: Tuple[int, int, int],
    is_mvp: bool,
    avatar_cache: Dict[str, Optional[Image.Image]],
) -> None:
    alive = bool(pet.get("alive", True))
    kills = int(pet.get("kills") or 0)
    dmg = int(pet.get("total_damage") or 0)
    pid = str(pet.get("pid") or "")
    name = str(pet.get("name") or f"#{pid}")

    card_fill = (20, 29, 58, 228) if alive else (18, 22, 42, 210)
    if is_mvp and kills > 0:
        card_outline = (251, 191, 36, 190)
    elif alive:
        card_outline = (accent_rgb[0], accent_rgb[1], accent_rgb[2], 95)
    else:
        card_outline = (100, 116, 148, 70)

    _rounded_rect_card(canvas, (x, y, x + w, y + h), radius=16, fill=card_fill, outline=card_outline, width=2 if is_mvp and kills > 0 else 1)

    # Avatar (88x88)
    av_sz = 88
    av_x = x + 14
    av_y = y + (h - av_sz) // 2
    av_border = (251, 191, 36) if (is_mvp and kills > 0) else (accent_rgb if alive else (148, 163, 184))
    av = _load_pet_avatar(
        engine, game_root, pid, name, av_sz, radius=14, dim_dead=not alive, border_rgb=av_border, cache=avatar_cache
    )
    canvas.alpha_composite(av, (av_x, av_y))

    if not alive:
        # Crisp crimson KO ribbon at bottom of avatar
        _rounded_rect_card(
            canvas,
            (av_x + 8, av_y + av_sz - 24, av_x + av_sz - 8, av_y + av_sz - 4),
            radius=8,
            fill=(190, 24, 60, 232),
            outline=(253, 164, 175, 200),
            width=1,
        )
        _draw_text_centered(draw, av_x + av_sz / 2, av_y + av_sz - 14, "阵亡", _load_font(12, bold=True), (255, 241, 242, 255))

    # Right content area
    rx = av_x + av_sz + 14
    rw = x + w - rx - 14

    # Row 1: Pet name + Kill badge
    badge_w = 0
    if kills > 0:
        f_kill = _load_font(14, bold=True)
        k_txt = f"{kills}杀" + (" · MVP" if is_mvp else "")
        kw = _text_bbox(draw, k_txt, f_kill)[0] + 32
        bx0 = x + w - 14 - kw
        by0 = y + 14
        _draw_horizontal_gradient_rect(
            canvas,
            (bx0, by0, bx0 + kw, by0 + 26),
            radius=13,
            left_rgba=(249, 115, 22, 235),
            right_rgba=(234, 179, 8, 235),
        )
        k_ic = _make_vector_icon("kill", 13, (255, 251, 235))
        canvas.alpha_composite(k_ic, (bx0 + 8, by0 + 6))
        _draw_text_vc(draw, bx0 + 24, by0 + 13, k_txt, f_kill, (255, 251, 235, 255))
        badge_w = kw + 8

    f_name = _load_font(20, bold=True)
    disp_name = _truncate_text(draw, name, f_name, rw - badge_w)
    name_color = (244, 248, 255, 255) if alive else (168, 178, 200, 225)
    _draw_text_vc(draw, rx, y + 27, disp_name, f_name, name_color)

    # Row 2: Nature + EVs tag + Total damage
    f_tag = _load_font(14, bold=False)
    nat_s = str((cfg or {}).get("nature_name") or "").strip()
    ev_s = _format_ev_tag((cfg or {}).get("evs"))
    trait_s = str((cfg or {}).get("trait_name") or "").strip()
    parts = []
    if nat_s:
        parts.append(nat_s)
    if ev_s:
        parts.append(ev_s)
    tag_txt = " · ".join(parts)
    if trait_s and len(tag_txt) < 10:
        tag_txt = f"{tag_txt} · {trait_s}" if tag_txt else trait_s
    if not tag_txt:
        tag_txt = "出场出战" if pet.get("appeared") else "未登场待命"

    dmg_w = 0
    if dmg > 0:
        dmg_txt = f"伤 {dmg:,}"
        dmg_w = _text_bbox(draw, dmg_txt, f_tag)[0] + 10
        _draw_text_vc(draw, x + w - 14, y + 60, dmg_txt, f_tag, (251, 191, 36, 235), align_right=True)

    tag_clean = _truncate_text(draw, tag_txt, f_tag, rw - dmg_w - 14)
    tw_tag = _text_bbox(draw, tag_clean, f_tag)[0]
    pill_w = min(rw - dmg_w, tw_tag + 18)
    _rounded_rect_card(
        canvas,
        (rx, y + 48, rx + pill_w, y + 72),
        radius=8,
        fill=(36, 49, 90, 210),
        outline=(96, 128, 190, 110),
        width=1,
    )
    _draw_text_vc(draw, rx + 9, y + 60, tag_clean, f_tag, (191, 215, 252, 245))

    # Row 3: HP bar + HP label
    hp = int(pet.get("hp", -1))
    mhp = int(pet.get("max_hp") or 0)
    if mhp <= 0 and cfg:
        mhp = int(((cfg.get("stats") or {}).get("hp")) or 0)
    ko_round = int(pet.get("ko_round") or 0)

    bar_x = rx
    bar_y = y + 86
    bar_w = rw
    bar_h = 10
    _rounded_rect_card(canvas, (bar_x, bar_y, bar_x + bar_w, bar_y + bar_h), radius=5, fill=(13, 18, 38, 245))

    if not alive:
        ratio = 0.0
        hp_label = f"第 {ko_round} 回合阵亡" if ko_round > 0 else "已阵亡"
        hp_color = (248, 113, 113, 230)
    elif hp < 0:
        ratio = 1.0
        hp_label = f"未登场 · 满血 {mhp}" if mhp > 0 else "未登场 · 存活"
        hp_color = (148, 197, 255, 225)
    else:
        ratio = max(0.0, min(1.0, (hp / float(mhp)) if mhp > 0 else 1.0))
        hp_label = f"HP {hp:,} / {mhp:,}" if mhp > 0 else f"HP {hp:,}"
        hp_color = (110, 231, 183, 240) if ratio >= 0.5 else ((252, 211, 77, 240) if ratio >= 0.25 else (252, 165, 165, 240))

    if ratio > 0:
        fill_w = max(10, int(bar_w * ratio))
        if ratio >= 0.5:
            bar_l, bar_r = (16, 185, 129, 255), (52, 211, 153, 255)
        elif ratio >= 0.25:
            bar_l, bar_r = (217, 119, 6, 255), (251, 191, 36, 255)
        else:
            bar_l, bar_r = (225, 29, 72, 255), (251, 113, 133, 255)
        _draw_horizontal_gradient_rect(canvas, (bar_x, bar_y, bar_x + fill_w, bar_y + bar_h), radius=5, left_rgba=bar_l, right_rgba=bar_r)

    f_hp = _load_font(13, bold=False)
    _draw_text_vc(draw, bar_x, y + 109, hp_label, f_hp, hp_color)
    if alive and ratio > 0 and mhp > 0:
        _draw_text_vc(draw, bar_x + bar_w, y + 109, f"{int(round(ratio * 100))}%", f_hp, (160, 180, 215, 210), align_right=True)


# ---------------------------------------------------------------------------
# Public API 2: Esports Battle Report Poster Renderer
# ---------------------------------------------------------------------------
def render_replay_poster_png(
    game_root: str,
    data_root: str,
    match_key: str,
) -> Dict[str, Any]:
    """Render a 1080px-wide dark-nebula esports battle report poster PNG."""
    detail = rm.get_replay_detail(game_root, data_root, match_key, auto_complete=False)
    self_p = detail.get("self_player") or {}
    opp_p = detail.get("opp_player") or {}
    is_complete = bool(detail.get("is_complete"))
    self_won = bool(self_p.get("is_winner"))
    opp_won = bool(opp_p.get("is_winner"))

    self_picked = list(self_p.get("picked") or [])[:6]
    opp_picked = list(opp_p.get("picked") or [])[:6]
    self_banned = list(self_p.get("banned") or [])[:3]
    opp_banned = list(opp_p.get("banned") or [])[:3]
    highlights = _select_highlights(detail, max_items=8)

    # Index 6-pet configs by pid
    self_cfg_map = {str(c.get("pid") or ""): c for c in (self_p.get("configs") or [])}
    opp_cfg_map = {str(c.get("pid") or ""): c for c in (opp_p.get("configs") or [])}

    # Find MVP per side (highest kills, tiebreak by total_damage)
    def _find_mvp_pid(roster: List[Dict[str, Any]]) -> str:
        best = max(roster, key=lambda p: (int(p.get("kills") or 0), int(p.get("total_damage") or 0)), default=None)
        if best and int(best.get("kills") or 0) > 0:
            return str(best.get("pid") or "")
        return ""

    self_mvp = _find_mvp_pid(self_picked)
    opp_mvp = _find_mvp_pid(opp_picked)

    # Layout constants
    W = 1080
    PAD = 40
    CW = W - PAD * 2  # 1000
    CARD_GAP = 16
    PET_COLS = 2
    PET_CARD_W = (CW - CARD_GAP) // PET_COLS  # 492
    PET_CARD_H = 124
    PET_ROW_GAP = 14

    self_rows = max(1, math.ceil(len(self_picked) / 2))
    opp_rows = max(1, math.ceil(len(opp_picked) / 2))

    hero_h = 248
    players_h = 152
    sec_hdr_h = 54
    self_grid_h = self_rows * PET_CARD_H + max(0, self_rows - 1) * PET_ROW_GAP
    opp_grid_h = opp_rows * PET_CARD_H + max(0, opp_rows - 1) * PET_ROW_GAP
    has_bans = bool(self_banned or opp_banned)
    ban_h = 142 if has_bans else 0
    hl_row_h = 46
    hl_h = (sec_hdr_h + len(highlights) * hl_row_h + 24) if highlights else 0
    footer_h = 92

    total_h = (
        34
        + hero_h
        + 24
        + players_h
        + 28
        + sec_hdr_h
        + self_grid_h
        + 28
        + sec_hdr_h
        + opp_grid_h
        + (26 + ban_h if has_bans else 0)
        + (26 + hl_h if hl_h else 0)
        + 24
        + footer_h
    )

    # Background canvas: deep cosmic indigo gradient + nebula glows + starfield
    canvas = _make_vertical_gradient(W, total_h, (11, 16, 40), (13, 19, 44), (8, 12, 29))
    if self_won:
        _add_radial_glow(canvas, 210, 120, 340, (56, 189, 248), peak_alpha=72)
        _add_radial_glow(canvas, 860, 140, 320, (250, 204, 21), peak_alpha=52)
    elif opp_won:
        _add_radial_glow(canvas, 220, 120, 340, (244, 63, 94), peak_alpha=68)
        _add_radial_glow(canvas, 860, 140, 320, (139, 92, 246), peak_alpha=58)
    else:
        _add_radial_glow(canvas, 220, 120, 340, (56, 189, 248), peak_alpha=64)
        _add_radial_glow(canvas, 860, 140, 320, (168, 85, 247), peak_alpha=60)
    _add_radial_glow(canvas, W // 2, total_h - 220, 380, (99, 102, 241), peak_alpha=42)
    _draw_starfield(canvas, seed_val=abs(hash(match_key)) % 100000)

    draw = ImageDraw.Draw(canvas)
    engine = SkinEngine(data_root)
    avatar_cache: Dict[str, Optional[Image.Image]] = {}

    y = 34

    # ------------------------------------------------------------------
    # 1. Hero Banner
    # ------------------------------------------------------------------
    if self_won:
        hero_l, hero_r = (18, 42, 88, 238), (58, 41, 96, 238)
        hero_border = (96, 195, 255, 160)
        badge_l, badge_r = (14, 165, 233, 240), (234, 179, 8, 240)
        badge_title = "己方胜利  ·  VICTORY"
        badge_icon = "crown"
    elif opp_won:
        hero_l, hero_r = (66, 20, 52, 238), (28, 22, 62, 238)
        hero_border = (251, 113, 133, 155)
        badge_l, badge_r = (225, 29, 72, 240), (147, 51, 234, 240)
        badge_title = "遗憾落败  ·  DEFEAT"
        badge_icon = "defeat"
    else:
        hero_l, hero_r = (24, 34, 78, 238), (46, 28, 86, 238)
        hero_border = (129, 140, 248, 155)
        badge_l, badge_r = (59, 130, 246, 240), (139, 92, 246, 240)
        badge_title = "巅峰对决  ·  BATTLE REPORT"
        badge_icon = "sword"

    _draw_horizontal_gradient_rect(canvas, (PAD, y, PAD + CW, y + hero_h), radius=24, left_rgba=hero_l, right_rgba=hero_r, outline=hero_border, width=2)
    # Top neon accent strip
    _draw_horizontal_gradient_rect(
        canvas,
        (PAD + 30, y + 2, PAD + CW - 30, y + 6),
        radius=2,
        left_rgba=(56, 189, 248, 230),
        right_rgba=(250, 204, 21, 230) if self_won else (244, 114, 182, 230),
    )

    # Victory / Defeat capsule
    f_b = _load_font(22, bold=True)
    bw = _text_bbox(draw, badge_title, f_b)[0] + 64
    bx0 = (W - bw) // 2
    by0 = y + 22
    _draw_horizontal_gradient_rect(canvas, (bx0, by0, bx0 + bw, by0 + 44), radius=22, left_rgba=badge_l, right_rgba=badge_r)
    b_ic = _make_vector_icon(badge_icon, 22, (255, 255, 255))
    canvas.alpha_composite(b_ic, (bx0 + 18, by0 + 11))
    _draw_text_vc(draw, bx0 + 48, by0 + 22, badge_title, f_b, (255, 255, 255, 255))

    # Big Scoreboard
    self_alive = int(detail.get("self_alive") or 0)
    opp_alive = int(detail.get("opp_alive") or 0)
    f_score = _load_font(68, bold=True)
    sc_y = y + 114
    _draw_text_centered(draw, W // 2 - 72, sc_y, str(self_alive), f_score, (125, 211, 252, 255))
    _draw_text_centered(draw, W // 2, sc_y - 4, ":", _load_font(56, bold=True), (203, 213, 245, 220))
    _draw_text_centered(draw, W // 2 + 72, sc_y, str(opp_alive), f_score, (253, 164, 175, 255))

    # Meta pills row: Rounds + End Reason + Time
    f_meta = _load_font(15, bold=True)
    rounds = int(detail.get("rounds") or 0)
    end_reason = str(detail.get("end_reason") or "已结算")
    time_str = str(detail.get("time_str") or "")
    meta_pills = [f"共 {rounds} 回合", end_reason]
    if time_str:
        meta_pills.append(time_str)
    pill_widths = [_text_bbox(draw, p, f_meta)[0] + 28 for p in meta_pills]
    total_pw = sum(pill_widths) + 12 * (len(pill_widths) - 1)
    px = (W - total_pw) // 2
    py = y + 162
    for p_txt, pw in zip(meta_pills, pill_widths):
        _rounded_rect_card(canvas, (px, py, px + pw, py + 30), radius=15, fill=(11, 17, 38, 195), outline=(120, 150, 220, 95), width=1)
        _draw_text_centered(draw, px + pw / 2, py + 15, p_txt, f_meta, (214, 228, 255, 245))
        px += pw + 12

    # Share code strip
    share_code = str(detail.get("share_code") or f"SEER-RP:{match_key}")
    f_code = _load_font(14, bold=False)
    code_txt = _truncate_text(draw, f"分享码  {share_code}", f_code, CW - 80)
    cw = _text_bbox(draw, code_txt, f_code)[0] + 34
    cx0 = (W - cw) // 2
    cy0 = y + 204
    _rounded_rect_card(canvas, (cx0, cy0, cx0 + cw, cy0 + 28), radius=14, fill=(8, 13, 30, 210), outline=(71, 95, 155, 110), width=1)
    _draw_text_centered(draw, W / 2, cy0 + 14, code_txt, f_code, (148, 197, 255, 235))

    y += hero_h + 24

    # ------------------------------------------------------------------
    # 2. Player Comparison Cards + Center VS Medallion
    # ------------------------------------------------------------------
    p_card_w = (CW - 24) // 2  # 488
    _draw_player_card(canvas, draw, PAD, y, p_card_w, players_h, self_p, is_self=True, is_complete=is_complete)
    _draw_player_card(canvas, draw, PAD + p_card_w + 24, y, p_card_w, players_h, opp_p, is_self=False, is_complete=is_complete)

    # Center VS emblem
    vs_r = 24
    vs_cx, vs_cy = W // 2, y + players_h // 2
    vs_layer = Image.new("RGBA", (vs_r * 2 + 8, vs_r * 2 + 8), (0, 0, 0, 0))
    vd = ImageDraw.Draw(vs_layer)
    vd.ellipse((4, 4, vs_r * 2 + 4, vs_r * 2 + 4), fill=(26, 36, 76, 250), outline=(147, 197, 253, 215), width=2)
    canvas.alpha_composite(vs_layer, (vs_cx - vs_r - 4, vs_cy - vs_r - 4))
    _draw_text_centered(draw, vs_cx, vs_cy, "VS", _load_font(18, bold=True), (254, 240, 138, 255))

    y += players_h + 28

    # ------------------------------------------------------------------
    # 3. Self 6-Pet Roster Grid
    # ------------------------------------------------------------------
    self_sub = f"{self_p.get('nick', '')}  ·  存活 {self_alive}/{max(len(self_picked), 1)}"
    _draw_section_header(canvas, draw, PAD, y, CW, "己方出战阵容", self_sub, (56, 189, 248))
    y += sec_hdr_h

    for idx, pet in enumerate(self_picked):
        col = idx % PET_COLS
        row = idx // PET_COLS
        cx = PAD + col * (PET_CARD_W + CARD_GAP)
        cy = y + row * (PET_CARD_H + PET_ROW_GAP)
        pid = str(pet.get("pid") or "")
        _draw_pet_card(
            canvas,
            draw,
            engine,
            game_root,
            cx,
            cy,
            PET_CARD_W,
            PET_CARD_H,
            pet,
            self_cfg_map.get(pid),
            accent_rgb=(56, 189, 248),
            is_mvp=(pid == self_mvp),
            avatar_cache=avatar_cache,
        )
    y += self_grid_h + 28

    # ------------------------------------------------------------------
    # 4. Opponent 6-Pet Roster Grid
    # ------------------------------------------------------------------
    opp_sub = f"{opp_p.get('nick', '')}  ·  存活 {opp_alive}/{max(len(opp_picked), 1)}"
    _draw_section_header(canvas, draw, PAD, y, CW, "对手出战阵容", opp_sub, (251, 113, 133))
    y += sec_hdr_h

    for idx, pet in enumerate(opp_picked):
        col = idx % PET_COLS
        row = idx // PET_COLS
        cx = PAD + col * (PET_CARD_W + CARD_GAP)
        cy = y + row * (PET_CARD_H + PET_ROW_GAP)
        pid = str(pet.get("pid") or "")
        _draw_pet_card(
            canvas,
            draw,
            engine,
            game_root,
            cx,
            cy,
            PET_CARD_W,
            PET_CARD_H,
            pet,
            opp_cfg_map.get(pid),
            accent_rgb=(251, 113, 133),
            is_mvp=(pid == opp_mvp),
            avatar_cache=avatar_cache,
        )
    y += opp_grid_h

    # ------------------------------------------------------------------
    # 5. Dual 3-BAN Strip
    # ------------------------------------------------------------------
    if has_bans:
        y += 26
        ban_card_w = (CW - 16) // 2  # 492
        f_ban_hdr = _load_font(16, bold=True)
        f_ban_nm = _load_font(13, bold=False)

        for b_idx, (title_b, b_list, b_accent) in enumerate(
            (
                ("己方被禁阵容  ·  BAN", self_banned, (56, 189, 248)),
                ("对手被禁阵容  ·  BAN", opp_banned, (251, 113, 133)),
            )
        ):
            bx = PAD + b_idx * (ban_card_w + 16)
            _rounded_rect_card(
                canvas,
                (bx, y, bx + ban_card_w, y + ban_h),
                radius=16,
                fill=(18, 25, 52, 226),
                outline=(b_accent[0], b_accent[1], b_accent[2], 95),
                width=1,
            )
            _draw_text_vc(draw, bx + 16, y + 22, title_b, f_ban_hdr, (220, 232, 255, 245))
            if not b_list:
                _draw_text_centered(draw, bx + ban_card_w / 2, y + 84, "无禁用记录", _load_font(14), (130, 148, 185, 200))
                continue
            slot_w = (ban_card_w - 32) // 3
            for si, bp in enumerate(b_list[:3]):
                sx = bx + 16 + si * slot_w
                scx = sx + slot_w // 2
                av = _load_pet_avatar(
                    engine,
                    game_root,
                    str(bp.get("pid") or ""),
                    str(bp.get("name") or ""),
                    58,
                    radius=12,
                    dim_dead=True,
                    border_rgb=(244, 63, 94),
                    cache=avatar_cache,
                )
                # Subtle red ban slash across corner
                ad = ImageDraw.Draw(av)
                ad.line([(8, 50), (50, 8)], fill=(244, 63, 94, 175), width=3)
                canvas.alpha_composite(av, (scx - 29, y + 42))
                nm_s = _truncate_text(draw, str(bp.get("name") or ""), f_ban_nm, slot_w - 8)
                _draw_text_centered(draw, scx, y + 116, nm_s, f_ban_nm, (195, 208, 235, 235))
        y += ban_h

    # ------------------------------------------------------------------
    # 6. Highlight Turns Summary
    # ------------------------------------------------------------------
    if highlights:
        y += 26
        _draw_section_header(canvas, draw, PAD, y, CW, "关键高光节点", f"精选 {len(highlights)} 个核心转折回合", (167, 139, 250))
        y += sec_hdr_h

        box_h = len(highlights) * hl_row_h + 18
        _rounded_rect_card(
            canvas,
            (PAD, y, PAD + CW, y + box_h),
            radius=18,
            fill=(17, 24, 50, 228),
            outline=(139, 92, 246, 100),
            width=1,
        )
        f_rnd = _load_font(14, bold=True)
        f_tag = _load_font(13, bold=True)
        f_txt = _load_font(16, bold=False)

        ry = y + 10
        for idx_h, item in enumerate(highlights):
            if idx_h % 2 == 1:
                _rounded_rect_card(
                    canvas,
                    (PAD + 10, ry, PAD + CW - 10, ry + hl_row_h - 4),
                    radius=10,
                    fill=(26, 36, 72, 130),
                )
            rcy = ry + (hl_row_h - 4) / 2.0
            # Round pill
            rnd_txt = f"R{int(item['round']):02d}"
            _rounded_rect_card(
                canvas,
                (PAD + 18, int(rcy - 13), PAD + 74, int(rcy + 13)),
                radius=10,
                fill=(38, 52, 98, 235),
                outline=(108, 140, 210, 120),
                width=1,
            )
            _draw_text_centered(draw, PAD + 46, rcy, rnd_txt, f_rnd, (191, 219, 254, 255))

            # Event kind pill
            kind = item.get("kind") or ""
            if kind == "final_ko":
                t_rgb = (250, 204, 21)
                t_fg = (254, 249, 195, 255)
            elif kind == "ko":
                t_rgb = (244, 63, 94)
                t_fg = (255, 228, 230, 255)
            elif kind == "crit":
                t_rgb = (249, 115, 22)
                t_fg = (255, 237, 213, 255)
            else:
                t_rgb = (56, 189, 248)
                t_fg = (224, 242, 254, 255)
            _rounded_rect_card(
                canvas,
                (PAD + 84, int(rcy - 13), PAD + 144, int(rcy + 13)),
                radius=10,
                fill=(t_rgb[0], t_rgb[1], t_rgb[2], 48),
                outline=(t_rgb[0], t_rgb[1], t_rgb[2], 185),
                width=1,
            )
            _draw_text_centered(draw, PAD + 114, rcy, str(item.get("tag") or "高光"), f_tag, t_fg)

            # Description
            desc = _truncate_text(draw, str(item.get("text") or ""), f_txt, CW - 172)
            _draw_text_vc(draw, PAD + 158, rcy, desc, f_txt, (232, 240, 255, 245))
            ry += hl_row_h

        y += box_h + 6

    # ------------------------------------------------------------------
    # 7. Branded Footer
    # ------------------------------------------------------------------
    y += 22
    _draw_horizontal_gradient_rect(
        canvas,
        (PAD + 100, y, PAD + CW - 100, y + 2),
        radius=1,
        left_rgba=(56, 189, 248, 25),
        right_rgba=(167, 139, 250, 150),
    )
    _draw_text_centered(
        draw,
        W / 2,
        y + 34,
        "SeerSkin Studio v2.0  ·  Minakami佑栖 & 哈基米 (Gemini)",
        _load_font(18, bold=True),
        (210, 226, 255, 240),
    )
    _draw_text_centered(
        draw,
        W / 2,
        y + 62,
        "巅峰圣战本地战报复盘长图  ·  只读解析零注入",
        _load_font(13, bold=False),
        (134, 156, 198, 210),
    )

    out_dir = os.path.join(data_root, "exports", "replay_posters")
    os.makedirs(out_dir, exist_ok=True)
    safe_key = _safe_filename_key(match_key)
    fname = f"replay_{safe_key}.png"
    abs_path = os.path.abspath(os.path.join(out_dir, fname))
    canvas.convert("RGB").save(abs_path, format="PNG", optimize=True)
    sz = os.path.getsize(abs_path)

    return {
        "file": abs_path,
        "filename": fname,
        "out_dir": os.path.abspath(out_dir),
        "url": f"/api/exported_media/replay_posters/{fname}",
        "width": canvas.width,
        "height": canvas.height,
        "size_bytes": sz,
    }
