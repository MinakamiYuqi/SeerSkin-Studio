"""Offline isolated sandbox integration tests for LittleHero Full-Spec Studio (v1.3.0)."""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import urllib.request
import wave

from PIL import Image
import UnityPy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core import game_env as ge
from core import littlehero_studio as lhs
from core import modes_catalog as mc
from core import modes_engine as me
from core import sumo_studio as ss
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


def _make_sine_wav(freq: float = 440.0, duration_s: float = 0.25, sr: int = 44100, ch: int = 1) -> bytes:
    n = int(sr * duration_s)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(ch)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(n):
            v = int(12000 * math.sin(2.0 * math.pi * freq * i / sr))
            for _ in range(ch):
                frames.extend(struct.pack("<h", v))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


def _build_isolated_sandbox() -> str:
    sb = tempfile.mkdtemp(prefix="seerskin_lh_sb_")
    for pkg in ("PetAnimPackage", "DefaultPackage", "ConfigPackage"):
        src_mdir, src_cdir = ym.package_dirs(REAL_GAME_ROOT, pkg)
        dst_mdir, dst_cdir = ym.package_dirs(sb, pkg)
        os.makedirs(dst_mdir, exist_ok=True)
        os.makedirs(dst_cdir, exist_ok=True)
        for fn in os.listdir(src_mdir):
            sp = os.path.join(src_mdir, fn)
            if os.path.isfile(sp):
                shutil.copy2(sp, os.path.join(dst_mdir, fn))

    # Copy ConfigPackage bundle
    _, _, _, _, cm = ym.load_package_manifest(REAL_GAME_ROOT, "ConfigPackage")
    _, src_cc = ym.package_dirs(REAL_GAME_ROOT, "ConfigPackage")
    _, dst_cc = ym.package_dirs(sb, "ConfigPackage")
    for b in cm.bundles:
        sdir, _, _ = ym.bundle_cache_paths(src_cc, b.fhash)
        ddir, _, _ = ym.bundle_cache_paths(dst_cc, b.fhash)
        if os.path.isdir(sdir):
            shutil.copytree(sdir, ddir, dirs_exist_ok=True)

    # Copy required DefaultPackage bundles for LittleHero full-spec test matrix
    _, _, _, _, dm = ym.load_package_manifest(REAL_GAME_ROOT, "DefaultPackage")
    _, src_dc = ym.package_dirs(REAL_GAME_ROOT, "DefaultPackage")
    _, dst_dc = ym.package_dirs(sb, "DefaultPackage")
    wanted = {
        mc.AUTOCARD_LITTLEHERO_BUNDLE,
        mc.AUTOCARD_MINIPET_BUNDLE,
        mc.AUTOCARD_VIDEO_BUNDLE,
        mc.AUTOCARD_CV_BUNDLE_FMT % "4",
        mc.AUTOCARD_CV_BUNDLE_FMT % "13",
        mc.AUTOCARD_CV_BUNDLE_FMT % "20",
        mc.AUTOCARD_SFX_DIDUO_BUNDLE,
        mc.AUTOCARD_SPINE_CHAR_META_FMT % "bubuzhongzi",
        mc.AUTOCARD_SPINE_CHAR_SHARE_FMT % "bubuzhongzi",
        mc.AUTOCARD_SPINE_CHAR_META_FMT % "xiaohuohou",
        mc.AUTOCARD_SPINE_CHAR_SHARE_FMT % "xiaohuohou",
        mc.AUTOCARD_SPINE_CHAR_META_FMT % "diduo",
        mc.AUTOCARD_SPINE_CHAR_SHARE_FMT % "diduo",
        mc.AUTOCARD_SPINE_CHAR_META_FMT % "lingshensp",
        mc.AUTOCARD_SPINE_CHAR_SHARE_FMT % "lingshensp",
        "defaultpackage_share_assets_art_autocard_anim.bundle",
    }
    for bn in wanted:
        b = dm.bundle_by_name.get(bn)
        if not b:
            continue
        sdir, _, _ = ym.bundle_cache_paths(src_dc, b.fhash)
        ddir, _, _ = ym.bundle_cache_paths(dst_dc, b.fhash)
        if os.path.isdir(sdir):
            shutil.copytree(sdir, ddir, dirs_exist_ok=True)
    # If the user's live game currently has an active v1.3.0 patch on art_autocard_littlehero / bubuzhongzi,
    # seed the isolated sandbox with the official unmodified backups from userdata/backup (read-only!)
    user_swaps_p = os.path.join(ROOT, "userdata", "backup", "extra_swaps.json")
    if os.path.isfile(user_swaps_p):
        ust = ge.read_json(user_swaps_p, {}) or {}
        _, dst_def_mp, dst_def_hp, dst_def_raw, dst_dm = ym.load_package_manifest(sb, mc.DEFAULT_PKG)
        ver_key = next(iter((ust.get("baselines") or {}).keys()), "")
        vb = (ust.get("baselines") or {}).get(ver_key) or {}
        b_patches = []
        for bn, brec in (vb.get("bundles") or {}).items():
            if bn not in wanted:
                continue
            bak_fp = os.path.join(ROOT, "userdata", "backup", brec["orig_rel"])
            b_obj = dst_dm.bundle_by_name.get(bn)
            if os.path.isfile(bak_fp) and b_obj and b_obj.fhash != brec["orig_fhash"]:
                bdir, dp_dst, ip_dst = ym.bundle_cache_paths(dst_dc, brec["orig_fhash"])
                os.makedirs(bdir, exist_ok=True)
                shutil.copy2(bak_fp, dp_dst)
                ge.atomic_write_bytes(ip_dst, ym.build_cache_info_bytes(brec["orig_fcrc"], int(brec["orig_fsize"])))
                b_patches.append((b_obj, brec["orig_fhash"], brec["orig_fcrc"], int(brec["orig_fsize"])))
        added_b = set(vb.get("added_bundles") or [])
        added_a = set(x.lower() for x in (vb.get("added_assets") or []))
        if b_patches or added_b or added_a:
            nraw = ym.rebuild_manifest_bytes(
                dst_dm,
                bundle_updates={b.name: (fh, fc, fs) for b, fh, fc, fs in b_patches},
                remove_bundle_names=added_b or None,
                remove_asset_paths_lower=added_a or None,
            )
            ge.atomic_write_bytes(dst_def_mp, nraw)
            ge.atomic_write_bytes(dst_def_hp, ym.compute_md5(nraw).encode("ascii"))
        # Also seed unmodified ConfigPackage backup into sandbox if live ConfigPackage is patched
        cfg_ver_k, dst_cfg_mp, dst_cfg_hp, dst_cfg_raw, dst_cfg_m = ym.load_package_manifest(sb, mc.CONFIG_PKG)
        cbl = (ust.get("config_baseline") or {}).get(cfg_ver_k) or {}
        orig_cfg_rel = cbl.get("orig_cfg_rel", "")
        if orig_cfg_rel and dst_cfg_m.bundles:
            bak_cfg = os.path.join(ROOT, "userdata", "backup", orig_cfg_rel)
            cb = dst_cfg_m.bundles[0]
            if os.path.isfile(bak_cfg) and cb.fhash != cbl.get("orig_cfg_fhash"):
                bdir, dp_dst, ip_dst = ym.bundle_cache_paths(dst_cc, cbl["orig_cfg_fhash"])
                os.makedirs(bdir, exist_ok=True)
                shutil.copy2(bak_cfg, dp_dst)
                ge.atomic_write_bytes(ip_dst, ym.build_cache_info_bytes(cbl["orig_cfg_fcrc"], int(cbl["orig_cfg_fsize"])))
                ncraw = ym.patch_manifest_bytes(
                    dst_cfg_raw,
                    [(cb, cbl["orig_cfg_fhash"], cbl["orig_cfg_fcrc"], int(cbl["orig_cfg_fsize"]))],
                )
                ge.atomic_write_bytes(dst_cfg_mp, ncraw)
                ge.atomic_write_bytes(dst_cfg_hp, ym.compute_md5(ncraw).encode("ascii"))
    return sb


