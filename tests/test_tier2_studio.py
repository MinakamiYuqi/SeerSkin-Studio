"""End-to-end tests for Tier-2 PC Workbench (101 SFX, Map BGM names, Peak Jihad, PetBag, 36 Rooms, 506 Furnitures, Map Trail & Chat Bubbles).

Strictly read-only against the real game dir; all write/restore/weekly-reload tests run inside
an isolated temporary sandbox directory.
"""

from __future__ import annotations

import io
import math
import os
import shutil
import struct
import sys
import tempfile
import unittest
from unittest import mock
import wave

from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import game_env as ge
from core import media_ui_studio as mus
from core import tier2_studio as t2
from core import ui_layout_composer as ulc
from core import yoo_manifest as ym

REAL_GAME_DIR = r"G:\SeerLauncher\Games\NewSeer"


def _make_wav_bytes(freq_hz: float, duration_sec: float, sr: int = 22050) -> bytes:
    n = int(sr * duration_sec)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(n):
            val = int(12000 * math.sin(2.0 * math.pi * freq_hz * i / sr))
            frames.extend(struct.pack("<h", val))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


def _make_png_bytes(w: int, h: int, rgba: tuple) -> bytes:
    buf = io.BytesIO()
    Image.new("RGBA", (w, h), rgba).save(buf, format="PNG")
    return buf.getvalue()


def _wav_duration(wav_bytes: bytes) -> float:
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        return wf.getnframes() / float(wf.getframerate() or 1)


def _build_isolated_sandbox(src_game: str, bundle_names: list[str]) -> tuple[str, str]:
    """Create a minimal isolated YooAsset sandbox copying only ManifestFiles + requested bundles."""
    tmp_root = tempfile.mkdtemp(prefix="seerskin_t2_sandbox_")
    sb_game = os.path.join(tmp_root, "game")
    sb_data = os.path.join(tmp_root, "userdata")
    os.makedirs(sb_data, exist_ok=True)

    # Copy ManifestFiles for PetAnimPackage (for is_valid_game_root), DefaultPackage, ConfigPackage
    for pkg in ("PetAnimPackage", "DefaultPackage", "ConfigPackage"):
        src_mf = os.path.join(src_game, "Seer_Data", "yoo", pkg, "ManifestFiles")
        dst_mf = os.path.join(sb_game, "Seer_Data", "yoo", pkg, "ManifestFiles")
        if os.path.isdir(src_mf):
            shutil.copytree(src_mf, dst_mf)

    # Copy ConfigPackage bundle
    _, _, _, _, cfg_m = ym.load_package_manifest(src_game, "ConfigPackage")
    _, src_cfg_c = ym.package_dirs(src_game, "ConfigPackage")
    _, dst_cfg_c = ym.package_dirs(sb_game, "ConfigPackage")
    for b in cfg_m.bundles:
        _, sdp, sip = ym.bundle_cache_paths(src_cfg_c, b.fhash)
        bdir, ddp, dip = ym.bundle_cache_paths(dst_cfg_c, b.fhash)
        if os.path.isfile(sdp):
            os.makedirs(bdir, exist_ok=True)
            shutil.copy2(sdp, ddp)
            if os.path.isfile(sip):
                shutil.copy2(sip, dip)

    # Copy selected DefaultPackage bundles
    _, _, _, _, def_m = ym.load_package_manifest(src_game, "DefaultPackage")
    _, src_def_c = ym.package_dirs(src_game, "DefaultPackage")
    _, dst_def_c = ym.package_dirs(sb_game, "DefaultPackage")
    for bn in bundle_names:
        b = def_m.bundle_by_name.get(bn)
        if not b:
            continue
        _, sdp, sip = ym.bundle_cache_paths(src_def_c, b.fhash)
        bdir, ddp, dip = ym.bundle_cache_paths(dst_def_c, b.fhash)
        if os.path.isfile(sdp):
            os.makedirs(bdir, exist_ok=True)
            shutil.copy2(sdp, ddp)
            if os.path.isfile(sip):
                shutil.copy2(sip, dip)

    return tmp_root, sb_game, sb_data


