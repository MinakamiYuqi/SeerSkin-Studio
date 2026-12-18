"""Isolated sandbox end-to-end tests for Somua Studio (Spine 4.0 assets, transparent GIF,
DIY 9-part somua.skel remapping incl. LinkedMesh parent skins, dangoAction/dangoStory editing,
coexistence with AutoCard ConfigPackage, byte-exact restore, and HTTP API)."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request

from PIL import Image, ImageDraw
import UnityPy

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core import game_env as ge
from core import modes_catalog as mc
from core import modes_engine as me
from core import sumo_studio as ss
from core import yoo_manifest as ym
from web import server as srv

REAL_GAME_ROOT = os.environ.get("SEER_GAME_ROOT") or ge.detect_game_root() or r"C:\SeerLauncher\Games\NewSeer"


def sha256_file(p: str) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def make_rgba_png_bytes(w: int, h: int, color: tuple[int, int, int, int]) -> bytes:
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    draw.ellipse((w // 6, h // 6, w * 5 // 6, h * 5 // 6), fill=color)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def build_sandbox_game(tmp_dir: str) -> str:
    """Copy minimal DefaultPackage & ConfigPackage bundles needed for Somua Studio + AutoCard coexistence."""
    sb = os.path.join(tmp_dir, "NewSeer")
    for pkg in ("PetAnimPackage", mc.DEFAULT_PKG, mc.CONFIG_PKG):
        ver, mp, hp, _, m = ym.load_package_manifest(REAL_GAME_ROOT, pkg)
        src_mdir, src_cdir = ym.package_dirs(REAL_GAME_ROOT, pkg)
        dst_mdir, dst_cdir = ym.package_dirs(sb, pkg)
        os.makedirs(dst_mdir, exist_ok=True)
        os.makedirs(dst_cdir, exist_ok=True)
        for fn in (f"PackageManifest_{pkg}.version", f"PackageManifest_{pkg}_{ver}.bytes", f"PackageManifest_{pkg}_{ver}.hash"):
            sp = os.path.join(src_mdir, fn)
            if os.path.isfile(sp):
                shutil.copy2(sp, os.path.join(dst_mdir, fn))

        if pkg == "PetAnimPackage":
            continue

        needed_bundles = []
        if pkg == mc.CONFIG_PKG:
            needed_bundles = list(m.bundles)
        else:
            want_names = {
                ss.SOMUA_MASTER_BUNDLE,
                mc.SOMUA_PORTRAIT_BUNDLE,
                mc.AUTOCARD_LITTLEHERO_BUNDLE,
                mc.AUTOCARD_MINIPET_BUNDLE,
                "art_ui_tuanzi_baby_1",
                "art_ui_tuanzi_dango_10",
                "defaultpackage_share_assets_art_ui_assets_tuanzi_dango_10.bundle",
            }
            for bn in want_names:
                b = m.bundle_by_name.get(bn)
                if b:
                    needed_bundles.append(b)

        for b in needed_bundles:
            sb_dir, sdp, sip = ym.bundle_cache_paths(src_cdir, b.fhash)
            db_dir, ddp, dip = ym.bundle_cache_paths(dst_cdir, b.fhash)
            if os.path.isfile(sdp):
                os.makedirs(db_dir, exist_ok=True)
                shutil.copy2(sdp, ddp)
                if os.path.isfile(sip):
                    shutil.copy2(sip, dip)
    return sb


def verify_skel_with_spine_js(skel_bytes: bytes, atlas_text: str, check_skins: list[str], assert_4643_body_only: bool = False) -> None:
    """Run real Spine 4.0 JS runtime in Node to verify zero-error load & animation playback."""
    with tempfile.TemporaryDirectory(prefix="spine_js_chk_") as td:
        sp = os.path.join(td, "test.skel")
        ap = os.path.join(td, "test.atlas")
        js = os.path.join(td, "chk.js")
        with open(sp, "wb") as f:
            f.write(skel_bytes)
        with open(ap, "w", encoding="utf-8", newline="\n") as f:
            f.write(atlas_text)

        vendor_js = os.path.join(ROOT, "web", "static", "vendor", "spine-webgl-4.0.js")
        extra_4643_chk = ""
        if assert_4643_body_only:
            extra_4643_chk = """
