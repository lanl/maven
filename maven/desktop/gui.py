"""Native window embedding the Streamlit UI, so the packaged app shows up
as a real desktop app (Dock/taskbar entry, native menu) instead of running
headless and sending the user out to their own browser like the `maven`
CLI's `streamlit run` + localhost-URL flow does today."""
import os
import sys
import threading
import time
import urllib.request

import webview
from webview.menu import Menu, MenuAction

from maven.desktop.docs_viewer import open_doc_window
from maven.desktop.updater import run_manual_check
from maven.desktop.wrapper_log import export_logs, get_logger

logger = get_logger("gui")


def _set_macos_app_name():
    """Dev-mode `python -m` runs have no app bundle, so macOS falls back to
    showing "Python" in the Dock/menu bar. Patch the in-memory bundle info
    so it shows "MAVEN" instead, matching the packaged app's Info.plist.

    This must run before anything triggers Cocoa's NSApplication init
    (e.g. creating a tkinter.Tk() for the splash screen, or a pywebview
    window) - the menu bar name is locked in at that point and patching
    the bundle info afterward has no effect."""
    if sys.platform != "darwin":
        return
    try:
        from AppKit import NSBundle

        NSBundle.mainBundle().infoDictionary()["CFBundleName"] = "MAVEN"
    except Exception:
        logger.warning("Could not set macOS app name", exc_info=True)


def _wait_for_server(url, timeout=20, splash=None):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            urllib.request.urlopen(url, timeout=1)
            return True
        except Exception:
            if splash:
                splash.pump()
            time.sleep(0.3)
    return False


def export_logs_action(window):
    path = window.create_file_dialog(
        webview.SAVE_DIALOG,
        save_filename="maven-wrapper-log.json",
        file_types=("JSON Files (*.json)", "Text Files (*.txt)"),
    )
    if not path:
        return
    dest = path[0] if isinstance(path, (list, tuple)) else path
    export_logs(dest)
    logger.info("Exported logs to %s", dest)


def _warn_if_legacy_renderer():
    """pywebview silently falls back to the legacy MSHTML (IE) engine on
    Windows if the Edge WebView2 Runtime isn't installed on the machine.
    MSHTML's text selection and clipboard handling is badly broken inside
    Streamlit's dynamically-rendered content, and no amount of WebView2
    settings (debug flag, context menu, accelerator keys) fixes it since
    that code path isn't even used. Warn the user so they know to install
    the WebView2 Runtime instead of assuming the app itself is broken."""
    renderer = getattr(webview, "renderer", None)
    logger.info("pywebview renderer: %s", renderer)
    if renderer == "edgechromium":
        return
    logger.error(
        "pywebview is using the legacy '%s' renderer instead of WebView2 - "
        "text selection and copy/paste will likely be broken. Install the "
        "Microsoft Edge WebView2 Runtime and restart MAVEN.",
        renderer,
    )
    import ctypes

    ctypes.windll.user32.MessageBoxW(
        0,
        "MAVEN could not find the Microsoft Edge WebView2 Runtime on this "
        "computer, so it fell back to an older browser engine. Text "
        "selection and copy/paste will likely be broken until the WebView2 "
        "Runtime is installed.\n\n"
        "Install it from https://developer.microsoft.com/microsoft-edge/webview2/ "
        "and restart MAVEN.",
        "MAVEN - Copy/paste may not work",
        0x30,  # MB_ICONWARNING
    )


def _allow_clipboard_permission(window):
    """WebView2 gates `navigator.clipboard` (used by some Streamlit "copy"
    icon buttons) behind a permission prompt that has no visible UI in a
    chrome-less embedded webview, silently leaving it unresolved. Reach the
    native CoreWebView2 object through pywebview's internal BrowserView
    registry (there's no public API for this) and auto-allow it. This is
    undocumented pywebview internals, not a public API, so failures here
    are logged and swallowed rather than crashing the app.

    The `loaded` event that triggers this fires off the WinForms UI thread,
    but CoreWebView2 can only be touched from that thread - so the actual
    registration has to be marshalled over with Control.Invoke, same as
    pywebview's own winforms backend does internally."""
    try:
        import clr
        from webview.util import interop_dll_path

        clr.AddReference(interop_dll_path("Microsoft.Web.WebView2.Core.dll"))
        from Microsoft.Web.WebView2.Core import CoreWebView2PermissionKind, CoreWebView2PermissionState
        from System import Func, Type

        browser = window.gui.BrowserView.instances[window.uid]

        def on_permission_requested(sender, args):
            if args.PermissionKind == CoreWebView2PermissionKind.ClipboardReadWrite:
                args.State = CoreWebView2PermissionState.Allow

        def _register():
            browser.webview.CoreWebView2.PermissionRequested += on_permission_requested

        browser.Invoke(Func[Type](_register))
    except Exception:
        logger.warning("Could not register WebView2 clipboard permission handler", exc_info=True)


def _force_exit_soon():
    """Backstop for the native "Quit MAVEN" menu item (and Cmd+Q), which both
    route through Cocoa's own `terminate:` handling rather than any Python
    code here. That native teardown is known to sometimes never reach its
    own process-exit call (e.g. with the splash screen's leftover hidden
    Tk root, or extra doc-viewer windows still open) - this fires on the
    same window-closing event Cocoa consults either way, and force-exits a
    moment later if the normal shutdown hasn't already finished the job."""
    threading.Timer(1.0, lambda: os._exit(0)).start()


def run_gui(port, splash=None):
    url = f"http://127.0.0.1:{port}/"
    logger.info("Waiting for Streamlit server to come up")
    if not _wait_for_server(url, splash=splash):
        logger.error("Streamlit server did not come up within timeout")

    if splash:
        # Hide rather than destroy: destroying the Tk root here leaves
        # Cocoa's run loop in a state where the native app menu's Quit
        # item (NSApplication terminate:) stops actually exiting the
        # process once pywebview starts.
        splash.hide()
    logger.info("Opening main window")
    window = webview.create_window("MAVEN", url, width=1280, height=900, text_select=True)
    window.events.closing += _force_exit_soon
    menu = [
        Menu(
            "Help",
            [
                MenuAction("Check for Updates", lambda: run_manual_check(window)),
                MenuAction("Export Logs...", lambda: export_logs_action(window)),
                Menu(
                    "Documentation",
                    [
                        MenuAction(
                            "Installation Guide",
                            lambda: open_doc_window(window, "Installable_Readme.md", "MAVEN - Installation Guide"),
                        ),
                        MenuAction(
                            "Database Migrations",
                            lambda: open_doc_window(window, "Database_Migrations.md", "MAVEN - Database Migrations"),
                        ),
                    ],
                ),
            ],
        )
    ]
    if sys.platform == "win32":
        # The WebView2 (EdgeChromium) backend ties the right-click context
        # menu to pywebview's debug flag, unlike the Cocoa backend macOS
        # uses. Enable it here so right-click copy/paste works, but
        # suppress its auto-opening devtools window.
        webview.settings["OPEN_DEVTOOLS_IN_DEBUG"] = False
        window.events.shown += _warn_if_legacy_renderer
        window.events.loaded += lambda: _allow_clipboard_permission(window)
        webview.start(menu=menu, debug=True)
    else:
        webview.start(menu=menu)
