"""End-to-end test for exact UV/Spine atlas part splitting & lossless reassembly."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image, ImageDraw
import UnityPy

from core import atlas_parts as ap
from core import game_env as ge
from core import yoo_manifest as ym
from tests.test_engine_sandbox import cleanup_extra_files, snapshot_tree
from web.server import StudioController, start_local_server

GAME_COPY = os.environ.get("SEER_GAME_COPY") or os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "game_copy")
)


def main() -> None:
    # 1. Read-only split of real #4147 into Studio userdata/exports/pet_4147_parts (zero writes to game)
    real_root = ge.detect_game_root()
    meta4147 = ap.split_pet_atlas_parts(real_root, ge.app_data_root(), "4147")
    body_parts = [p for p in meta4147["parts"] if p["group"] == "body"]
    fx_parts = [p for p in meta4147["parts"] if p["group"] != "body"]
    head_part = next(
        p
        for p in body_parts
        if p["rect"][0] <= 3980 <= p["rect"][2] and p["rect"][1] <= 2040 <= p["rect"][3]
    )
    print(
        f"[PASS 1] #4147 split: method={meta4147['method']}, total={len(meta4147['parts'])}, "
        f"body={len(body_parts)}, fx={len(fx_parts)}"
    )
    print(f"         HEAD isolated cleanly: {head_part['filename']} rect={head_part['rect']}")

    # 2. Full HTTP E2E on isolated game_copy #760: split -> edit 1 part -> apply_parts -> pixel verify -> restore
    # Bypass game-running guard ONLY for isolated game_copy sandbox test
    orig_detect = ge.detect_running_game_process
    ge.detect_running_game_process = lambda: None
    base_snap = snapshot_tree(GAME_COPY)
    with tempfile.TemporaryDirectory(prefix="parts_e2e_") as td:
        ctrl = StudioController(data_root=td, game_root_override=GAME_COPY)
        srv, base_url = start_local_server(ctrl)
        base = base_url.rstrip("/")
        hdr = {"Content-Type": "application/json", "X-Studio-Token": ctrl.token}

        def post(m: str, body: dict):
            req = urllib.request.Request(
                base + "/api/" + m,
                data=json.dumps(body).encode("utf-8"),
                headers=hdr,
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                obj = json.loads(resp.read().decode("utf-8"))
                assert obj["ok"], f"{m} failed: {obj}"
                return obj["result"]

        try:
            m760 = post("split_parts", {"pid": "760"})
            assert len(m760["parts"]) >= 1
            p0 = m760["parts"][0]

            with urllib.request.urlopen(base + "/api/part_img/760/" + p0["filename"], timeout=5) as resp:
                assert resp.status == 200 and resp.read().startswith(b"\x89PNG\r\n\x1a\n")

            # Edit 1 single part on disk
            with Image.open(p0["file"]) as im:
                im2 = im.convert("RGBA")
                ImageDraw.Draw(im2).rectangle([0, 0, 12, 12], fill=(0, 255, 64, 255))
                im2.save(p0["file"], format="PNG")

            ref = post("refresh_parts", {"pid": "760"})
            mods = [p for p in ref["parts"] if p["modified"]]
            assert len(mods) == 1 and mods[0]["filename"] == p0["filename"]

            res = post("apply_parts", {"pid": "760"})
            assert res["result"]["changed_parts"] == [p0["filename"]]

            # Verify exact pixel in repacked game_copy bundle
            _, _, _, _, pm = ym.load_package_manifest(GAME_COPY, "PetAnimPackage")
            _, pcdir = ym.package_dirs(GAME_COPY, "PetAnimPackage")
            _, b760 = pm.find_asset("Assets/Pets/760.prefab")
            _, dp760, _ = ym.bundle_cache_paths(pcdir, b760.fhash)
            env = UnityPy.load(dp760)
            tex = next(o.read() for o in env.objects if o.type.name == "Texture2D")
            ax, ay = p0["rect"][0] + 4, p0["rect"][1] + 4
            got_px = tex.image.convert("RGBA").getpixel((ax, ay))
            assert got_px == (0, 255, 64, 255), f"Pixel mismatch: {got_px}"
            print(f"[PASS 2] #760 edit {p0['filename']} -> reassembled & verified pixel at ({ax},{ay})={got_px}")

            # Offline byte-exact restore
            ctrl.engine._fetch_official_manifest = lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("OFFLINE"))
            post("restore_all", {})
            after = snapshot_tree(GAME_COPY)
            mismatches = [k for k, v in base_snap.items() if after.get(k) != v]
            assert not mismatches, f"Baseline mismatches: {mismatches}"
            print("[PASS 3] Offline restore_all -> 0 baseline mismatches (100% byte-exact!)")
        finally:
            srv.shutdown()
            srv.server_close()

    cleanup_extra_files(GAME_COPY, set(base_snap.keys()))
    assert snapshot_tree(GAME_COPY) == base_snap
    print("\nALL PARTS SPLITTER & REASSEMBLY TESTS PASSED!")


if __name__ == "__main__":
    main()
