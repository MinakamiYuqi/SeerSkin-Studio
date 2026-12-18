# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

datas = [
    ("web/static", "web/static"),
    ("builtin_skins", "builtin_skins"),
]
binaries = []
hiddenimports = [
    "core.anim_preview",
    "core.atlas_parts",
    "core.builtin_skins",
    "core.config_tables",
    "core.game_env",
    "core.head_service",
    "core.littlehero_studio",
    "core.modes_catalog",
    "core.modes_engine",
    "core.skin_engine",
    "core.sumo_studio",
    "core.yoo_manifest",
    "web.server",
    "PIL._tkinter_finder",
    "tkinter",
    "tkinter.filedialog",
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

a = Analysis(
    ["app.py"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "unittest", "matplotlib", "numpy.testing"],
    noarchive=False,
    optimize=0,
)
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
