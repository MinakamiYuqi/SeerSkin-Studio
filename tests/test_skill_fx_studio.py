"""End-to-end sandbox verification for Skill FX, Voiced Video Ultimates & Chongshen Ziyi SWF voice import."""

from __future__ import annotations

import hashlib
import os
import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import UnityPy
from core import game_env as ge
from core import skill_fx_studio as sfx
from core import skin_engine as se
from core import swf_compiler as swfc
from core import swf_vector_compiler as swfvc
from core import yoo_manifest as ym

REAL_GAME = os.environ.get("SEER_GAME_ROOT") or r"G:\SeerLauncher\Games\NewSeer"
CHONGSHENG_SWF = ROOT / "community_swf" / "files" / "chongsheng_ziyi.swf"


def _sha256_file(p: str) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _copy_manifest_and_bundles(src_game: str, dst_game: str, pkg: str, bundle_names: list[str]) -> None:
    src_mdir, src_cdir = ym.package_dirs(src_game, pkg)
    dst_mdir, dst_cdir = ym.package_dirs(dst_game, pkg)
    os.makedirs(dst_mdir, exist_ok=True)
    os.makedirs(dst_cdir, exist_ok=True)
    for fn in os.listdir(src_mdir):
        fp = os.path.join(src_mdir, fn)
        if os.path.isfile(fp):
            shutil.copy2(fp, os.path.join(dst_mdir, fn))
    _, _, _, _, m = ym.load_package_manifest(src_game, pkg)
    for bn in bundle_names:
        b = m.bundle_by_name.get(bn)
        if not b:
            continue
        _, sdp, sip = ym.bundle_cache_paths(src_cdir, b.fhash)
        ddir, ddp, dip = ym.bundle_cache_paths(dst_cdir, b.fhash)
        if os.path.isfile(sdp):
            os.makedirs(ddir, exist_ok=True)
            shutil.copy2(sdp, ddp)
            if os.path.isfile(sip):
                shutil.copy2(sip, dip)


def _wav_peak(wav_bytes: bytes) -> int:
    # Skip 44-byte RIFF header or find data chunk
    pos = wav_bytes.find(b"data")
    if pos < 0 or pos + 8 > len(wav_bytes):
        return 0
    dlen = struct.unpack_from("<I", wav_bytes, pos + 4)[0]
    pcm = wav_bytes[pos + 8 : pos + 8 + dlen]
    peak = 0
    for i in range(0, len(pcm) - 1, 2):
        v = abs(struct.unpack_from("<h", pcm, i)[0])
        if v > peak:
            peak = v
    return peak