// Simulate game server sending ONLY 4643/body + 4643/expression + 4643/hair + 4643/hand (NO topwear/back/tail/surrounding!)
{
  const comb = new spine.Skin("sim_server_4643");
  if (data.defaultSkin) comb.addSkin(data.defaultSkin);
  for (const p of ["body", "expression", "hair", "hand"]) {
    const sk = data.findSkin("4643/" + p);
    if (sk) comb.addSkin(sk);
  }
  const paths = comb.getAttachments().map(e => (e.attachment && (e.attachment.path || e.attachment.name)) || "");
  for (const expectPrefix of ["4643/", "3711/", "4586/", "3529/", "3437/", "3740/", "3613/"]) {
    if (!paths.some(p => p.startsWith(expectPrefix))) {
      throw new Error("Missing DIY part prefix " + expectPrefix + " when server only loads body+expression! Got: " + JSON.stringify(paths));
    }
  }
  // Also verify 4643/topwear, back, tail, surrounding, hair, hand are cleared empty
  for (const p of ["hair", "topwear", "ear", "hand", "back", "tail", "surrounding"]) {
    const sk = data.findSkin("4643/" + p);
    if (sk && sk.getAttachments().length !== 0) {
      throw new Error("Expected cleared skin 4643/" + p + " to be empty, got " + sk.getAttachments().length);
    }
  }
}
"""
        script = f"""
