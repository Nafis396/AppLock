"""AppLock: asks for a password before chosen Windows apps can be used.

Run this file (or the packaged AppLock.exe) to start it. It lives in the
system tray; click the padlock there to open settings.
"""
import ctypes
import logging
import os
import sys
import threading
import tkinter as tk
from ctypes import wintypes

import pystray

import system
from config import APP_DIR, Config
from icon import make_icon
from ui import AppLockUI
from watcher import Watcher

log = logging.getLogger("applock")


def already_running():
    """True if another copy of AppLock is running. Keeps a named mutex alive otherwise."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    already_running.handle = kernel32.CreateMutexW(None, False, "Local\\AppLockSingleInstance")
    return ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS


def start_tray(ui):
    menu = pystray.Menu(
        pystray.MenuItem("Open AppLock", lambda: ui.post(ui.open_settings), default=True),
        pystray.MenuItem("Lock all apps now", lambda: ui.post(ui.lock_all)),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Turn off AppLock", lambda: ui.post(ui.request_exit)),
    )
    tray = pystray.Icon("AppLock", make_icon(64), "AppLock is protecting your apps", menu)
    threading.Thread(target=tray.run, name="AppLockTray", daemon=True).start()
    return tray


def _selftest():
    """Run with --selftest to check the packaged build without any windows."""
    import hello
    with open(os.path.join(APP_DIR, "selftest.txt"), "w", encoding="utf-8") as f:
        f.write(f"python ok\nhello_available={hello.available()}\n")


def main():
    os.makedirs(APP_DIR, exist_ok=True)
    if "--selftest" in sys.argv:
        _selftest()
        return
    logging.basicConfig(filename=os.path.join(APP_DIR, "applock.log"), level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")

    if already_running():
        ctypes.windll.user32.MessageBoxW(
            None, "AppLock is already running.\n\nLook for the blue padlock in the system tray "
                  "(bottom-right corner, near the clock).", "AppLock", 0x40)
        return

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # sharp text on high-DPI screens
    except (AttributeError, OSError):
        pass

    config = Config()
    root = tk.Tk()
    root.withdraw()
    ui = AppLockUI(root, config)

    first_run = not config.has_password
    if first_run and not ui.first_run_setup():
        return

    try:
        if system.startup_enabled():
            system.set_startup(True)  # keep the saved path current if AppLock.exe was moved
        elif first_run and getattr(sys, "frozen", False):
            system.set_startup(True)
    except OSError:
        log.exception("Couldn't update the start-with-Windows setting")

    watcher = Watcher(on_locked_app=lambda name: ui.post(ui.show_lock_prompt, name))
    watcher.set_locked(config.locked_names())
    watcher.set_schedules(config.schedules)
    watcher.set_relock_minutes(config.get("relock_minutes"))
    ui.watcher = watcher
    watcher.start()
    tray = start_tray(ui)

    def shutdown():
        watcher.stop()
        watcher.join(timeout=3)
        watcher.release_all()
        tray.stop()
        root.destroy()

    ui.on_exit = shutdown
    log.info("AppLock started, %d apps locked", len(config.locked_apps))
    if first_run:
        ui.show_settings()
    root.mainloop()
    log.info("AppLock stopped")


if __name__ == "__main__":
    main()
