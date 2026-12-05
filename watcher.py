"""Watches for locked apps starting, freezes them, and asks for the password.

Several times a second the watcher looks at the list of running programs. When
a locked program shows up it is frozen (suspended) straight away so it can't be
used, and the UI is asked to show the password box. The right password unfreezes
it; a wrong password or Cancel closes it.

Only programs that actually show a window are locked: a background process
with no window (for example a browser's auto-updater, which runs under the
same program name) is left alone, so updates can finish without a password
box popping up. If that process opens a window later, it is locked then.

An app counts as locked if you locked it directly, or if a schedule is locking it
right now. Once unlocked it stays unlocked until it closes, or until the auto
re-lock time passes (if you turned that on), whichever comes first.
"""
import ctypes
import logging
import os
import queue
import threading
import time

import psutil

import schedules

POLL_SECONDS = 0.3

log = logging.getLogger("applock")


def _pids_with_visible_windows():
    """Pids that own at least one visible top-level window (Windows only).

    Returns None if the check is unavailable (not Windows, or the Win32 call
    failed). Callers must then treat every process as windowed, so a failure
    here can never silently switch the protection off.
    """
    if os.name != "nt":
        return None
    try:
        user32 = ctypes.windll.user32
        pids = set()

        # CFUNCTYPE (not WINFUNCTYPE): identical on 64-bit Windows, and it
        # also exists on other platforms so this helper stays testable.
        @ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def _collect(hwnd, _lparam):
            if user32.IsWindowVisible(hwnd):
                pid = ctypes.c_ulong()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value:
                    pids.add(pid.value)
            return True

        user32.EnumWindows(_collect, 0)
        return pids
    except Exception:
        log.exception("Could not list visible windows; locking every matching process")
        return None


class Watcher(threading.Thread):
    def __init__(self, on_locked_app):
        super().__init__(name="AppLockWatcher", daemon=True)
        self._on_locked_app = on_locked_app  # called with the app name, from this thread
        self._always = frozenset()    # apps you locked directly
        self._schedules = []          # time-based locking rules
        self._relock_seconds = 0      # 0 = never re-lock while an app stays open
        self._unlocked = {}           # app name -> time it was unlocked (monotonic)
        self._waiting = {}            # app name -> pids frozen while its password box is up
        self._uncontrollable = set()  # pids Windows won't let us freeze (e.g. run as admin)
        self._messages = queue.Queue()
        self._stopping = threading.Event()
        self._my_pid = os.getpid()

    # --- called from other threads ---

    def set_locked(self, names, spare_open_apps=False):
        """Changes which apps you've locked directly. With spare_open_apps, newly locked
        apps that are open right now keep working until the next time they open."""
        self._messages.put(("set_locked", frozenset(names), spare_open_apps))

    def set_schedules(self, schedule_list):
        self._messages.put(("set_schedules", list(schedule_list), None))

    def set_relock_minutes(self, minutes):
        self._messages.put(("set_relock", minutes, None))

    def answer(self, name, allowed):
        self._messages.put(("answer", name, allowed))

    def lock_all(self):
        self._messages.put(("lock_all", None, None))

    def stop(self):
        self._stopping.set()
        self._messages.put(("stop", None, None))

    def release_all(self):
        """Unfreezes anything still waiting for a password. Call only after stop() + join()."""
        for name in list(self._waiting):
            self._finish(name, allowed=True)

    # --- the watcher thread ---

    def _effective_locked(self):
        return self._always | schedules.active_locked_names(self._schedules)

    def run(self):
        next_scan = 0.0
        while not self._stopping.is_set():
            try:
                kind, arg, flag = self._messages.get(
                    timeout=max(0.0, next_scan - time.monotonic()))
            except queue.Empty:
                try:
                    self._scan()
                except Exception:
                    log.exception("Scan failed")  # a hiccup must never stop the protection
                next_scan = time.monotonic() + POLL_SECONDS
                continue
            if kind == "answer":
                self._finish(arg, flag)
            elif kind == "set_locked":
                if flag:
                    now = time.monotonic()
                    for name in arg - self._always:
                        self._unlocked.setdefault(name, now)
                self._always = arg
            elif kind == "set_schedules":
                self._schedules = arg
            elif kind == "set_relock":
                self._relock_seconds = max(0, int(arg)) * 60
            elif kind == "lock_all":
                self._unlocked.clear()

    def _scan(self):
        locked = self._effective_locked()
        # Only processes with a visible window can be locked. A background
        # process with no window (e.g. a browser auto-updater running under
        # the same program name) is left alone; if it opens a window later,
        # a later scan locks it then.
        windowed = _pids_with_visible_windows()
        running = {}
        for proc in psutil.process_iter(["name"]):
            name = (proc.info["name"] or "").lower()
            if name in locked and proc.pid != self._my_pid:
                if windowed is not None and proc.pid not in windowed:
                    continue
                running.setdefault(name, []).append(proc)

        # Apps no longer locked (e.g. a schedule's time window just ended) are set free.
        for name in list(self._waiting):
            if name not in locked:
                self._finish(name, allowed=True)

        # Drop "unlocked" marks for apps that have fully closed, or whose re-lock time
        # has passed, so they lock again.
        now = time.monotonic()
        self._unlocked = {
            name: when for name, when in self._unlocked.items()
            if name in running and not (self._relock_seconds and now - when >= self._relock_seconds)
        }
        running_pids = {proc.pid for procs in running.values() for proc in procs}
        self._uncontrollable &= running_pids

        for name, procs in running.items():
            if name in self._unlocked:
                continue
            frozen = self._waiting.get(name, set())
            for proc in procs:
                if proc.pid in frozen or proc.pid in self._uncontrollable:
                    continue
                try:
                    proc.suspend()
                except psutil.NoSuchProcess:
                    continue
                except psutil.AccessDenied:
                    log.warning("Can't lock %s (pid %d): access denied. It may be running "
                                "as administrator.", name, proc.pid)
                    self._uncontrollable.add(proc.pid)
                    continue
                frozen.add(proc.pid)
            if frozen and name not in self._waiting:
                self._waiting[name] = frozen
                self._on_locked_app(name)

    def _finish(self, name, allowed):
        for pid in self._waiting.pop(name, ()):
            try:
                proc = psutil.Process(pid)
                if allowed:
                    proc.resume()
                else:
                    proc.kill()
            except psutil.Error:
                pass
        if allowed:
            self._unlocked[name] = time.monotonic()
