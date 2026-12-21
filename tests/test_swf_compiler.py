"""End-to-end tests for Flash .swf -> UnityFS .bundle compiler and HTTP APIs."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image
from core import anim_preview as ap
from core import game_env as ge
from core import skin_engine as se
from core import swf_compiler as swfc
from core import swf_vector_compiler as svc
from tests.test_engine_sandbox import cleanup_extra_files, snapshot_tree
from web.server import StudioController, start_local_server

GAME_COPY = os.environ.get("SEER_GAME_COPY") or os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "game_copy")
)
SWF_3437 = r"g:\QQ_file\艾欧丽娅未和谐（台服）.swf"
SWF_CUSTOM = r"g:\QQ_file\重生子翼（加特效）.swf"


def http_req(url: str, method: str = "GET", data=None, headers=None):
    hdrs = dict(headers or {})
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    r = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def main() -> None:
    ffdec = swfc.find_ffdec_cli()
    assert ffdec and os.path.isfile(ffdec), f"FFDec CLI not found: {ffdec}"
    print(f"[INFO] Using FFDec: {ffdec}")

    # Test 1: inspect_swf (both Taiwan 3437 and custom player SWF)
    info1 = swfc.inspect_swf(SWF_3437, ffdec_cli=ffdec, parse_scripts=True)
    seq_map1 = {s["name"]: s for s in info1["sequences"]}
    assert {"standby", "attack", "sa", "cp", "hited"}.issubset(seq_map1.keys()), seq_map1.keys()
    assert seq_map1["standby"]["cid"] == 254, seq_map1["standby"]
    assert 124 in seq_map1["attack"]["hit_frames"], seq_map1["attack"]
    assert 44 in seq_map1["sa"]["hit_frames"], seq_map1["sa"]
    assert 25 in seq_map1["cp"]["hit_frames"], seq_map1["cp"]
    assert info1["sound_count"] == 0

    info2 = swfc.inspect_swf(SWF_CUSTOM, ffdec_cli=ffdec, parse_scripts=True)
    seq_map2 = {s["name"]: s for s in info2["sequences"]}
    assert {"standby", "attack", "sa", "cp", "hited", "appear"}.issubset(seq_map2.keys()), seq_map2.keys()
    assert seq_map2["standby"]["cid"] == 252
    assert seq_map2["appear"]["anchor_frame"] == -1
    assert 123 in seq_map2["attack"]["hit_frames"]
    assert 53 in seq_map2["sa"]["hit_frames"]
    assert 27 in seq_map2["cp"]["hit_frames"]
    assert 2 in seq_map2["appear"]["hit_frames"]
    assert info2["sound_count"] == 4
    print("[SWF PASS 1] inspect_swf + AS3 hit_frames & implicit standby/anchor verified on both SWFs")

    # Test 2: Fast end-to-end vector_parts compile on standby + attack + hited (DXT5 + head + sounds)
    base_snap = snapshot_tree(GAME_COPY)
    with tempfile.TemporaryDirectory(prefix="seerskin_swf_test_") as tmp_dir:
        data_root = os.path.join(tmp_dir, "userdata")
        progress_events = []
        res = swfc.compile_swf_to_bundle(
            swf_path=SWF_CUSTOM,
            game_root=GAME_COPY,
            data_root=data_root,
            ffdec_cli=ffdec,
            output_name="重生子翼_极速单测",
            compile_mode="vector_parts",
            zoom=1.5,
            tex_format="dxt5",
            export_head=True,
            export_sounds=True,
            selected_seqs=["standby", "attack", "hited"],
            progress_cb=lambda ev: progress_events.append(ev),
        )
        assert res["compile_mode"] == "vector_parts"
        assert res["pack_scale"] == 1.0, res["pack_scale"]
        assert res["tile_count"] >= 50 and res["max_quads_per_frame"] >= 20, res
        assert os.path.isfile(res["out_bundle_path"])
        assert os.path.isfile(res["head_path"])
        with Image.open(res["head_path"]) as him:
            assert him.size == (200, 200) and him.mode == "RGBA"
        assert len(res["audio_files"]) >= 4 and all(fn.endswith(".mp3") for fn in res["audio_files"]), res["audio_files"]
        assert any(ev.get("stage") == "export_shapes" for ev in progress_events)

        pdata = ap.extract_bundle_animation_data(res["out_bundle_path"], game_root=GAME_COPY)
        assert pdata["supported"] and pdata["kind"] == "FTRUNTIME"
        pseqs = {s["name"]: s for s in pdata["sequences"]}
        assert "standby" in pseqs and "attack" in pseqs and "hited" in pseqs
        assert pseqs["standby"]["has_end_label"] is True
        assert pseqs["attack"]["has_end_label"] is True
        assert 123 in pseqs["attack"]["hit_frames"]
        assert pseqs["hited"]["has_end_label"] is True
        # Verify multi-material blends (normal + add + filter tiles) exist in attack frames
        all_blends = {q[11] for fr in pseqs["attack"]["frames"] for q in fr}
        assert "normal" in all_blends and "add" in all_blends, all_blends

        png_atlas, sc = ap.render_bundle_atlas_png_bytes(res["out_bundle_path"], max_dim=1024)
        assert png_atlas.startswith(b"\x89PNG\r\n\x1a\n") and sc > 0
        print(
            f"[SWF PASS 2] Vector-Parts+DXT5 compile -> {res['bundle_filename']} ({res['size_bytes']} B, "
            f"atlas={res['atlas_size']} scale={res['pack_scale']}, tiles={res['tile_count']}, maxQ={res['max_quads_per_frame']}, {res['elapsed_sec']}s)"
        )

        # Test 3: HTTP APIs + isolated game_copy apply + byte-exact restore
        # (Sandbox game_copy is isolated; bypass live Seer.exe running guard for offline sandbox apply test)
        orig_detect_proc = ge.detect_running_game_process
        ge.detect_running_game_process = lambda: None
        ctrl = StudioController(data_root=data_root, game_root_override=GAME_COPY)
        server, base_url = start_local_server(ctrl)
        base = base_url.rstrip("/")
        hdr = {"X-Studio-Token": ctrl.token}
        try:
            st_js, _, b_js = http_req(base + "/static/swf_studio.js")
            assert st_js == 200 and b"window.swfStudio" in b_js

            st_e, _, b_e = http_req(base + "/api/swf_env", "POST", {}, hdr)
            obj_e = json.loads(b_e.decode("utf-8"))
            assert st_e == 200 and obj_e["ok"] and obj_e["result"]["ffdec_ok"] and obj_e["result"]["template_ok"]
            assert any(x["bundle_filename"] == "重生子翼_极速单测.bundle" for x in obj_e["result"]["bundles"])

            st_p, _, b_p = http_req(
                base + "/api/swf_preview_data",
                "POST",
                {"bundle_name": "重生子翼_极速单测.bundle"},
                hdr,
            )
            obj_p = json.loads(b_p.decode("utf-8"))
            assert st_p == 200 and obj_p["ok"] and obj_p["result"]["supported"]

            st_pa, _, b_pa = http_req(base + "/api/swf/bundle_atlas/%E9%87%8D%E7%94%9F%E5%AD%90%E7%BF%BC_%E6%9E%81%E9%80%9F%E5%8D%95%E6%B5%8B.bundle")
            assert st_pa == 200 and b_pa.startswith(b"\x89PNG\r\n\x1a\n")

            st_hd, _, b_hd = http_req(base + "/api/swf/head/%E9%87%8D%E7%94%9F%E5%AD%90%E7%BF%BC_%E6%9E%81%E9%80%9F%E5%8D%95%E6%B5%8B_head.png")
            assert st_hd == 200 and b_hd.startswith(b"\x89PNG\r\n\x1a\n")

            st_ap, _, b_ap = http_req(
                base + "/api/swf_apply_bundle",
                "POST",
                {"target_pid": "760", "bundle_name": "重生子翼_极速单测.bundle", "use_head": True},
                hdr,
            )
            obj_ap = json.loads(b_ap.decode("utf-8"))
            assert st_ap == 200 and obj_ap["ok"] and len(obj_ap["result"]["state"]["active_swaps"]) >= 1

            ctrl.engine._fetch_official_manifest = lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("OFFLINE_TEST"))
            st_r, _, b_r = http_req(base + "/api/restore_all", "POST", {}, hdr)
            obj_r = json.loads(b_r.decode("utf-8"))
            assert st_r == 200 and obj_r["ok"] and obj_r["result"]["state"]["active_swaps"] == []

            st_del, _, b_del = http_req(
                base + "/api/swf_delete",
                "POST",
                {"bundle_name": "重生子翼_极速单测.bundle"},
                hdr,
            )
            obj_del = json.loads(b_del.decode("utf-8"))
            assert st_del == 200 and obj_del["ok"] and obj_del["result"]["items"] == []
            print("[SWF PASS 3] HTTP APIs (env/preview/atlas/head/apply/restore/delete) verified")

            # Test 4: v1.5.0 Official Flash SWF pull + anonymous Timeline hit_frames + catalog metadata + single-pass align
            assert swfc.normalize_official_swf_pid("871", is_skin=True) == "1400871"
            assert swfc.normalize_official_swf_pid("#5357") == "5357"

            st_off, _, b_off = http_req(
                base + "/api/swf_fetch_official",
                "POST",
                {"pid": "5357", "is_skin": False, "preset": "remaster"},
                hdr,
            )
            obj_off = json.loads(b_off.decode("utf-8"))
            assert st_off == 200 and obj_off["ok"], b_off
            r_off = obj_off["result"]
            assert r_off["official_pid"] == "5357"
            assert r_off["hit_source"] == "as3", r_off
            assert r_off["bitmap_count"] == 0 and r_off["is_bitmap_heavy"] is False
            s_off = {s["name"]: s for s in r_off["sequences"]}
            assert s_off["attack"]["hit_frames"] == [204], s_off["attack"]
            assert s_off["sa"]["hit_frames"] == [107], s_off["sa"]
            assert s_off["cp"]["hit_frames"] == [39], s_off["cp"]

            read_only_newseer = r"G:\SeerLauncher\Games\NewSeer"
            if ge.is_valid_game_root(read_only_newseer):
                ro_eng = se.SkinEngine(data_root=data_root)
                it_5026 = ro_eng.get_catalog_item(read_only_newseer, "5026")
                it_5005 = ro_eng.get_catalog_item(read_only_newseer, "5005")
                it_5357 = ro_eng.get_catalog_item(read_only_newseer, "5357")
                if it_5026:
                    assert it_5026["migrated_to"] == "15026", it_5026
                if it_5005:
                    assert it_5005["can_flash_revive"] is True, it_5005
                if it_5357:
                    assert it_5357["can_flash_remaster"] is True and it_5357["remaster_recommended"] is True, it_5357

                off_b = svc._measure_official_standby_bounds(read_only_newseer, "5357")
                assert off_b is not None, "Expected cached official ppets_5357 in NewSeer for align verification"
                aligned_res = swfc.compile_swf_to_bundle(
                    swf_path=r_off["swf_path"],
                    game_root=read_only_newseer,
                    data_root=data_root,
                    ffdec_cli=ffdec,
                    output_name="v150_5357_单测对齐",
                    compile_mode="vector_parts",
                    zoom=1.5,
                    tex_format="dxt5",
                    export_head=False,
                    widescreen_curtain=True,
                    align_official_pid="5357",
                    source_pid="5357",
                )
                assert aligned_res["aligned_official_pid"] == "5357"
                assert aligned_res["source_pid"] == "5357"
                adata = ap.extract_bundle_animation_data(aligned_res["out_bundle_path"], game_root=read_only_newseer)
                aseqs = {s["name"]: s for s in adata["sequences"]}
                assert aseqs["attack"]["hit_frames"] == [204], aseqs["attack"]
                assert aseqs["sa"]["hit_frames"] == [107], aseqs["sa"]
                assert aseqs["cp"]["hit_frames"] == [39], aseqs["cp"]
                # Verify single-pass standby bounds match official ppets_5357 within < 0.05
                q0s = [q for q in aseqs["standby"]["frames"][0] if q[11] not in ("mask_incr", "mask_decr")]
                xs = [v for q in q0s for v in (q[0], q[2], q[4], q[2] + q[4] - q[0])]
                ys = [v for q in q0s for v in (q[1], q[3], q[5], q[3] + q[5] - q[1])]
                rmx0, rmy0, rmx1, rmy1 = min(xs), min(ys), max(xs), max(ys)
                for rv, ov in zip((rmx0, rmy0, rmx1, rmy1), off_b):
                    assert abs(rv - ov) < 0.05, f"bounds mismatch: rem={(rmx0, rmy0, rmx1, rmy1)} vs off={off_b}"
                # Verify widescreen curtain width on sa[107]
                sa_curtain = aseqs["sa"]["frames"][107][0]
                c_w = max(sa_curtain[0], sa_curtain[2], sa_curtain[4]) - min(sa_curtain[0], sa_curtain[2], sa_curtain[4])
                assert c_w > 18.0, f"expected widescreen curtain width > 18.0, got {c_w}"

            print("[SWF PASS 4] Official SWF fetch + anonymous hits + catalog flags + single-pass align verified")

            # Test 5: Community SWF catalog/preview/download/delete API + Chinese '出场' -> appear alias
            tianqi_swf = os.path.abspath(
                os.path.join(os.path.dirname(swfc.__file__), "..", "community_swf", "files", "tianqi_dijun.swf")
            )
            assert os.path.isfile(tianqi_swf), f"Missing community SWF asset: {tianqi_swf}"
            tq_info = swfc.inspect_swf(tianqi_swf, ffdec_cli=ffdec, parse_scripts=False)
            tq_seqs = {s["name"]: s for s in tq_info["sequences"]}
            assert "appear" in tq_seqs and tq_seqs["appear"]["frame_count"] == 30, tq_seqs

            st_cl, _, raw_cl = http_req(f"{base}/api/community_swf_list", method="POST", data={"refresh_remote": False}, headers=hdr)
            cl_j = json.loads(raw_cl.decode("utf-8"))
            assert st_cl == 200 and cl_j["ok"], cl_j
            cl_res = cl_j["result"]
            assert len(cl_res["items"]) == 23, len(cl_res["items"])
            assert all((it.get("sha256") or "").strip() for it in cl_res["items"])
            assert cl_res["counts"]["all"] == 23, cl_res["counts"]
            by_id = {it["id"]: it for it in cl_res["items"]}
            assert by_id["hunyuan_ronghe"]["group_id"] == "hunyuan_huangshen"
            assert by_id["hunyuan_ronghe"]["target_pid"] == "3788"
            assert by_id["hunyuan_ronghe"]["group_title"] == "混圆天尊（荒神双形态）"
            assert by_id["hunyuan_fuxing"]["group_id"] == "hunyuan_huangshen"
            assert by_id["hunyuan_fuxing"]["target_pid"] == "290003788"
            assert by_id["hunyuan_fuxing"]["group_title"] == "混圆天尊（荒神双形态）"
            assert all("套装" not in (it.get("title", "") + it.get("group_title", "")) for it in cl_res["items"])
            credited_ids = {
                "chongsheng_ziyi", "hunyuan_ronghe", "hunyuan_fuxing", "shengdian_zhuzai",
                "tianqi_dijun", "leike_yiya", "rexue_gaiya", "kaxiuluo", "bulaike0",
                "bulaike2", "jiasiting", "dien", "yuansu", "puni_yuansu", "longwang_hamo",
            }
            assert all(by_id[cid].get("author") == "B站UP主 索子黄金葱" for cid in credited_ids)

            st_pv, _, pv_bytes = http_req(f"{base}/api/community_swf/preview/aolia_tw")
            assert st_pv == 200 and pv_bytes.startswith(b"\xff\xd8\xff"), (st_pv, pv_bytes[:8])

            st_dl, _, raw_dl = http_req(f"{base}/api/community_swf_download", method="POST", data={"id": "xiaohamo"}, headers=hdr)
            dl_j = json.loads(raw_dl.decode("utf-8"))
            assert st_dl == 200 and dl_j["ok"], dl_j
            dl_res = dl_j["result"]
            assert os.path.isfile(dl_res["swf_path"])
            assert dl_res["source"] in ("local_repo", "github_raw", "jsdelivr_cdn", "fastly_jsdelivr", "gh_proxy")
            assert len(dl_res["inspect"]["sequences"]) >= 1

            st_del, _, raw_del = http_req(f"{base}/api/community_swf_delete_cache", method="POST", data={"id": "xiaohamo"}, headers=hdr)
            del_j = json.loads(raw_del.decode("utf-8"))
            assert st_del == 200 and del_j["ok"] and del_j["result"]["removed"] is True, del_j
            assert not os.path.exists(dl_res["swf_path"])
            print("[SWF PASS 5] Community SWF catalog (23), preview JPEG, local/cloud download + delete cache & appear alias verified")
        finally:
            ge.detect_running_game_process = orig_detect_proc
            server.shutdown()
            server.server_close()

    cleanup_extra_files(GAME_COPY, set(base_snap.keys()))
    after_snap = snapshot_tree(GAME_COPY)
    mismatches = [k for k, v in base_snap.items() if after_snap.get(k) != v]
    assert not mismatches, f"Mismatches: {mismatches}"
    print("\nALL 5 SWF COMPILER INTEGRATION TESTS PASSED! (0/41 game_copy mismatches)")


if __name__ == "__main__":
    main()
