# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

datas = [
    ("web/static", "web/static"),
    ("builtin_skins", "builtin_skins"),
    ("community_swf/catalog.json", "community_swf"),
    ("community_swf/previews", "community_swf/previews"),
    ("seerplan_videos/catalog.json", "seerplan_videos"),
    ("seerplan_videos/previews", "seerplan_videos/previews"),
]
binaries = []
# Bundle Win7 API shim DLLs (e.g. api-ms-win-core-path-l1-1-0.dll from PythonWin7) when present
import os as _os, sys as _sys
_win7_shim = _os.path.join(_os.path.dirname(_sys.executable), "api-ms-win-core-path-l1-1-0.dll")
if _os.path.isfile(_win7_shim):
    binaries.append((_win7_shim, "."))
hiddenimports = [
    "core.agent_tools",
    "core.ai_asset_radar",
    "core.ai_copilot",
    "core.ai_providers",
    "core.ai_stickers",
    "core.anim_preview",
    "core.app_updater",
    "core.atlas_parts",
    "core.avatar_dressup_studio",
    "core.batch_import",
    "core.battle_result_studio",
    "core.builtin_skins",
    "core.community_swf",
    "core.config_diff_tables",
    "core.config_tables",
    "core.game_env",
    "core.head_service",
    "core.littlehero_studio",
    "core.mcp_server",
    "core.media_ui_studio",
    "core.mintmark_studio",
    "core.modes_catalog",
    "core.modes_engine",
    "core.profile_and_art_studio",
    "core.profile_manager",
    "core.replay_manager",
    "core.replay_posters",
    "core.seerplan_videos",
    "core.skill_fx_studio",
    "core.skin_engine",
    "core.sumo_studio",
    "core.swf_compiler",
    "core.swf_vector_compiler",
    "core.theme_pack",
    "core.tier2_studio",
    "core.ui_atlas_patcher",
    "core.ui_layout_composer",
    "core.update_radar",
    "core.weekly_digest",
    "core.yoo_manifest",
    "web.server",
    "clr",
    "pythonnet",
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
]

for pkg in (
    "UnityPy",
    "webview",
    "clr_loader",
    "pythonnet",
    "archspec",
    "etcpak",
    "texture2ddecoder",
    "astc_encoder",
    "fmod_toolkit",
    "pyfmodex",
    "tpk_ar",
    "lz4",
    "brotli",
):
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception:
        pass

# Drop unneeded platform subpackages from collected hiddenimports
_SKIP_HI_PREFIXES = (
    "webview.platforms.android",
    "webview.platforms.cocoa",
    "webview.platforms.gtk",
    "webview.platforms.qt",
    "webview.platforms.cef",
    "webview.platforms.mshtml",
    "UnityPy.tools",
    "archspec.cpu.tests",
)
hiddenimports = [h for h in hiddenimports if not any(h.startswith(p) for p in _SKIP_HI_PREFIXES)]

a = Analysis(
    ["app.py"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "pytest",
        "unittest",
        "matplotlib",
        "numpy.testing",
        "setuptools",
        "pkg_resources",
        "PyInstaller",
        "pefile",
        "pydoc",
        "pydoc_data",
        "_pyrepl",
        "tkinter",
        "_tkinter",
        "tcl",
        "PIL._avif",
        "PIL._imagingtk",
        "PIL._tkinter_finder",
        "webview.platforms.cocoa",
        "webview.platforms.gtk",
        "webview.platforms.qt",
        "webview.platforms.android",
        "webview.platforms.cef",
        "webview.platforms.mshtml",
    ],
    noarchive=False,
    optimize=1,
)


def _keep_binary(entry) -> bool:
    name = entry[0].replace("\\", "/").lower()
    if name.endswith((".iobj", ".ipdb", ".pdb", ".lib", ".exp")):
        return False
    if "pil/_avif" in name or "pil/_imagingtk" in name:
        return False
    if "clr_loader/ffi/dlls/x86/" in name:
        return False
    return True


def _keep_data(entry) -> bool:
    name = entry[0].replace("\\", "/").lower()
    # Always keep our own app static/preset/skin assets and full webview/lib runtime layout
    if name.startswith(("web/", "builtin_skins/", "community_swf/", "seerplan_videos/", "webview/lib/")):
        return True
    if name.endswith((".iobj", ".ipdb", ".pdb", ".lib", ".exp", ".py", ".pyi", ".pyc", ".jar")):
        return False
    if "archspec/json/tests/" in name:
        return False
    if "clr_loader/ffi/dlls/x86/" in name:
        return False
    return True


a.binaries = [b for b in a.binaries if _keep_binary(b)]
a.datas = [d for d in a.datas if _keep_data(d)]

# Replace Win11-only MSVCP140.dll (imports GetSystemTimePreciseAsFileTime) with Win7-compatible VC++ 14.29 build when available
_win7_msvcp = _os.environ.get("SEERSKIN_WIN7_MSVCP") or _os.path.join(_os.path.dirname(_sys.executable), "win7_dlls", "msvcp140.dll")
if _os.path.isfile(_win7_msvcp) and _os.path.isfile(_win7_shim):
    a.binaries = [b for b in a.binaries if b[0].lower() != "msvcp140.dll"]
    a.binaries.append(("MSVCP140.dll", _win7_msvcp, "BINARY"))
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="SeerSkinStudio",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="web/static/icon.ico",
)
