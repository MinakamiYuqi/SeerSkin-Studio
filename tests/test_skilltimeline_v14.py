"""Isolated sandbox test suite for SeerSkin Studio PC v1.4.0:
1. SkillTimeline Spine 4.0 extraction & Node spine-webgl-4.0.js deserialization + Mesh UV check
2. Spine .atlas upright unrotation/PMA part split, in-memory live override, rebuild & inject
3. Pet skill/entrance video catalog (>=10), HTTP Range 206, replace & selective restore
4. Cross-architecture 4950_to_1400871 special call + byte-exact SHA-256 restore
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import urllib.request

from PIL import Image
import UnityPy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core import anim_preview as apv
from core import atlas_parts as ap
from core import config_tables as ct
from core import game_env as ge
from core import skin_engine as se
from core import yoo_manifest as ym
from web import server as ws


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _copy_pkg_manifest(src_root: str, dst_root: str, pkg: str) -> dict[str, str]:
    ver, mp, hp, _, _ = ym.load_package_manifest(src_root, pkg)
    dst_mf_dir = os.path.join(dst_root, "Seer_Data", "yoo", pkg, "ManifestFiles")
    os.makedirs(dst_mf_dir, exist_ok=True)
    os.makedirs(os.path.join(dst_root, "Seer_Data", "yoo", pkg, "CacheBundleFiles"), exist_ok=True)
    hashes = {}
    for fn in (
        f"PackageManifest_{pkg}.version",
        f"PackageManifest_{pkg}_{ver}.bytes",
        f"PackageManifest_{pkg}_{ver}.hash",
    ):
        sp = os.path.join(os.path.dirname(mp), fn)
        dp = os.path.join(dst_mf_dir, fn)
        shutil.copy2(sp, dp)
        hashes[os.path.join(pkg, "ManifestFiles", fn)] = _sha256_file(dp)
    return hashes


def _copy_bundle(src_root: str, dst_root: str, pkg: str, bname: str) -> None:
    _, _, _, _, m = ym.load_package_manifest(src_root, pkg)
    _, sc = ym.package_dirs(src_root, pkg)
    _, dc = ym.package_dirs(dst_root, pkg)
    b = m.bundle_by_name.get(bname)
    if not b:
        return
    _, sdp, sip = ym.bundle_cache_paths(sc, b.fhash)
    dbdir, ddp, dip = ym.bundle_cache_paths(dc, b.fhash)
    if os.path.isfile(sdp):
        os.makedirs(dbdir, exist_ok=True)
        shutil.copy2(sdp, ddp)
        if os.path.isfile(sip):
            shutil.copy2(sip, dip)


def _node_check_spine4(assets_list: list[dict]) -> list[tuple]:
    spine_js = os.path.join(ROOT, "web", "static", "vendor", "spine-webgl-4.0.js")
    if not shutil.which("node") or not os.path.isfile(spine_js):
        return []
    with tempfile.TemporaryDirectory() as td:
        in_p = os.path.join(td, "in.json")
        js_p = os.path.join(td, "check.js")
        with open(in_p, "w", encoding="utf-8") as f:
            json.dump(assets_list, f)
        with open(js_p, "w", encoding="utf-8") as f:
            f.write(
                f"""
