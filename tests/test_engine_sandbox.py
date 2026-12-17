"""End-to-end automated sandbox test suite for SeerSkin Studio core engine."""

from __future__ import annotations

import hashlib
import io
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image, ImageDraw
import UnityPy

from core import config_tables as ct
from core import head_service as hs
from core import skin_engine as se
from core import yoo_manifest as ym

GAME_COPY = os.environ.get("SEER_GAME_COPY") or os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "game_copy")
)


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def snapshot_tree(root: str) -> dict:
    snap = {}
    for dp, _, fns in os.walk(root):
        for fn in fns:
            fp = os.path.join(dp, fn)
            rel = os.path.relpath(fp, root)
            snap[rel] = (os.path.getsize(fp), sha256_file(fp))
    return snap


def cleanup_extra_files(root: str, baseline_keys: set) -> None:
    cur = snapshot_tree(root)
    for rel in set(cur) - baseline_keys:
        fp = os.path.join(root, rel)
        if os.path.isfile(fp):
            os.remove(fp)
    for dp, dns, fns in os.walk(root, topdown=False):
        if not dns and not fns:
            os.rmdir(dp)


def run_tests() -> None:
    # Ensure game_copy starts clean (remove any leftover orphans from earlier experiments)
    base_snap = snapshot_tree(GAME_COPY)
    print(f"[INIT] Baseline snapshot: {len(base_snap)} files in {GAME_COPY}")

    with tempfile.TemporaryDirectory(prefix="seerskin_test_") as tmp_dir:
        engine = se.SkinEngine(data_root=os.path.join(tmp_dir, "userdata"))

        # 1. Live catalog from monsters.bytes
        catalog = engine.get_monster_catalog(GAME_COPY)
        by_id = {x["id"]: x for x in catalog}
        assert len(catalog) >= 6571, f"Expected >=6571 monsters, got {len(catalog)}"
        assert by_id["3311"]["name"] == "圣光灵神"
        assert by_id["4950"]["name"] == "帝皇之戎"
        assert by_id["1400871"]["name"] == "直至烈阳升起·帝皇之戎"
        assert by_id["3311"]["has_model"] is True
        assert by_id["3311"]["has_head"] is True
        print(f"[PASS 1] Live catalog parsed {len(catalog)} pets (3311={by_id['3311']['name']}, 4950={by_id['4950']['name']})")

        # 2. Local head PNG extraction
        png3311 = engine.get_head_png(GAME_COPY, "3311")
        assert png3311 and png3311.startswith(b"\x89PNG\r\n\x1a\n")
        with Image.open(io.BytesIO(png3311)) as im:
            assert im.size == (200, 200), f"Unexpected head size {im.size}"
        print(f"[PASS 2] Local head PNG extracted for #3311 ({len(png3311)} B, 200x200)")

        # Record #3312 head image hash before swap to verify zero side-effect on sibling textures
        png3312_before = engine.get_head_png(GAME_COPY, "3312", prefer_live=True)
        png2607_before = engine.get_head_png(GAME_COPY, "2607", prefer_live=True)
        assert png3312_before and png2607_before

        # 3. Normal unrestricted swap: 3311 <- 2607
        res_swap = engine.swap_pet(GAME_COPY, "3311", "2607", log=lambda m: print("  ", m))
        assert res_swap["count"] == 1
        assert res_swap["items"][0]["head_synced"] is True
        # Verify pet bundle container & name
        _, _, _, _, pm1 = ym.load_package_manifest(GAME_COPY, se.PET_PKG)
        _, pcdir = ym.package_dirs(GAME_COPY, se.PET_PKG)
        _, b3311 = pm1.find_asset("Assets/Pets/3311.prefab")
        _, dp3311, _ = ym.bundle_cache_paths(pcdir, b3311.fhash)
        env3311 = UnityPy.load(dp3311)
        ab_obj = next(o.read() for o in env3311.objects if o.type.name == "AssetBundle")
        assert ab_obj.m_Name == "ppets_3311"
        assert ab_obj.m_Container[0][0] == "assets/pets/3311.prefab"
        # Verify head swap & sibling preservation
        png3311_after = engine.get_head_png(GAME_COPY, "3311", prefer_live=True)
        png3312_after = engine.get_head_png(GAME_COPY, "3312", prefer_live=True)
        assert png3312_after == png3312_before, "Sibling head #3312 was modified!"
        with Image.open(io.BytesIO(png3311_after)) as im_a, Image.open(io.BytesIO(png2607_before)) as im_b:
            assert im_a.size == im_b.size
            assert im_a.tobytes() == im_b.tobytes(), "Swapped head #3311 pixels do not match #2607!"
        print("[PASS 3] Normal swap 3311 <- 2607 verified (model container + cross-format head + sibling intact)")

        # 4. Workshop: Export pet textures -> Recolor -> Reimport (#760)
        exp_dir = os.path.join(tmp_dir, "export_760")
        exp_res = engine.export_pet_textures(GAME_COPY, "760", out_dir=exp_dir, log=lambda m: print("  ", m))
        assert len(exp_res["textures"]) >= 1
        tex0 = exp_res["textures"][0]
        edited_png = os.path.join(tmp_dir, "edited_760.png")
        with Image.open(tex0["file"]) as im0:
            im_edit = im0.convert("RGBA")
            # Paint a distinct test marker in top-left 16x16
            draw = ImageDraw.Draw(im_edit)
            draw.rectangle([0, 0, 15, 15], fill=(255, 0, 128, 255))
            im_edit.save(edited_png, format="PNG")
        rec_res = engine.apply_recolored_textures(
            GAME_COPY, "760", {tex0["name"]: edited_png}, log=lambda m: print("  ", m)
        )
        assert rec_res["replaced_count"] == 1
        # Verify pixel readback
        _, _, _, _, pm_rc = ym.load_package_manifest(GAME_COPY, se.PET_PKG)
        _, b760 = pm_rc.find_asset("Assets/Pets/760.prefab")
        _, dp760, _ = ym.bundle_cache_paths(pcdir, b760.fhash)
        env760 = UnityPy.load(dp760)
        reloaded_tex = next(
            o.read() for o in env760.objects if o.type.name == "Texture2D" and o.read().m_Name == tex0["name"]
        )
        px = reloaded_tex.image.convert("RGBA").getpixel((5, 5))
        assert px == (255, 0, 128, 255), f"Recolored pixel mismatch: got {px}"
        print(f"[PASS 4] Workshop export & recolor reimport on #760 verified (pixel={px})")

        # 5. Workshop: Arbitrary custom .bundle import (NO SHA256 whitelist!) -> #4875
        custom_bundle_file = os.path.join(tmp_dir, "my_custom_mod_skin.bundle")
        shutil.copyfile(dp760, custom_bundle_file)
        cb_res = engine.install_custom_bundle(
            GAME_COPY,
            "4875",
            custom_bundle_file,
            source_label="朋友自制炎魔改色.bundle",
            log=lambda m: print("  ", m),
        )
        _, _, _, _, pm_cb = ym.load_package_manifest(GAME_COPY, se.PET_PKG)
        _, b4875 = pm_cb.find_asset("Assets/Pets/4875.prefab")
        _, dp4875, _ = ym.bundle_cache_paths(pcdir, b4875.fhash)
        env4875 = UnityPy.load(dp4875)
        ab4875 = next(o.read() for o in env4875.objects if o.type.name == "AssetBundle")
        assert ab4875.m_Name == "ppets_4875"
        assert ab4875.m_Container[0][0] == "assets/pets/4875.prefab"
        print(f"[PASS 5] Arbitrary custom .bundle import onto #4875 verified ({cb_res['new_model_hash'][:12]})")

        # 6. Workshop: Custom PNG head injection + orientation check (top=RED, bottom=BLUE)
        test_im = Image.new("RGBA", (256, 256), (0, 0, 255, 255))
        draw = ImageDraw.Draw(test_im)
        draw.rectangle([0, 0, 255, 127], fill=(255, 0, 0, 255))
        buf = io.BytesIO()
        test_im.save(buf, format="PNG")
        engine.install_custom_head(GAME_COPY, "4875", buf.getvalue(), log=lambda m: print("  ", m))
        png4875_live = engine.get_head_png(GAME_COPY, "4875", prefer_live=True)
        with Image.open(io.BytesIO(png4875_live)) as im_chk:
            assert im_chk.size == (200, 200)
            top_px = im_chk.convert("RGBA").getpixel((100, 30))
            bot_px = im_chk.convert("RGBA").getpixel((100, 170))
            assert top_px == (255, 0, 0, 255) and bot_px == (0, 0, 255, 255), (
                f"Head orientation wrong! top={top_px}, bot={bot_px}"
            )
        print(f"[PASS 6] Custom 200x200 PNG head injection verified (top={top_px}, bottom={bot_px})")

        # 7. Special call swap on 4950 (monsters.bytes + pet_skin_poly + 4 heads)
        sc_res = engine.install_special_call(
            GAME_COPY,
            "4950",
            real_id="3404",
            transform_id="3512",
            extra_monster_ids=["1400871"],
            poly_updates={1: "3512", 5: "3512"},
            head_pairs=[("4950", "3404"), ("290004950", "3512"), ("1400871", "3404"), ("2900871", "3512")],
            log=lambda m: print("  ", m),
        )
        assert sc_res["poly_patched"] is True
        # Read back ConfigPackage
        _, _, _, _, cfg_m = ym.load_package_manifest(GAME_COPY, se.CONFIG_PKG)
        _, cfg_cdir = ym.package_dirs(GAME_COPY, se.CONFIG_PKG)
        _, cfg_b = cfg_m.find_asset(se.CONFIG_MONSTERS_ASSET)
        _, cfg_dp, _ = ym.bundle_cache_paths(cfg_cdir, cfg_b.fhash)
        cfg_env = UnityPy.load(cfg_dp)
        for o in cfg_env.objects:
            if o.type.name == "TextAsset":
                d = o.read()
                if d.m_Name == "monsters":
                    m_map, _, _ = ct.parse_monsters_textasset_raw(o.get_raw_data())
                    assert m_map[4950].real_id == 3404 and m_map[4950].transform == 3512
                    assert m_map[1400871].real_id == 3404 and m_map[1400871].transform == 3512
                elif d.m_Name == "pet_skin_poly":
                    _, _, entries = ct.parse_poly_textasset_raw(o.get_raw_data())
                    assert entries[0].replace_id == "3512" and entries[4].replace_id == "3512"
        print("[PASS 7] Special call swap on #4950 (monsters.bytes + pet_skin_poly + 4 heads) verified")

        # 8. Single pet restore (#760) + full restore (offline, byte-exact SHA-256)
        r_one = engine.restore(GAME_COPY, only_pid="760", try_official_cdn=False, log=lambda m: print("  ", m))
        assert r_one["restored_pets"] == 1 and r_one["remaining_records"] > 0
        r_all = engine.restore(GAME_COPY, try_official_cdn=False, log=lambda m: print("  ", m))
        assert r_all["remaining_records"] == 0

        after_snap = snapshot_tree(GAME_COPY)
        mismatches = [k for k, v in base_snap.items() if after_snap.get(k) != v]
        assert not mismatches, f"Baseline SHA-256 mismatches after restore: {mismatches}"
        print(f"[PASS 8] Single + Full offline restore verified: 0/{len(base_snap)} baseline mismatches (100% byte-exact!)")

    # Clean orphaned generated cache bundles from game_copy so game_copy stays pristine
    cleanup_extra_files(GAME_COPY, set(base_snap.keys()))
    assert snapshot_tree(GAME_COPY) == base_snap
    print("\nALL 8 SANDBOX AUTOMATED TESTS PASSED!")


if __name__ == "__main__":
    run_tests()
