import hashlib
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import UnityPy
from core import config_tables as ct
from core import head_service as hs
from core import skin_engine as se
from core import yoo_manifest as ym

REAL_GAME = r"G:\SeerLauncher\Games\NewSeer"


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for ch in iter(lambda: f.read(1 << 16), b""):
            h.update(ch)
    return h.hexdigest()


def _copy_pkg_bundle(src_root: str, dst_root: str, pkg: str, bundle_name: str) -> None:
    _, _, _, _, m = ym.load_package_manifest(src_root, pkg)
    _, src_c = ym.package_dirs(src_root, pkg)
    _, dst_c = ym.package_dirs(dst_root, pkg)
    b = m.bundle_by_name.get(bundle_name)
    if not b:
        return
    sd, sdp, sip = ym.bundle_cache_paths(src_c, b.fhash)
    dd, ddp, dip = ym.bundle_cache_paths(dst_c, b.fhash)
    if os.path.isfile(sdp):
        os.makedirs(dd, exist_ok=True)
        shutil.copy2(sdp, ddp)
        if os.path.isfile(sip):
            shutil.copy2(sip, dip)


def _build_mini_sandbox(src_root: str, dst_root: str) -> None:
    """Create an isolated tiny sandbox with manifests + 4950/1400871/2900871 bundles (strictly read-only on REAL_GAME)."""
    for pkg in (se.PET_PKG, se.HEAD_PKG, se.CONFIG_PKG):
        src_mdir, _ = ym.package_dirs(src_root, pkg)
        rel_mdir = os.path.relpath(src_mdir, src_root)
        dst_mdir = os.path.join(dst_root, rel_mdir)
        os.makedirs(dst_mdir, exist_ok=True)
        for fn in os.listdir(src_mdir):
            fp = os.path.join(src_mdir, fn)
            if os.path.isfile(fp):
                shutil.copy2(fp, os.path.join(dst_mdir, fn))

    # Copy ConfigPackage monsters bundle
    _, _, _, _, cm = ym.load_package_manifest(src_root, se.CONFIG_PKG)
    m_hit = cm.find_asset(se.CONFIG_MONSTERS_ASSET)
    assert m_hit is not None
    _copy_pkg_bundle(src_root, dst_root, se.CONFIG_PKG, m_hit[1].name)

    # Copy PetAnimPackage 4950, 290004950, 1400871, 2900871
    for bn in ("ppets_4950", "ppets_290004950", "pskilltimeline_spines_1400871", "pskilltimeline_spines_2900871"):
        _copy_pkg_bundle(src_root, dst_root, se.PET_PKG, bn)

    # Copy DefaultPackage heads (4950, 290004950, 1400871, 2900871) & skilltimeline_effects_1400871
    _, _, _, _, dm = ym.load_package_manifest(src_root, se.HEAD_PKG)
    for pid in ("4950", "290004950", "1400871", "2900871"):
        hh = dm.find_asset(hs.HEAD_ASSET_FMT % pid)
        if hh:
            _copy_pkg_bundle(src_root, dst_root, se.HEAD_PKG, hh[1].name)
    _copy_pkg_bundle(src_root, dst_root, se.HEAD_PKG, "skilltimeline_effects_1400871")