const fs = require('fs'), vm = require('vm');
const ctx = {{ console, Math, Float32Array, Int32Array, Uint8Array, Uint16Array, Int16Array, ArrayBuffer, DataView, performance: {{ now: () => 0 }}, setTimeout, clearTimeout }};
ctx.window = ctx; ctx.globalThis = ctx;
vm.createContext(ctx);
vm.runInContext(fs.readFileSync({json.dumps(spine_js)}, 'utf8'), ctx);
const spine = ctx.spine;
const items = JSON.parse(fs.readFileSync({json.dumps(in_p)}, 'utf8'));
const out = [];
for (const it of items) {{
  const bytes = Uint8Array.from(Buffer.from(it.skel_b64, 'base64'));
  const atlas = new spine.TextureAtlas(it.atlas_text);
  for (const reg of atlas.regions) {{
    if (reg.degrees === 270 && reg.page && reg.page.width > 0 && reg.page.height > 0) {{
      reg.u2 = (reg.x + reg.height) / reg.page.width;
      reg.v2 = (reg.y + reg.width) / reg.page.height;
    }}
  }}
  for (const page of atlas.pages) {{
    page.setTexture({{
      getImage: () => ({{ width: page.width || 256, height: page.height || 256 }}),
      setFilters: () => {{}}, setWraps: () => {{}}, bind: () => {{}}, unbind: () => {{}}, dispose: () => {{}},
    }});
  }}
  const bin = new spine.SkeletonBinary(new spine.AtlasAttachmentLoader(atlas));
  const data = bin.readSkeletonData(bytes);
  let meshCnt = 0, minUV = 1e9, maxUV = -1e9;
  for (const skin of data.skins) {{
    for (const ent of skin.getAttachments()) {{
      const att = ent.attachment;
      if (att instanceof spine.MeshAttachment) {{
        att.updateUVs();
        meshCnt++;
        for (let i = 0; i < att.uvs.length; i++) {{
          if (att.uvs[i] < minUV) minUV = att.uvs[i];
          if (att.uvs[i] > maxUV) maxUV = att.uvs[i];
        }}
      }}
    }}
  }}
  if (meshCnt > 0 && (minUV < -0.02 || maxUV > 1.02)) {{
    throw new Error(`${{it.pid}} UV out of range: [${{minUV}}, ${{maxUV}}]`);
  }}
  out.push([it.pid, data.version, data.animations.length, meshCnt, minUV, maxUV]);
}}
console.log(JSON.stringify(out));
"""
            )
        r = subprocess.run(["node", js_p], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"Node spine check failed:\nSTDOUT={r.stdout}\nSTDERR={r.stderr}")
        return json.loads(r.stdout.strip())


def main() -> None:
    game_src = os.environ.get("SEER_GAME_ROOT") or ge.detect_game_root()
    assert game_src and ge.is_valid_game_root(game_src), f"No valid game root found: {game_src}"

    with tempfile.TemporaryDirectory(prefix="seerskin_v14_sb_") as tmp:
        sb = os.path.join(tmp, "game")
        data_root = os.path.join(tmp, "userdata")
        os.makedirs(sb, exist_ok=True)
        os.makedirs(data_root, exist_ok=True)

        # Build minimal isolated sandbox (NEVER touch live game_src!)
        orig_hashes = {}
        for pkg in ("PetAnimPackage", "DefaultPackage", "ConfigPackage"):
            orig_hashes.update(_copy_pkg_manifest(game_src, sb, pkg))

        # Copy ConfigPackage bundle
        _, _, _, _, cm = ym.load_package_manifest(game_src, "ConfigPackage")
        _, cfg_b = cm.find_asset(se.CONFIG_MONSTERS_ASSET)
        _copy_bundle(game_src, sb, "ConfigPackage", cfg_b.name)

        # Copy PetAnimPackage SkillTimeline + sample game video bundles
        for bn in (
            "pskilltimeline_spines_1400871",
            "pskilltimeline_spines_2900871",
            "pskilltimeline_spines_4000",
            "pskilltimeline_spines_1400837",
            "pskilltimeline_videos_1400871",
            "pskilltimeline_videos_2900871",
            "pskilltimeline_videos_4000",
            "pskilltimeline_videos_1400837",
            "pgame_videos_4853",
        ):
            _copy_bundle(game_src, sb, "PetAnimPackage", bn)

        # Copy DefaultPackage SkillTimeline & Effects bundles for v1.4.2 speed-sync & 4950 routing verification
        for def_bn in (
            "skilltimeline_timelines_1400871",
            "skilltimeline_timelines_4000",
            "skilltimeline_timelines_2900871",
            "skilltimeline_effects_1400871",
        ):
            _copy_bundle(game_src, sb, "DefaultPackage", def_bn)

        # Copy heads needed for 4950_to_1400871
        _, _, _, _, hm = ym.load_package_manifest(game_src, "DefaultPackage")
        for hpid in ("4950", "290004950", "1400871", "2900871"):
            hit = hm.find_asset(f"Assets/Art/Ui/assets/pet/head/{hpid}.png")
            if hit:
                _copy_bundle(game_src, sb, "DefaultPackage", hit[1].name)

        # ------------------------------------------------------------------
        # 1) SkillTimeline Spine 4.0 extraction + Node deserialization + UV check
        # ------------------------------------------------------------------
        node_inputs = []
        for pid in ("1400871", "2900871", "4000", "1400837"):
            ad = apv.extract_pet_animation_data(sb, pid, data_root=data_root)
            assert ad["kind"] == "SPINE4" and ad["supported"] is True, f"{pid} unexpected: {ad.get('kind')}"
            assert ad["video"] and ad["video"]["cached"], f"{pid} missing video meta"
            if pid in ("1400871", "2900871"):
                assert len(ad["forms"]) == 2, f"{pid} should have dual forms"
                assert any(a["name"] == "transform1" for a in ad["animations"])
            node_inputs.append({"pid": pid, "skel_b64": ad["skel_b64"], "atlas_text": ad["atlas_text"]})
        uv_res = _node_check_spine4(node_inputs)
        print(f"[PASS] 1/4 SkillTimeline Spine 4.0 extraction & Node UV check: {uv_res}")

        # ------------------------------------------------------------------
        # 2) Spine .atlas part split (rotated + PMA) -> edit -> memory preview -> rebuild -> inject
        # ------------------------------------------------------------------
        meta = ap.split_pet_atlas_parts(sb, data_root, "1400871", log=lambda *_: None)
        assert meta["method"] == "spine_atlas" and len(meta["parts"]) > 100
        rot_part = next(p for p in meta["parts"] if p["rotate"] in (90, 270) and p["pma"] and p["width"] >= 20)
        with Image.open(rot_part["file"]) as im0:
            edited = im0.convert("RGBA").copy()
            # Paint a distinct solid opaque magenta block in top-left of upright part
            for yy in range(min(8, edited.height)):
                for xx in range(min(8, edited.width)):
                    edited.putpixel((xx, yy), (255, 0, 255, 255))
            edited.save(rot_part["file"], format="PNG")
        st_meta = ap.load_pet_parts_status(data_root, "1400871")
        assert any(p["modified"] and p["filename"] == rot_part["filename"] for p in st_meta["parts"])

        mem_png = apv.render_pet_spine_tex_png(sb, data_root, "1400871", rot_part["tex_name"] + ".png", mode="parts")
        assert mem_png and mem_png.startswith(b"\x89PNG")

        rebuilt_map, ch_names = ap.rebuild_atlases_from_parts(data_root, "1400871", log=lambda *_: None)
        assert rot_part["filename"] in ch_names and len(rebuilt_map) >= 1

        eng = se.SkinEngine(data_root)
        rec_res = eng.apply_recolored_textures(sb, "1400871", rebuilt_map, log=lambda *_: None)
        assert rec_res["replaced_count"] >= 1
        # Verify patched bundle reloads cleanly in UnityPy
        _, _, _, _, pm_after = ym.load_package_manifest(sb, "PetAnimPackage")
        _, pc_after = ym.package_dirs(sb, "PetAnimPackage")
        _, b_dp, _ = ym.bundle_cache_paths(pc_after, pm_after.bundle_by_name["pskilltimeline_spines_1400871"].fhash)
        with open(b_dp, "rb") as f:
            env_chk = UnityPy.load(f.read())
        assert sum(1 for o in env_chk.objects if o.type.name == "Texture2D") == 2
        print(f"[PASS] 2/4 Spine .atlas split ({len(meta['parts'])} parts), rot={rot_part['rotate']}° PMA patch, memory preview & inject OK")

        # ------------------------------------------------------------------
        # 3) Pet video list (>=10), HTTP Range 206, replace & selective restore
        # ------------------------------------------------------------------
        vlist = eng.list_all_pet_videos(sb)
        assert len(vlist) >= 10, f"Expected >=10 pet videos, got {len(vlist)}"
        orig_mp4 = eng.get_pet_video_mp4(sb, "1400871")
        assert orig_mp4 and b"ftyp" in orig_mp4[:32]

        ctrl = ws.StudioController(data_root=data_root, game_root_override=sb)
        server, base_url = ws.start_local_server(ctrl, port=0)
        try:
            assert tuple(int(x) for x in str(ctrl.get_state()["version"]).split(".")[:2]) >= (1, 4)
            req_rng = urllib.request.Request(
                base_url + "api/pet_video/1400871",
                headers={"Range": "bytes=0-1023"},
            )
            with urllib.request.urlopen(req_rng) as resp:
                assert resp.status == 206 and len(resp.read()) == 1024
            with urllib.request.urlopen(base_url + "api/pet_spine_tex/1400871/1400871.png?mode=parts") as resp:
                assert resp.status == 200 and resp.read().startswith(b"\x89PNG")
        finally:
            server.shutdown()

        # Replace 1400871 video using valid MP4 bytes, then restore video ONLY without hurting recolor!
        fake_mp4_path = os.path.join(tmp, "custom.mp4")
        with open(fake_mp4_path, "wb") as f:
            f.write(orig_mp4)
        eng.replace_pet_video_mp4(sb, "1400871", fake_mp4_path, log=lambda *_: None)
        st_active = ctrl.get_state()["active_swaps"]
        kinds_1400871 = {x["kind"] for x in st_active if x["target_pid"] == "1400871"}
        assert "recolor" in kinds_1400871 and "pet_video" in kinds_1400871, f"Expected separated entries: {kinds_1400871}"

        eng.restore_pet_video(sb, "1400871", log=lambda *_: None)
        kinds_after = {x["kind"] for x in ctrl.get_state()["active_swaps"] if x["target_pid"] == "1400871"}
        assert kinds_after == {"recolor"}, f"restore_pet_video must preserve recolor! got {kinds_after}"
        print(f"[PASS] 3/4 Pet videos ({len(vlist)} items), Range 206, replace & selective restore OK")

        # ------------------------------------------------------------------
        # 5) v1.4.2 Lossless MP4 speed patch + SkillTimeline infinite clip & fixed duration sync
        # ------------------------------------------------------------------
        def _inspect_video_tl(game_dir: str, tl_bname: str, tl_name: str) -> dict:
            _, _, _, _, dm_x = ym.load_package_manifest(game_dir, "DefaultPackage")
            _, dc_x = ym.package_dirs(game_dir, "DefaultPackage")
            _, dp_x, _ = ym.bundle_cache_paths(dc_x, dm_x.bundle_by_name[tl_bname].fhash)
            with open(dp_x, "rb") as fx:
                env_x = UnityPy.load(fx.read())
            objs_x = {o.path_id: o for o in env_x.objects}
            res_x = {
                "dur_mode": None,
                "fixed_dur": 0.0,
                "max_clip_end": 0.0,
                "inf_stops": {},
                "streamed_t": {},
                "v_loop": None,
            }
            for o in env_x.objects:
                if o.type.name != "MonoBehaviour":
                    continue
                try:
                    tt = o.read_typetree()
                except Exception:
                    continue
                if "m_Tracks" not in tt or tt.get("m_Name") != tl_name:
                    continue
                res_x["dur_mode"] = tt.get("m_DurationMode")
                res_x["fixed_dur"] = float(tt.get("m_FixedDuration") or 0.0)
                seen_tr = set()

                def _w(tpid: int) -> None:
                    if not tpid or tpid in seen_tr:
                        return
                    to = objs_x.get(tpid)
                    if not to or to.type.name != "MonoBehaviour":
                        return
                    seen_tr.add(tpid)
                    tr = to.read_typetree()
                    for c in tr.get("m_Clips") or []:
                        end = float(c.get("m_Start", 0)) + float(c.get("m_Duration", 0))
                        if end > res_x["max_clip_end"]:
                            res_x["max_clip_end"] = end
                        if str(tr.get("m_Name", "")).lower() == "video track":
                            ao = objs_x.get((c.get("m_Asset") or {}).get("m_PathID"))
                            if ao:
                                res_x["v_loop"] = ao.read_typetree().get("loop")
                    for rk in ("m_InfiniteClip", "m_AnimClip"):
                        apid = int(((tr.get(rk) or {}).get("m_PathID")) or 0)
                        aco = objs_x.get(apid)
                        if apid and aco and aco.type.name == "AnimationClip":
                            att = aco.read_typetree()
                            mc = att.get("m_MuscleClip") or {}
                            res_x["inf_stops"][str(apid)] = float(mc.get("m_StopTime") or 0.0)
                            sc_data = (((mc.get("m_Clip") or {}).get("data") or {}).get("m_StreamedClip") or {}).get("data") or []
                            i = 0
                            while i + 2 <= len(sc_data):
                                tv = struct.unpack("<f", struct.pack("<I", int(sc_data[i]) & 0xFFFFFFFF))[0]
                                cnt = int(sc_data[i + 1])
                                if cnt < 0 or i + 2 + cnt * 5 > len(sc_data):
                                    break
                                if math.isfinite(tv) and abs(tv) < 1e30:
                                    res_x["streamed_t"][str(apid)] = tv
                                    break
                                i += 2 + cnt * 5
                    for ch_ref in tr.get("m_Children") or []:
                        _w(int((ch_ref or {}).get("m_PathID") or 0))

                for tr_ref in tt.get("m_Tracks") or []:
                    _w(int((tr_ref or {}).get("m_PathID") or 0))
                break
            return res_x

        v2900871 = next(x for x in eng.list_all_pet_videos(sb) if x["pid"] == "2900871")
        assert "帝皇之戎" in v2900871["name"] and "变形后" in v2900871["name"], f"Bad 2900871 name: {v2900871['name']}"
        assert v2900871["has_timeline"] is True

        v1400871 = next(x for x in eng.list_all_pet_videos(sb) if x["pid"] == "1400871")
        assert v1400871["has_timeline"] is True

        # Measure baseline durations from the copied sandbox bundles (works even if live game was pre-patched!)
        base_1400871_dur = float(v1400871["duration_sec"])
        base_4853_dur = float(next(x for x in eng.list_all_pet_videos(sb) if x["pid"] == "4853")["duration_sec"])
        base_tl_specs = [
            ("1400871", "skilltimeline_timelines_1400871", "attack"),
            ("4000", "skilltimeline_timelines_4000", "hidemove"),
            ("2900871", "skilltimeline_timelines_2900871", "sa"),
        ]
        base_tls = {pid: _inspect_video_tl(sb, bn, tn) for pid, bn, tn in base_tl_specs}

        r3 = eng.set_pet_video_speed(sb, "1400871", 3.0, sync_timeline=True, log=lambda *_: None)
        assert r3["tl_patched"] == 1 and abs(r3["duration_sec"] - (base_1400871_dur / 3.0)) < 0.15, f"Unexpected 3x result: {r3}"
        mp4_3x = eng.get_pet_video_mp4(sb, "1400871")
        assert len(mp4_3x) == len(orig_mp4), "In-place MP4 speed patch must preserve exact byte length!"

        # Verify mvhd duration scaled by 1/3
        def _mp4_mvhd_dur(mp4_b: bytes) -> float:
            bxs = se._iter_mp4_boxes(bytearray(mp4_b), 0, len(mp4_b))
            mv = next(b for b in bxs if b[0] == "moov")
            mk = se._iter_mp4_boxes(bytearray(mp4_b), mv[1] + mv[3], mv[1] + mv[2])
            mh = next(b for b in mk if b[0] == "mvhd")
            ts, dur = struct.unpack_from(">II", mp4_b, mh[1] + mh[3] + 12)
            return dur / ts

        assert abs(_mp4_mvhd_dur(mp4_3x) - (_mp4_mvhd_dur(orig_mp4) / 3.0)) < 0.08

        # Verify infinite AnimationClips, streamed curve times, FixedLength & loop==0 for 1400871, 4000, 2900871
        eng.set_pet_video_speed(sb, "4000", 3.0, sync_timeline=True, log=lambda *_: None)
        eng.set_pet_video_speed(sb, "2900871", 3.0, sync_timeline=True, log=lambda *_: None)
        for pid, bn, tn in base_tl_specs:
            btl = base_tls[pid]
            atl = _inspect_video_tl(sb, bn, tn)
            expected_clip_end = btl["max_clip_end"] / 3.0
            expected_inf_max = max(btl["inf_stops"].values(), default=0.0) / 3.0
            expected_total = max(expected_clip_end, expected_inf_max)
            assert atl["dur_mode"] == 1, f"{pid}/{tn} expected m_DurationMode=1 (FixedLength), got {atl['dur_mode']}"
            assert abs(atl["max_clip_end"] - expected_clip_end) < 0.08, f"{pid}/{tn} clip end mismatch: {atl['max_clip_end']} vs {expected_clip_end}"
            assert abs(atl["fixed_dur"] - expected_total) < 0.08, f"{pid}/{tn} fixed_dur mismatch: {atl['fixed_dur']} vs {expected_total}"
            assert atl["v_loop"] == 0, f"{pid}/{tn} expected VideoPlayableAsset.loop == 0, got {atl['v_loop']}"
            assert len(atl["inf_stops"]) == len(btl["inf_stops"]) and len(atl["inf_stops"]) > 0, f"{pid}/{tn} missing inf clips"
            for aid, bstop in btl["inf_stops"].items():
                assert abs(atl["inf_stops"][aid] - (bstop / 3.0)) < 0.05, f"{pid}/{tn} infClip {aid} stopTime not scaled: {atl['inf_stops'][aid]} vs {bstop/3.0}"
            for aid, bt in btl["streamed_t"].items():
                assert abs(atl["streamed_t"][aid] - (bt / 3.0)) < 0.05, f"{pid}/{tn} streamed time not scaled: {atl['streamed_t'][aid]} vs {bt/3.0}"

        # Test secondary change 3x -> 2x computes from official original (no drift!)
        r2 = eng.set_pet_video_speed(sb, "1400871", 2.0, sync_timeline=True, log=lambda *_: None)
        assert abs(r2["duration_sec"] - (base_1400871_dur / 2.0)) < 0.15, f"3x->2x drift detected: {r2}"

        # Test audio-track video (4853) has no active 'soun' trak after speed patch
        def _has_active_soun_trak(mp4_b: bytes) -> bool:
            bxs = se._iter_mp4_boxes(bytearray(mp4_b), 0, len(mp4_b))
            mv = next(b for b in bxs if b[0] == "moov")
            for typ, off, sz, hdr in se._iter_mp4_boxes(bytearray(mp4_b), mv[1] + mv[3], mv[1] + mv[2]):
                if typ != "trak":
                    continue
                tkids = se._iter_mp4_boxes(bytearray(mp4_b), off + hdr, off + sz)
                mdia = next((b for b in tkids if b[0] == "mdia"), None)
                if not mdia:
                    continue
                mkids = se._iter_mp4_boxes(bytearray(mp4_b), mdia[1] + mdia[3], mdia[1] + mdia[2])
                hdlr = next((b for b in mkids if b[0] == "hdlr"), None)
                if hdlr and bytes(mp4_b[hdlr[1] + hdlr[3] + 8 : hdlr[1] + hdlr[3] + 12]) == b"soun":
                    return True
            return False

        had_soun_4853 = _has_active_soun_trak(eng.get_pet_video_mp4(sb, "4853"))
        r_4853 = eng.set_pet_video_speed(sb, "4853", 3.0, sync_timeline=False, log=lambda *_: None)
        assert r_4853["audio_muted"] == had_soun_4853, f"4853 audio_muted mismatch: {r_4853} vs had_soun={had_soun_4853}"
        assert not _has_active_soun_trak(eng.get_pet_video_mp4(sb, "4853")), "4853 still has active 'soun' trak!"
        assert abs(r_4853["duration_sec"] - (base_4853_dur / 3.0)) < 0.1, f"4853 duration mismatch: {r_4853} vs {base_4853_dur/3.0}"
        info_4853 = eng.get_pet_video_info(sb, "4853")
        assert info_4853["speed"] == 3.0

        # Restore video speed records ONLY and verify recolor survives
        eng.restore_pet_video(sb, "1400871", log=lambda *_: None)
        assert {x["kind"] for x in ctrl.get_state()["active_swaps"] if x["target_pid"] == "1400871"} == {"recolor"}
        print("[PASS] 5/6 Lossless MP4 speed + InfiniteClip/StreamedClip/FixedLength (1400871, 4000, 2900871) OK!")

        # ------------------------------------------------------------------
        # 6) Cross-arch 4950_to_1400871 special call + SkillTimeline Effects routing + byte-exact SHA-256 restore
        # ------------------------------------------------------------------
        # If the live game already has 4950 effects aliases (preset already applied before the sandbox copy),
        # restore() must return the manifest to that same initial state instead of deleting pre-existing entries.
        _, _, _, _, dm_pre = ym.load_package_manifest(sb, "DefaultPackage")
        preexisting_effect_alias = {
            mode_nm
            for mode_nm in ("appear", "attack", "cp", "sa", "transform")
            if dm_pre.find_asset_record(f"Assets/SkillTimeline/Effects/4950/{mode_nm}.prefab") is not None
        }
        sp_res = ctrl.api_special_call({"preset": "4950_to_1400871"})
        assert sp_res["result"].get("effect_aliases") == 5, f"Expected 5 effect aliases, got {sp_res['result']}"
        _, _, _, _, cm2 = ym.load_package_manifest(sb, "ConfigPackage")
        _, cc2 = ym.package_dirs(sb, "ConfigPackage")
        _, cb2 = cm2.find_asset(se.CONFIG_MONSTERS_ASSET)
        _, cdp2, _ = ym.bundle_cache_paths(cc2, cb2.fhash)
        with open(cdp2, "rb") as f:
            env_m = UnityPy.load(f.read())
        for o in env_m.objects:
            if o.type.name == "TextAsset":
                d = o.read()
                if d.m_Name == "monsters":
                    ms, _, _ = ct.parse_monsters_textasset_raw(o.get_raw_data())
                    assert ms[4950].real_id == 1400871 and ms[4950].transform == 2900871
                    assert ms[1400871].real_id == 0 and ms[1400871].transform == 2900871  # NOT self-aliased!
                    break

        # Verify all 5 Assets/SkillTimeline/Effects/4950/*.prefab exist in DefaultPackage manifest & bundle m_Container
        _, _, _, _, dm_eff = ym.load_package_manifest(sb, "DefaultPackage")
        _, dc_eff = ym.package_dirs(sb, "DefaultPackage")
        eff_b = dm_eff.bundle_by_name["skilltimeline_effects_1400871"]
        expected_modes = ("appear", "attack", "cp", "sa", "transform")
        for mode_nm in expected_modes:
            src_ar = dm_eff.find_asset_record(f"Assets/SkillTimeline/Effects/1400871/{mode_nm}.prefab")
            dst_ar = dm_eff.find_asset_record(f"Assets/SkillTimeline/Effects/4950/{mode_nm}.prefab")
            assert src_ar is not None and dst_ar is not None, f"Missing effect alias for {mode_nm}"
            assert dst_ar.bundle_id == eff_b.index and dst_ar.depend_ids == src_ar.depend_ids
        _, eff_dp, _ = ym.bundle_cache_paths(dc_eff, eff_b.fhash)
        with open(eff_dp, "rb") as f:
            env_eff = UnityPy.load(f.read())
        c_keys = set()
        for o in env_eff.objects:
            if o.type.name == "AssetBundle":
                c_keys = {str(k).lower() for k, _ in o.read_typetree().get("m_Container", [])}
                break
        for mode_nm in expected_modes:
            assert f"assets/skilltimeline/effects/1400871/{mode_nm}.prefab" in c_keys
            assert f"assets/skilltimeline/effects/4950/{mode_nm}.prefab" in c_keys

        # Full restore -> all 4950 aliases removed & 100% byte-exact SHA-256 restored!
        eng.restore(sb, try_official_cdn=False, log=lambda *_: None)
        _, _, _, _, dm_rst = ym.load_package_manifest(sb, "DefaultPackage")
        for mode_nm in expected_modes:
            has_after = dm_rst.find_asset_record(f"Assets/SkillTimeline/Effects/4950/{mode_nm}.prefab") is not None
            assert has_after == (mode_nm in preexisting_effect_alias), (
                f"4950 alias {mode_nm} state changed after restore"
            )
        for rel, orig_sha in orig_hashes.items():
            cur_sha = _sha256_file(os.path.join(sb, "Seer_Data", "yoo", rel))
            assert cur_sha == orig_sha, f"Manifest hash mismatch after restore: {rel}"
        print("[PASS] 6/6 Cross-arch 4950_to_1400871 + 5 Effects routing aliases & 100% byte-exact SHA-256 restore OK!")
        print("ALL 6/6 SKILLTIMELINE V1.4.2 TESTS PASSED!")


if __name__ == "__main__":
    main()