class TestSkillFxAndChongshengVoice(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not os.path.isdir(REAL_GAME):
            raise unittest.SkipTest("Real game directory not available for read-only sandbox construction")
        cls._tmp = tempfile.TemporaryDirectory(prefix="seerskin_sfx_test_")
        cls.sandbox = os.path.join(cls._tmp.name, "NewSeer_sandbox")
        cls.data_root = os.path.join(cls._tmp.name, "userdata")
        os.makedirs(os.path.join(cls.sandbox, "Seer_Data", "yoo"), exist_ok=True)
        os.makedirs(cls.data_root, exist_ok=True)
        # Create minimal dummy Seer.exe marker so normalize_game_root recognizes sandbox
        with open(os.path.join(cls.sandbox, "Seer.exe"), "wb") as f:
            f.write(b"MZ")

        # Populate read-only copies of required bundles into isolated sandbox (NEVER touches REAL_GAME!)
        _, _, _, _, cm = ym.load_package_manifest(REAL_GAME, "ConfigPackage")
        _copy_manifest_and_bundles(REAL_GAME, cls.sandbox, "ConfigPackage", [cm.bundles[0].name])
        _copy_manifest_and_bundles(
            REAL_GAME,
            cls.sandbox,
            "PetAnimPackage",
            ["ppets_2987", "ppets_3740", "ppets_4765", "pgame_videos_1400691", "pgame_videos_4853"],
        )
        _copy_manifest_and_bundles(
            REAL_GAME,
            cls.sandbox,
            "DefaultPackage",
            [
                "game_ui_battle",
                "game_scenes_map_2168",
                "game_audios_cv_petspeaker",
                "skilltimeline_effects_1400871",
            ],
        )
        # Disable live process check inside isolated sandbox tests
        cls._orig_detect_proc = ge.detect_running_game_process
        ge.detect_running_game_process = lambda: None

        # Strip any pre-existing seerskin_* virtual entries from the sandbox copy (in case user has active mods in REAL_GAME)
        for pkg in ("PetAnimPackage", "DefaultPackage"):
            _, mp, hp, _, m = ym.load_package_manifest(cls.sandbox, pkg)
            stale_b = {b.name for b in m.bundles if b.name.startswith("seerskin_")}
            if stale_b:
                stale_ids = {b.index for b in m.bundles if b.name in stale_b}
                stale_a = {ap.lower() for ap, bid in m.assets if bid in stale_ids}
                clean_raw = ym.rebuild_manifest_bytes(
                    m,
                    remove_bundle_names=stale_b,
                    remove_asset_paths_lower=stale_a or None,
                )
                ge.atomic_write_bytes(mp, clean_raw)
                ge.atomic_write_bytes(hp, ym.compute_md5(clean_raw).encode("ascii"))

        # Snapshot clean baseline manifest hashes
        cls.orig_hashes = {}
        for pkg in ("PetAnimPackage", "DefaultPackage", "ConfigPackage"):
            _, mp, hp, _, _ = ym.load_package_manifest(cls.sandbox, pkg)
            cls.orig_hashes[pkg] = (_sha256_file(mp), _sha256_file(hp))

    @classmethod
    def tearDownClass(cls) -> None:
        ge.detect_running_game_process = cls._orig_detect_proc
        cls._tmp.cleanup()

    def test_1_swf_media_and_mf_decode_chongsheng_ziyi(self) -> None:
        self.assertTrue(CHONGSHENG_SWF.is_file(), f"Missing {CHONGSHENG_SWF}")
        info = sfx.inspect_swf_media(str(CHONGSHENG_SWF))
        act_sounds = info["action_sounds"]
        for act in ("appear", "attack", "sa", "cp"):
            self.assertIn(act, act_sounds, f"Missing action sound {act}")
        out_dir = os.path.join(self.data_root, "tmp_ziyi_wavs")
        wavs = sfx.extract_swf_action_wavs(str(CHONGSHENG_SWF), out_dir)
        self.assertEqual(set(wavs.keys()), {"appear", "attack", "sa", "cp"})
        for act, meta in wavs.items():
            wav_b = Path(meta["wav_path"]).read_bytes()
            pk = _wav_peak(wav_b)
            print(f"  [PASS1] chongsheng_ziyi {act}: {meta['sample_rate']}Hz {meta['channels']}ch {meta['duration']}s peak={pk}")
            self.assertGreater(pk, 2000, f"{act} audio decoded as silence!")

    def test_2_config_tables_roundtrip_and_pet_skills(self) -> None:
        # Verify PetFightSkinSkillReplace.bytes exact byte-for-byte roundtrip
        _, _, _, _, cm = ym.load_package_manifest(self.sandbox, "ConfigPackage")
        _, cc = ym.package_dirs(self.sandbox, "ConfigPackage")
        _, cd, _ = ym.bundle_cache_paths(cc, cm.bundles[0].fhash)
        with open(cd, "rb") as f:
            env = UnityPy.load(f.read())
        raw_script = None
        for o in env.objects:
            if o.type.name == "TextAsset" and getattr(o.read(), "m_Name", "") == "PetFightSkinSkillReplace":
                _, _, raw_script = sfx._extract_textasset_script(o.get_raw_data())
                break
        self.assertIsNotNone(raw_script)
        items = sfx.parse_skill_replace_bytes(raw_script)
        self.assertGreaterEqual(len(items), 6)
        rebuilt = sfx.serialize_skill_replace_bytes(items)
        self.assertEqual(rebuilt, raw_script, "PetFightSkinSkillReplace roundtrip mismatch!")

        # Verify pet skills lookup for 2987 (重生之翼), 3740 (怒涛·沧岚), 4765 (怒雷神裁·雷伊)
        sk2987 = sfx.list_pet_skills(self.sandbox, "2987")
        print(f"  [PASS2] #2987 {sk2987['pet_name']} fifth={sk2987['fifth_skill_ids']} skills={len(sk2987['skills'])}")
        self.assertTrue(sk2987["fifth_skill_ids"], "2987 should have fifth skill")
        sk4765 = sfx.list_pet_skills(self.sandbox, "4765")
        self.assertIn(37908, sk4765["fifth_skill_ids"])

    def test_3_video_audio_switch_action_rebind_and_video_ultimate(self) -> None:
        # 1. Battle video audio switch -> 2 (Direct)
        st0 = sfx.get_battle_video_audio_status(self.sandbox)
        sfx.set_battle_video_audio_enabled(self.sandbox, self.data_root, True, log=lambda *_: None)
        st1 = sfx.get_battle_video_audio_status(self.sandbox)
        self.assertTrue(st1["enabled"])
        self.assertTrue(all(m == 2 for m in st1["modes"]))

        # 2. Action rebind + multi-action random on #3740
        sk3740 = sfx.list_pet_skills(self.sandbox, "3740")
        sid = sk3740["fifth_skill_ids"][0]
        sfx.bind_pet_skill_action(self.sandbox, self.data_root, "3740", sid, "sa", extra_seqs=["attack"], log=lambda *_: None)
        sk3740_after = sfx.list_pet_skills(self.sandbox, "3740")
        names = {s["name"] for s in sk3740_after["sequences"]}
        self.assertIn(f"moves_{sid}", names)
        self.assertIn(f"moves_{sid}_1", names)

        # 3. Voiced MP4 video ultimate on #3740 using official sample MP4 bytes
        _, _, _, _, pm = ym.load_package_manifest(self.sandbox, "PetAnimPackage")
        _, pc = ym.package_dirs(self.sandbox, "PetAnimPackage")
        _, vdp, _ = ym.bundle_cache_paths(pc, pm.bundle_by_name["pgame_videos_1400691"].fhash)
        with open(vdp, "rb") as f:
            env_v = UnityPy.load(f.read())
        sample_mp4 = next(
            bytes(f.bytes) if hasattr(f, "bytes") else bytes(f.save())
            for k, f in env_v.file.files.items()
            if k.endswith(".resource")
        )
        tmp_mp4 = os.path.join(self.data_root, "test_ult.mp4")
        Path(tmp_mp4).write_bytes(sample_mp4)
        vres = sfx.install_pet_skill_video(
            self.sandbox, self.data_root, "3740", sid, tmp_mp4, source_seq="sa", trigger_frame=0, log=lambda *_: None
        )
        # Verify manifest registered virtual video bundle & ppets_3740 carries event_video_s<sid>
        _, _, _, _, pm2 = ym.load_package_manifest(self.sandbox, "PetAnimPackage")
        self.assertIsNotNone(pm2.find_asset(vres["video_asset"]))
        sk3740_v = sfx.list_pet_skills(self.sandbox, "3740")
        mv_seq = next(s for s in sk3740_v["sequences"] if s["name"] == f"moves_{sid}")
        self.assertIn((0, f"event_video_s{sid}"), mv_seq["labels"])
        print(f"  [PASS3] #3740 video ultimate verified -> {vres['video_asset']} + event_video_s{sid}")

        # Clean restore of step 3 before step 4
        sfx.restore_skill_fx_entry(self.sandbox, self.data_root, entry_id=None, log=lambda *_: None)
        self.assertEqual(sfx.get_battle_video_audio_status(self.sandbox)["enabled"], st0["enabled"])

    def test_4_chongsheng_ziyi_compile_import_voice_and_full_restore(self) -> None:
        ffdec = swfc.find_ffdec_cli("", data_root=str(ROOT / "userdata"))
        if not ffdec:
            # Also try common local path
            for cand in (r"G:\Seer\FFDec\ffdec-cli.exe", r"G:\Seer\FFDec\ffdec.bat"):
                if os.path.isfile(cand):
                    ffdec = cand
                    break
        self.assertTrue(ffdec, "FFDec CLI not found for chongsheng_ziyi compile test")

        # 1. Compile chongsheng_ziyi.swf -> .bundle with automatic voice extraction & appear AudioSource injection!
        comp = swfvc.compile_swf_vector_parts_to_bundle(
            swf_path=str(CHONGSHENG_SWF),
            game_root=self.sandbox,
            data_root=self.data_root,
            ffdec_cli=ffdec,
            output_name="chongsheng_ziyi_voice_test",
            zoom=1.0,
            tex_format="rgba32",
            export_head=True,
            export_sounds=True,
            log=lambda msg: print("   ", msg),
        )
        self.assertTrue(comp.get("has_embedded_appear_voice"), "Compiled chongsheng_ziyi bundle missing appear voice!")
        self.assertEqual(set((comp.get("embedded_voices") or {}).keys()), {"appear", "attack", "sa", "cp"})
        bpath = comp["out_bundle_path"]

        # Verify AudioSource + AudioClip inside compiled .bundle directly
        with open(bpath, "rb") as f:
            env_b = UnityPy.load(f.read())
        as_objs = [o for o in env_b.objects if o.type.name == "AudioSource"]
        ac_objs = [o for o in env_b.objects if o.type.name == "AudioClip"]
        self.assertEqual(len(as_objs), 1)
        self.assertEqual(len(ac_objs), 1)
        # Verify appear AudioSource uses Battle-Only 3D Spatial Gate (silent in bag/skin UI previews, full volume in battle)
        as_tr = as_objs[0].read_typetree()
        self.assertEqual(as_tr["rolloffMode"], 2)
        self.assertAlmostEqual(as_tr["MaxDistance"], 40.0, places=2)
        self.assertAlmostEqual(as_tr["DopplerLevel"], 0.0, places=3)
        self.assertAlmostEqual(as_tr["panLevelCustomCurve"]["m_Curve"][0]["value"], 1.0, places=3)
        self.assertAlmostEqual(as_tr["spreadCustomCurve"]["m_Curve"][0]["value"], 0.5, places=3)
        rc = as_tr["rolloffCustomCurve"]["m_Curve"]
        self.assertEqual(len(rc), 4)
        self.assertAlmostEqual(rc[1]["value"], 1.0, places=3)
        self.assertAlmostEqual(rc[2]["value"], 0.0, places=3)
        ac_samples = ac_objs[0].read().samples
        self.assertTrue(ac_samples)
        appear_peak = _wav_peak(next(iter(ac_samples.values())))
        self.assertGreater(appear_peak, 2000)
        print(f"  [PASS4a] Compiled chongsheng_ziyi.bundle has Battle-Only 3D Gated appear AudioSource + AudioClip (peak={appear_peak})")

        # 2. Install onto #2987 (重生之翼) in sandbox with apply_embedded_skill_voice=True!
        engine = se.SkinEngine(data_root=self.data_root)
        ires = engine.install_custom_bundle(
            self.sandbox,
            "2987",
            bpath,
            source_label="重生子翼（含语音实测）",
            apply_embedded_skill_voice=True,
            log=lambda msg: print("   ", msg),
        )
        self.assertIsNotNone(ires.get("skill_voice"), "Skill voice was not auto-bound!")
        sv = ires["skill_voice"]["skill_voice"]

        # 3a. Verify PetAnimPackage/ppets_2987 after CAB- retarget still decodes appear AudioClip cleanly!
        _, _, _, _, pm = ym.load_package_manifest(self.sandbox, "PetAnimPackage")
        _, pc = ym.package_dirs(self.sandbox, "PetAnimPackage")
        _, dp2987, _ = ym.bundle_cache_paths(pc, pm.bundle_by_name["ppets_2987"].fhash)
        with open(dp2987, "rb") as f:
            env_live = UnityPy.load(f.read())
        live_ac = next(o for o in env_live.objects if o.type.name == "AudioClip")
        live_peak = _wav_peak(next(iter(live_ac.read().samples.values())))
        self.assertGreater(live_peak, 2000, "Retargeted ppets_2987 AudioClip lost audio after CAB rename!")

        # 3b. Verify DefaultPackage virtual .skill.prefab bundles cover ALL 3 categories (attack / sa / cp) with 2x speed_guard!
        self.assertEqual(sv.get("mode"), "multi_category")
        bound_actions = {x["action"] for x in sv.get("bound_skills", [])}
        self.assertEqual(bound_actions, {"attack", "sa", "cp"}, f"Expected all 3 skill voice categories, got {bound_actions}")
        _, _, _, _, dm = ym.load_package_manifest(self.sandbox, "DefaultPackage")
        _, dc = ym.package_dirs(self.sandbox, "DefaultPackage")
        for apath in sv["skill_assets"]:
            hit = dm.find_asset(apath)
            self.assertIsNotNone(hit, f"Virtual skill voice asset missing: {apath}")
        # Inspect one bundle for 2x speed_guard frames & audio peak
        hit0 = dm.find_asset(sv["skill_assets"][0])
        _, sdp, _ = ym.bundle_cache_paths(dc, hit0[1].fhash)
        with open(sdp, "rb") as f:
            env_sv = UnityPy.load(f.read())
        sv_ac = next(o for o in env_sv.objects if o.type.name == "AudioClip")
        sv_as = next(o for o in env_sv.objects if o.type.name == "AudioSource")
        sv_clip_frames = next(
            len(o.read_typetree()["Sequences"][0]["Frames"])
            for o in env_sv.objects
            if o.type.name == "MonoBehaviour" and "Sequences" in o.read_typetree()
        )
        sv_peak = _wav_peak(next(iter(sv_ac.read().samples.values())))
        self.assertGreater(sv_peak, 2000)
        self.assertGreater(sv_clip_frames, 70, f"Expected 2x speed_guard frames > 70, got {sv_clip_frames}")
        self.assertTrue(sv_as.read_typetree()["m_PlayOnAwake"])

        # 3c. Verify ConfigPackage moves.bytes has ordinary=1 for all bound exclusive skills (e.g. #19103, #19014, #24640)!
        _, _, _, _, cm = ym.load_package_manifest(self.sandbox, "ConfigPackage")
        _, cc = ym.package_dirs(self.sandbox, "ConfigPackage")
        _, cdp, _ = ym.bundle_cache_paths(cc, cm.bundles[0].fhash)
        with open(cdp, "rb") as f:
            env_c = UnityPy.load(f.read())
        moves_after = {}
        for o in env_c.objects:
            if o.type.name == "TextAsset" and getattr(o.read(), "m_Name", "") == "moves":
                _, _, tb = sfx._extract_textasset_script(o.get_raw_data())
                moves_after = sfx._parse_moves_bytes(tb)
                break
        for sid_chk in sv["skill_ids"]:
            self.assertEqual(moves_after[sid_chk]["ordinary"], 1, f"Move #{sid_chk} ordinary not patched to 1")
        print(
            f"  [PASS4b] #2987 installed: live appear peak={live_peak}, "
            f"bound {len(sv['skill_ids'])} exclusive skills across {sorted(bound_actions)}, frames={sv_clip_frames} (2x guard)"
        )

        # 4. Full restore & verify 100% byte-for-byte SHA-256 restoration across ALL 3 packages!
        engine.restore(self.sandbox, only_pid=None, try_official_cdn=False, log=lambda *_: None)
        for pkg, (orig_m_sha, orig_h_sha) in self.orig_hashes.items():
            _, mp, hp, _, _ = ym.load_package_manifest(self.sandbox, pkg)
            self.assertEqual(_sha256_file(mp), orig_m_sha, f"{pkg} manifest did not restore byte-for-byte!")
            self.assertEqual(_sha256_file(hp), orig_h_sha, f"{pkg} .hash did not restore byte-for-byte!")
        print("  [PASS4c] Full restore verified: PetAnimPackage / DefaultPackage / ConfigPackage 100% byte-exact SHA-256!")

    def test_5_silence_trim_fifth_override_and_audio_preview_api(self) -> None:
        import json
        import urllib.error
        import urllib.parse
        import urllib.request
        from web.server import StudioController, start_local_server

        # 1. Extract chongsheng_ziyi WAVs inside userdata/exports/swf_custom/ so audio_preview allowlist permits it
        swf_audio_dir = os.path.join(self.data_root, "exports", "swf_custom", "ziyi_preview_audio")
        wavs = sfx.extract_swf_action_wavs(str(CHONGSHENG_SWF), swf_audio_dir)
        atk_path = wavs["attack"]["wav_path"]
        sa_path = wavs["sa"]["wav_path"]
        cp_path = wavs["cp"]["wav_path"]
        app_path = wavs["appear"]["wav_path"]

        # Verify trim_pcm16_silence trims dead air while preserving full voice peak
        pcm_raw, sr, ch, dur_raw = sfx.decode_audio_to_pcm16(Path(atk_path).read_bytes(), ext_hint=".wav")
        pcm_trim, dur_trim = sfx.trim_pcm16_silence(pcm_raw, sr, ch)
        self.assertLess(dur_trim, dur_raw - 0.25, f"Expected >=0.25s silence trimmed, raw={dur_raw:.3f}s trim={dur_trim:.3f}s")
        self.assertGreater(dur_trim, 1.0)
        trim_wav = sfx.render_audio_preview_wav(atk_path)
        self.assertTrue(trim_wav.startswith(b"RIFF"))
        self.assertGreater(_wav_peak(trim_wav), 2000)
        print(f"  [PASS5a] trim_pcm16_silence: attack {dur_raw:.2f}s -> {dur_trim:.2f}s (saved {dur_raw - dur_trim:.2f}s)")

        # 2. Test HTTP audio_preview (allowlist + security block) & /api/skill_fx_install_multi_voice with fifth override
        ctrl = StudioController(data_root=self.data_root, game_root_override=self.sandbox)
        server, base_url = start_local_server(ctrl)
        base = base_url.rstrip("/")
        try:
            # 2a. Allowed path inside exports/swf_custom -> 200 audio/wav
            q_ok = urllib.parse.urlencode({"path": sa_path})
            with urllib.request.urlopen(f"{base}/api/skill_fx/audio_preview?{q_ok}", timeout=15) as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn("audio/wav", resp.headers.get("Content-Type", ""))
                body = resp.read()
                self.assertTrue(body.startswith(b"RIFF"))
                self.assertGreater(_wav_peak(body), 2000)

            # 2b. Disallowed arbitrary path outside swf_custom and not picked -> 404
            q_bad = urllib.parse.urlencode({"path": str(CHONGSHENG_SWF)})
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"{base}/api/skill_fx/audio_preview?{q_bad}", timeout=10)
            self.assertEqual(ctx.exception.code, 404)

            # 2c. POST /api/skill_fx_install_multi_voice with fifth_audio_path + 1.0x speed_guard + trim_silence
            payload = json.dumps({
                "pet_id": "2987",
                "appear_audio_path": app_path,
                "attack_audio_path": atk_path,
                "sa_audio_path": sa_path,
                "cp_audio_path": cp_path,
                "fifth_audio_path": sa_path,
                "speed_guard": 1.0,
                "trim_silence": True,
            }).encode("utf-8")
            req = urllib.request.Request(
                f"{base}/api/skill_fx_install_multi_voice",
                data=payload,
                headers={"Content-Type": "application/json", "X-Studio-Token": ctrl.token},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                self.assertEqual(resp.status, 200)
                obj = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(obj["ok"], obj)
                sv = obj["result"]["result"]["skill_voice"]
                self.assertTrue(sv.get("trim_silence"))
                bound = sv.get("bound_skills", [])
                fifth_hits = [b for b in bound if b.get("action") == "fifth"]
                atk_hits = [b for b in bound if b.get("action") == "attack"]
                self.assertTrue(fifth_hits, "Fifth skill override not applied!")
                self.assertTrue(atk_hits, "Remaining attack skills should still bind attack!")
                print(
                    f"  [PASS5b] HTTP audio_preview(200/404) + multi_voice(fifth override={len(fifth_hits)}, "
                    f"attack={len(atk_hits)}, speed_guard=1.0, trim=True) OK"
                )
        finally:
            server.shutdown()
            server.server_close()

        # 3. Restore and verify 100% byte-exact SHA-256 across all 3 packages
        sfx.restore_skill_fx_entry(self.sandbox, self.data_root, entry_id=None, log=lambda *_: None)
        for pkg, (orig_m_sha, orig_h_sha) in self.orig_hashes.items():
            _, mp, hp, _, _ = ym.load_package_manifest(self.sandbox, pkg)
            self.assertEqual(_sha256_file(mp), orig_m_sha, f"{pkg} manifest did not restore after test_5!")
            self.assertEqual(_sha256_file(hp), orig_h_sha, f"{pkg} .hash did not restore after test_5!")
        print("  [PASS5c] test_5 full byte-exact restore verified!")

    def test_6_signboard_seerplan_swf_video_and_skilltimeline_voice(self) -> None:
        from core import seerplan_videos as spv

        # 1. Verify official hidden petSpeaker/2.wav decode & Signboard custom voice roundtrip
        sb_list0 = sfx.list_signboard_voices(self.sandbox, self.data_root)
        self.assertGreaterEqual(sb_list0["total"], 200)
        wav2 = sfx.get_signboard_audio_wav(self.sandbox, "2")
        self.assertIsNotNone(wav2)
        self.assertGreater(_wav_peak(wav2), 2000, "Hidden official petSpeaker/2.wav should be real voice!")

        # Extract a sample WAV from chongsheng_ziyi to test signboard & SkillTimeline injection
        aud_dir = os.path.join(self.data_root, "tmp_test6_aud")
        wavs = sfx.extract_swf_action_wavs(str(CHONGSHENG_SWF), aud_dir)
        sample_wav = wavs["appear"]["wav_path"]

        sb_res = sfx.install_signboard_voice(
            self.sandbox,
            self.data_root,
            4853,
            "梅赫维特主界面看板语音实测！",
            audio_path=sample_wav,
            log=lambda *_: None,
        )
        custom_wav = sfx.get_signboard_audio_wav(self.sandbox, sb_res["voice_id"])
        self.assertIsNotNone(custom_wav)
        self.assertGreater(_wav_peak(custom_wav), 2000)
        print(f"  [PASS6a] Signboard voice verified (hidden 2.wav peak={_wav_peak(wav2)}, custom #4853 vid={sb_res['voice_id']})")

        # 2. Verify SeerPlan 99-video theater catalog & old-F video-SWF (4643.swf) -> voiced H.264/AAC MP4 extraction
        sp_info = spv.list_seerplan_videos(str(ROOT / "userdata"), game_root=self.sandbox)
        self.assertGreaterEqual(sp_info["total"], 99)
        self.assertGreaterEqual(sp_info["cached_count"], 99)
        swf_4643 = Path(r"G:\Seer\FFDec\swf\4643.swf")
        if swf_4643.is_file() and spv.find_ffmpeg_exe():
            ext_res = spv.extract_swf_video_to_mp4(str(swf_4643), self.data_root, log=lambda *_: None)
            self.assertTrue(os.path.isfile(ext_res["mp4_path"]))
            self.assertTrue(ext_res["has_audio"], "4643.swf extracted MP4 should merge author MP3 audio!")
            self.assertGreater(ext_res["duration"], 1.5)
            print(
                f"  [PASS6b] SeerPlan theater ({sp_info['cached_count']}/{sp_info['total']}) + "
                f"4643.swf -> voiced MP4 ({ext_res['width']}x{ext_res['height']}, {ext_res['duration']}s, has_audio=True)"
            )
        else:
            print(f"  [PASS6b] SeerPlan theater verified ({sp_info['cached_count']}/{sp_info['total']})")

        # 3. Verify Next-Gen SkillTimeline per-action voice injection on #1400871 attack.prefab
        st_targets = sfx.list_skilltimeline_voice_targets(self.sandbox)
        self.assertTrue(any(t["pet_id"] == "1400871" for t in st_targets))
        st_res = sfx.install_skilltimeline_action_voice(
            self.sandbox,
            self.data_root,
            "1400871",
            "attack",
            sample_wav,
            delay_sec=0.2,
            log=lambda *_: None,
        )
        self.assertGreater(st_res["duration"], 1.5)
        live = sfx.inspect_skill_fx_live_status(self.sandbox, self.data_root)
        self.assertEqual(live["inactive_count"], 0)
        self.assertGreaterEqual(live["active_count"], 2)
        print(f"  [PASS6c] SkillTimeline #1400871 attack voice injected ({st_res['duration']}s) + live_status={live['active_count']} active")

        # 4. Full restore & verify 100% byte-exact SHA-256 across all 3 packages!
        sfx.restore_skill_fx_entry(self.sandbox, self.data_root, entry_id=None, log=lambda *_: None)
        for pkg, (orig_m_sha, orig_h_sha) in self.orig_hashes.items():
            _, mp, hp, _, _ = ym.load_package_manifest(self.sandbox, pkg)
            self.assertEqual(_sha256_file(mp), orig_m_sha, f"{pkg} manifest did not restore after test_6!")
            self.assertEqual(_sha256_file(hp), orig_h_sha, f"{pkg} .hash did not restore after test_6!")
        print("  [PASS6d] test_6 full byte-exact SHA-256 restore verified across all 3 packages!")


if __name__ == "__main__":
    unittest.main(verbosity=2)
