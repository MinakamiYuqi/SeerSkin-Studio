"""SeerSkin Studio - Main desktop launcher.

Usage:
    python app.py                   # Launch native Edge WebView2 desktop window (falls back to browser)
    python app.py --browser         # Launch in default web browser
    python app.py --mcp             # Run stdio JSON-RPC 2.0 MCP Server for external AI agents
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


def _is_win7_or_older() -> bool:
    if os.name != "nt":
        return False
    try:
        v = sys.getwindowsversion()
        return (v.major < 6) or (v.major == 6 and v.minor <= 1)
    except Exception:
        return False


def _has_webview2_runtime() -> bool:
    if os.name != "nt":
        return False
    try:
        import winreg

        guid = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
        candidates = (
            (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{guid}"),
            (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{guid}"),
            (winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\EdgeUpdate\Clients\{guid}"),
        )
        for root, subkey in candidates:
            try:
                with winreg.OpenKey(root, subkey) as k:
                    val, _ = winreg.QueryValueEx(k, "pv")
                    if val and str(val).strip() and str(val).strip() != "0.0.0.0":
                        return True
            except OSError:
                continue
    except Exception:
        pass
    return False


def main() -> None:
    parser = argparse.ArgumentParser(description="SeerSkin Studio - 免费开源赛尔号换肤与自制皮肤工作台")
    parser.add_argument("--browser", action="store_true", help="使用系统默认浏览器打开界面")
    parser.add_argument("--headless", action="store_true", help="仅启动本地 HTTP 服务，不打开桌面窗口或浏览器（用于自动化验收）")
    parser.add_argument("--mcp", action="store_true", help="以标准 stdio JSON-RPC 2.0 MCP Server 模式运行（供 Antigravity / Claude / Cursor / dsh 等 AI 接入）")
    parser.add_argument("--port", type=int, default=0, help="指定本地监听端口（默认随机空闲端口）")
    parser.add_argument("--game", type=str, default="", help="指定游戏根目录（如测试用副本目录）")
    parser.add_argument("--data", type=str, default="", help="指定备份与数据目录")
    parser.add_argument("--keep-console", action="store_true", help="保留调试控制台窗口")
    args = parser.parse_args()

    if args.mcp:
        from core.mcp_server import run_mcp_stdio_server

        code = run_mcp_stdio_server(
            game_root_override=args.game or None,
            data_root=args.data or None,
        )
        raise SystemExit(code)

    _ensure_stdio()
    _set_win_app_id()

    if not args.keep_console and not args.browser:
        _hide_console_if_owned()

    # Clean up any leftover `.exe.old` from a previous silent self-update
    if getattr(sys, "frozen", False):
        old_bak = os.path.abspath(sys.executable) + ".old"
        if os.path.isfile(old_bak):
            try:
                os.remove(old_bak)
            except OSError:
                pass

    ctrl = StudioController(
        data_root=args.data or None,
        game_root_override=args.game or None,
    )
    server, url = start_local_server(ctrl, host="127.0.0.1", port=args.port)
    print(f"SeerSkin Studio running at {url}")

    icon_ico = _resource_path(os.path.join("web", "static", "icon.ico"))
    icon_png = _resource_path(os.path.join("web", "static", "icon.png"))
    win_icon = icon_ico if os.path.isfile(icon_ico) else (icon_png if os.path.isfile(icon_png) else None)

    use_browser = bool(args.browser)
    if not use_browser and _is_win7_or_older() and not _has_webview2_runtime():
        print("[Info] 检测到 Windows 7 且未安装 WebView2 运行时，自动切换为默认浏览器模式。")
        ctrl.log("[兼容] 检测到 Windows 7 且未安装 WebView2，已自动切换为默认浏览器模式（可在顶栏点「退出服务」关闭后台）")
        use_browser = True

    try:
        if args.headless:
            ctrl.browser_mode = True
            while not ctrl.shutdown_event.is_set():
                time.sleep(0.2)
            return

        if not use_browser:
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
                ctrl.log(f"[兼容] WebView2 启动失败（{e}），已自动回退到默认浏览器模式")

        ctrl.browser_mode = True
        webbrowser.open(url)
        print("界面已在浏览器中打开，按 Ctrl+C 或在网页顶栏点击「退出服务」关闭后台服务。")
        while not ctrl.shutdown_event.is_set():
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