@unittest.skipUnless(os.path.isdir(REAL_GAME), "Real game directory not available")
class TestIssue1SpineDualForm(unittest.TestCase):
    def test_catalog_and_dualform_spine_swap_and_byte_exact_restore(self):
        with tempfile.TemporaryDirectory(prefix="seer_issue1_") as td:
            sandbox = os.path.join(td, "game")
            data_root = os.path.join(td, "userdata")
            os.makedirs(data_root, exist_ok=True)
            _build_mini_sandbox(REAL_GAME, sandbox)

            eng = se.SkinEngine(data_root)

            # 1) Catalog must list BOTH 1400871 and 2900871 as cached SkillTimeline Spine models
            cat = eng.get_monster_catalog(sandbox)
            by_id = {x["id"]: x for x in cat}
            self.assertIn("1400871", by_id)
            self.assertIn("2900871", by_id)
            self.assertTrue(by_id["1400871"]["has_model"])
            self.assertEqual(by_id["1400871"]["model_kind"], "skilltimeline")
            self.assertGreater(by_id["1400871"]["bundle_fsize"], 0)
            self.assertTrue(by_id["2900871"]["has_model"])
            self.assertEqual(by_id["2900871"]["model_kind"], "skilltimeline")
            self.assertEqual(by_id["2900871"]["base_form_id"], "1400871")
            self.assertIn("变形后", by_id["2900871"]["name"])
            self.assertGreater(by_id["2900871"]["bundle_fsize"], 0)

            # 2) Pre-validation: missing transform skin must fail cleanly with 0 mutations
            _, cfg_mp, cfg_hp, _, _ = ym.load_package_manifest(sandbox, se.CONFIG_PKG)
            _, head_mp, head_hp, _, _ = ym.load_package_manifest(sandbox, se.HEAD_PKG)
            pre_fail_cfg = _sha256(cfg_mp)
            pre_fail_head = _sha256(head_mp)
            with self.assertRaises(se.SkinEngineError):
                eng.swap_batch(
                    sandbox,
                    [("4950", "1400871", "4950"), ("290004950", "99999999", "290004950")],
                    sync_head=True,
                )
            self.assertEqual(_sha256(cfg_mp), pre_fail_cfg)
            self.assertEqual(_sha256(head_mp), pre_fail_head)

            # 3) Dual-form Spine swap via standard swap_batch: 4950 <- 1400871 & 290004950 <- 2900871
            res = eng.swap_batch(
                sandbox,
                [("4950", "1400871", "4950"), ("290004950", "2900871", "290004950")],
                sync_head=True,
            )
            self.assertEqual(res["count"], 2)
            self.assertEqual(res["items"][0]["mode"], "skilltimeline_special_call")

            # Verify ConfigPackage monsters.bytes has 4950 -> real_id=1400871, transform=2900871
            _, _, _, _, cm2 = ym.load_package_manifest(sandbox, se.CONFIG_PKG)
            _, cc2 = ym.package_dirs(sandbox, se.CONFIG_PKG)
            _, cdp2, _ = ym.bundle_cache_paths(cc2, cm2.find_asset(se.CONFIG_MONSTERS_ASSET)[1].fhash)
            with open(cdp2, "rb") as f:
                u2 = UnityPy.load(f.read())
            ta2 = next(o for o in u2.objects if o.type.name == "TextAsset" and o.read().m_Name == "monsters")
            ents2, _, _ = ct.parse_monsters_textasset_raw(ta2.get_raw_data())
            self.assertEqual(ents2[4950].real_id, 1400871)
            self.assertEqual(ents2[4950].transform, 2900871)

            # Verify DefaultPackage has SkillTimeline/Effects/4950/* aliases
            _, _, _, _, dm2 = ym.load_package_manifest(sandbox, se.HEAD_PKG)
            eff_4950 = [r.asset_path for r in dm2.asset_records if r.asset_path.startswith("Assets/SkillTimeline/Effects/4950/")]
            self.assertGreaterEqual(len(eff_4950), 5, f"Expected 5 Effects aliases, got {eff_4950}")

            # 4) First restore establishes clean official baseline, then re-swap + restore MUST be 100% byte-exact!
            eng.restore(sandbox)
            self.assertEqual(len(eng.load_active_swaps()), 0)
            clean_hashes = {
                "cfg_mp": _sha256(cfg_mp),
                "cfg_hp": _sha256(cfg_hp),
                "head_mp": _sha256(head_mp),
                "head_hp": _sha256(head_hp),
            }
            eng.swap_batch(
                sandbox,
                [("4950", "1400871", "4950"), ("290004950", "2900871", "290004950")],
                sync_head=True,
            )
            self.assertNotEqual(_sha256(cfg_mp), clean_hashes["cfg_mp"])
            eng.restore(sandbox)
            self.assertEqual(_sha256(cfg_mp), clean_hashes["cfg_mp"])
            self.assertEqual(_sha256(cfg_hp), clean_hashes["cfg_hp"])
            self.assertEqual(_sha256(head_mp), clean_hashes["head_mp"])
            self.assertEqual(_sha256(head_hp), clean_hashes["head_hp"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
