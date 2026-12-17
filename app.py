"""SeerSkin Studio - Main desktop launcher.

Usage:
    python app.py                   # Launch native Edge WebView2 desktop window (falls back to browser)
    python app.py --browser         # Launch in default web browser
    python app.py --game <path>     # Override initial game root (useful for sandbox testing)
"""

from __future__ import annotations

import argparse
import os
import sys
import time
import webbrowser

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from web.server import StudioController, start_local_server


def _resource_path(rel: str) -> str:
    base = getattr(sys, "_MEIPASS", ROOT_DIR)
    return os.path.join(base, rel)


def _set_win_app_id() -> None:
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SeerSkinStudio.App.1")
        except Exception:
            pass


def _ensure_stdio() -> None:
    """In --noconsole frozen EXE mode, stdout/stderr may be None; redirect safely."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def _hide_console_if_owned() -> None:
    """Auto-hide console window on Windows when launched directly (double-click / bat)."""
    if os.name != "nt":
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        user32 = ctypes.windll.user32
        hwnd = kernel32.GetConsoleWindow()
        if not hwnd:
            return
        # Only hide if this process owns the console (not invoked inside an existing IDE/PowerShell terminal)
        pid_list = (ctypes.c_uint32 * 4)()
        count = kernel32.GetConsoleProcessList(pid_list, 4)
        if count <= 2:
            user32.ShowWindow(hwnd, 0)  # SW_HIDE
    except Exception:
        pass


def main() -> None:
    _ensure_stdio()
    _set_win_app_id()
    parser = argparse.ArgumentParser(description="SeerSkin Studio - 免费开源赛尔号换肤与自制皮肤工作台")
    parser.add_argument("--browser", action="store_true", help="使用系统默认浏览器打开界面")
    parser.add_argument("--port", type=int, default=0, help="指定本地监听端口（默认随机空闲端口）")
    parser.add_argument("--game", type=str, default="", help="指定游戏根目录（如测试用副本目录）")
    parser.add_argument("--data", type=str, default="", help="指定备份与数据目录")
    parser.add_argument("--keep-console", action="store_true", help="保留调试控制台窗口")
    args = parser.parse_args()

    if not args.keep_console and not args.browser:
        _hide_console_if_owned()

    ctrl = StudioController(
        data_root=args.data or None,
        game_root_override=args.game or None,
    )
    server, url = start_local_server(ctrl, host="127.0.0.1", port=args.port)
    print(f"SeerSkin Studio running at {url}")

    icon_ico = _resource_path(os.path.join("web", "static", "icon.ico"))
    icon_png = _resource_path(os.path.join("web", "static", "icon.png"))
    win_icon = icon_ico if os.path.isfile(icon_ico) else (icon_png if os.path.isfile(icon_png) else None)

    try:
        if not args.browser:
            try:
                import webview

                win = webview.create_window(
                    "SeerSkin Studio — 免费赛尔号换肤与自制皮肤工作台 · by Minakami佑栖 & 哈基米 (Gemini)",
                    url,
                    width=1240,
                    height=820,
                    min_size=(980, 660),
                )
                ctrl.window = win
                webview.start(debug=False, icon=win_icon)
                return
            except Exception as e:
                print(f"[Info] WebView2 启动失败，自动回退到系统默认浏览器: {e}")

        webbrowser.open(url)
        print("界面已在浏览器中打开，按 Ctrl+C 退出后台服务。")
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
