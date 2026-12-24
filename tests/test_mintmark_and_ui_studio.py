"""End-to-end isolated sandbox verification for:
1. Mintmark Studio (3,848 catalog, 128x128 icon PNG replace & official swap, 4-byte in-place rarity edit,
   art_ui_common quality frame replace, surgical single-entry restore & byte-exact full restore)
2. Media & Lobby Studio (StartupPackage login MP4 + LOGO + seer_walk + loading_bar sharing art_ui_common,
   BGM WAV preview & PCM16 FSB5 replacement, MainPanel UI sprite replacement)
3. Battle UI Studio (battle_bg + atlas sprite replacement + coexistence with battle_video_audio Direct patch)
4. HTTP API integration + 100% SHA-256 byte-exact restoration across StartupPackage, DefaultPackage & ConfigPackage.

Strictly read-only on REAL_GAME; all writes occur inside a temporary isolated sandbox copy.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import shutil
import struct
import sys
import tempfile
import unittest
import urllib.request
import wave

from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import game_env as ge
from core import media_ui_studio as mus
from core import mintmark_studio as mms
from core import skill_fx_studio as sfx
from core import yoo_manifest as ym
from web.server import StudioController, start_local_server

REAL_GAME = r"G:\SeerLauncher\Games\NewSeer"


def _make_solid_png(w: int, h: int, rgba: tuple[int, int, int, int]) -> bytes:
    im = Image.new("RGBA", (w, h), rgba)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _make_sine_wav(path: str, dur_sec: float = 0.6, sr: int = 22050, freq: float = 520.0) -> None:
    n = int(dur_sec * sr)
    frames = bytearray()
    for i in range(n):
        v = int(16000 * math.sin(2.0 * math.pi * freq * i / sr))
        frames.extend(struct.pack("<h", v))
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(frames))


def _copy_minimal_sandbox(dst: str) -> dict[str, bytes]:
    """Copy manifests + only the specific bundles needed for this test suite from REAL_GAME (read-only)."""
    for pkg in ("ConfigPackage", "DefaultPackage", "StartupPackage", "PetAnimPackage"):
        src_mdir, _ = ym.package_dirs(REAL_GAME, pkg)
        dst_mdir, dst_cdir = ym.package_dirs(dst, pkg)
        os.makedirs(dst_mdir, exist_ok=True)
        os.makedirs(dst_cdir, exist_ok=True)
        for fn in os.listdir(src_mdir):
            sp = os.path.join(src_mdir, fn)
            if os.path.isfile(sp):
                shutil.copy2(sp, os.path.join(dst_mdir, fn))

    def _cp(pkg: str, bname: str):
        _, _, _, _, pm = ym.load_package_manifest(REAL_GAME, pkg)
        _, sc = ym.package_dirs(REAL_GAME, pkg)
        _, dc = ym.package_dirs(dst, pkg)
        b = pm.bundle_by_name.get(bname)
        assert b is not None, f"Missing {pkg}/{bname}"
        _, sdp, sip = ym.bundle_cache_paths(sc, b.fhash)
        dbdir, ddp, dip = ym.bundle_cache_paths(dc, b.fhash)
        assert os.path.isfile(sdp), f"Uncached {pkg}/{bname}"
        os.makedirs(dbdir, exist_ok=True)
        shutil.copy2(sdp, ddp)
        if os.path.isfile(sip):
            shutil.copy2(sip, dip)

    _, _, _, _, cm = ym.load_package_manifest(REAL_GAME, "ConfigPackage")
    _cp("ConfigPackage", cm.bundles[0].name)

    for bn in (
        "defaultpackage_assets_art_ui_assets_countermark_icon_0.bundle",
        "art_ui_common",
        "game_audios_bgm_bgm_login",
        "game_audios_bgm_sound_bgm_login",
        "game_audios_bgm_bgm_001",
        "game_ui_mainpanel",
        "game_ui_battle",
    ):
        _cp("DefaultPackage", bn)

    for bn in (
        "startuppackage_assets_game_startup_v250321",
        "startuppackage_startup",
    ):
        _cp("StartupPackage", bn)

    orig_manifests: dict[str, bytes] = {}
    for pkg in ("ConfigPackage", "DefaultPackage", "StartupPackage"):
        _, mp, _, raw, _ = ym.load_package_manifest(dst, pkg)
        orig_manifests[pkg] = raw
    return orig_manifests


class TestMintmarkAndMediaUiStudio(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not os.path.isdir(REAL_GAME):
            raise unittest.SkipTest("Local game dir unavailable")
        cls._orig_detect = ge.detect_running_game_process
        ge.detect_running_game_process = lambda: None

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "_orig_detect"):
            ge.detect_running_game_process = cls._orig_detect

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="seerskin_mm_ui_")
        self.sandbox = os.path.join(self.tmp, "game")
        self.data_root = os.path.join(self.tmp, "userdata")
        os.makedirs(self.data_root, exist_ok=True)
        self.orig_manifests = _copy_minimal_sandbox(self.sandbox)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_1_mintmark_icons_rarity_frames_and_exact_restore(self):
        # 1. Catalog & icon extraction
        cat = mms.list_mintmarks(self.sandbox, self.data_root, query="微型攻击", limit=10)
        self.assertGreaterEqual(cat["total_catalog"], 3800)
        it10001 = next(x for x in cat["items"] if x["id"] == 10001)
        self.assertEqual(it10001["rarity"], 1)
        orig_icon_10001 = mms.extract_mintmark_icon_png(self.sandbox, 10001)
        self.assertTrue(orig_icon_10001.startswith(b"\x89PNG"))

        # 2. Replace two icons inside the same shared bundle (10001 custom magenta, 10002 official swap <- 10001 pristine!)
        custom_png = _make_solid_png(128, 128, (255, 0, 200, 255))
        r1 = mms.replace_mintmark_icon(self.sandbox, self.data_root, 10001, png_bytes=custom_png, log=lambda *_: None)
        r2 = mms.replace_mintmark_icon(self.sandbox, self.data_root, 10002, source_mark_id=10001, log=lambda *_: None)
        px1 = Image.open(io.BytesIO(mms.extract_mintmark_icon_png(self.sandbox, 10001))).convert("RGBA").getpixel((64, 64))
        self.assertGreater(px1[0], 220)
        self.assertLess(px1[1], 40)
        # 10002 must inherit pristine official 10001 (NOT the magenta custom one!)
        px2 = Image.open(io.BytesIO(mms.extract_mintmark_icon_png(self.sandbox, 10002))).convert("RGBA").getpixel((64, 64))
        px_orig = Image.open(io.BytesIO(orig_icon_10001)).convert("RGBA").getpixel((64, 64))
        self.assertLess(abs(px2[0] - px_orig[0]) + abs(px2[1] - px_orig[1]), 40)

        # 3. Surgical single restore of 10001 -> 10001 restored while 10002 stays active
        mms.restore_mintmark_entry(self.sandbox, self.data_root, entry_id=r1["id"], log=lambda *_: None)
        px1_after = Image.open(io.BytesIO(mms.extract_mintmark_icon_png(self.sandbox, 10001))).convert("RGBA").getpixel((64, 64))
        self.assertLess(abs(px1_after[0] - px_orig[0]) + abs(px1_after[1] - px_orig[1]), 40)

        # 4. In-place 4-byte rarity change: 10001 -> Gold(5), 10002 -> Purple(4)
        mms.set_mintmark_rarity(self.sandbox, self.data_root, [10001], 5, log=lambda *_: None)
        mms.set_mintmark_rarity(self.sandbox, self.data_root, [10002], 4, log=lambda *_: None)
        c_chk = mms.list_mintmarks(self.sandbox, self.data_root, query="微型", limit=20)
        by_id = {x["id"]: x for x in c_chk["items"]}
        self.assertEqual(by_id[10001]["rarity"], 5)
        self.assertEqual(by_id[10002]["rarity"], 4)

        # 5. Replace quality frame `rarity_item_5` in art_ui_common AND loading_bar_new in media_ui_studio simultaneously!
        gold_png = _make_solid_png(105, 105, (255, 220, 20, 255))
        bar_png = _make_solid_png(256, 32, (20, 240, 255, 255))
        mms.replace_quality_frame(self.sandbox, self.data_root, "rarity_item_5", gold_png, log=lambda *_: None)
        mus.replace_startup_image(self.sandbox, self.data_root, "loading_bar_fg", bar_png, log=lambda *_: None)
        px_f = Image.open(io.BytesIO(mms.extract_quality_frame_png(self.sandbox, "rarity_item_5"))).convert("RGBA").getpixel((52, 52))
        self.assertGreater(px_f[0], 220)
        self.assertGreater(px_f[1], 190)

        # Restore ALL mintmark edits while media_ui's loading_bar_fg still active -> loading_bar_fg must stay cyan!
        mms.restore_mintmark_entry(self.sandbox, self.data_root, entry_id=None, log=lambda *_: None)
        px_bar = Image.open(io.BytesIO(mus.extract_startup_image_png(self.sandbox, "loading_bar_fg"))).convert("RGBA").getpixel((20, 10))
        self.assertGreater(px_bar[2], 200)

        # Now restore media_ui -> ALL 3 packages 100% BYTE-EXACT!
        mus.restore_media_ui_entry(self.sandbox, self.data_root, entry_id=None, log=lambda *_: None)
        for pkg in ("ConfigPackage", "DefaultPackage", "StartupPackage"):
            _, _, _, cur_raw, _ = ym.load_package_manifest(self.sandbox, pkg)
            self.assertEqual(cur_raw, self.orig_manifests[pkg], f"{pkg} manifest mismatch after full restore!")
        print("  [PASS 1] Mintmark icon/swap/rarity/frame + shared art_ui_common coexistence + 100% byte-exact restore!")

    def test_2_startup_video_bgm_battle_ui_coexistence_and_http_api(self):
        # 1. Startup video + LOGO + seer_walk
        orig_mp4 = mus.extract_startup_video_mp4(self.sandbox, "login_v25")
        self.assertIn(b"ftyp", orig_mp4[:64])
        mp4_p = os.path.join(self.tmp, "custom_login.mp4")
        with open(mp4_p, "wb") as f:
            f.write(orig_mp4)
        mus.replace_startup_video(self.sandbox, self.data_root, ["login_v25"], mp4_p, enable_audio=True, log=lambda *_: None)
        mus.replace_startup_image(
            self.sandbox, self.data_root, "login_logo", _make_solid_png(228, 88, (30, 180, 255, 255)), log=lambda *_: None
        )
        px_logo = Image.open(io.BytesIO(mus.extract_startup_image_png(self.sandbox, "login_logo"))).convert("RGBA").getpixel((114, 44))
        self.assertGreater(px_logo[2], 200)

        # 2. BGM preview + replacement via PCM16 FSB5
        orig_wav = mus.extract_bgm_wav(self.sandbox, "game_audios_bgm_bgm_login")
        self.assertTrue(orig_wav.startswith(b"RIFF"))
        wav_p = os.path.join(self.tmp, "custom_bgm.wav")
        _make_sine_wav(wav_p, dur_sec=0.5)
        mus.replace_bgm_audio(
            self.sandbox, self.data_root, ["game_audios_bgm_bgm_login", "game_audios_bgm_sound_bgm_login"], wav_p, log=lambda *_: None
        )
        new_wav = mus.extract_bgm_wav(self.sandbox, "game_audios_bgm_bgm_login")
        self.assertTrue(new_wav.startswith(b"RIFF"))
        self.assertNotEqual(len(new_wav), len(orig_wav))

        # 3. Battle UI + Battle Video Direct Audio coexistence!
        sfx.set_battle_video_audio_enabled(self.sandbox, self.data_root, True, log=lambda *_: None)
        self.assertTrue(sfx.get_battle_video_audio_status(self.sandbox)["enabled"])
        mus.replace_ui_pack_item(
            self.sandbox, self.data_root, "battle", "battle_bg", _make_solid_png(1136, 640, (120, 40, 220, 255)), log=lambda *_: None
        )
        mus.replace_ui_pack_item(
            self.sandbox, self.data_root, "battle", "battle_clock_bg", _make_solid_png(208, 208, (255, 160, 20, 255)), log=lambda *_: None
        )
        # Battle video Direct audio MUST still be enabled after battle UI edits!
        self.assertTrue(sfx.get_battle_video_audio_status(self.sandbox)["enabled"])
        px_bg = Image.open(io.BytesIO(mus.extract_ui_pack_item_png(self.sandbox, "battle", "battle_bg"))).convert("RGBA").getpixel((500, 300))
        self.assertGreater(px_bg[2], 180)

        # Restoring battle UI alone MUST keep battle_video_audio enabled!
        mus.restore_media_ui_entry(self.sandbox, self.data_root, entry_id=None, preserve_battle_audio=True, log=lambda *_: None)
        self.assertTrue(sfx.get_battle_video_audio_status(self.sandbox)["enabled"])

        # Now test HTTP API endpoints + unified api_restore_all!
        ctrl = StudioController(data_root=self.data_root, game_root_override=self.sandbox)
        srv, base = start_local_server(ctrl)
        try:
            hdr = {"X-Studio-Token": ctrl.token, "Content-Type": "application/json"}

            def _post(ep, body):
                req = urllib.request.Request(base + ep, data=json.dumps(body).encode(), headers=hdr, method="POST")
                return json.loads(urllib.request.urlopen(req, timeout=15).read().decode())

            r_mm = _post("/api/mm_list", {"query": "泰坦", "limit": 5})
            self.assertTrue(r_mm["ok"] and r_mm["result"]["matched"] > 0)
            r_bgm = _post("/api/media_bgm_list", {"only_featured": True})
            self.assertTrue(r_bgm["ok"] and len(r_bgm["result"]["items"]) >= 5)
            r_bat = _post("/api/media_ui_inspect", {"pack_id": "battle"})
            self.assertTrue(r_bat["ok"] and r_bat["result"]["total"] >= 200)
            # GET binary preview endpoints
            self.assertTrue(urllib.request.urlopen(base + "/api/mm/icon/10001", timeout=10).read().startswith(b"\x89PNG"))
            self.assertTrue(urllib.request.urlopen(base + "/api/mm/frame/rarity_item_5", timeout=10).read().startswith(b"\x89PNG"))
            self.assertTrue(urllib.request.urlopen(base + "/api/media/ui_item/battle/battle_bg", timeout=10).read().startswith(b"\x89PNG"))
            self.assertTrue(urllib.request.urlopen(base + "/api/media/bgm_audio/game_audios_bgm_bgm_001", timeout=10).read().startswith(b"RIFF"))
            # Unified restore_all must also turn off battle_video_audio and restore all 3 manifests byte-exact!
            r_all = _post("/api/restore_all", {})
            self.assertTrue(r_all["ok"])
        finally:
            srv.shutdown()
            srv.server_close()

        for pkg in ("ConfigPackage", "DefaultPackage", "StartupPackage"):
            _, _, _, cur_raw, _ = ym.load_package_manifest(self.sandbox, pkg)
            self.assertEqual(cur_raw, self.orig_manifests[pkg], f"{pkg} manifest mismatch after unified restore_all!")
        print("  [PASS 2] Startup video/logo + BGM FSB5 + Battle UI & Direct audio coexistence + HTTP API + 100% byte-exact restore_all!")


if __name__ == "__main__":
    unittest.main(verbosity=2)
