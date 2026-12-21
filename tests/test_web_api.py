"""End-to-end HTTP API integration test against isolated game_copy."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import game_env as ge
from tests.test_engine_sandbox import cleanup_extra_files, snapshot_tree
from web.server import StudioController, start_local_server

GAME_COPY = os.environ.get("SEER_GAME_COPY") or os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "game_copy")
)


def http_req(url: str, method: str = "GET", data=None, headers=None):
    hdrs = dict(headers or {})
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    r = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(r, timeout=20) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def main() -> None:
    base_snap = snapshot_tree(GAME_COPY)
    with tempfile.TemporaryDirectory(prefix="seerskin_web_") as tmp_dir:
        ctrl = StudioController(
            data_root=os.path.join(tmp_dir, "userdata"),
            game_root_override=GAME_COPY,
        )
        server, base_url = start_local_server(ctrl)
        base = base_url.rstrip("/")
        orig_detect_proc = ge.detect_running_game_process
        ge.detect_running_game_process = lambda: None
        try:
            # 1. GET /
            st, _, body = http_req(base + "/")
            html = body.decode("utf-8")
            assert st == 200 and ctrl.token in html and "SeerSkin Studio" in html
            print(f"[WEB PASS 1] GET / -> 200 ({len(body)} B), session token injected")

            # 2. Token guard
            st_no, _, _ = http_req(base + "/api/state", "POST", {})
            assert st_no == 403
            print("[WEB PASS 2] POST /api/state without token -> 403 Forbidden")

            hdr = {"X-Studio-Token": ctrl.token}

            # 3. GET /api/head/3311
            st_h, hdr_h, body_h = http_req(base + "/api/head/3311")
            assert st_h == 200 and body_h.startswith(b"\x89PNG\r\n\x1a\n")
            print(f"[WEB PASS 3] GET /api/head/3311 -> 200 PNG ({len(body_h)} B)")

            # 4. POST /api/state & /api/catalog
            st_s, _, b_s = http_req(base + "/api/state", "POST", {}, hdr)
            obj_s = json.loads(b_s.decode("utf-8"))
            assert st_s == 200 and obj_s["ok"] and obj_s["result"]["catalog_count"] >= 6571

            st_c, _, b_c = http_req(base + "/api/catalog", "POST", {"query": "帝皇", "filter": "all"}, hdr)
            obj_c = json.loads(b_c.decode("utf-8"))
            ids = [x["id"] for x in obj_c["result"]["items"]]
            assert "4950" in ids and "1400871" in ids
            print(f"[WEB PASS 4] /api/state & /api/catalog('帝皇') -> {len(ids)} hits (4950, 1400871 found)")

            # 5. POST /api/swap (3311 <- 2607) + /api/inspect_pet + /api/export_textures
            st_sw, _, b_sw = http_req(base + "/api/swap", "POST", {"target_pid": "3311", "skin_pid": "2607"}, hdr)
            obj_sw = json.loads(b_sw.decode("utf-8"))
            assert st_sw == 200 and obj_sw["ok"] and len(obj_sw["result"]["state"]["active_swaps"]) == 1

            st_in, _, b_in = http_req(base + "/api/inspect_pet", "POST", {"pid": "760"}, hdr)
            obj_in = json.loads(b_in.decode("utf-8"))
            assert st_in == 200 and obj_in["ok"] and obj_in["result"]["kind"] == "FTRUNTIME"

            st_ex, _, b_ex = http_req(base + "/api/export_textures", "POST", {"pid": "760"}, hdr)
            obj_ex = json.loads(b_ex.decode("utf-8"))
            assert st_ex == 200 and obj_ex["ok"] and len(obj_ex["result"]["textures"]) >= 1
            print("[WEB PASS 5] /api/swap + /api/inspect_pet + /api/export_textures all OK")

            # 6. POST /api/restore_all (force offline in test via direct engine monkey-patch)
            ctrl.engine._fetch_official_manifest = lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("OFFLINE_TEST"))
            st_r, _, b_r = http_req(base + "/api/restore_all", "POST", {}, hdr)
            obj_r = json.loads(b_r.decode("utf-8"))
            assert st_r == 200 and obj_r["ok"] and obj_r["result"]["state"]["active_swaps"] == []

            after_snap = snapshot_tree(GAME_COPY)
            mismatches = [k for k, v in base_snap.items() if after_snap.get(k) != v]
            assert not mismatches, f"Mismatches: {mismatches}"
            print("[WEB PASS 6] /api/restore_all -> 100% byte-exact baseline restore verified")
        finally:
            ge.detect_running_game_process = orig_detect_proc
            server.shutdown()
            server.server_close()

    cleanup_extra_files(GAME_COPY, set(base_snap.keys()))
    assert snapshot_tree(GAME_COPY) == base_snap
    print("\nALL 6 WEB API INTEGRATION TESTS PASSED!")


if __name__ == "__main__":
    main()