const fs = require("fs");
const vm = require("vm");
const code = fs.readFileSync({json.dumps(vendor_js)}, "utf8");
const sandbox = {{ console, window: {{}}, self: {{}}, document: {{}}, performance: {{ now: () => Date.now() }} }};
sandbox.window = sandbox; sandbox.self = sandbox;
vm.createContext(sandbox);
vm.runInContext(code, sandbox);
const spine = sandbox.spine;
const atlas = new spine.TextureAtlas(fs.readFileSync({json.dumps(ap)}, "utf8"));
for (const p of atlas.pages) p.setTexture({{ getImage: () => ({{ width: p.width, height: p.height }}), setFilters: () => {{}}, setWraps: () => {{}}, dispose: () => {{}} }});
const data = new spine.SkeletonBinary(new spine.AtlasAttachmentLoader(atlas)).readSkeletonData(new Uint8Array(fs.readFileSync({json.dumps(sp)})));
if (data.skins.length !== 613) throw new Error("Expected 613 skins, got " + data.skins.length);
if (data.animations.length !== 11) throw new Error("Expected 11 anims, got " + data.animations.length);
for (const sid of {json.dumps(check_skins)}) {{
  const comb = new spine.Skin("chk_" + sid);
  if (data.defaultSkin) comb.addSkin(data.defaultSkin);
  for (const part of ["body","expression","hair","topwear","ear","hand","back","tail","surrounding"]) {{
    const sk = data.findSkin(sid + "/" + part);
    if (sk) comb.addSkin(sk);
  }}
  const skel = new spine.Skeleton(data);
  skel.setSkin(comb);
  skel.setSlotsToSetupPose();
  const st = new spine.AnimationState(new spine.AnimationStateData(data));
  for (const a of data.animations) {{
    st.setAnimation(0, a.name, true);
    st.update(0.1);
    st.apply(skel);
    skel.updateWorldTransform();
  }}
}}
{extra_4643_chk}
console.log("SPINE_JS_OK");
"""
        with open(js, "w", encoding="utf-8") as f:
            f.write(script)
        cp = subprocess.run(["node", js], capture_output=True, text=True, check=False)
        assert cp.returncode == 0 and "SPINE_JS_OK" in cp.stdout, f"Spine JS validation failed:\nSTDOUT:{cp.stdout}\nSTDERR:{cp.stderr}"


def run_all() -> None:
    if not ge.is_valid_game_root(REAL_GAME_ROOT):
        raise RuntimeError(f"Real game root unavailable for read-only cloning: {REAL_GAME_ROOT}")

    orig_detect = ge.detect_running_game_process
    ge.detect_running_game_process = lambda: None
    try:
        with tempfile.TemporaryDirectory(prefix="seerskin_sumo_studio_") as tmp:
            sb = build_sandbox_game(tmp)
            data_root = os.path.join(tmp, "userdata")
            eng = me.ModesEngine(data_root=data_root)

            # Record official sandbox hashes & raw manifest bytes BEFORE any modification
            _, def_mp, def_hp, def_raw0, def_m0 = ym.load_package_manifest(sb, mc.DEFAULT_PKG)
            _, cfg_mp, cfg_hp, cfg_raw0, cfg_m0 = ym.load_package_manifest(sb, mc.CONFIG_PKG)
            def_mp_sha0 = sha256_file(def_mp)
            cfg_mp_sha0 = sha256_file(cfg_mp)

            # 1. Master Somua metadata & lazy textures + dango_10 dependency extraction
            meta = ss.get_master_somua_meta(sb)
            assert len(meta["somuas"]) == 68, f"Expected 68 master somuas, got {len(meta['somuas'])}"
            assert len(meta["parts"]) == 9
            assert len(meta["actions"]) == 6 and len(meta["expressions"]) == 5
            png_shadow = ss.get_master_tex_png(sb, "somua.png")
            png_p2 = ss.get_master_tex_png(sb, "somua_2.png")
            assert png_shadow and png_p2
            with Image.open(io.BytesIO(png_p2)) as im:
                assert im.size[0] > 64 and im.mode == "RGBA"

            tz_baby = ss.get_tuanzi_spine_assets(sb, "baby_1")
            assert tz_baby["pages"] and tz_baby["skel_b64"]
            tz10 = ss.get_tuanzi_spine_assets(sb, "dango_10")
            tz10_png = ss.get_tuanzi_tex_png(sb, "dango_10", tz10["pages"][0])
            assert tz10_png and len(tz10_png) > 1000
            print("[PASS 1/7] Master Somua (68x9) & Tuanzi (incl. dango_10 external dep) extraction OK")

            # 2. Transparent GIF (tight auto-crop + snug floating game bubble) & PNG export
            frames_b64 = [
                "data:image/png;base64," + base64.b64encode(make_rgba_png_bytes(400, 400, (40 * i, 140, 240, 230))).decode("ascii")
                for i in range(1, 7)
            ]
            gif_res = ss.export_sumo_gif(
                data_root,
                frames_b64,
                fps=20,
                filename_prefix="测试苏摩",
                target_size=480,
                auto_crop=True,
                bubble_text="广之 惩戒！",
                bubble_style="cute",
            )
            assert os.path.isfile(gif_res["file"]) and gif_res["frames"] == 6
            assert gif_res["width"] >= 440 and gif_res["height"] >= 500
            with Image.open(gif_res["file"]) as gim:
                assert gim.format == "GIF" and getattr(gim, "is_animated", False) and gim.n_frames == 6
                assert "transparency" in gim.info
            png_res = ss.export_sumo_png(
                data_root,
                frames_b64[0],
                filename_prefix="测试快照",
                target_size=480,
                auto_crop=True,
                bubble_text="反弹！",
                bubble_style="meme",
            )
            assert os.path.isfile(png_res["file"]) and png_res["width"] >= 440
            print("[PASS 2/7] Transparent auto-cropped HD GIF (480px + floating bubble) & meme PNG export OK")

            # 3. DIY Preset Vault CRUD & JSON import
            p1 = ss.save_diy_preset(data_root, "布鲁×雷伊混血", {"body": "10", "expression": "108", "hair": "3311"})
            assert len(p1["presets"]) == 1
            imp = ss.import_diy_presets_json(
                data_root,
                json.dumps({"name": "导入团子", "parts": {"body": "261", "expression": "4321", "back": "3311"}}),
            )
            assert imp["imported"] == 1 and len(imp["presets"]) == 2
            ss.delete_diy_preset(data_root, p1["preset"]["id"])
            assert len(ss.list_diy_presets(data_root)) == 1
            print("[PASS 3/7] DIY Preset Vault save / import / delete OK")

            # 4. DIY 9-part write to somua.skel — STRESS TEST overwriting LinkedMesh parent skins 4321 & 3788 + 10!
            portrait_png = make_rgba_png_bytes(512, 407, (255, 180, 60, 255))
            # 108/body links to 4321/body; 10/expression links to 3788/expression!
            eng.apply_sumo_diy(
                sb,
                "4321",
                {
                    "body": "108",
                    "expression": "10",
                    "hair": "3311",
                    "topwear": "",
                    "ear": "108",
                    "hand": "261",
                    "back": "3311",
                    "tail": "",
                    "surrounding": "3311",
                },
                display_name="极限测试4321",
                portrait_png_bytes=portrait_png,
                sync_portrait=True,
                log=lambda _: None,
            )
            eng.apply_sumo_diy(
                sb,
                "3788",
                {"body": "10", "expression": "108", "hair": "4321"},
                display_name="极限测试3788",
                sync_portrait=False,
                log=lambda _: None,
            )
            eng.apply_sumo_diy(
                sb,
                "10",
                {"body": "261", "expression": "4321", "back": "3311"},
                display_name="布鲁混血",
                sync_portrait=False,
                log=lambda _: None,
            )
            eng.apply_sumo_diy(
                sb,
                "4643",
                {
                    "body": "4643",
                    "expression": "3711",
                    "hair": "4586",
                    "topwear": "3529",
                    "ear": "",
                    "hand": "3711",
                    "back": "3437",
                    "tail": "3740",
                    "surrounding": "3613",
                },
                display_name="蓓丽安特8件混血",
                portrait_png_bytes=portrait_png,
                sync_portrait=True,
                log=lambda _: None,
            )
            # Verify SomuaModelConfig 9-part toggles synced for #4643!
            cfgs_sm = mc.load_config_textassets(sb, ("SomuaModelConfig",))
            sm_by_pid = {str(r["pet_id"]): r for r in mc.parse_somua_model_full_bytes(cfgs_sm["SomuaModelConfig"])}
            ints4643 = sm_by_pid["4643"]["ints"]
            assert ints4643[1] != 0 and ints4643[8] != 0 and ints4643[9] != 0 and ints4643[3] == 0, f"Unexpected 4643 ints: {ints4643}"

            # Verify Sprite 4643 has zero textureRectOffset & clean 4-vertex FullRect quad & centered portrait!
            _, _, _, _, dm_after = ym.load_package_manifest(sb, mc.DEFAULT_PKG)
            _, def_cdir = ym.package_dirs(sb, mc.DEFAULT_PKG)
            b_port = dm_after.bundle_by_name[mc.SOMUA_PORTRAIT_BUNDLE]
            _, pdp_after, _ = ym.bundle_cache_paths(def_cdir, b_port.fhash)
            with open(pdp_after, "rb") as f:
                penv = UnityPy.load(f.read())
            sp4643 = next(o.read() for o in penv.objects if o.type.name == "Sprite" and o.read().m_Name == "4643")
            assert sp4643.m_RD.textureRectOffset.x == 0.0 and sp4643.m_RD.textureRectOffset.y == 0.0
            assert sp4643.m_RD.m_VertexData.m_VertexCount == 4
            tex4643 = next(o.read() for o in penv.objects if o.type.name == "Texture2D" and o.read().m_Name == "4643")
            bb4643 = tex4643.image.convert("RGBA").getbbox()
            cx4643 = (bb4643[0] + bb4643[2]) * 0.5
            assert 240 <= cx4643 <= 272 and 345 <= bb4643[3] <= 365, f"Portrait 4643 misaligned: {bb4643}"

            # Extract live patched somua.skel from sandbox and validate with real Spine 4.0 JS runtime!
            sb_master = dm_after.bundle_by_name[ss.SOMUA_MASTER_BUNDLE]
            _, sdp_after, _ = ym.bundle_cache_paths(def_cdir, sb_master.fhash)
            with open(sdp_after, "rb") as f:
                env_after = UnityPy.load(f.read())
            live_skel = None
            live_atlas = None
            for obj in env_after.objects:
                if obj.type.name == "TextAsset":
                    nm, pl = ss.extract_textasset_raw_bytes(obj)
                    if nm == "somua.skel":
                        live_skel = pl
                    elif nm == "somua.atlas":
                        live_atlas = pl.decode("utf-8").replace("\r\n", "\n")
            assert live_skel and live_atlas
            # Verify 4643 (even when server ONLY loads body+expression!), 4321, 3788, 10 AND untouched LinkedMesh dependents ALL pass Spine 4.0 runtime!
            verify_skel_with_spine_js(live_skel, live_atlas, ["4643", "4321", "3788", "10", "62", "108", "261", "4636"], assert_4643_body_only=True)
            print("[PASS 4/7] DIY 9-part somua.skel + SomuaModelConfig toggles + FullRect centered Sprite all verified!")

            # 5. Dialogue editing (dangoAction + dangoStory) coexisting with AutoCard LittleHero (autocardPlayer)
            eng.swap_autocard_player(sb, "1", "4", sync_ui=True, sync_actions=True, log=lambda _: None)
            dlgs = ss.get_sumo_dialogues(sb)
            assert len(dlgs["actions"]) == 300 and len(dlgs["stories"]) == 15
            # Verify #58-#68 names are resolved via SomuaModelConfig fallback
            choices_map = {c["id"]: c["name"] for c in dlgs["dango_choices"]}
            assert choices_map.get(65) == "圣甲·盖亚" and choices_map.get(66) == "莫伊莱" and choices_map.get(67) == "圣光灵神sp"
            edited_actions = [dict(r) for r in dlgs["actions"]]
            edited_actions[0]["text"] = "哈基米测试自定义苏摩台词喵！"
            edited_actions[0]["weight"] = 99
            edited_actions.append(
                {
                    "id": 99999,
                    "pet_id": 10,
                    "stage": 1,
                    "cond_type": 3,
                    "cond_params": [108],
                    "anim": "happy",
                    "text": "布鲁和格林贴贴成功！",
                    "weight": 88,
                }
            )
            edited_stories = [dict(r) for r in dlgs["stories"]]
            edited_stories[0]["desc"] = "自定义抱抱故事测试！"
            eng.save_sumo_dialogues(sb, actions=edited_actions, stories=edited_stories, log=lambda _: None)

            # Re-read live dialogues & autocardPlayer to confirm coexistence!
            dlgs2 = ss.get_sumo_dialogues(sb)
            assert len(dlgs2["actions"]) == 301
            assert dlgs2["actions"][0]["text"] == "哈基米测试自定义苏摩台词喵！"
            assert dlgs2["actions"][-1]["id"] == 99999 and dlgs2["actions"][-1]["cond_params"] == [108]
            assert dlgs2["stories"][0]["desc"] == "自定义抱抱故事测试！"
            # Check autocardPlayer #1 still synced to #4
            cfgs_live = mc.load_config_textassets(sb, ("autocardPlayer", "monsters"))
            ap_rows = {r["id"]: r for r in mc.parse_autocard_player_bytes(cfgs_live["autocardPlayer"])}
            assert ap_rows[1]["res"] == ap_rows[4]["res"]
            assert len(cfgs_live["monsters"]) > 10000
            print("[PASS 5/7] dangoAction(301) + dangoStory(15) + autocardPlayer + monsters.bytes coexistence OK")

            # 6. HTTP Web API full smoke check on sandbox
            ctrl = srv.StudioController(data_root=data_root, game_root_override=sb)
            httpd, base_url = srv.start_local_server(ctrl, port=0)
            try:
                for get_path in (
                    "/static/vendor/spine-webgl-4.0.js",
                    "/static/sumo_studio.js",
                    "/api/sumo_master/skel",
                    "/api/sumo_master/atlas",
                    "/api/sumo_master/tex/somua.png",
                    f"/api/sumo_tuanzi/tex/dango_10/{tz10['pages'][0]}",
                ):
                    with urllib.request.urlopen(base_url.rstrip("/") + get_path, timeout=10) as resp:
                        assert resp.status == 200 and len(resp.read()) > 100, f"GET {get_path} failed"

                def post_api(method: str, body: dict) -> dict:
                    req = urllib.request.Request(
                        base_url.rstrip("/") + f"/api/{method}",
                        data=json.dumps(body).encode("utf-8"),
                        headers={"Content-Type": "application/json", "X-Studio-Token": ctrl.token},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=15) as resp:
                        obj = json.loads(resp.read().decode("utf-8"))
                        assert obj.get("ok"), f"POST /api/{method} error: {obj}"
                        return obj["result"]

                m_api = post_api("sumo_master_meta", {})
                assert len(m_api["somuas"]) == 68
                d_api = post_api("sumo_dialogues_get", {})
                assert len(d_api["actions"]) == 301
                p_api = post_api("sumo_diy_presets_list", {})
                assert len(p_api["presets"]) == 1

                # 6b. Simulate weekly game update overwriting DefaultPackage & ConfigPackage manifests back to official!
                st_before_upd = post_api("state", {})
                assert st_before_upd["inactive_count"] == 0, f"Expected 0 inactive before update, got {st_before_upd['inactive_count']}"
                ge.atomic_write_bytes(def_mp, def_raw0)
                ge.atomic_write_bytes(def_hp, ym.compute_md5(def_raw0).encode("ascii"))
                ge.atomic_write_bytes(cfg_mp, cfg_raw0)
                ge.atomic_write_bytes(cfg_hp, ym.compute_md5(cfg_raw0).encode("ascii"))

                st_after_upd = post_api("state", {})
                assert st_after_upd["inactive_count"] >= 4, f"Weekly update overwrite NOT detected! state={st_after_upd['inactive_count']}"

                # Startup auto-detect & auto-reapply should restore ALL inactive entries seamlessly!
                sync_res = post_api("sync_all_inactive", {"only_inactive": True, "include_plan": True, "is_startup": True})
                assert sync_res["result"]["reloaded_extra"] >= 4
                assert sync_res["state"]["inactive_count"] == 0, "Entries still inactive after auto-reapply!"

                # Single-entry force reload check (e.g. DIY #4643 without preset)
                rel_res = post_api("extra_reload", {"entry_id": "sumo_diy:4643", "force": True})
                assert rel_res["result"]["reloaded"] == 1
                assert rel_res["state"]["inactive_count"] == 0
                print("[PASS 6/7] HTTP APIs + Weekly-update overwrite detection + Startup auto-reapply + Single DIY force reload OK")
            finally:
                httpd.shutdown()
                httpd.server_close()

            # 7. Full restore -> byte-exact SHA-256 restore of DefaultPackage & ConfigPackage!
            eng.restore_all(sb, domain=None, log=lambda _: None)
            assert sha256_file(def_mp) == def_mp_sha0, "DefaultPackage manifest NOT byte-exact restored!"
            assert sha256_file(cfg_mp) == cfg_mp_sha0, "ConfigPackage manifest NOT byte-exact restored!"
            dlgs_restored = ss.get_sumo_dialogues(sb)
            assert len(dlgs_restored["actions"]) == 300
            assert dlgs_restored["stories"][0]["desc"] != "自定义抱抱故事测试！"
            print("[PASS 7/7] Full byte-exact SHA-256 restore of DefaultPackage & ConfigPackage OK")

        print("\nALL 7/7 SOMUA STUDIO SANDBOX TESTS PASSED!")
    finally:
        ge.detect_running_game_process = orig_detect


if __name__ == "__main__":
    run_all()
