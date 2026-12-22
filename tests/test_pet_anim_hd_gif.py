"""Regression tests for HD native-res pet atlas, FlashTools mask/color metadata, and GIF/PNG export."""

from __future__ import annotations

import base64
import io
import json
import os
import sys
import tempfile
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image, ImageDraw

from core import anim_preview as anim_p
from core import game_env as ge
from tests.test_anim_preview import render_frame_with_canvas_math
from web.server import StudioController, start_local_server


def _http(url: str, method: str = "GET", data=None, headers=None):
    hdrs = dict(headers or {})
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def _img_to_data_url(im: Image.Image) -> str:
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def main() -> None:
    root = ge.detect_game_root()
    with tempfile.TemporaryDirectory(prefix="seerskin_hd_gif_") as tmp_dir:
        ctrl = StudioController(data_root=os.path.join(tmp_dir, "userdata"), game_root_override=root)
        srv, base_url = start_local_server(ctrl)
        base = base_url.rstrip("/")
        hdr = {"X-Studio-Token": ctrl.token}
        try:
            # 1. Static JS asset served
            st, _, body = _http(base + "/static/pet_anim_hd.js")
            assert st == 200 and b"FTRuntimeWebGLRenderer" in body and b"exportGif" in body
            print(f"[HD PASS 1] /static/pet_anim_hd.js -> 200 ({len(body)} B)")

            # 2. Native 4K/8K full-resolution atlas by default + optional max_dim cap
            st, h_full, b_full = _http(base + "/api/pet_atlas/4422?mode=live")
            assert st == 200
            im_full = Image.open(io.BytesIO(b_full))
            assert im_full.size == (4096, 4096), f"Expected native 4096x4096, got {im_full.size}"
            assert abs(float(h_full.get("X-Atlas-Scale", "0")) - 1.0) < 1e-4

            st2, h_cap, b_cap = _http(base + "/api/pet_atlas/4422?mode=live&max_dim=2048")
            assert st2 == 200
            im_cap = Image.open(io.BytesIO(b_cap))
            assert im_cap.size == (2048, 2048), f"Expected capped 2048x2048, got {im_cap.size}"
            assert abs(float(h_cap.get("X-Atlas-Scale", "0")) - 0.5) < 1e-4
            print(f"[HD PASS 2] /api/pet_atlas/4422 native={im_full.size} vs max_dim=2048->{im_cap.size}")

            # 3. 8K pet (#3788) native atlas + mask_ref & MulColors/AddColors extraction
            st3, _, b_anim = _http(base + "/api/pet_anim_data", "POST", {"pid": "3788"}, hdr)
            obj3 = json.loads(b_anim.decode("utf-8"))
            assert st3 == 200 and obj3["ok"] and obj3["result"]["supported"]
            d3788 = obj3["result"]
            assert d3788["tex_width"] == 8192 and d3788["tex_height"] == 8192
            has_mask_ref = False
            has_color_xf = False
            for seq in d3788["sequences"]:
                for fr in seq["frames"]:
                    for q in fr:
                        if len(q) > 12 and q[12] > 0:
                            has_mask_ref = True
                        if len(q) > 13 and q[13]:
                            has_color_xf = True
            assert has_mask_ref, "Expected non-zero mask_ref on #3788"
            assert has_color_xf, "Expected MulColors/AddColors transform on #3788"
            st3a, _, b_8k = _http(base + "/api/pet_atlas/3788?mode=live")
            assert st3a == 200
            im_8k = Image.open(io.BytesIO(b_8k))
            assert im_8k.size == (8192, 8192), f"Expected native 8192x8192, got {im_8k.size}"
            print(f"[HD PASS 3] #3788 native 8192x8192 OK, mask_ref={has_mask_ref}, color_xform={has_color_xf}")

            # 4. Real rendered pet frames -> Transparent GIF + Dark GIF + PNG export
            st4, _, b_4422 = _http(base + "/api/pet_anim_data", "POST", {"pid": "4422"}, hdr)
            d4422 = json.loads(b_4422.decode("utf-8"))["result"]
            # Render 6 real transparent frames of #4422 standby using exact matrix
            rgba_urls = []
            standby_len = d4422["sequences"][0]["frame_count"]
            for i in range(6):
                fi = (i * standby_len) // 6
                fr_im = render_frame_with_canvas_math(d4422, im_full.convert("RGBA"), 0, fi, out_sz=640)
                # Strip solid bg used by helper -> make pure transparent test frames with crisp pet silhouette
                # Re-render on transparent background cleanly for real GIF alpha validation
                rgba_urls.append(_img_to_data_url(_render_transparent_ft(d4422, im_full.convert("RGBA"), 0, fi, 640)))

            # 4a. Transparent GIF
            st_g, _, b_g = _http(
                base + "/api/pet_export_gif",
                "POST",
                {
                    "frames": rgba_urls,
                    "fps": 20,
                    "filename_prefix": "天奔流东辉_4422_待机",
                    "target_size": 480,
                    "bg_mode": "transparent",
                    "auto_crop": True,
                },
                hdr,
            )
            res_g = json.loads(b_g.decode("utf-8"))
            assert st_g == 200 and res_g["ok"], res_g
            info_g = res_g["result"]
            assert os.path.isfile(info_g["file"]) and info_g["frames"] == 6
            assert max(info_g["width"], info_g["height"]) == 480
            with Image.open(info_g["file"]) as gim:
                assert gim.format == "GIF" and getattr(gim, "n_frames", 1) == 6
                assert "transparency" in gim.info
                assert gim.info.get("loop") == 0
            print(f"[HD PASS 4a] Transparent GIF OK: {info_g['filename']} ({info_g['width']}x{info_g['height']}, {info_g['size_bytes']//1024} KB)")

            # 4b. Dark solid background GIF (for glowing VFX)
            st_gd, _, b_gd = _http(
                base + "/api/pet_export_gif",
                "POST",
                {
                    "frames": rgba_urls,
                    "fps": 24,
                    "filename_prefix": "天奔流东辉_4422_炫光",
                    "target_size": 640,
                    "bg_mode": "dark",
                    "auto_crop": True,
                },
                hdr,
            )
            res_gd = json.loads(b_gd.decode("utf-8"))
            assert st_gd == 200 and res_gd["ok"], res_gd
            info_gd = res_gd["result"]
            with Image.open(info_gd["file"]) as gim2:
                assert gim2.format == "GIF" and getattr(gim2, "n_frames", 1) == 6
                assert "transparency" not in gim2.info
            print(f"[HD PASS 4b] Dark VFX GIF OK: {info_gd['filename']} ({info_gd['width']}x{info_gd['height']}, {info_gd['size_bytes']//1024} KB)")

            # 4c. Transparent PNG snapshot
            st_p, _, b_p = _http(
                base + "/api/pet_export_png",
                "POST",
                {
                    "frame": rgba_urls[0],
                    "filename_prefix": "天奔流东辉_4422_快照",
                    "target_size": 640,
                    "bg_mode": "transparent",
                    "auto_crop": True,
                },
                hdr,
            )
            res_p = json.loads(b_p.decode("utf-8"))
            assert st_p == 200 and res_p["ok"], res_p
            info_p = res_p["result"]
            with Image.open(info_p["file"]) as pim:
                assert pim.format == "PNG" and pim.mode == "RGBA"
            print(f"[HD PASS 4c] Transparent PNG OK: {info_p['filename']} ({info_p['width']}x{info_p['height']})")

            # 5. Media download endpoint + traversal guard
            from urllib.parse import quote
            media_url = base + "/api/exported_media/pet_gifs/" + quote(info_g["filename"]) + "?download=1"
            st_m, h_m, b_m = _http(media_url)
            assert st_m == 200 and b_m.startswith(b"GIF89a")
            assert "attachment" in h_m.get("Content-Disposition", "")
            st_bad, _, _ = _http(base + "/api/exported_media/backup/foo.gif")
            assert st_bad == 400
            print("[HD PASS 5] /api/exported_media download & path whitelist guard OK")

            print("\nALL 5 HD PREVIEW & GIF EXPORT TESTS PASSED!")
        finally:
            srv.shutdown()
            srv.server_close()


