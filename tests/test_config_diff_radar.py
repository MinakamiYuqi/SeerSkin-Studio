"""Unit tests for ConfigPackage Deep Diff Engine (周更透视镜 2.0)."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core import config_diff_tables as cdt
from core import yoo_manifest as ym

REAL_GAME = r"G:\SeerLauncher\Games\NewSeer"
COPY_GAME = r"G:\Gemini\换肤软件\game_copy"


class ConfigDiffRadarTests(unittest.TestCase):
    def test_1_parse_real_config_bundle_exact(self):
        if not os.path.isdir(REAL_GAME):
            self.skipTest("NewSeer not present")
        ver, _, _, _, pm = ym.load_package_manifest(REAL_GAME, cdt.CFG_PKG)
        _, cdir = ym.package_dirs(REAL_GAME, cdt.CFG_PKG)
        b = pm.bundle_by_name.get(cdt.CFG_BUNDLE) or pm.bundles[0]
        _, dp, _ = ym.bundle_cache_paths(cdir, b.fhash)
        with open(dp, "rb") as f:
            snap = cdt.parse_config_bundle_bytes(f.read(), ver=ver)
        c = snap["counts"]
        self.assertGreaterEqual(c["skill_effects"], 2400)
        self.assertGreaterEqual(c["moves"], 27000)
        self.assertGreaterEqual(c["sign_icons"], 230)
        self.assertGreaterEqual(c["effect_des"], 600)
        self.assertGreaterEqual(c["pet_effects"], 1100)
        self.assertGreaterEqual(c["monsters"], 6500)
        self.assertGreaterEqual(c["mintmarks"], 3800)

        # Verify enum substitution on move #49999 (SideEffect [4, 4], args [0, 100, 2, 4, 100, 2])
        mv49999 = snap["moves"].get("49999")
        self.assertIsNotNone(mv49999)
        joined = mv49999["effects_plain"]
        self.assertIn("[命中]", joined)
        self.assertIn("攻击", joined)
        self.assertIn("速度", joined)
        self.assertIn("+2", joined)

    def test_2_cross_version_diff_and_latest_search(self):
        if not (os.path.isdir(REAL_GAME) and os.path.isdir(COPY_GAME)):
            self.skipTest("Need both NewSeer and game_copy for cross-version diff")
        with tempfile.TemporaryDirectory(prefix="seerskin_cfgdiff_") as td:
            r1 = cdt.capture_current_config_snapshot(COPY_GAME, td, force=True)
            r2 = cdt.capture_current_config_snapshot(REAL_GAME, td, force=True)
            self.assertTrue(r1["ok"] and r2["ok"])
            self.assertNotEqual(r1["version"], r2["version"])

            snaps = cdt.discover_config_snapshots(REAL_GAME, td)
            self.assertGreaterEqual(len(snaps), 2)

            diff = cdt.diff_config_versions(REAL_GAME, td, r1["version"], r2["version"])
            self.assertIn("summary", diff)
            self.assertIn("配置表深度解包速报", diff["markdown"])
            # Between Dec 17 game_copy and Dec 25 NewSeer, there must be new moves / effects / sign_icons
            total_new = (
                diff["summary"]["skill_effects_added"]
                + diff["summary"]["moves_added"]
                + diff["summary"]["sign_icons_added"]
                + diff["summary"]["monsters_added"]
            )
            self.assertGreater(total_new, 0)

            lat = cdt.get_latest_config_entries(REAL_GAME, td, limit=20, query="神代")
            self.assertTrue(lat["ok"])
            self.assertGreater(len(lat["sign_icons"]) + len(lat["effect_des"]), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