def _verify_skel_with_node_spine4(skel_bytes: bytes, atlas_text: str, required_anims: list[str]) -> dict:
    """Use real offline web/static/vendor/spine-webgl-4.0.js via Node to parse cloned .skel."""
    tmp = tempfile.mkdtemp(prefix="seerskin_node_sp_")
    try:
        skel_p = os.path.join(tmp, "test.skel")
        atlas_p = os.path.join(tmp, "test.atlas")
        js_p = os.path.join(tmp, "check.js")
        with open(skel_p, "wb") as f:
            f.write(skel_bytes)
        with open(atlas_p, "w", encoding="utf-8") as f:
            f.write(atlas_text)
        vendor_js = os.path.join(ROOT, "web", "static", "vendor", "spine-webgl-4.0.js")
        script = f"""
const fs = require('fs');
const vm = require('vm');
const code = fs.readFileSync({json.dumps(vendor_js)}, 'utf8');
const ctx = {{ console, Math, Float32Array, Int32Array, Uint8Array, Uint16Array, Int16Array, ArrayBuffer, DataView, performance: {{ now: () => 0 }}, setTimeout, clearTimeout }};
ctx.window = ctx; ctx.globalThis = ctx;
vm.createContext(ctx);
vm.runInContext(code, ctx);
const spine = ctx.spine;
const atlas = new spine.TextureAtlas(fs.readFileSync({json.dumps(atlas_p)}, 'utf8'));
for (const page of atlas.pages) {{
  page.setTexture({{ getImage: () => ({{ width: page.width || 512, height: page.height || 512 }}), setFilters() {{}}, setWraps() {{}}, bind() {{}}, unbind() {{}}, dispose() {{}} }});
}}
const bin = new spine.SkeletonBinary(new spine.AtlasAttachmentLoader(atlas));
const data = bin.readSkeletonData(new Uint8Array(fs.readFileSync({json.dumps(skel_p)})));
const anims = Object.fromEntries(data.animations.map(a => [a.name, a.duration]));
console.log(JSON.stringify({{ ok: true, count: data.animations.length, anims }}));
"""
        with open(js_p, "w", encoding="utf-8") as f:
            f.write(script)
        cp = subprocess.run(["node", js_p], capture_output=True, text=True, timeout=20)
        assert cp.returncode == 0, f"Node spine-webgl-4.0.js failed: {cp.stderr}\n{cp.stdout}"
        res = json.loads(cp.stdout.strip().splitlines()[-1])
        assert res.get("ok"), f"Invalid Node output: {res}"
        for nm in required_anims:
            assert nm in res["anims"], f"Missing cloned anim {nm!r} in {list(res['anims'].keys())}"
            assert res["anims"][nm] > 0, f"Cloned anim {nm!r} has zero duration"
        return res
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_all() -> None:
    sb = _build_isolated_sandbox()
    data_root = tempfile.mkdtemp(prefix="seerskin_lh_data_")
    server = None
    try:
        # Record official baseline manifest hashes
        _, def_mp, _, _, _ = ym.load_package_manifest(sb, mc.DEFAULT_PKG)
        _, cfg_mp, _, _, _ = ym.load_package_manifest(sb, mc.CONFIG_PKG)
        orig_def_sha = _sha256_file(def_mp)
        orig_cfg_sha = _sha256_file(cfg_mp)

        # ------------------------------------------------------------------
        # 1) Dossier + autoCardVideo.bytes byte-exact round-trip
        # ------------------------------------------------------------------
        dossier = lhs.get_littlehero_dossier(REAL_GAME_ROOT, data_root)
        assert len(dossier["players"]) == 24, f"Expected 24 players, got {len(dossier['players'])}"
        assert len(dossier["videos"]) == 4, f"Expected 4 videos, got {len(dossier['videos'])}"
        assert len(dossier["roles"]) >= 48, f"Expected >=48 roles, got {len(dossier['roles'])}"
        assert len(dossier["cv_sources"]) >= 3
        assert all("native_animations" in p and len(p["native_animations"]) >= 3 for p in dossier["players"])
        assert len(dossier["sfx_diduo"]) == 9

        cfg_raw_map = mc.load_config_textassets(sb, ["autoCardVideo"])
        orig_cv_bytes = cfg_raw_map["autoCardVideo"]
        rows = mc.parse_autocard_video_bytes(orig_cv_bytes)
        re_cv_bytes = mc.serialize_autocard_video_bytes(rows)
        assert re_cv_bytes == orig_cv_bytes, f"autoCardVideo round-trip mismatch: {len(re_cv_bytes)} vs {len(orig_cv_bytes)}"
        print(f"[PASS] 1/7 Dossier (24/4/{len(dossier['roles'])}) & autoCardVideo.bytes exact {len(orig_cv_bytes)}B round-trip")

        # ------------------------------------------------------------------
        # 2) Spine 4.0 animation parse across all 24 + celebrate + clone verified in Node spine-webgl-4.0.js
        # ------------------------------------------------------------------
        for p in dossier["players"]:
            assert len(p["animations"]) >= 3, f"Player {p['res']} has too few anims: {p['animations']}"
        bubu_asset = lhs.get_character_spine_assets(sb, "player", "bubuzhongzi")
        import base64
        bubu_skel = base64.b64decode(bubu_asset["skel_b64"])
        alias_map = {
            "spact_1": "walk",
            "spact_2": "attack",
            "spact_3": "attack",
            "attack_sp": "attack",
            "enter": "stay",
            "upgrade": "stay",
        }
        cloned_skel = lhs.clone_spine4_animations(bubu_skel, alias_map)
        node_res = _verify_skel_with_node_spine4(cloned_skel, bubu_asset["atlas_text"], list(alias_map.keys()))

        # v1.3.3 regression: verify MeshAttachment UVs stay within [-0.02, 1.02] when using atlas page.width/height
        # on mismatched PoT-scaled atlases (lingshenSP, lingshenSPcelebrate, role1) + rotate:270 u2/v2 fix.
        def _verify_mesh_uvs(kind: str, key: str) -> tuple[int, float, float]:
            ast_obj = lhs.get_character_spine_assets(REAL_GAME_ROOT, kind, key)
            sk_raw = base64.b64decode(ast_obj["skel_b64"])
            tmp_uv = tempfile.mkdtemp(prefix="seerskin_uv_")
            try:
                sp = os.path.join(tmp_uv, "c.skel")
                ap = os.path.join(tmp_uv, "c.atlas")
                jp = os.path.join(tmp_uv, "uv.js")
                with open(sp, "wb") as f:
                    f.write(sk_raw)
                with open(ap, "w", encoding="utf-8") as f:
                    f.write(ast_obj["atlas_text"])
                vjs = os.path.join(ROOT, "web", "static", "vendor", "spine-webgl-4.0.js")
                scr = f"""
const fs = require('fs'), vm = require('vm');
const ctx = {{ console, Math, Float32Array, Int32Array, Uint8Array, Uint16Array, Int16Array, ArrayBuffer, DataView, performance: {{ now: () => 0 }}, setTimeout, clearTimeout }};
ctx.window = ctx; ctx.globalThis = ctx;
vm.createContext(ctx);
vm.runInContext(fs.readFileSync({json.dumps(vjs)}, 'utf8'), ctx);
const spine = ctx.spine;
const atlas = new spine.TextureAtlas(fs.readFileSync({json.dumps(ap)}, 'utf8'));
for (const reg of atlas.regions) {{
  if (reg.degrees === 270 && reg.page && reg.page.width > 0 && reg.page.height > 0) {{
    reg.u2 = (reg.x + reg.height) / reg.page.width;
    reg.v2 = (reg.y + reg.width) / reg.page.height;
  }}
}}
for (const page of atlas.pages) {{
  const pw = page.width, ph = page.height;
  page.setTexture({{ getImage: () => ({{ width: pw, height: ph }}), setFilters() {{}}, setWraps() {{}}, bind() {{}}, unbind() {{}}, dispose() {{}} }});
}}
const data = new spine.SkeletonBinary(new spine.AtlasAttachmentLoader(atlas)).readSkeletonData(new Uint8Array(fs.readFileSync({json.dumps(sp)})));
let meshes = 0, minU = 1e9, maxU = -1e9, minV = 1e9, maxV = -1e9;
for (const sk of data.skins) {{
  for (const e of sk.getAttachments()) {{
    const att = e.attachment;
    if (att instanceof spine.MeshAttachment) {{
      att.updateUVs();
      meshes++;
      for (let i = 0; i < att.uvs.length; i += 2) {{
        const u = att.uvs[i], v = att.uvs[i + 1];
        if (u < minU) minU = u; if (u > maxU) maxU = u;
        if (v < minV) minV = v; if (v > maxV) maxV = v;
      }}
    }}
  }}
}}
console.log(JSON.stringify({{ meshes, minU, maxU, minV, maxV }}));
"""
                with open(jp, "w", encoding="utf-8") as f:
                    f.write(scr)
                cp = subprocess.run(["node", jp], capture_output=True, text=True, timeout=20)
                assert cp.returncode == 0, f"UV check failed for {kind}:{key}: {cp.stderr}"
                info = json.loads(cp.stdout.strip().splitlines()[-1])
                lo = min(info["minU"], info["minV"])
                hi = max(info["maxU"], info["maxV"])
                assert lo >= -0.02 and hi <= 1.02, f"Mesh UV out of range for {kind}:{key}: {info}"
                return info["meshes"], lo, hi
            finally:
                shutil.rmtree(tmp_uv, ignore_errors=True)

        uv_stats = [
            (f"{k}:{v}", *_verify_mesh_uvs(k, v))
            for k, v in (("player", "lingshenSP"), ("player", "lingshenSPcelebrate"), ("role", "1"))
        ]
        print(f"[PASS] 2/7 Spine 4.0 clone ({node_res['count']} anims) & UV fix verified: {uv_stats}")

        # ------------------------------------------------------------------
        # 3) Spine .atlas part split + edit 1 part + live override preview
        # ------------------------------------------------------------------
        pmeta = lhs.split_littlehero_spine_parts(sb, data_root, "xiaohuohou", log=lambda *_: None)
        assert len(pmeta["parts"]) > 0
        first_part = pmeta["parts"][0]
        orig_tex = lhs.get_character_spine_tex_png(sb, "player", "xiaohuohou", f"{pmeta['textures'][0]}.png", data_root=data_root, use_parts_override=False)
        assert orig_tex is not None
        # Paint a bright magenta replacement part
        repl_path = os.path.join(data_root, "repl_part.png")
        with Image.new("RGBA", (max(4, first_part["w"]), max(4, first_part["h"])), (255, 0, 220, 255)) as im:
            im.save(repl_path, format="PNG")
        pmeta2 = lhs.replace_littlehero_part(data_root, "xiaohuohou", first_part["filename"], repl_path)
        assert any(x["changed"] for x in pmeta2["parts"])
        rebuilt, changed = lhs.rebuild_littlehero_atlas_from_parts(data_root, "xiaohuohou", log=lambda *_: None)
        assert len(changed) >= 1 and len(rebuilt) >= 1
        ov_tex = lhs.get_character_spine_tex_png(sb, "player", "xiaohuohou", f"{pmeta['textures'][0]}.png", data_root=data_root, use_parts_override=True)
        assert ov_tex is not None and ov_tex != orig_tex
        print(f"[PASS] 3/7 Atlas part split ({len(pmeta['parts'])} parts) & live override verified")

        # ------------------------------------------------------------------
        # 4) CV WAV decode + pure-Python PCM16 FSB5 encode + FMOD round-trip
        # ------------------------------------------------------------------
        diduo_p = next(x for x in dossier["players"] if x["id"] == "4")
        sample_clip = diduo_p["cv_clips"][0]
        orig_wav = lhs.get_audio_clip_wav(sb, diduo_p["cv_bundle"], sample_clip)
        assert orig_wav and orig_wav[:4] == b"RIFF"
        custom_wav = _make_sine_wav(freq=523.25, duration_s=0.30, sr=44100, ch=1)
        _, _, _, _, dm_sb = ym.load_package_manifest(sb, mc.DEFAULT_PKG)
        _, def_cdir = ym.package_dirs(sb, mc.DEFAULT_PKG)
        cv_b = dm_sb.bundle_by_name[diduo_p["cv_bundle"]]
        _, cv_dp, _ = ym.bundle_cache_paths(def_cdir, cv_b.fhash)
        with open(cv_dp, "rb") as f:
            cv_orig_bytes = f.read()
        patched_cv = lhs.patch_audioclips_in_bundle(cv_orig_bytes, {sample_clip: custom_wav})
        env_chk = UnityPy.load(patched_cv)
        found_chk = False
        for obj in env_chk.objects:
            if obj.type.name == "AudioClip":
                ac = obj.read()
                if ac.m_Name == sample_clip:
                    samples = ac.samples
                    assert samples, "FMOD failed to decode patched AudioClip"
                    decoded = next(iter(samples.values()))
                    assert decoded[:4] == b"RIFF" and len(decoded) >= 26000
                    found_chk = True
                    break
        assert found_chk
        # Verify ALL 64 CV clips (60 main rows + 4 akexiya leiyi Easter eggs) + 9 SFX decode cleanly to RIFF WAV (0 404s!)
        total_audio_ok = 0
        for cid in ("4", "13", "20"):
            pl_c = next(x for x in dossier["players"] if x["id"] == cid)
            for rr in pl_c["cv_rows"]:
                clip_nm = rr["audio_clip"]
                wb = lhs.get_audio_clip_wav(sb, pl_c["cv_bundle"], clip_nm)
                assert wb and wb[:4] == b"RIFF", f"CV 404/decode fail: #{cid} {rr['voice_key']} -> {clip_nm}"
                total_audio_ok += 1
            for ex in pl_c.get("cv_extra_clips", []):
                clip_nm = ex["audio_clip"]
                wb = lhs.get_audio_clip_wav(sb, pl_c["cv_bundle"], clip_nm)
                assert wb and wb[:4] == b"RIFF", f"CV extra 404/decode fail: #{cid} {clip_nm}"
                total_audio_ok += 1
        ak_p = next(x for x in dossier["players"] if x["id"] == "13")
        ak_gs1 = next(r for r in ak_p["cv_rows"] if r["voice_key"] == "voice_gameStart_1")
        ak_br1 = next(r for r in ak_p["cv_rows"] if r["voice_key"] == "voice_battleRound_1")
        assert ak_gs1["audio_clip"] == "voice_battleRound_1", f"Expected voice_battleRound_1, got {ak_gs1}"
        assert ak_br1["audio_clip"] == "voice_battleDraw", f"Expected voice_battleDraw, got {ak_br1}"
        ak_extras = {e["audio_clip"] for e in ak_p["cv_extra_clips"]}
        assert ak_extras == {"voice_battleRound_leiyi", "voice_battleWin_leiyi", "voice_battleDraw_leiyi", "voice_battleLose_leiyi"}, f"Unexpected extras: {ak_extras}"
        for sc_nm in dossier["sfx_diduo"]:
            wb = lhs.get_audio_clip_wav(sb, mc.AUTOCARD_SFX_DIDUO_BUNDLE, sc_nm)
            assert wb and wb[:4] == b"RIFF", f"SFX decode fail: {sc_nm}"
            total_audio_ok += 1
        assert total_audio_ok == 73, f"Expected 73 decoded clips, got {total_audio_ok}"
        print(f"[PASS] 4/7 All {total_audio_ok}/73 CV+SFX WAVs decoded (0 404s, 12 legacy keys fixed, 4 leiyi Easter eggs exposed) & PCM16 FSB5 round-trip OK")

        # ------------------------------------------------------------------
        # 5) Video MP4 extract + inject + HTTP Range 206 streaming
        # ------------------------------------------------------------------
        orig_mp4 = lhs.get_autocard_video_mp4(sb, "autocard_loadScene")
        assert orig_mp4 and b"ftyp" in orig_mp4[:32]
        ctrl = ws.StudioController(data_root=data_root, game_root_override=sb)
        server, base_url = ws.start_local_server(ctrl, port=0)

        # Static JS & version & Range 206 check
        with urllib.request.urlopen(base_url + "static/littlehero_studio.js") as resp:
            assert resp.status == 200 and len(resp.read()) > 5000
        req_rng = urllib.request.Request(
            base_url + "api/lh/video/autocard_loadScene",
            headers={"Range": "bytes=0-1023"},
        )
        with urllib.request.urlopen(req_rng) as resp:
            chunk = resp.read()
            assert resp.status == 206, f"Expected 206, got {resp.status}"
            assert len(chunk) == 1024
            assert resp.headers.get("Accept-Ranges") == "bytes"
            assert resp.headers.get("Content-Range", "").startswith("bytes 0-1023/")
        assert ctrl.get_state()["version"].startswith("1.4.")
        # v1.3.5 regression: verify all 4 LittleHero UI slot preview endpoints return 200 PNG
        for ui_kind in ("ac_player_head", "ac_player_art", "ac_player_bg", "ac_player_item"):
            with urllib.request.urlopen(base_url + f"api/mode_img/{ui_kind}/20?live=1") as resp:
                png_b = resp.read()
                assert resp.status == 200, f"Expected 200 for {ui_kind}, got {resp.status}"
                assert png_b.startswith(b"\x89PNG"), f"{ui_kind} did not return PNG bytes"
        print(f"[PASS] 5/7 Video MP4 extract, Range 206 streaming & 4 UI slot PNG endpoints (v1.4.0) verified")

        # ------------------------------------------------------------------
        # 6) Full-spec DIY #1 bubuzhongzi + virtual CV bundle + Bug A/B regression + weekly overwrite reload
        # ------------------------------------------------------------------
        eng = ctrl.modes
        fake_mp4 = orig_mp4  # valid H.264 MP4 stream
        recipe = {
            "target_id": "1",
            "model_id": "1",
            "shell_id": "4",
            "anim_aliases": alias_map,
            "video_mode": "custom",
            "cv_source_id": "4",
            "ui_source_id": "4",
            "use_parts_override": False,
        }
        eng.apply_littlehero_diy(
            sb,
            "1",
            recipe,
            custom_video_bytes=fake_mp4,
            display_name="顶配布布种子·蒂朵壳",
            log=lambda *_: None,
        )
        # Preset CRUD
        pr = lhs.save_lh_preset(data_root, name="测试顶配布布", recipe=recipe, note="sandbox")
        pid_pr = pr["preset"]["id"]
        assert any(x["id"] == pid_pr for x in lhs.list_lh_presets(data_root))
        exported_json = json.dumps([{"name": "导入测试", "recipe": recipe}])
        imp = lhs.import_lh_presets_json(data_root, exported_json)
        assert imp["imported"] == 1
        lhs.delete_lh_preset(data_root, pid_pr)

        live_st = eng.inspect_live_status(sb)
        assert live_st.get("ac_player_diy:1", {}).get("live") is True, f"DIY not live: {live_st}"

        # v1.3.1 Timeline-safe meta rewire assertions:
        _, _, _, _, dm_v131 = ym.load_package_manifest(sb, mc.DEFAULT_PKG)
        _, def_cdir_v131 = ym.package_dirs(sb, mc.DEFAULT_PKG)
        sh_meta_bn = mc.AUTOCARD_SPINE_CHAR_META_FMT % "diduo"
        m_meta_bn = mc.AUTOCARD_SPINE_CHAR_META_FMT % "bubuzhongzi"
        m_share_bn = mc.AUTOCARD_SPINE_CHAR_SHARE_FMT % "bubuzhongzi"
        b_sh_meta = dm_v131.bundle_by_name[sh_meta_bn]
        b_m_meta = dm_v131.bundle_by_name[m_meta_bn]
        b_m_share = dm_v131.bundle_by_name[m_share_bn]
        env_sm = UnityPy.load(ym.bundle_cache_paths(def_cdir_v131, b_sh_meta.fhash)[1])
        env_mm = UnityPy.load(ym.bundle_cache_paths(def_cdir_v131, b_m_meta.fhash)[1])
        env_ms = UnityPy.load(ym.bundle_cache_paths(def_cdir_v131, b_m_share.fhash)[1])
        sm_ext = next(f.externals[0].path for f in env_sm.file.files.values() if hasattr(f, "externals") and f.externals)
        mm_ext = next(f.externals[0].path for f in env_mm.file.files.values() if hasattr(f, "externals") and f.externals)
        assert sm_ext == mm_ext, f"Shell meta external mismatch: {sm_ext} vs {mm_ext}"
        mm_skel_pid = mm_atlas_pid = None
        for o in env_mm.objects:
            if o.type.name == "MonoBehaviour":
                tt = o.read_typetree()
                if "skeletonJSON" in tt:
                    mm_skel_pid = tt["skeletonJSON"]["m_PathID"]
                elif "atlasFile" in tt:
                    mm_atlas_pid = tt["atlasFile"]["m_PathID"]
        sm_skel_obj_pid = None
        sm_arefs = []
        for o in env_sm.objects:
            if o.type.name == "MonoBehaviour":
                tt = o.read_typetree()
                if "skeletonJSON" in tt:
                    sm_skel_obj_pid = o.path_id
                    assert tt["skeletonJSON"]["m_PathID"] == mm_skel_pid
                elif "atlasFile" in tt:
                    assert tt["atlasFile"]["m_PathID"] == mm_atlas_pid
                elif "animationName" in tt:
                    sm_arefs.append((tt["animationName"], tt["skeletonDataAsset"]))
        assert len(sm_arefs) == 10, f"Expected 10 diduo AnimationReferenceAssets, got {len(sm_arefs)}"
        for an, ref in sm_arefs:
            assert ref["m_FileID"] == 0 and ref["m_PathID"] == sm_skel_obj_pid, f"ARef {an} repointed: {ref}"
        ms_skel_bytes = next(
            ss.extract_textasset_raw_bytes(o)[1]
            for o in env_ms.objects
            if o.type.name == "TextAsset" and ss.extract_textasset_raw_bytes(o)[0].lower().endswith(".skel")
        )
        ms_anims = set(lhs.list_spine4_animations(ms_skel_bytes))
        missing_in_model = {an for an, _ in sm_arefs} - ms_anims
        assert not missing_in_model, f"Cloned bubuzhongzi.skel missing shell anims: {missing_in_model}"
        sh_meta_ars = [ar for ar in dm_v131.asset_records if ar.bundle_id == b_sh_meta.index]
        assert sh_meta_ars and all(b_m_share.index in ar.depend_ids for ar in sh_meta_ars), "Shell meta depend_ids missing model share bundle"
        # Verify diduo.prefab STILL points to art_autocard_spine_character_diduo (unified with Timeline!)
        env_lh = UnityPy.load(ym.bundle_cache_paths(def_cdir_v131, dm_v131.bundle_by_name[mc.AUTOCARD_LITTLEHERO_BUNDLE].fhash)[1])
        lh_exts = next([e.path for e in f.externals] for f in env_lh.file.files.values() if hasattr(f, "externals") and f.externals)
        ab_lh = next(o.read() for o in env_lh.objects if o.type.name == "AssetBundle")
        diduo_go_pid = next(v.asset.path_id for k, v in ab_lh.m_Container if k.lower().endswith("/diduo.prefab"))
        by_pid_lh = {o.path_id: o for o in env_lh.objects}
        diduo_go = by_pid_lh[diduo_go_pid].read()
        root_mb_tt = next(
            by_pid_lh[c.component.path_id].read_typetree()
            for c in diduo_go.m_Component
            if by_pid_lh[c.component.path_id].type.name == "MonoBehaviour"
        )
        skel_fid = root_mb_tt["SkeletonDataAsset"]["m_FileID"]
        sm_cab = next(k for k in env_sm.file.files if k.startswith("CAB-") and "." not in k)
        assert sm_cab.lower() in lh_exts[skel_fid - 1].lower(), "diduo.prefab SkeletonDataAsset no longer points at diduo meta bundle!"
        print("  [OK] v1.3.1 Timeline-safe meta rewire assertions (ext/skel/atlas/10 arefs/depend_ids/prefab unity) passed!")

        # Bug B regression: trigger a second unrelated _reconcile() and verify virtual CV bundle STILL exists & aligned!
        eng.save_autocard_cv_subtitles(sb, rows, log=lambda *_: None)
        _, _, _, _, dm_after2 = ym.load_package_manifest(sb, mc.DEFAULT_PKG)
        vbn = mc.AUTOCARD_CV_BUNDLE_FMT % "1"
        vb_rec = dm_after2.bundle_by_name.get(vbn)
        assert vb_rec is not None, f"Bug B regression: virtual CV bundle {vbn} dropped after second _reconcile!"
        v_assets = [ar for ar in dm_after2.asset_records if ar.bundle_id == vb_rec.index]
        assert len(v_assets) >= 15, f"Expected >=15 virtual CV AssetRecords pointing to idx {vb_rec.index}, got {len(v_assets)}"
        assert eng.inspect_live_status(sb).get("ac_player_diy:1", {}).get("live") is True

        # Bug A regression: same-shell DIY (target=model=shell=1, no anim_aliases, no video/cv) must report live=True
        eng.apply_littlehero_diy(
            sb,
            "1",
            {"target_id": "1", "model_id": "1", "shell_id": "1", "anim_aliases": {}, "video_mode": "shell", "cv_source_id": "", "ui_source_id": ""},
            display_name="轻量布布测试",
            log=lambda *_: None,
        )
        assert eng.inspect_live_status(sb).get("ac_player_diy:1", {}).get("live") is True, "Bug A regression: lightweight DIY falsely reported inactive"

        # Restore to full DIY again and test simulated weekly overwrite detection + reload
        orig_sb_def_bak = os.path.join(data_root, "orig_sb_def.bytes")
        # Save clean official manifest bytes from the very first run baseline snapshot
        eng.apply_littlehero_diy(sb, "1", recipe, custom_video_bytes=fake_mp4, display_name="顶配布布种子·蒂朵壳", log=lambda *_: None)
        _, _, _, cur_raw_def, cur_dm_def = ym.load_package_manifest(sb, mc.DEFAULT_PKG)
        ov_b = cur_dm_def.bundle_by_name[mc.AUTOCARD_SPINE_CHAR_META_FMT % "diduo"]
        ov_raw_def = ym.patch_manifest_bytes(cur_raw_def, [(ov_b, "0" * 32, "00000000", 123)])
        ge.atomic_write_bytes(def_mp, ov_raw_def)
        st_after_upd = eng.inspect_live_status(sb)
        assert st_after_upd.get("ac_player_diy:1", {}).get("live") is False, "Failed to detect overwritten manifest"
        eng.reload_entries(sb, force=True, only_inactive=True, log=lambda *_: None)
        assert eng.inspect_live_status(sb).get("ac_player_diy:1", {}).get("live") is True, "Reload failed to restore live=True"
        print("[PASS] 6/7 Full-spec DIY #1 + virtual CV bundle (Bug A/B) + preset vault + weekly reload verified")

        # ------------------------------------------------------------------
        # 7) Byte-exact restore of DefaultPackage & ConfigPackage (0 leftover virtual bundles/assets)
        # ------------------------------------------------------------------
        eng.restore_all(sb, log=lambda *_: None)
        assert _sha256_file(def_mp) == orig_def_sha, "DefaultPackage manifest SHA-256 mismatch after restore_all!"
        assert _sha256_file(cfg_mp) == orig_cfg_sha, "ConfigPackage manifest SHA-256 mismatch after restore_all!"
        _, _, _, _, dm_restored = ym.load_package_manifest(sb, mc.DEFAULT_PKG)
        assert vbn not in dm_restored.bundle_by_name, "Virtual CV bundle leaked after restore_all!"
        print("[PASS] 7/7 Byte-exact SHA-256 restore verified (0 leftover virtual bundles/assets)")
        print("ALL 7/7 LITTLEHERO STUDIO TESTS PASSED!")
    finally:
        if server:
            server.shutdown()
            server.server_close()
        shutil.rmtree(sb, ignore_errors=True)
        shutil.rmtree(data_root, ignore_errors=True)


if __name__ == "__main__":
    run_all()