def _render_transparent_ft(data: dict, atlas: Image.Image, seq_idx: int, frame_idx: int, out_sz: int = 640) -> Image.Image:
    W = H = out_sz
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    seq = data["sequences"][seq_idx]
    minX, minY, maxX, maxY = seq.get("bounds") or data["bounds"]
    bw = max(0.5, maxX - minX)
    bh = max(0.5, maxY - minY)
    cx = (minX + maxX) * 0.5
    cy = (minY + maxY) * 0.5
    scale = min((W * 0.84) / bw, (H * 0.84) / bh)
    camX = W * 0.5 - cx * scale
    camY = H * 0.5 + cy * scale
    sScale = atlas.width / data["tex_width"]
    for q in seq["frames"][frame_idx]:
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
        a = (v1x - v0x) / sw
        b = -(v1y - v0y) / sw
        c = (v0x - v3x) / sh
        d = -(v0y - v3y) / sh
        e, f = v3x, -v3y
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
        ia, ib, ic = D / det, -C / det, (C * F - D * E) / det
        id_, ie, if_ = -B / det, A / det, (B * E - A * F) / det
        tile = atlas.crop((int(rx), int(ry), max(int(rx) + 1, int(round(rx + rw))), max(int(ry) + 1, int(round(ry + rh)))))
        warped = tile.transform((W, H), Image.Transform.AFFINE, (ia, ib, ic, id_, ie, if_), resample=Image.Resampling.BILINEAR)
        if alpha < 0.999:
            warped.putalpha(warped.getchannel("A").point(lambda v: int(v * alpha)))
        canvas.alpha_composite(warped)
    return canvas


if __name__ == "__main__":
    main()