@unittest.skipUnless(ge.is_valid_game_root(REAL_GAME_DIR), "Real game dir not available")
class TestTier2Studio(unittest.TestCase):
    def test_01_readonly_resolvers_and_catalogs(self) -> None:
        # 1. ConfigPackage Chinese name resolvers
        bgm_maps = t2.parse_map_bgm_names(REAL_GAME_DIR)
        self.assertGreaterEqual(len(bgm_maps), 600)
        self.assertIn("克洛斯星", bgm_maps.get("bgm_206", []))
        self.assertIn("海洋星深水区", bgm_maps.get("bgm_006", []))

        rooms = t2.parse_room_names(REAL_GAME_DIR)
        self.assertEqual(len(rooms), 36)
        self.assertEqual(rooms[500001], "默认房型")
        self.assertEqual(rooms[500013], "赫尔卡基地")

        furns = t2.parse_furniture_names(REAL_GAME_DIR)
        self.assertGreaterEqual(len(furns), 480)
        self.assertEqual(furns["500501"], "精灵仓库")

        with tempfile.TemporaryDirectory() as td:
            # 2. BGM list with Chinese planet search
            bgm_res = mus.list_game_bgms(REAL_GAME_DIR, td, query="克洛斯", limit=20)
            self.assertGreaterEqual(bgm_res["total"], 1)
            self.assertTrue(any("bgm_206" in it["bundle"] for it in bgm_res["items"]))

            # 3. 101 SFX listing & WAV extraction
            sfx_res = t2.list_game_sfx(REAL_GAME_DIR, td)
            self.assertEqual(sfx_res["total_all"], 101)
            self.assertEqual(len(sfx_res["bundles"]), 14)
            wav_win = t2.extract_sfx_wav(REAL_GAME_DIR, "game_audios_effect", "Sound_Win")
            self.assertTrue(wav_win.startswith(b"RIFF"))
            self.assertGreater(_wav_duration(wav_win), 1.0)

            # 4. Standalone backgrounds (Peak 37 + Room 36)
            peak_res = t2.list_standalone_bgs(REAL_GAME_DIR, td, category="peak_bg")
            self.assertGreaterEqual(peak_res["total"], 35)
            p_png = t2.extract_standalone_bg_png(
                REAL_GAME_DIR, "art_ui_background_peakjihadroompanel_bg", data_root=td
            )
            self.assertTrue(p_png.startswith(b"\x89PNG"))

            room_res = t2.list_standalone_bgs(REAL_GAME_DIR, td, category="room_bg")
            self.assertEqual(room_res["total"], 36)
            self.assertTrue(any("默认房型" in it["title"] for it in room_res["items"]))
            r_png = t2.extract_standalone_bg_png(
                REAL_GAME_DIR, "art_ui_roombg_map_500001_bg_mc", data_root=td
            )
            self.assertTrue(r_png.startswith(b"\x89PNG"))

            # 5. All 7 new UI packs inspect + extract PNG
            for pid, expect_item in (
                ("peak_first", "imgBgNew"),
                ("peak_bp", "bg"),
                ("petbag_main", "SEffectPreview_shiyi_2"),
                ("petbag_modules", "pet_bag_empty_sign"),
                ("fitment", "500767"),
                ("scene_fx", "trail_006_wq"),
                ("chat_bubble", "common_bubble_bg"),
            ):
                pack = mus.inspect_ui_pack(REAL_GAME_DIR, td, pid)
                self.assertGreater(pack["total"], 0, f"{pid} should have items")
                if pid == "chat_bubble":
                    self.assertEqual(pack["total"], 3)
                png_b = mus.extract_ui_pack_item_png(REAL_GAME_DIR, pid, expect_item, data_root=td)
                self.assertTrue(png_b.startswith(b"\x89PNG"), f"{pid}/{expect_item} png failed")

    @mock.patch.object(ge, "detect_running_game_process", return_value=None)
    def test_02_sandbox_multi_sfx_surgical_restore_and_bg_weekly_reload(self, _mock_proc) -> None:
        bundles = [
            "game_audios_effect",
            "art_ui_roombg_map_500001_bg_mc",
            "art_ui_background_peakjihadroompanel_bg",
            "game_prefabs_sceneobjects",
            "art_ui_common",
        ]
        tmp_root, sb_game, sb_data = _build_isolated_sandbox(REAL_GAME_DIR, bundles)
        try:
            # Snapshot pristine DefaultPackage manifest for weekly-update simulation
            _, dmp, dhp, orig_dm_raw, orig_dm = ym.load_package_manifest(sb_game, "DefaultPackage")
            orig_sfx_hash = orig_dm.bundle_by_name["game_audios_effect"].fhash
            orig_win_dur = _wav_duration(t2.extract_sfx_wav(sb_game, "game_audios_effect", "Sound_Win"))
            orig_lost_dur = _wav_duration(t2.extract_sfx_wav(sb_game, "game_audios_effect", "Sound_Lost"))

            # 1) Replace 2 clips inside the SAME multi-clip bundle (`game_audios_effect`)
            wav1_p = os.path.join(tmp_root, "custom_win.wav")
            wav2_p = os.path.join(tmp_root, "custom_btn.wav")
            with open(wav1_p, "wb") as f:
                f.write(_make_wav_bytes(440.0, 0.85))
            with open(wav2_p, "wb") as f:
                f.write(_make_wav_bytes(880.0, 0.35))

            r1 = t2.replace_sfx_clip(sb_game, sb_data, "game_audios_effect", "Sound_Win", wav1_p, log=lambda _: None)
            r2 = t2.replace_sfx_clip(sb_game, sb_data, "game_audios_effect", "ButtonHit", wav2_p, log=lambda _: None)

            # Verify both replaced clips & untouched Sound_Lost all decode cleanly!
            self.assertAlmostEqual(_wav_duration(t2.extract_sfx_wav(sb_game, "game_audios_effect", "Sound_Win")), 0.85, delta=0.05)
            self.assertAlmostEqual(_wav_duration(t2.extract_sfx_wav(sb_game, "game_audios_effect", "ButtonHit")), 0.35, delta=0.05)
            self.assertAlmostEqual(_wav_duration(t2.extract_sfx_wav(sb_game, "game_audios_effect", "Sound_Lost")), orig_lost_dur, delta=0.05)

            # Surgical single-clip restore of Sound_Win (ButtonHit must remain custom & live!)
            mus.restore_media_ui_entry(sb_game, sb_data, entry_id=r1["id"], log=lambda _: None)
            self.assertAlmostEqual(_wav_duration(t2.extract_sfx_wav(sb_game, "game_audios_effect", "Sound_Win")), orig_win_dur, delta=0.05)
            self.assertAlmostEqual(_wav_duration(t2.extract_sfx_wav(sb_game, "game_audios_effect", "ButtonHit")), 0.35, delta=0.05)
            live_after_partial = mus.inspect_media_ui_live_status(sb_game, sb_data)
            self.assertEqual(live_after_partial["active_count"], 1)
            self.assertEqual(live_after_partial["inactive_count"], 0)

            # 2) Replace Peak BG, Room BG, Map Trail, Chat Bubble
            t2.replace_standalone_bg(
                sb_game, sb_data, "art_ui_roombg_map_500001_bg_mc", _make_png_bytes(320, 180, (30, 120, 220, 255)),
                fit_mode="cover", label="test_room.png", log=lambda _: None
            )
            t2.replace_standalone_bg(
                sb_game, sb_data, "art_ui_background_peakjihadroompanel_bg", _make_png_bytes(320, 160, (180, 40, 90, 255)),
                fit_mode="cover", label="test_peak.png", log=lambda _: None
            )
            mus.replace_ui_pack_item(
                sb_game, sb_data, "scene_fx", "trail_006_wq", _make_png_bytes(256, 256, (255, 220, 0, 200)),
                label="test_trail.png", log=lambda _: None
            )
            mus.replace_ui_pack_item(
                sb_game, sb_data, "chat_bubble", "common_bubble_bg", _make_png_bytes(256, 48, (80, 200, 160, 230)),
                label="test_bubble.png", log=lambda _: None
            )

            live_all = mus.inspect_media_ui_live_status(sb_game, sb_data)
            self.assertEqual(live_all["active_count"], 5)
            self.assertEqual(live_all["inactive_count"], 0)

            # 3) Simulate Friday weekly game update wiping DefaultPackage manifest back to official!
            ge.atomic_write_bytes(dmp, orig_dm_raw)
            ge.atomic_write_bytes(dhp, ym.compute_md5(orig_dm_raw).encode("ascii"))
            live_wiped = mus.inspect_media_ui_live_status(sb_game, sb_data)
            self.assertEqual(live_wiped["active_count"], 0)
            self.assertEqual(live_wiped["inactive_count"], 5)

            # 4) Weekly auto-reload must restore ALL 5 entries cleanly!
            rel = mus.reload_inactive_media_ui(sb_game, sb_data, log=lambda _: None)
            self.assertEqual(rel["failed"], [])
            self.assertEqual(rel["reloaded"], 5)
            live_reloaded = mus.inspect_media_ui_live_status(sb_game, sb_data)
            self.assertEqual(live_reloaded["active_count"], 5)
            self.assertEqual(live_reloaded["inactive_count"], 0)
            self.assertAlmostEqual(_wav_duration(t2.extract_sfx_wav(sb_game, "game_audios_effect", "ButtonHit")), 0.35, delta=0.05)

            # 5) Restore all -> byte-exact back to pristine official hash!
            mus.restore_media_ui_entry(sb_game, sb_data, entry_id=None, log=lambda _: None)
            _, _, _, _, final_dm = ym.load_package_manifest(sb_game, "DefaultPackage")
            self.assertEqual(final_dm.bundle_by_name["game_audios_effect"].fhash, orig_sfx_hash)
            self.assertEqual(len(mus.load_media_ui_state(sb_data)["entries"]), 0)
        finally:
            shutil.rmtree(tmp_root, ignore_errors=True)

    @mock.patch.object(ge, "detect_running_game_process", return_value=None)
    def test_03_visual_ui_composer_all_scenes_and_cross_bundle_replace(self, _mock_proc) -> None:
        petbag_bd_item = ""
        with tempfile.TemporaryDirectory() as td:
            for sid in ("petbag_main", "petbag_storage", "peak_first", "peak_sports", "peak_6v6_bp", "peak_bp", "battle_main", "mainpanel", "login_screen"):
                lay = ulc.extract_ui_scene_layout(REAL_GAME_DIR, td, sid)
                self.assertGreater(lay["editable_unique_count"], 5, f"{sid} editable count too low")
                img_lyrs = [l for l in lay["layers"] if l["kind"] == "image" and l["editable"]]
                self.assertTrue(len(img_lyrs) > 0)
                if sid == "petbag_main":
                    petbag_bd_item = img_lyrs[0]["item"]
                first_png = ulc.extract_any_ui_sprite_png(
                    REAL_GAME_DIR, img_lyrs[0]["bundle"], img_lyrs[0]["item"], data_root=td
                )
                self.assertTrue(first_png.startswith(b"\x89PNG"))

            # Verify all 7 slot variant groups & Spine + 3D Battle Arena extraction
            for gid, min_n in (
                ("peak_rank_badge", 7),
                ("battle_hp_frame", 4),
                ("fifth_skill_seal", 8),
                ("normal_skill_seal", 5),
                ("battle_head_frame", 2),
                ("battle_restraint", 25),
                ("lobby_left_icons", 15),
                ("pet_type_icons", 135),
            ):
                vg = ulc.get_variant_group_items(REAL_GAME_DIR, td, gid)
                self.assertGreaterEqual(len(vg["items"]), min_n, f"variant group {gid} too few items")
                if gid == "battle_hp_frame":
                    self.assertEqual(len(vg.get("sub_groups") or []), 2)

            a3d = ulc.extract_battle_arena_3d_scene(REAL_GAME_DIR)
            self.assertIn(a3d["mode"], ("arena_3d", "wallpaper_2d"))
            if a3d["mode"] == "arena_3d":
                self.assertGreaterEqual(len(a3d["draws"]), 10)

            bg1_skel, bg1_ct = ulc.extract_spine_bundle_asset(REAL_GAME_DIR, "game_spine_mainpanel", "skel", prefix="BG1")
            self.assertIn("json", bg1_ct)
            self.assertIn(b"skeleton", bg1_skel)

            skel_b, _ = ulc.extract_spine_bundle_asset(
                REAL_GAME_DIR, "defaultpackage_share_assets_game_spine_yearvip2026.bundle", "skel"
            )
            atlas_b, _ = ulc.extract_spine_bundle_asset(
                REAL_GAME_DIR, "defaultpackage_share_assets_game_spine_yearvip2026.bundle", "atlas"
            )
            sp_png, _ = ulc.extract_spine_bundle_asset(
                REAL_GAME_DIR, "defaultpackage_share_assets_game_spine_yearvip2026.bundle", "png"
            )
            self.assertGreater(len(skel_b), 10000)
            self.assertIn(b"2026yearsbg.png", atlas_b)
            self.assertTrue(sp_png.startswith(b"\x89PNG"))

        # Isolated sandbox test for cross-bundle visual click replace (PetBag starry backdrop) + reload + restore
        tmp_root, sb_game, sb_data = _build_isolated_sandbox(
            REAL_GAME_DIR, ["art_ui_background_imgnewcommonbg", "game_ui_petbag"]
        )
        try:
            _, dmp, dhp, orig_dm_raw, orig_dm = ym.load_package_manifest(sb_game, "DefaultPackage")
            orig_bg_hash = orig_dm.bundle_by_name["art_ui_background_imgnewcommonbg"].fhash

            ulc.replace_any_ui_sprite(
                sb_game,
                sb_data,
                "art_ui_background_imgnewcommonbg",
                petbag_bd_item,
                _make_png_bytes(320, 180, (25, 40, 120, 255)),
                fit_mode="cover",
                label="starry_custom.png",
                log=lambda _: None,
            )
            self.assertEqual(mus.inspect_media_ui_live_status(sb_game, sb_data)["active_count"], 1)

            # Simulate weekly update wipe + auto-reload
            ge.atomic_write_bytes(dmp, orig_dm_raw)
            ge.atomic_write_bytes(dhp, ym.compute_md5(orig_dm_raw).encode("ascii"))
            rel = mus.reload_inactive_media_ui(sb_game, sb_data, log=lambda _: None)
            self.assertEqual(rel["failed"], [])
            self.assertEqual(rel["reloaded"], 1)

            # Restore byte-exact
            mus.restore_media_ui_entry(sb_game, sb_data, entry_id=None, log=lambda _: None)
            _, _, _, _, final_dm = ym.load_package_manifest(sb_game, "DefaultPackage")
            self.assertEqual(final_dm.bundle_by_name["art_ui_background_imgnewcommonbg"].fhash, orig_bg_hash)
        finally:
            shutil.rmtree(tmp_root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
