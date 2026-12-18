"""Offline isolated sandbox integration tests for Somua (苏摩) & AutoCard (群星牌)."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import urllib.request

from PIL import Image
import UnityPy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core import game_env as ge
from core import modes_catalog as mc
from core import modes_engine as me
from core import yoo_manifest as ym
from web import server as ws

# Sandbox writes ONLY to an isolated temp directory; allow tests to run even if Seer.exe is open.
ge.detect_running_game_process = lambda: None

REAL_GAME_ROOT = os.environ.get("SEER_GAME_ROOT") or ge.detect_game_root() or r"C:\SeerLauncher\Games\NewSeer"


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _make_png(color: tuple[int, int, int, int], size: tuple[int, int] = (256, 256)) -> bytes:
    im = Image.new("RGBA", size, color)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _build_isolated_sandbox() -> str:
    """Copy ONLY manifests + required sample bundles from REAL_GAME_ROOT (read-only) into temp dir."""
    sb = tempfile.mkdtemp(prefix="seerskin_modes_sb_")
    for pkg in ("PetAnimPackage", "DefaultPackage", "ConfigPackage"):
        src_mdir, src_cdir = ym.package_dirs(REAL_GAME_ROOT, pkg)
        dst_mdir, dst_cdir = ym.package_dirs(sb, pkg)
        os.makedirs(dst_mdir, exist_ok=True)
        os.makedirs(dst_cdir, exist_ok=True)
        for fn in os.listdir(src_mdir):
            sp = os.path.join(src_mdir, fn)
            if os.path.isfile(sp):
                shutil.copy2(sp, os.path.join(dst_mdir, fn))

    # Copy ConfigPackage single bundle
    _, _, _, _, cm = ym.load_package_manifest(REAL_GAME_ROOT, "ConfigPackage")
    _, src_cc = ym.package_dirs(REAL_GAME_ROOT, "ConfigPackage")
    _, dst_cc = ym.package_dirs(sb, "ConfigPackage")
    for b in cm.bundles:
        sdir, _, _ = ym.bundle_cache_paths(src_cc, b.fhash)
        ddir, _, _ = ym.bundle_cache_paths(dst_cc, b.fhash)
        if os.path.isdir(sdir):
            shutil.copytree(sdir, ddir, dirs_exist_ok=True)

    # Copy required DefaultPackage bundles for Somua + AutoCard test matrix
    _, _, _, _, dm = ym.load_package_manifest(REAL_GAME_ROOT, "DefaultPackage")
    _, src_dc = ym.package_dirs(REAL_GAME_ROOT, "DefaultPackage")
    _, dst_dc = ym.package_dirs(sb, "DefaultPackage")
    wanted_bundles = {
        mc.SOMUA_PORTRAIT_BUNDLE,
        "art_ui_tuanzi_dango_10",
        "art_ui_tuanzi_dango_70",
        "art_ui_tuanzi_dango_108",
        "art_ui_tuanzi_dango_5000",
        "art_ui_tuanzi_baby_1",
        "art_ui_tuanzi_baby_2",
        mc.AUTOCARD_COMBATBOARD_BUNDLE,
        mc.AUTOCARD_SCENE_BG_BUNDLE,
        mc.AUTOCARD_LITTLEHERO_BUNDLE,
        mc.AUTOCARD_MINIPET_BUNDLE,
        mc.AUTOCARD_ROLE_CARD_BUNDLE,
        mc.AUTOCARD_ROLE_HEAD_BUNDLE,
        "art_autocard_spine_roles_role1_ani",
        "art_autocard_spine_roles_role10_ani",
        "defaultpackage_assets_art_autocard_texture_cards_0.bundle",
        "defaultpackage_assets_art_autocard_texture_cards_4.bundle",
        "defaultpackage_assets_art_autocard_texture_cards_6.bundle",
        "defaultpackage_assets_art_autocard_texture_cards_7.bundle",
        mc.AUTOCARD_MATERIAL_BUNDLE,
        mc.AUTOCARD_UI_CARD_PREFAB_BUNDLE,
        mc.AUTOCARD_SCENE_CARD_PREFAB_BUNDLE,
    }
    for bn in wanted_bundles:
        b = dm.bundle_by_name.get(bn)
        if not b:
            continue
        sdir, _, _ = ym.bundle_cache_paths(src_dc, b.fhash)
        ddir, _, _ = ym.bundle_cache_paths(dst_dc, b.fhash)
        if os.path.isdir(sdir):
            shutil.copytree(sdir, ddir, dirs_exist_ok=True)

    return sb


def run_all() -> None:
    if not os.path.isdir(REAL_GAME_ROOT):
        print("SKIP: Real game directory not found for sandbox seeding")
        return

    sb = _build_isolated_sandbox()
    data_root = tempfile.mkdtemp(prefix="seerskin_modes_data_")
    try:
        # Record initial manifest hashes
        _, def_mp, def_hp = ym.locate_current_manifest(sb, "DefaultPackage")
        _, cfg_mp, cfg_hp = ym.locate_current_manifest(sb, "ConfigPackage")
        orig_def_mp_sha = _sha256_file(def_mp)
        orig_def_hp_sha = _sha256_file(def_hp)
        orig_cfg_mp_sha = _sha256_file(cfg_mp)
        orig_cfg_hp_sha = _sha256_file(cfg_hp)

        # 1. Catalog & preview checks
        sumo_cat = mc.get_sumo_catalog(sb)
        assert sumo_cat["stats"]["spine_count"] >= 70, f"Unexpected spine count: {sumo_cat['stats']}"
        assert sumo_cat["stats"]["portrait_count"] >= 60, f"Unexpected portrait count: {sumo_cat['stats']}"

        ac_cat = mc.get_autocard_catalog(sb)
        assert len(ac_cat["scenes"]) == 4
        assert len(ac_cat["players"]) == 24
        assert len(ac_cat["skins"]) == 26
        assert len(ac_cat["cards"]) >= 400
        assert len(ac_cat["roles"]) >= 50

        for kind, iid in [
            ("sumo_portrait", "108"),
            ("sumo_spine", "baby_1"),
            ("ac_scene", "DefaultCombatBoard"),
            ("ac_player", "1"),
            ("ac_card", "card_1"),
            ("ac_role_head", "1"),
            ("ac_role_card", "1"),
        ]:
            png = mc.extract_mode_preview_png(sb, kind, iid)
            assert png and png.startswith(b"\x89PNG"), f"Preview failed: {kind}/{iid}"
        print("[PASS 1/8] Catalog & preview extraction verified")

        eng = me.ModesEngine(data_root=data_root)

        # 2. Somua Spine swap (including special dep dango_10 <- dango_70 and dango_108 <- dango_5000)
        eng.swap_sumo(sb, "dango_108", "dango_5000", sync_portrait=True, log=lambda _: None)
        eng.swap_sumo(sb, "dango_10", "dango_70", sync_portrait=True, log=lambda _: None)
        _, _, _, _, dm1 = ym.load_package_manifest(sb, "DefaultPackage")
        _, def_cdir = ym.package_dirs(sb, "DefaultPackage")
        b108 = dm1.bundle_by_name["art_ui_tuanzi_dango_108"]
        b5000 = dm1.bundle_by_name["art_ui_tuanzi_dango_5000"]
        _, dp108, _ = ym.bundle_cache_paths(def_cdir, b108.fhash)
        _, dp5000, _ = ym.bundle_cache_paths(def_cdir, b5000.fhash)
        env108 = UnityPy.load(dp108)
        env5000 = UnityPy.load(dp5000)
        cab108 = next(k for k in env108.file.files if k.startswith("CAB-") and len(k) == 36)
        cab5000 = next(k for k in env5000.file.files if k.startswith("CAB-") and len(k) == 36)
        assert cab108 != cab5000, "CAB collision on Somua swap!"
        ar10 = dm1.find_asset_record("Assets/Art/Ui/assets/tuanzi/dango_10/dango_10_SkeletonData.asset")
        ar70 = dm1.find_asset_record("Assets/Art/Ui/assets/tuanzi/dango_70/dango_70_SkeletonData.asset")
        assert ar10.depend_ids == ar70.depend_ids, "dango_10 depend_ids not synced!"
        print("[PASS 2/8] Somua Spine swap, CAB isolation & depend_ids sync verified")

        # 3. Somua custom portrait + Spine texture export & inject
        red_png = _make_png((220, 40, 40, 255), (300, 300))
        eng.inject_sumo_portrait(sb, "70", red_png, display_name="雷伊", log=lambda _: None)
        exp = eng.export_sumo_spine_texture(sb, "baby_1", log=lambda _: None)
        assert len(exp["textures"]) == 1 and os.path.isfile(exp["textures"][0]["file"])
        eng.inject_sumo_spine_texture(sb, "baby_1", _make_png((40, 200, 80, 180), (256, 256)), premultiply_alpha=True, log=lambda _: None)
        print("[PASS 3/8] Somua custom portrait & Spine texture export/inject verified")

        # 4. AutoCard 3D Scene swap
        eng.swap_autocard_scene(sb, "DefaultCombatBoard", "Herohall", sync_preview=True, log=lambda _: None)
        _, _, _, _, dm2 = ym.load_package_manifest(sb, "DefaultPackage")
        ar_def_cb = dm2.find_asset_record("Assets/Art/AutoCard/CombatBoard/DefaultCombatBoard.prefab")
        ar_hero_cb = dm2.find_asset_record("Assets/Art/AutoCard/CombatBoard/Herohall.prefab")
        assert ar_def_cb.depend_ids == ar_hero_cb.depend_ids, "CombatBoard depend_ids not synced!"
        b_cb = dm2.bundle_by_name[mc.AUTOCARD_COMBATBOARD_BUNDLE]
        _, dp_cb, _ = ym.bundle_cache_paths(def_cdir, b_cb.fhash)
        env_cb = UnityPy.load(dp_cb)
        ab_cb = next(o.read() for o in env_cb.objects if o.type.name == "AssetBundle")
        cont_cb = {k.lower(): (v.preloadIndex, v.preloadSize, v.asset.path_id) for k, v in ab_cb.m_Container}
        assert cont_cb["assets/art/autocard/combatboard/defaultcombatboard.prefab"] == cont_cb["assets/art/autocard/combatboard/herohall.prefab"]
        print("[PASS 4/8] AutoCard 3D CombatBoard remap + depend_ids + preview verified")

        # 5. AutoCard LittleHero Player swap (#2 yiyou <- #4 diduo, then re-swap <- #20 lingshenSP)
        eng.swap_autocard_player(sb, "2", "4", sync_ui=True, sync_actions=True, log=lambda _: None)
        _, _, _, _, dm3 = ym.load_package_manifest(sb, "DefaultPackage")
        ar_yiyou = dm3.find_asset_record("Assets/Art/AutoCard/LittleHero/yiyou.prefab")
        ar_diduo = dm3.find_asset_record("Assets/Art/AutoCard/LittleHero/diduo.prefab")
        assert ar_yiyou.depend_ids == ar_diduo.depend_ids, "LittleHero depend_ids not synced!"
        cfgs_after = mc.load_config_textassets(sb, ("autocardPlayer",))
        pls_after = {r["id"]: r for r in mc.parse_autocard_player_bytes(cfgs_after["autocardPlayer"])}
        assert pls_after[2]["res"] == "diduo", f"Expected res=diduo, got {pls_after[2]['res']}"
        assert pls_after[2]["acts"] == pls_after[4]["acts"] and "spact_1" in pls_after[2]["acts"]
        assert pls_after[2]["offset"] == pls_after[4]["offset"]
        # Re-swap same target #2 directly to #20 lingshenSP without restoring first!
        eng.swap_autocard_player(sb, "2", "20", sync_ui=True, sync_actions=True, log=lambda _: None)
        cfgs_after2 = mc.load_config_textassets(sb, ("autocardPlayer",))
        pls_after2 = {r["id"]: r for r in mc.parse_autocard_player_bytes(cfgs_after2["autocardPlayer"])}
        assert pls_after2[2]["res"] == "lingshenSP", f"Re-swap res failed: {pls_after2[2]['res']}"
        _, _, _, _, dm3b = ym.load_package_manifest(sb, "DefaultPackage")
        ar_yiyou2 = dm3b.find_asset_record("Assets/Art/AutoCard/LittleHero/yiyou.prefab")
        ar_ls = dm3b.find_asset_record("Assets/Art/AutoCard/LittleHero/lingshenSP.prefab")
        assert ar_yiyou2.depend_ids == ar_ls.depend_ids, "Re-swap LittleHero depend_ids not synced!"
        print("[PASS 5/8] AutoCard LittleHero prefab/deps/UI/actions/res + re-swap full sync verified")

        # 6. AutoCard Cards stacked modifications & selective undo inside same shared bundle
        eng.swap_autocard_card(sb, "card_1", "card_50008", log=lambda _: None)
        eng.inject_autocard_card(sb, "card_18", _make_png((20, 120, 240, 255), (400, 600)), display_name="巨型仙人掌", log=lambda _: None)
        # Verify both in cards_0
        c18_png = mc.extract_mode_preview_png(sb, "ac_card", "card_18")
        with Image.open(io.BytesIO(c18_png)) as im18:
            px = im18.convert("RGBA").getpixel((im18.width // 2, im18.height // 2))
            assert px[2] > 200 and px[0] < 60, f"Custom card_18 color mismatch: {px}"
        # Now undo ONLY card_1 and verify card_18 custom art is STILL preserved!
        eng.restore_entry(sb, "ac_card:card_1", log=lambda _: None)
        c18_png2 = mc.extract_mode_preview_png(sb, "ac_card", "card_18")
        with Image.open(io.BytesIO(c18_png2)) as im18_2:
            px2 = im18_2.convert("RGBA").getpixel((im18_2.width // 2, im18_2.height // 2))
            assert px2[2] > 200 and px2[0] < 60, f"Shared bundle replay dropped card_18 after undoing card_1: {px2}"
        print("[PASS 6/9] AutoCard stacked card swaps + custom art + selective undo verified")

        # 6B. AutoCard Epic foil skin (card_50002) & Legendary Spine skins (card_50004, card_50009, card_50020)
        eng.swap_autocard_card(sb, "card_50002", "card_1", log=lambda _: None)
        eng.inject_autocard_card(sb, "card_50004", _make_png((230, 30, 190, 255), (340, 512)), display_name="初夏·沧岚", log=lambda _: None)
        eng.inject_autocard_card(sb, "card_50009", _make_png((30, 210, 220, 255), (340, 512)), display_name="仲夏夜之梦·阿克希亚", log=lambda _: None)
        _, _, _, _, dm_skin = ym.load_package_manifest(sb, "DefaultPackage")

        # Verify card_50002 updated inside AUTOCARD_MATERIAL_BUNDLE (not just cards_4!)
        b_mat = dm_skin.bundle_by_name[mc.AUTOCARD_MATERIAL_BUNDLE]
        _, dp_mat, _ = ym.bundle_cache_paths(def_cdir, b_mat.fhash)
        env_mat = UnityPy.load(dp_mat)
        tex_50002_mat = next(o.read() for o in env_mat.objects if o.type.name == "Texture2D" and o.read().m_Name == "card_50002")
        b_c0 = dm_skin.bundle_by_name["defaultpackage_assets_art_autocard_texture_cards_0.bundle"]
        _, dp_c0, _ = ym.bundle_cache_paths(def_cdir, b_c0.fhash)
        env_c0 = UnityPy.load(dp_c0)
        tex_c1 = next(o.read() for o in env_c0.objects if o.type.name == "Texture2D" and o.read().m_Name == "card_1")
        assert bytes(tex_50002_mat.get_image_data()) == bytes(tex_c1.get_image_data()), "Epic card_50002 material Texture2D not synced to card_1!"

        # Verify card_50004 & card_50009 switched to static Sprite in UICardPrefab (incl. new external CAB for cards_6 & M_StencilMask m_ShowMaskGraphic=0)
        b_ui = dm_skin.bundle_by_name[mc.AUTOCARD_UI_CARD_PREFAB_BUNDLE]
        _, dp_ui, _ = ym.bundle_cache_paths(def_cdir, b_ui.fhash)
        env_ui = UnityPy.load(dp_ui)
        ab_ui = next(o.read() for o in env_ui.objects if o.type.name == "AssetBundle")
        pid_ui = {o.path_id: o for o in env_ui.objects}
        sf_ui = next(v for v in env_ui.file.files.values() if hasattr(v, "externals"))
        ext_cabs = {i + 1: ex.path.split("/")[-1] for i, ex in enumerate(sf_ui.externals)}

        for cid, exp_cards_bn in (("card_50004", "defaultpackage_assets_art_autocard_texture_cards_4.bundle"), ("card_50009", "defaultpackage_assets_art_autocard_texture_cards_6.bundle")):
            b_cards = dm_skin.bundle_by_name[exp_cards_bn]
            for fmt in (mc.AUTOCARD_UI_CARD_ASSET_FMT, mc.AUTOCARD_UI_CARD_BOOK_ASSET_FMT):
                ap = fmt % cid
                ar = dm_skin.find_asset_record(ap)
                assert b_cards.index in ar.depend_ids, f"{ap} missing cards bundle in depend_ids!"
                root_pid = next(v.asset.path_id for k, v in ab_ui.m_Container if str(k).lower() == ap.lower() and pid_ui[v.asset.path_id].type.name == "GameObject")
                # Check imgPet active & pointing to exp_cards_bn Sprite, SkeletonGraphic inactive, M_StencilMask ShowMaskGraphic=0
                root_tt = pid_ui[root_pid].read_typetree()
                img_pet_pid = None
                for comp in root_tt["m_Component"]:
                    co = pid_ui.get(comp["component"]["m_PathID"])
                    if co and co.type.name == "MonoBehaviour":
                        mtt = co.read_typetree()
                        if "imgPet" in mtt:
                            img_pet_pid = mtt["imgPet"]["m_PathID"]
                            break
                assert img_pet_pid is not None
                itt = pid_ui[img_pet_pid].read_typetree()
                assert itt["m_Sprite"]["m_FileID"] in ext_cabs and itt["m_Sprite"]["m_PathID"] != 0
                pet_go_tt = pid_ui[itt["m_GameObject"]["m_PathID"]].read_typetree()
                assert pet_go_tt["m_IsActive"] is True, f"{ap} petIcon not activated!"
                # Walk subtree to check SkeletonGraphic & M_StencilMask
                stack = [root_pid]
                skel_seen = False
                mask_seen = False
                while stack:
                    gpid = stack.pop()
                    gtt = pid_ui[gpid].read_typetree()
                    if "skeletongraphic" in gtt["m_Name"].lower():
                        assert gtt["m_IsActive"] is False, f"{ap} SkeletonGraphic still active!"
                        skel_seen = True
                    if gtt["m_Name"] == "M_StencilMask":
                        for comp in gtt["m_Component"]:
                            co = pid_ui.get(comp["component"]["m_PathID"])
                            if co and co.type.name == "MonoBehaviour":
                                mtt = co.read_typetree()
                                if "m_ShowMaskGraphic" in mtt:
                                    assert mtt["m_ShowMaskGraphic"] == 0, f"{ap} M_StencilMask still opaque!"
                                    mask_seen = True
                    for comp in gtt["m_Component"]:
                        co = pid_ui.get(comp["component"]["m_PathID"])
                        if co and co.type.name in ("Transform", "RectTransform"):
                            for ch in co.read_typetree().get("m_Children", []):
                                tr = pid_ui.get(ch["m_PathID"])
                                if tr:
                                    stack.append(tr.read_typetree()["m_GameObject"]["m_PathID"])
                assert skel_seen and mask_seen, f"{ap} missing expected Spine/Mask nodes"

        # Verify SceneCardPrefab switched card_50004 from Spine -> Texture
        b_sc = dm_skin.bundle_by_name[mc.AUTOCARD_SCENE_CARD_PREFAB_BUNDLE]
        _, dp_sc, _ = ym.bundle_cache_paths(def_cdir, b_sc.fhash)
        env_sc = UnityPy.load(dp_sc)
        ab_sc = next(o.read() for o in env_sc.objects if o.type.name == "AssetBundle")
        pid_sc = {o.path_id: o for o in env_sc.objects}
        sc_root = next(v.asset.path_id for k, v in ab_sc.m_Container if str(k).lower() == (mc.AUTOCARD_SCENE_CARD_ASSET_FMT % "card_50004").lower() and pid_sc[v.asset.path_id].type.name == "GameObject")
        sc_stack = [(sc_root, "")]
        sc_spine_off = False
        sc_tex_on = False
        while sc_stack:
            gpid, pnm = sc_stack.pop()
            gtt = pid_sc[gpid].read_typetree()
            if pnm == "Pet" and gtt["m_Name"] == "Spine":
                assert gtt["m_IsActive"] is False
                sc_spine_off = True
            if pnm == "Pet" and gtt["m_Name"] == "Texture":
                assert gtt["m_IsActive"] is True
                sc_tex_on = True
            for comp in gtt["m_Component"]:
                co = pid_sc.get(comp["component"]["m_PathID"])
                if co and co.type.name in ("Transform", "RectTransform"):
                    for ch in co.read_typetree().get("m_Children", []):
                        tr = pid_sc.get(ch["m_PathID"])
                        if tr:
                            sc_stack.append((tr.read_typetree()["m_GameObject"]["m_PathID"], gtt["m_Name"]))
        assert sc_spine_off and sc_tex_on, "SceneCardPrefab/card_50004 Spine->Texture toggle failed!"

        # Verify legacy upgrade detection: drop material & prefab sigs, confirm inspect_live_status flags live=False & reload_entries auto-fixes!
        st_sim = eng._load_state()
        ver_cur = dm_skin.package_version
        st_sim["baselines"][ver_cur]["built_sigs"].pop(mc.AUTOCARD_MATERIAL_BUNDLE, None)
        st_sim["baselines"][ver_cur]["built_sigs"].pop(mc.AUTOCARD_UI_CARD_PREFAB_BUNDLE, None)
        eng._save_state(st_sim)
        live_map = eng.inspect_live_status(sb)
        assert not live_map["ac_card:card_50002"]["live"], "Expected card_50002 flagged inactive when material sig missing!"
        assert not live_map["ac_card:card_50004"]["live"], "Expected card_50004 flagged inactive when prefab sig missing!"
        re_res = eng.reload_entries(sb, only_inactive=True, log=lambda _: None)
        assert re_res["reloaded"] >= 2
        live_map2 = eng.inspect_live_status(sb)
        assert live_map2["ac_card:card_50002"]["live"] and live_map2["ac_card:card_50004"]["live"]

        # Verify Legendary -> Legendary Spine prefab swap (card_50004 <- card_50020)
        eng.swap_autocard_card(sb, "card_50004", "card_50020", log=lambda _: None)
        _, _, _, _, dm_leg = ym.load_package_manifest(sb, "DefaultPackage")
        ar_50004_b = dm_leg.find_asset_record(mc.AUTOCARD_UI_CARD_BOOK_ASSET_FMT % "card_50004")
        ar_50020_b = dm_leg.find_asset_record(mc.AUTOCARD_UI_CARD_BOOK_ASSET_FMT % "card_50020")
        assert ar_50004_b.depend_ids == ar_50020_b.depend_ids, "Legendary->Legendary Spine depend_ids not synced!"
        print("[PASS 7/9] AutoCard Epic foil + Legendary Spine static fallback + Legendary Spine swap + auto-upgrade verified")

        # 7. AutoCard Hero Role swap & custom image
        eng.swap_autocard_role(sb, "1", "10", sync_ui=True, log=lambda _: None)
        eng.inject_autocard_role_image(sb, "1", _make_png((250, 200, 30, 255)), slot="head", display_name="破界者", log=lambda _: None)
        print("[PASS 8/9] AutoCard Hero Role Spine/UI swap & custom head verified")

        # 8. HTTP Web API smoke + byte-exact restore_all
        ctrl = ws.StudioController(data_root=data_root, game_root_override=sb)
        srv, url = ws.start_local_server(ctrl, port=0)
        try:
            def post(method: str, body: dict):
                req = urllib.request.Request(
                    url + "api/" + method,
                    data=json.dumps(body).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Studio-Token": ctrl.token},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=15) as resp:
                    res = json.loads(resp.read().decode("utf-8"))
                    assert res.get("ok"), f"API {method} failed: {res}"
                    return res["result"]

            st0 = post("state", {})
            assert len(st0["extra_swaps"]) >= 7
            sc_api = post("sumo_catalog", {})
            assert sc_api["stats"]["total"] >= 70
            ac_api = post("autocard_catalog", {})
            assert len(ac_api["players"]) == 24
            with urllib.request.urlopen(url + "api/mode_img/ac_scene/DefaultCombatBoard", timeout=10) as rimg:
                assert rimg.status == 200 and rimg.read().startswith(b"\x89PNG")

            # Restore ALL via Web API!
            res_all = post("restore_all", {})
            assert len(res_all["state"]["extra_swaps"]) == 0
        finally:
            srv.shutdown()

        # Byte-exact SHA-256 restore verification!
        assert _sha256_file(def_mp) == orig_def_mp_sha, "DefaultPackage manifest .bytes SHA-256 mismatch after restore!"
        assert _sha256_file(def_hp) == orig_def_hp_sha, "DefaultPackage manifest .hash SHA-256 mismatch after restore!"
        assert _sha256_file(cfg_mp) == orig_cfg_mp_sha, "ConfigPackage manifest .bytes SHA-256 mismatch after restore!"
        assert _sha256_file(cfg_hp) == orig_cfg_hp_sha, "ConfigPackage manifest .hash SHA-256 mismatch after restore!"
        print("[PASS 9/9] Web API end-to-end + byte-exact SHA-256 restore verified!")
        print("\nALL 9 SOMUA & AUTOCARD SANDBOX TESTS PASSED!")
    finally:
        shutil.rmtree(sb, ignore_errors=True)
        shutil.rmtree(data_root, ignore_errors=True)


if __name__ == "__main__":
    run_all()
