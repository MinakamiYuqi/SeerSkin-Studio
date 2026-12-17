"""Verify animation preview APIs + visually render #4147 standby & attack frames using exact Canvas matrix."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image

from core import game_env as ge
from web.server import StudioController, start_local_server


def render_frame_with_canvas_math(data: dict, atlas: Image.Image, seq_idx: int, frame_idx: int, out_sz: int = 512) -> Image.Image:
    W = H = out_sz
    canvas = Image.new("RGBA", (W, H), (18, 25, 40, 255))
    minX, minY, maxX, maxY = data["bounds"]
    bw = max(0.5, maxX - minX)
    bh = max(0.5, maxY - minY)
    cx = (minX + maxX) * 0.5
    cy = (minY + maxY) * 0.5
    scale = min((W * 0.68) / bw, (H * 0.72) / bh)
    camX = W * 0.5 - cx * scale
    camY = H * 0.54 + cy * scale
    sScale = atlas.width / data["tex_width"]

    quads = data["sequences"][seq_idx]["frames"][frame_idx]
    for q in quads:
        blend = q[11]
        if blend in ("mask_incr", "mask_decr"):
            continue
        v0x, v0y, v1x, v1y, v3x, v3y = q[0], q[1], q[2], q[3], q[4], q[5]
        sx, sy, sw, sh, alpha = q[6] * sScale, q[7] * sScale, q[8] * sScale, q[9] * sScale, q[10]
        if abs(sw) < 0.2 or abs(sh) < 0.2 or alpha <= 0.004:
            continue
        rx = sx if sw >= 0 else sx + sw
        ry = sy if sh >= 0 else sy + sh
        rw, rh = abs(sw), abs(sh)

        # Exact same forward affine matrix as JS drawAnimFrame():
        # [x_dst] = [A C E] [x_src]
        # [y_dst]   [B D F] [y_src]
        a = (v1x - v0x) / sw
        b = -(v1y - v0y) / sw
        c = (v0x - v3x) / sh
        d = -(v0y - v3y) / sh
        e = v3x
        f = -v3y
        if sw < 0:
            e += a * sw
            f += b * sw
        if sh < 0:
            e += c * sh
            f += d * sh

        A, B, C, D = a * scale, b * scale, c * scale, d * scale
        E, F = e * scale + camX, f * scale + camY
        det = A * D - B * C
        if abs(det) < 1e-9:
            continue
        # Invert for PIL Image.transform (maps dst -> src)
        ia = D / det
        ib = -C / det
        ic = (C * F - D * E) / det
        id_ = -B / det
        ie = A / det
        if_ = (B * E - A * F) / det

        tile = atlas.crop((int(rx), int(ry), max(int(rx) + 1, int(round(rx + rw))), max(int(ry) + 1, int(round(ry + rh)))))
        warped = tile.transform((W, H), Image.Transform.AFFINE, (ia, ib, ic, id_, ie, if_), resample=Image.Resampling.BILINEAR)
        if alpha < 0.999:
            a_ch = warped.getchannel("A").point(lambda v: int(v * alpha))
            warped.putalpha(a_ch)
        canvas.alpha_composite(warped)
    return canvas


def main() -> None:
    root = ge.detect_game_root()
    ctrl = StudioController(data_root=ge.app_data_root(), game_root_override=root)
    srv, base_url = start_local_server(ctrl)
    base = base_url.rstrip("/")
    hdr = {"Content-Type": "application/json", "X-Studio-Token": ctrl.token}
    try:
        t0 = time.monotonic()
        req = urllib.request.Request(base + "/api/pet_anim_data", data=json.dumps({"pid": "4147"}).encode("utf-8"), headers=hdr, method="POST")
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read()
            obj = json.loads(raw.decode("utf-8"))
        assert obj["ok"] and obj["result"]["supported"]
        data = obj["result"]
        dt_data = (time.monotonic() - t0) * 1000
        print(f"[PASS 1] /api/pet_anim_data(4147): {len(raw)/1024:.1f} KB in {dt_data:.0f} ms, fps={data['fps']}, seqs={[(s['name'], s['frame_count']) for s in data['sequences']]}")

        t1 = time.monotonic()
        with urllib.request.urlopen(base + "/api/pet_atlas/4147?mode=live", timeout=20) as resp:
            png_live = resp.read()
            sc_hdr = resp.headers.get("X-Atlas-Scale")
        dt_img = (time.monotonic() - t1) * 1000
        atlas = Image.open(io.BytesIO(png_live)).convert("RGBA")
        print(f"[PASS 2] /api/pet_atlas/4147?mode=live: {len(png_live)/1024:.1f} KB, size={atlas.size}, scale={sc_hdr} in {dt_img:.0f} ms")

        with urllib.request.urlopen(base + "/api/pet_atlas/4147?mode=parts", timeout=20) as resp:
            png_parts = resp.read()
        assert png_parts.startswith(b"\x89PNG\r\n\x1a\n")
        print(f"[PASS 3] /api/pet_atlas/4147?mode=parts: {len(png_parts)/1024:.1f} KB OK")

        # Visually render standby frame 0 and attack frame 40 side-by-side to verify matrix accuracy
        f_standby = render_frame_with_canvas_math(data, atlas, 0, 0, 480)
        f_attack = render_frame_with_canvas_math(data, atlas, 1, min(40, data["sequences"][1]["frame_count"] - 1), 480)
        out = Image.new("RGBA", (980, 500), (12, 16, 26, 255))
        out.paste(f_standby, (10, 10))
        out.paste(f_attack, (490, 10))
        qa_path = os.path.join(tempfile.gettempdir(), "seer_anim_4147_qa.png")
        os.makedirs(os.path.dirname(qa_path), exist_ok=True)
        out.save(qa_path)
        print(f"[PASS 4] Visual render QA saved -> {qa_path}")
    finally:
        srv.shutdown()
        srv.server_close()


if __name__ == "__main__":
    main()
