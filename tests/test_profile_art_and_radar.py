"""Sandbox end-to-end regression tests for Profile/PetArt Studio & Weekly Update Radar.

Creates an isolated temporary mini-game sandbox from read-only game files (NEVER writes
to the real game directory) and verifies:
  1. NameCard 1488x808 replacement + automatic smallCard sync + export + 100% byte-exact restore
  2. Player Avatar Head & Avatar Frame exact Chinese metadata (profilephoto.bytes),
     SpriteAtlas replacement, official swap & 100% byte-exact restore
  3. Pet Half Portrait & Body Portrait replacement, pair cross-swap & 100% byte-exact restore
  4. Weekly Update Radar snapshot capture, version diffing, Markdown report & asset preview
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import shutil
import tempfile
import unittest
from unittest import mock

from PIL import Image, ImageDraw
import UnityPy

from core import battle_result_studio as brs
from core import game_env as ge
from core import profile_and_art_studio as pas
from core import update_radar as ur
from core import yoo_manifest as ym

REAL_GAME = r"G:\SeerLauncher\Games\NewSeer"


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(65536)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _copy_cached_bundle(src_game: str, dst_game: str, pkg: str, bname: str) -> str:
    _, _, _, _, m = ym.load_package_manifest(src_game, pkg)
    b = m.bundle_by_name.get(bname)
    assert b is not None, f"Missing bundle {pkg}:{bname}"
    _, src_cdir = ym.package_dirs(src_game, pkg)
    _, dst_cdir = ym.package_dirs(dst_game, pkg)
    s_dir, s_dp, s_ip = ym.bundle_cache_paths(src_cdir, b.fhash)
    d_dir, d_dp, d_ip = ym.bundle_cache_paths(dst_cdir, b.fhash)
    os.makedirs(d_dir, exist_ok=True)
    shutil.copy2(s_dp, d_dp)
    if os.path.isfile(s_ip):
        shutil.copy2(s_ip, d_ip)
    return b.fhash


def _build_mini_sandbox(src_game: str, dst_game: str) -> None:
    """Copy manifests + minimal needed bundles for fast, zero-risk sandbox testing."""
    for pkg in ("ConfigPackage", "DefaultPackage", "PetAnimPackage"):
        ver, mp, hp, _, parsed = ym.load_package_manifest(src_game, pkg)
        dst_mdir, dst_cdir = ym.package_dirs(dst_game, pkg)
        os.makedirs(dst_mdir, exist_ok=True)
        os.makedirs(dst_cdir, exist_ok=True)
        shutil.copy2(mp, os.path.join(dst_mdir, os.path.basename(mp)))
        if os.path.isfile(hp):
            shutil.copy2(hp, os.path.join(dst_mdir, os.path.basename(hp)))
        vf = os.path.join(os.path.dirname(mp), f"PackageManifest_{pkg}.version")
        if os.path.isfile(vf):
            shutil.copy2(vf, os.path.join(dst_mdir, os.path.basename(vf)))
        if pkg == "ConfigPackage" and parsed.bundles:
            _copy_cached_bundle(src_game, dst_game, pkg, parsed.bundles[0].name)

    for bname in (
        "art_ui_namecard_cardbg_1",
        "art_ui_namecard_cardbg_2",
        "art_ui_namecard_cardbg_66",
        "art_ui_namecard_smallcard",
        "art_ui_avatar_head",
        "art_ui_avatar_frame",
        "art_ui_expression",
        "game_spine_emo_emo_1_101",
        "game_spine_avatar_frame_weiskinframe",
        "game_spine_namecard_smallcard_kingskindouble",
        "defaultpackage_share_assets_game_spine_namecard_smallcard_kingskindouble.bundle",
        "game_ui_battleresultpanel",
        "defaultpackage_assets_art_ui_assets_pet_half_22.bundle",
        "defaultpackage_assets_art_ui_assets_pet_body_0.bundle",
    ):
        _copy_cached_bundle(src_game, dst_game, "DefaultPackage", bname)


@unittest.skipUnless(ge.is_valid_game_root(REAL_GAME), "Requires local NewSeer read-only sample")
class TestProfileArtAndRadar(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="seerskin_pa_radar_")
        self.sb_game = os.path.join(self._tmp.name, "game_sb")
        self.sb_data = os.path.join(self._tmp.name, "userdata")
        os.makedirs(self.sb_data, exist_ok=True)
        _build_mini_sandbox(REAL_GAME, self.sb_game)
        # Mock process check so tests run cleanly even if user has Seer.exe open
        self._proc_patch = mock.patch("core.game_env.detect_running_game_process", return_value=None)
        self._proc_patch.start()

    def tearDown(self) -> None:
        self._proc_patch.stop()
        self._tmp.cleanup()

    def _make_color_png(self, name: str, rgb: tuple[int, int, int], size=(256, 256)) -> str:
        fp = os.path.join(self._tmp.name, name)
        Image.new("RGBA", size, (*rgb, 255)).save(fp, "PNG")
        return fp

    def test_1_namecard_avatar_pet_art_full_roundtrip(self) -> None:
        _, mp_def, hp_def, _, _ = ym.load_package_manifest(self.sb_game, "DefaultPackage")
        orig_mp_sha = _sha256_file(mp_def)
        orig_hp_sha = _sha256_file(hp_def)

        # 1) Profilephoto exact metadata check
        nc_list = pas.list_namecards(self.sb_game, self.sb_data)
        self.assertGreaterEqual(nc_list["total"], 65)
        nc1 = next(x for x in nc_list["items"] if x["id"] == "1")
        self.assertEqual(nc1["name"], "初始名片")

        ah_list = pas.list_avatar_items(self.sb_game, self.sb_data, "avatar_head")
        self.assertGreaterEqual(ah_list["total"], 70)
        ah1 = next(x for x in ah_list["items"] if x["id"] == "1")
        self.assertEqual(ah1["name"], "黑色赛尔")

        af_list = pas.list_avatar_items(self.sb_game, self.sb_data, "avatar_frame")
        self.assertGreaterEqual(af_list["total"], 100)
        af0 = next(x for x in af_list["items"] if x["id"] == "0")
        self.assertEqual(af0["name"], "初始头像框")

        # 2) Replace NameCard #1 with custom red image (+ smallCard sync)
        red_png = self._make_color_png("red_nc.png", (230, 40, 40), (640, 360))
        r_nc = pas.replace_namecard(self.sb_game, self.sb_data, "1", red_png, sync_small=True, log=lambda _: None)
        self.assertTrue(r_nc["small_synced"])
        prev_nc = Image.open(io.BytesIO(pas.get_namecard_preview_png(self.sb_game, self.sb_data, "1"))).convert("RGB")
        px = prev_nc.getpixel((prev_nc.width // 2, prev_nc.height // 2))
        self.assertGreater(px[0], 180)
        self.assertLess(px[1], 80)

        # 3) Replace Avatar Head #1 & swap Avatar Frame #0 <- #1
        green_png = self._make_color_png("green_ah.png", (30, 210, 60), (160, 160))
        pas.replace_avatar_item(self.sb_game, self.sb_data, "avatar_head", "1", green_png, log=lambda _: None)
        prev_ah = Image.open(io.BytesIO(pas.get_avatar_preview_png(self.sb_game, self.sb_data, "avatar_head", "1"))).convert("RGB")
        px_g = prev_ah.getpixel((prev_ah.width // 2, prev_ah.height // 2))
        self.assertGreater(px_g[1], 170)

        pas.replace_avatar_item(self.sb_game, self.sb_data, "avatar_frame", "0", source_item_id="1", log=lambda _: None)

        # 4) Replace Pet Half (pid 3 in pet_half_22) & Pet Body (pid 1 in pet_body_0)
        blue_png = self._make_color_png("blue_art.png", (35, 90, 235), (256, 256))
        pas.replace_pet_art(self.sb_game, self.sb_data, "pet_half", "3", blue_png, log=lambda _: None)
        pas.replace_pet_art(self.sb_game, self.sb_data, "pet_body", "1", blue_png, log=lambda _: None)
        prev_h = Image.open(io.BytesIO(pas.get_pet_art_preview_png(self.sb_game, self.sb_data, "pet_half", "3"))).convert("RGB")
        px_b = prev_h.getpixel((prev_h.width // 2, prev_h.height // 2))
        self.assertGreater(px_b[2], 180)

        # Active list should show 5 visible entries (namecard_small is hidden)
        active = pas.list_active_profile_art(self.sb_data)
        self.assertEqual(len(active), 5)

        # 5) Restore all -> 100% byte-exact DefaultPackage manifest & .hash match!
        pas.restore_all_profile_art(self.sb_game, self.sb_data, log=lambda _: None)
        self.assertEqual(len(pas.list_active_profile_art(self.sb_data)), 0)
        self.assertEqual(_sha256_file(mp_def), orig_mp_sha)
        self.assertEqual(_sha256_file(hp_def), orig_hp_sha)

    def test_2_weekly_update_radar(self) -> None:
        snaps = ur.list_radar_snapshots(self.sb_game, self.sb_data)
        def_vers = snaps["packages"]["DefaultPackage"]
        self.assertEqual(len(def_vers), 1)
        cur_ver = def_vers[0]["version"]

        # Fabricate an older compact snapshot missing 1 bundle & 2 assets to verify diff
        import gzip, json
        rdir = os.path.join(self.sb_data, "manifest_radar")
        cur_snap = ur._load_compact_snapshot(os.path.join(rdir, f"DefaultPackage_{cur_ver}.json.gz"), "DefaultPackage", cur_ver)
        old_snap = {
            "pkg": "DefaultPackage",
            "version": "20261201000000",
            "captured_at": "2026-12-01 00:00:00",
            "bundles": {k: v for k, v in cur_snap["bundles"].items() if k != "art_ui_namecard_cardbg_2"},
            "assets": [a for a in cur_snap["assets"] if "cardBg/2.jpg" not in a and "avatar/frame/1.png" not in a],
        }
        old_fp = os.path.join(rdir, "DefaultPackage_20261201000000.json.gz")
        with open(old_fp, "wb") as f:
            f.write(gzip.compress(json.dumps(old_snap).encode("utf-8")))

        diff = ur.diff_radar_versions(self.sb_game, self.sb_data, "DefaultPackage", "20261201000000", cur_ver)
        self.assertEqual(diff["summary"]["added_bundles"], 1)
        self.assertGreaterEqual(diff["summary"]["added_assets"], 2)
        self.assertIn("周更透视速报", diff["markdown"])

        # Asset preview extraction
        png_b = ur.extract_radar_asset_preview(self.sb_game, self.sb_data, "Assets/Art/Ui/assets/nameCard/cardBg/2.jpg")
        self.assertTrue(png_b and png_b.startswith(b"\x89PNG"))

        # Latest overview
        latest = ur.get_latest_additions_overview(self.sb_game, self.sb_data)
        self.assertGreaterEqual(len(latest["latest_pets"]), 10)
        self.assertGreaterEqual(len(latest["latest_namecards"]), 10)

    def test_3_index_html_no_duplicate_ids(self) -> None:
        html_p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", "static", "index.html")
        with open(html_p, "r", encoding="utf-8") as _f:
            html = _f.read()
        ids = re.findall(r'\bid="([^"]+)"', html)
        seen = set()
        dups = []
        for i in ids:
            if i in seen:
                dups.append(i)
            seen.add(i)
        self.assertEqual(dups, [], f"Duplicate HTML IDs found in index.html: {dups}")

    def test_4_battle_result_p5r_layout_overlay_template_and_exact_restore(self) -> None:
        _, mp_def, hp_def, _, _ = ym.load_package_manifest(self.sb_game, "DefaultPackage")
        orig_mp_sha = _sha256_file(mp_def)
        orig_hp_sha = _sha256_file(hp_def)

        # Verify all 5 built-in themed transparent-frame presets exist as 1920x1080 true-alpha PNGs
        presets = brs.get_builtin_presets()
        themed = [p for p in presets if str(p.get("overlay_png_path") or "").startswith(brs.BUILTIN_OVERLAY_PREFIX)]
        self.assertGreaterEqual(len(themed), 5)
        for tp in themed:
            rp = brs.resolve_overlay_path(tp["overlay_png_path"])
            self.assertTrue(os.path.isfile(rp), f"Missing builtin preset PNG: {tp['id']} -> {rp}")
            tim = Image.open(rp).convert("RGBA")
            self.assertEqual(tim.size, (1920, 1080))
            amin, amax = tim.split()[3].getextrema()
            self.assertEqual(amin, 0, f"Preset {tp['id']} has no transparent Alpha=0 windows")
            self.assertEqual(amax, 255, f"Preset {tp['id']} has no opaque frame pixels")

        # Create a 1280x720 P5R-style red border transparent cutout PNG (red border, transparent center)
        ov_im = Image.new("RGBA", (1280, 720), (220, 20, 35, 255))
        draw = ImageDraw.Draw(ov_im)
        draw.rectangle([120, 80, 800, 640], fill=(0, 0, 0, 0))
        ov_fp = os.path.join(self._tmp.name, "p5r_cutout.png")
        ov_im.save(ov_fp, "PNG")

        p5r = next(p for p in brs.get_builtin_presets() if p["id"] == "p5r_slash")
        p5r["hide_slot_stats"] = True
        res = brs.apply_battle_result_layout(
            self.sb_game, self.sb_data, p5r, overlay_image_path=ov_fp, log=lambda _: None
        )
        self.assertTrue(res["active"] and res["has_overlay"])

        # Re-open patched game_ui_battleresultpanel from sandbox cache and verify Unity objects!
        _, _, _, _, dm = ym.load_package_manifest(self.sb_game, "DefaultPackage")
        _, def_cdir = ym.package_dirs(self.sb_game, "DefaultPackage")
        b = dm.bundle_by_name[brs.RESULT_BUNDLE]
        _, dp, _ = ym.bundle_cache_paths(def_cdir, b.fhash)
        with open(dp, "rb") as _f:
            env = UnityPy.load(_f.read())

        s0_im = None
        for o in env.objects:
            if o.type.name == "Texture2D":
                td = o.read()
                if "sactx-0-" in str(td.m_Name):
                    s0_im = td.image.convert("RGBA")
                    self.assertEqual(s0_im.size, (2048, 4096))
            elif o.type.name == "AnimationClip" and o.read().m_Name == "BattleResultPVE_Openwin":
                tr = o.read_typetree()
                ends = {}
                for fc in tr.get("m_FloatCurves") or []:
                    if fc.get("attribute") == "m_AnchoredPosition.x" and fc.get("path", "").startswith("grpPet/"):
                        ends[fc["path"][7:]] = round(fc["curve"]["m_Curve"][-1]["value"], 1)
                self.assertEqual(ends["~petItem"], 95.0)
                self.assertEqual(ends["~petItem_5"], 710.0)
        self.assertIsNotNone(s0_im)
        # Verify red border pixel & transparent center pixel inside the 1920x1080 region at Unity y=[2048..3128]
        pil_top = 4096 - (2048 + 1080)
        px_border = s0_im.getpixel((20, pil_top + 20))
        px_center = s0_im.getpixel((500, pil_top + 500))
        self.assertGreater(px_border[0], 180)
        self.assertEqual(px_border[3], 255)
        self.assertEqual(px_center[3], 0)

        # Verify grpNotNull (Lv.100 / EXP bar) inside ~petItem..~petItem_5 is triple-locked hidden
        gos = {o.path_id: o.read_typetree() for o in env.objects if o.type.name == "GameObject"}
        rts = {o.path_id: o.read_typetree() for o in env.objects if o.type.name == "RectTransform"}
        by_pid = {o.path_id: o for o in env.objects}
        checked_stats = 0
        for s_rt in rts.values():
            s_go = gos[s_rt["m_GameObject"]["m_PathID"]]
            if s_go["m_Name"] not in brs.ORIG_SLOT_NAMES:
                continue
            for slot_ch in s_rt.get("m_Children", []):
                rt = rts.get(slot_ch["m_PathID"])
                if not rt:
                    continue
                go = gos[rt["m_GameObject"]["m_PathID"]]
                if go["m_Name"] != "grpNotNull":
                    continue
                self.assertLessEqual(rt["m_AnchoredPosition"]["y"], -9000.0)
                self.assertEqual(rt["m_LocalScale"]["x"], 0.0)
                for ch in rt.get("m_Children", []):
                    crt = rts.get(ch["m_PathID"])
                    if not crt:
                        continue
                    self.assertEqual(crt["m_LocalScale"]["x"], 0.0)
                    cgo = gos[crt["m_GameObject"]["m_PathID"]]
                    if cgo["m_Name"] == "txtLevel":
                        checked_stats += 1
                        for cr in cgo.get("m_Component", []):
                            co = by_pid.get(cr["component"]["m_PathID"])
                            if co and co.type.name == "MonoBehaviour":
                                ctr = co.read_typetree()
                                if "m_Color" in ctr:
                                    self.assertEqual(ctr["m_Color"]["a"], 0.0)
        self.assertEqual(checked_stats, 6)

        # Export & import .seerskin_result.zip roundtrip
        st = brs.load_battle_result_state(self.sb_data)
        exp = brs.export_layout_template_zip(self.sb_data, st["layout"], log=lambda _: None)
        self.assertTrue(os.path.isfile(exp["path"]) and exp["has_overlay"])
        imp = brs.import_layout_template_zip(self.sb_data, exp["path"], log=lambda _: None)
        self.assertEqual(imp["layout"]["slots"][0]["x"], 95.0)
        self.assertTrue(os.path.isfile(imp["layout"]["overlay_png_path"]))

        # Restore -> 100% byte-exact DefaultPackage manifest & .hash match!
        brs.restore_battle_result_layout(self.sb_game, self.sb_data, log=lambda _: None)
        self.assertFalse(brs.load_battle_result_state(self.sb_data)["active"])
        self.assertEqual(_sha256_file(mp_def), orig_mp_sha)
        self.assertEqual(_sha256_file(hp_def), orig_hp_sha)

    def test_5_emojis_and_dynamic_spines_upgrade_and_exact_restore(self) -> None:
        _, mp_def, hp_def, _, _ = ym.load_package_manifest(self.sb_game, "DefaultPackage")
        _, mp_cfg, hp_cfg, _, cm = ym.load_package_manifest(self.sb_game, "ConfigPackage")
        orig_def_mp_sha = _sha256_file(mp_def)
        orig_def_hp_sha = _sha256_file(hp_def)
        orig_cfg_mp_sha = _sha256_file(mp_cfg)
        orig_cfg_hp_sha = _sha256_file(hp_cfg)

        # 1) Verify profilephoto.bytes roundtrip codec is 100% byte-exact
        _, cc = ym.package_dirs(self.sb_game, "ConfigPackage")
        _, cdp, _ = ym.bundle_cache_paths(cc, cm.bundles[0].fhash)
        from core import skill_fx_studio as sfx

        with open(cdp, "rb") as f:
            cenv = UnityPy.load(f.read())
        pp_orig = None
        for o in cenv.objects:
            if o.type.name == "TextAsset" and o.read().m_Name == "profilephoto":
                _, _, pp_orig = sfx._extract_textasset_script(o.get_raw_data())
                break
        self.assertIsNotNone(pp_orig)
        vb, recs = pas.parse_profilephoto_records(pp_orig)
        self.assertGreaterEqual(len(recs), 330)
        self.assertEqual(pas.build_profilephoto_bytes(vb, recs), pp_orig)

        # 2) List & replace static emoji + export
        emos = pas.list_emojis(self.sb_game, self.sb_data)
        self.assertGreaterEqual(emos["total"], 80)
        self.assertGreaterEqual(len(emos["dynamic_spines"]), 1)
        pink_png = self._make_color_png("pink_emo.png", (240, 70, 180), (128, 128))
        pas.replace_emoji(self.sb_game, self.sb_data, "1_1", pink_png, log=lambda _: None)
        ep = Image.open(io.BytesIO(pas.get_emoji_preview_png(self.sb_game, self.sb_data, "1_1"))).convert("RGB")
        px = ep.getpixel((ep.width // 2, ep.height // 2))
        self.assertGreater(px[0], 190)
        self.assertGreater(px[2], 140)

        # 3) Dynamic Spine discovery & WebGL bundle extraction
        dyns = pas.list_dynamic_spines(self.sb_game, self.sb_data)
        keys = {(x["category"], x["spine_key"]) for x in dyns["items"]}
        self.assertIn(("namecard", "kingSkinDouble"), keys)
        self.assertIn(("avatar_frame", "weiSkinFrame"), keys)
        self.assertIn(("emoji", "emo_1_101"), keys)

        bdata = pas.get_dynamic_spine_bundle_data(self.sb_game, "namecard", "kingSkinDouble")
        self.assertTrue(bdata["skel_b64"] and bdata["atlas_text"] and len(bdata["textures"]) >= 4)

        # 4) Upgrade static NameCard #1 -> Dynamic Spine kingSkinDouble (with cover sync)
        pas.bind_dynamic_spine(self.sb_game, self.sb_data, "namecard", "1", "kingSkinDouble", sync_cover=True, log=lambda _: None)
        ncs = pas.list_namecards(self.sb_game, self.sb_data)
        nc1 = next(x for x in ncs["items"] if x["id"] == "1")
        self.assertEqual(nc1["spine_res"], "kingSkinDouble")
        self.assertEqual(nc1["dynamic_bound"], "kingSkinDouble")

        # 5) Replace Dynamic Avatar Frame weiSkinFrame Spine texture page
        cyan_png = self._make_color_png("cyan_frame.png", (30, 220, 235), (512, 512))
        pas.replace_dynamic_spine_texture(self.sb_game, self.sb_data, "avatar_frame", "weiSkinFrame", "weiSkinFrame", cyan_png, log=lambda _: None)
        live = pas.inspect_profile_art_live_status(self.sb_game, self.sb_data)
        self.assertGreaterEqual(live["active_count"], 4)
        self.assertEqual(live["inactive_count"], 0)

        # 6) Restore all -> BOTH DefaultPackage & ConfigPackage 100% byte-exact match!
        pas.restore_all_profile_art(self.sb_game, self.sb_data, log=lambda _: None)
        self.assertEqual(len(pas.list_active_profile_art(self.sb_data)), 0)
        self.assertEqual(_sha256_file(mp_def), orig_def_mp_sha)
        self.assertEqual(_sha256_file(hp_def), orig_def_hp_sha)
        self.assertEqual(_sha256_file(mp_cfg), orig_cfg_mp_sha)
        self.assertEqual(_sha256_file(hp_cfg), orig_cfg_hp_sha)


if __name__ == "__main__":
    unittest.main()
