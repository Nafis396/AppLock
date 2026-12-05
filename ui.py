"""All of AppLock's windows: the password boxes, the main app-grid window, and
the settings window (appearance, auto re-lock, Windows Hello, schedules, history).

Tk only works from the main thread, so other threads (the watcher, the tray icon,
the app scanner, Windows Hello) hand work over with post() instead of touching
windows directly.
"""
import datetime
import logging
import os
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk

import hello
import scanner
import schedules
import system
import theme
from config import PROTECTED
from icon import make_badge, make_icon

MAX_TRIES = 3
TILE_W, TILE_H, TILE_GAP = 112, 108, 4  # at 100% display scaling

RELOCK_CHOICES = [("Never", 0), ("After 1 minute", 1), ("After 5 minutes", 5),
                  ("After 15 minutes", 15), ("After 30 minutes", 30), ("After 1 hour", 60)]
THEME_CHOICES = [("Match Windows", "system"), ("Light", "light"), ("Dark", "dark")]
UNLOCK_CHOICES = [("Windows Hello (password as backup)", "hello"),
                  ("Password only", "password"), ("Ask me each time", "ask")]
RECOVERY_QUESTIONS = [
    "What was the name of your first pet?",
    "What city were you born in?",
    "What was the name of your first school?",
    "What is your mother's maiden name?",
    "What was your childhood nickname?",
]
TIME_VALUES = [f"{h:02d}:{m:02d}" for h in range(24) for m in (0, 30)]

log = logging.getLogger("applock")


class AppLockUI:
    def __init__(self, root, config):
        self.root = root
        self.config = config
        self.watcher = None
        self.on_exit = None
        self._main = None             # the main window, while open
        self._settings = None         # the settings window, while open
        self._prompts_open = set()    # stops repeat clicks stacking up password boxes
        self._images = {}             # icon images, kept so Tk doesn't lose them
        self._calls = queue.Queue()
        self._scale = root.winfo_fpixels("1i") / 96
        self.hello_ok = hello.available()

        self.style = ttk.Style(root)
        self.colors = theme.apply(root, self.style, config.get("theme"))
        self.style.configure("Toolbutton", padding=(self._px(12), self._px(4)))

        self._icon_big = ImageTk.PhotoImage(make_icon(self._px(56)))
        self._icon_small = ImageTk.PhotoImage(make_icon(32))
        root.iconphoto(True, self._icon_small)
        root.report_callback_exception = lambda *exc: log.error("UI error", exc_info=exc)
        root.after(100, self._pump)

    # --- plumbing ---

    def post(self, fn, *args):
        """Run fn(*args) on the UI thread. Safe to call from any thread."""
        self._calls.put((fn, args))

    def _pump(self):
        self.root.after(100, self._pump)
        while True:
            try:
                fn, args = self._calls.get_nowait()
            except queue.Empty:
                return
            fn(*args)

    def _px(self, n):
        return round(n * self._scale)

    def apply_theme(self, mode):
        self.config.set("theme", mode)
        self.colors = theme.apply(self.root, self.style, mode)
        self.style.configure("Toolbutton", padding=(self._px(12), self._px(4)))
        if self._main is not None and self._main.win.winfo_exists():
            self._main.retheme()

    def _window(self, title, resizable=False):
        win = tk.Toplevel(self.root, bg=self.colors["bg"])
        win.title(title)
        win.resizable(resizable, resizable)
        frame = ttk.Frame(win, padding=self._px(20))
        frame.pack(fill="both", expand=True)
        return win, frame

    def _center(self, win, over=None):
        win.update_idletasks()
        w, h = win.winfo_width(), win.winfo_height()
        if over is not None and over.winfo_exists():
            x = over.winfo_rootx() + (over.winfo_width() - w) // 2
            y = over.winfo_rooty() + (over.winfo_height() - h) // 3
        else:
            x = (win.winfo_screenwidth() - w) // 2
            y = (win.winfo_screenheight() - h) // 3
        win.geometry(f"+{max(0, x)}+{max(0, y)}")

    def _bring_to_front(self, win, widget, stay_on_top=False):
        if not win.winfo_exists():
            return
        win.deiconify()
        win.lift()
        win.attributes("-topmost", True)
        if not stay_on_top:
            win.after(300, lambda: win.winfo_exists() and win.attributes("-topmost", False))
        win.focus_force()
        widget.focus_set()

    def _header(self, frame, heading, message, rows, image=None):
        ttk.Label(frame, image=image or self._icon_big).grid(
            row=0, column=0, rowspan=rows, padx=(0, self._px(16)), sticky="n")
        ttk.Label(frame, text=heading, style="Title.TLabel").grid(row=0, column=1, sticky="w")
        ttk.Label(frame, text=message, wraplength=self._px(330), justify="left").grid(
            row=1, column=1, sticky="w", pady=(4, 12))

    def _password_field(self, parent, width=28):
        """An entry with a Show/Hide button, for typing a hidden password."""
        frame = ttk.Frame(parent)
        entry = ttk.Entry(frame, show="•", width=width)
        entry.pack(side="left", fill="x", expand=True)
        shown = tk.BooleanVar(value=False)

        def toggle():
            shown.set(not shown.get())
            entry.config(show="" if shown.get() else "•")
            btn.config(text="Hide" if shown.get() else "Show")

        btn = ttk.Button(frame, text="Show", width=5, command=toggle, takefocus=False)
        btn.pack(side="left", padx=(self._px(6), 0))
        return frame, entry

    def app_image(self, app, locked, size=48):
        """The app's icon (with a padlock badge if locked), ready to show in Tk."""
        key = (app["name"], locked, size)
        if key not in self._images:
            try:
                base = Image.open(scanner.make_icon_file(app)).convert("RGBA")
            except OSError:
                base = scanner.placeholder_icon(app.get("label") or app["name"])
            s = self._px(size)
            pad = s // 6
            img = Image.new("RGBA", (s + pad, s + pad), (0, 0, 0, 0))
            img.alpha_composite(base.resize((s, s), Image.LANCZOS), (pad // 2, pad // 2))
            if locked:
                badge = s // 2
                img.alpha_composite(make_badge(badge), (s + pad - badge, s + pad - badge))
            self._images[key] = ImageTk.PhotoImage(img)
        return self._images[key]

    # --- password box (also handles Windows Hello, recovery and lockout) ---

    def unlock_method(self):
        """How to unlock: "hello", "password" or "ask". Falls back to the password
        when Windows Hello isn't set up on this PC."""
        method = self.config.get("unlock_method")
        if method not in ("hello", "password", "ask"):
            method = "hello"
        if method != "password" and not self.hello_ok:
            return "password"
        return method

    def ask_password(self, heading, message, on_done, image=None, log_name=None,
                     allow_hello=True, allow_recovery=True):
        """Shows an unlock box that stays on top. Depending on the chosen unlock method
        it starts with Windows Hello, the password, or a choice between the two. Calls
        on_done(True) once the person proves who they are, or on_done(False) for Cancel."""
        win, f = self._window("AppLock")
        win.attributes("-topmost", True)
        self._header(f, heading, message, rows=4, image=image)
        method = self.unlock_method() if allow_hello else "password"
        can_hello = method != "password"
        tries = 0
        finished = False
        view = None
        px = self._px

        body = ttk.Frame(f)
        body.grid(row=2, column=1, sticky="we")

        # View 1: choose a method.
        choose_view = ttk.Frame(body)
        ttk.Label(choose_view, text="How do you want to unlock?").pack(anchor="w")
        choices = ttk.Frame(choose_view)
        choices.pack(anchor="w", pady=(px(8), 0))
        ttk.Button(choices, text="Windows Hello", style="Accent.TButton",
                   command=lambda: show("hello")).pack(side="left")
        ttk.Button(choices, text="Password", command=lambda: show("password")).pack(
            side="left", padx=(px(8), 0))

        # View 2: Windows Hello.
        hello_view = ttk.Frame(body)
        status = ttk.Label(hello_view, style="Muted.TLabel", wraplength=px(330))
        status.pack(anchor="w")
        hello_row = ttk.Frame(hello_view)
        hello_row.pack(anchor="w", pady=(px(8), 0))
        retry_btn = ttk.Button(hello_row, text="Try again", command=lambda: start_hello())
        retry_btn.pack(side="left")
        ttk.Button(hello_row, text="Use password instead",
                   command=lambda: show("password")).pack(side="left", padx=(px(8), 0))

        # View 3: password.
        password_view = ttk.Frame(body)
        field, entry = self._password_field(password_view)
        field.pack(fill="x")
        error = ttk.Label(password_view, style="Error.TLabel", wraplength=px(330))
        error.pack(anchor="w", pady=(px(6), 0))
        pw_row = ttk.Frame(password_view)
        pw_row.pack(anchor="w", pady=(px(4), 0))
        if allow_recovery and self.config.has_recovery:
            ttk.Button(pw_row, text="Forgot password?", style="Toolbutton",
                       command=lambda: forgot()).pack(side="left")
        if can_hello:
            ttk.Button(pw_row, text="Use Windows Hello", style="Toolbutton",
                       command=lambda: show("hello")).pack(side="left", padx=(px(6), 0))

        def show(name):
            nonlocal view
            if finished:
                return
            view = name
            for frame in (choose_view, hello_view, password_view):
                frame.pack_forget()
            unlock_btn.pack_forget()
            if name == "choose":
                choose_view.pack(fill="x")
            elif name == "hello":
                hello_view.pack(fill="x")
                status.config(text="Starting Windows Hello…")
                retry_btn.state(["disabled"])
                win.after(300, start_hello)  # let this box appear before the Hello prompt
            else:
                password_view.pack(fill="x")
                unlock_btn.pack(side="right", padx=(0, px(8)))
                entry.focus_set()
                tick_lockout()

        def finish(ok, result):
            nonlocal finished
            if finished:
                return
            finished = True
            if log_name and result:
                self.config.log_event(log_name, result)
            if ok:
                self.config.clear_lockout()
            win.destroy()
            on_done(ok)

        # Lock-out countdown after too many wrong tries.
        def tick_lockout():
            if finished or not win.winfo_exists() or view != "password":
                return
            remaining = self.config.lockout_remaining()
            if remaining > 0:
                entry.config(state="disabled")
                unlock_btn.config(state="disabled")
                error.config(text=f"Too many wrong tries. Try again in {remaining}s.")
                win.after(1000, tick_lockout)
            else:
                entry.config(state="normal")
                unlock_btn.config(state="normal")
                if error.cget("text").startswith("Too many"):
                    error.config(text="")

        def submit(event=None):
            nonlocal tries
            if self.config.lockout_remaining() > 0:
                return
            if self.config.check_password(entry.get()):
                finish(True, "unlocked")
                return
            tries += 1
            if log_name:
                self.config.log_event(log_name, "wrong-password")
            entry.delete(0, "end")
            if tries >= MAX_TRIES:
                tries = 0
                if self.config.get("lockout_enabled"):
                    self.config.start_lockout()
                    tick_lockout()
                    return
                finish(False, None)  # lockout turned off: give up (closes a locked app)
                return
            left = MAX_TRIES - tries
            error.config(text=f"Wrong password. {left} {'try' if left == 1 else 'tries'} left.")

        # Windows Hello (fingerprint / face / PIN). Only one Hello prompt runs at a time.
        hello_running = False

        def start_hello():
            nonlocal hello_running
            if finished or view != "hello":
                return
            status.config(text="Follow the Windows Hello prompt…")
            retry_btn.state(["disabled"])
            if hello_running:
                return
            hello_running = True

            def work():
                ok = hello.verify(f"Unlock {heading}")
                self.post(hello_done, ok)

            threading.Thread(target=work, name="AppLockHello", daemon=True).start()

        def hello_done(ok):
            nonlocal hello_running
            hello_running = False
            if finished or not win.winfo_exists():
                return
            if ok:
                finish(True, "hello")
            elif view == "hello":
                status.config(text="Windows Hello didn't work. Try again, or use your password.")
                retry_btn.state(["!disabled"])

        def forgot():
            if self._ask_recovery(win) and self.ask_new_password(
                    "Reset password", "Choose a new AppLock password."):
                finish(True, "unlocked")

        buttons = ttk.Frame(f)
        buttons.grid(row=3, column=1, sticky="e", pady=(px(14), 0))
        ttk.Button(buttons, text="Cancel", command=lambda: finish(False, "cancelled")).pack(
            side="right")
        unlock_btn = ttk.Button(buttons, text="Unlock", style="Accent.TButton", command=submit)

        entry.bind("<Return>", submit)
        win.bind("<Escape>", lambda e: finish(False, "cancelled"))
        win.protocol("WM_DELETE_WINDOW", lambda: finish(False, "cancelled"))
        show("choose" if method == "ask" else method)
        self._center(win)
        win.after(50, lambda: self._bring_to_front(
            win, entry if view == "password" else win, stay_on_top=True))

    def ask_new_password(self, heading, message):
        """Asks for a new password twice and saves it. Returns True if saved."""
        win, f = self._window("AppLock")
        self._header(f, heading, message, rows=8)
        ttk.Label(f, text="New password").grid(row=2, column=1, sticky="w")
        first_field, first = self._password_field(f)
        first_field.grid(row=3, column=1, sticky="we", pady=(2, 8))
        ttk.Label(f, text="Type it again").grid(row=4, column=1, sticky="w")
        second_field, second = self._password_field(f)
        second_field.grid(row=5, column=1, sticky="we", pady=(2, 0))
        error = ttk.Label(f, style="Error.TLabel")
        error.grid(row=6, column=1, sticky="w", pady=(6, 0))
        saved = False

        def save(event=None):
            nonlocal saved
            if len(first.get()) < 4:
                error.config(text="Use at least 4 characters.")
            elif first.get() != second.get():
                error.config(text="The two passwords don't match.")
            else:
                self.config.set_password(first.get())
                saved = True
                win.destroy()

        buttons = ttk.Frame(f)
        buttons.grid(row=7, column=1, sticky="e", pady=(12, 0))
        ttk.Button(buttons, text="Cancel", command=win.destroy).pack(side="right")
        ttk.Button(buttons, text="Save password", style="Accent.TButton",
                   command=save).pack(side="right", padx=(0, self._px(8)))
        first.bind("<Return>", lambda e: second.focus_set())
        second.bind("<Return>", save)
        win.bind("<Escape>", lambda e: win.destroy())
        self._center(win)
        win.after(50, lambda: self._bring_to_front(win, first))
        win.grab_set()
        win.wait_window()
        return saved

    def set_recovery_dialog(self, parent, allow_skip=True):
        """Lets the person set a security question used to reset a forgotten password."""
        win, f = self._window("Recovery question")
        self._header(f, "Recovery question",
                     "If you ever forget your password, answering this resets it.\n"
                     "Pick something only you would know.", rows=8)
        ttk.Label(f, text="Question").grid(row=2, column=1, sticky="w")
        question = ttk.Combobox(f, values=RECOVERY_QUESTIONS, width=36)
        question.grid(row=3, column=1, sticky="we", pady=(2, 8))
        question.set(self.config.recovery_question or RECOVERY_QUESTIONS[0])
        ttk.Label(f, text="Your answer").grid(row=4, column=1, sticky="w")
        answer_field, answer = self._password_field(f, width=30)
        answer_field.grid(row=5, column=1, sticky="we", pady=(2, 0))
        error = ttk.Label(f, style="Error.TLabel")
        error.grid(row=6, column=1, sticky="w", pady=(6, 0))
        saved = False

        def save():
            nonlocal saved
            if not question.get().strip():
                error.config(text="Type a question.")
            elif len(answer.get().strip()) < 2:
                error.config(text="Type an answer.")
            else:
                self.config.set_recovery(question.get(), answer.get())
                saved = True
                win.destroy()

        buttons = ttk.Frame(f)
        buttons.grid(row=7, column=1, sticky="e", pady=(12, 0))
        ttk.Button(buttons, text="Skip" if allow_skip else "Cancel",
                   command=win.destroy).pack(side="right")
        ttk.Button(buttons, text="Save", style="Accent.TButton",
                   command=save).pack(side="right", padx=(0, self._px(8)))
        win.bind("<Escape>", lambda e: win.destroy())
        self._center(win, parent)
        win.after(50, lambda: self._bring_to_front(win, question))
        win.grab_set()
        win.wait_window()
        return saved

    def _ask_recovery(self, parent):
        """Asks the security question. Returns True if answered correctly."""
        win, f = self._window("Reset password")
        self._header(f, "Answer your recovery question",
                     self.config.recovery_question, rows=6)
        answer_field, answer = self._password_field(f, width=30)
        answer_field.grid(row=2, column=1, sticky="we")
        error = ttk.Label(f, style="Error.TLabel")
        error.grid(row=3, column=1, sticky="w", pady=(6, 0))
        ok = False

        def check(event=None):
            nonlocal ok
            if self.config.check_recovery(answer.get()):
                ok = True
                win.destroy()
            else:
                error.config(text="That's not the saved answer.")
                answer.delete(0, "end")

        buttons = ttk.Frame(f)
        buttons.grid(row=4, column=1, sticky="e", pady=(12, 0))
        ttk.Button(buttons, text="Cancel", command=win.destroy).pack(side="right")
        ttk.Button(buttons, text="Continue", style="Accent.TButton",
                   command=check).pack(side="right", padx=(0, self._px(8)))
        answer.bind("<Return>", check)
        win.bind("<Escape>", lambda e: win.destroy())
        self._center(win, parent)
        win.after(50, lambda: self._bring_to_front(win, answer))
        win.grab_set()
        win.wait_window()
        return ok

    def _ask_once(self, key, heading, message, on_success):
        if key in self._prompts_open:
            return
        self._prompts_open.add(key)

        def done(ok):
            self._prompts_open.discard(key)
            if ok:
                on_success()

        self.ask_password(heading, message, done, log_name="AppLock")

    # --- actions (from the tray menu and the watcher) ---

    def first_run_setup(self):
        if not self.ask_new_password(
                "Welcome to AppLock",
                "Choose a password. You'll type it whenever you open a locked app, "
                "open AppLock, or turn it off.\n\nDon't forget it!"):
            return False
        self.set_recovery_dialog(self.root, allow_skip=True)  # optional but recommended
        return True

    def show_lock_prompt(self, name):
        app = next((a for a in self.config.locked_apps if a["name"] == name),
                   {"name": name, "label": self.config.display_label(name), "path": ""})
        self.ask_password(f"{app['label']} is locked", "Confirm it's you to open it.",
                          lambda ok: self.watcher.answer(name, ok),
                          image=self.app_image(app, locked=True, size=56), log_name=name)

    def open_settings(self):
        if self._main is not None and self._main.win.winfo_exists():
            self._bring_to_front(self._main.win, self._main.search_box)
            return
        self._ask_once("settings", "AppLock", "Confirm it's you to open AppLock.",
                       self.show_settings)

    def request_exit(self):
        self._ask_once("exit", "Turn off AppLock?",
                       "Confirm it's you to stop protecting your apps.", self.on_exit)

    def lock_all(self):
        self.watcher.lock_all()

    def show_settings(self):
        """Opens the main window without asking for the password (callers check it first)."""
        self._main = MainWindow(self)

    def open_settings_window(self, parent):
        if self._settings is not None and self._settings.win.winfo_exists():
            self._bring_to_front(self._settings.win, self._settings.win)
            return
        self._settings = SettingsWindow(self, parent)

    def settings_closed(self):
        self._settings = None

    def push_watcher_config(self):
        """Tells the watcher about the latest locked apps, schedules and re-lock time."""
        if self.watcher is None:
            return
        self.watcher.set_locked(self.config.locked_names(), spare_open_apps=True)
        self.watcher.set_schedules(self.config.schedules)
        self.watcher.set_relock_minutes(self.config.get("relock_minutes"))

    def main_closed(self):
        self._main = None
        if not self.config.data["tray_tip_shown"]:
            self.config.data["tray_tip_shown"] = True
            self.config.save()
            messagebox.showinfo(
                "AppLock",
                "AppLock keeps protecting your apps in the background.\n\n"
                "To open it again, click the blue padlock in the system tray "
                "(bottom-right corner, near the clock; you may need to click the ^ arrow).")


class MainWindow:
    """Shows every app on the PC as an icon. Clicking an icon locks or unlocks it."""

    def __init__(self, ui):
        self.ui = ui
        self.config = ui.config
        self.locked = self.config.locked_names()
        self.scanned = []     # apps found by the last scan
        self.apps = []        # what we show: scanned apps plus any other locked apps
        self.tiles = {}       # app name -> Tile
        self.columns = 0
        self.scanning = False
        self.progress = ""
        self.hint = ""
        px = ui._px
        c = ui.colors
        self.cell = px(TILE_W) + 2 * px(TILE_GAP)

        self.win = win = tk.Toplevel(ui.root, bg=c["bg"])
        win.title("AppLock")
        win.minsize(px(520), px(440))
        win.geometry(f"{px(880)}x{px(640)}")

        # Header: logo, title and search box.
        top = ttk.Frame(win, padding=(px(20), px(16), px(20), px(10)))
        top.pack(side="top", fill="x")
        ttk.Label(top, image=ui._icon_big).pack(side="left", padx=(0, px(12)))
        titles = ttk.Frame(top)
        titles.pack(side="left")
        ttk.Label(titles, text="AppLock", style="Title.TLabel").pack(anchor="w")
        ttk.Label(titles, text="Click an app to lock it. Click it again to unlock it.",
                  style="Muted.TLabel").pack(anchor="w")
        self.search = tk.StringVar()
        self.search_box = ttk.Entry(top, textvariable=self.search, width=26)
        self.search_box.pack(side="right")
        ttk.Label(top, text="Search").pack(side="right", padx=(0, px(8)))

        # Filter buttons and status line.
        bar = ttk.Frame(win, padding=(px(20), 0, px(20), px(8)))
        bar.pack(side="top", fill="x")
        self.filter = tk.StringVar(value="all")
        for value, text in (("all", "All apps"), ("locked", "Locked apps")):
            ttk.Radiobutton(bar, text=text, value=value, variable=self.filter,
                            style="Toolbutton", command=self._filter_changed).pack(
                side="left", padx=(0, px(4)))
        self.status = ttk.Label(bar, style="Muted.TLabel")
        self.status.pack(side="right")

        # Footer, packed before the grid so it stays visible when the window is short.
        foot = ttk.Frame(win, padding=(px(20), px(12), px(20), px(16)))
        foot.pack(side="bottom", fill="x")
        ttk.Button(foot, text="Add another program…", command=self._browse).pack(side="left")
        ttk.Button(foot, text="Lock all apps now", command=ui.lock_all).pack(
            side="left", padx=(px(8), 0))
        ttk.Button(foot, text="Settings…",
                   command=lambda: ui.open_settings_window(self.win)).pack(
            side="left", padx=(px(8), 0))
        ttk.Button(foot, text="Close", command=self.close).pack(side="right")

        # The scrollable grid of app icons.
        self.area = tk.Frame(win, bg=c["bg"], highlightthickness=1,
                             highlightbackground=c["border"])
        self.area.pack(side="top", fill="both", expand=True, padx=px(20))
        self.canvas = tk.Canvas(self.area, bg=c["bg"], highlightthickness=0,
                                yscrollincrement=px(20))
        scroll = ttk.Scrollbar(self.area, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.grid = tk.Frame(self.canvas, bg=c["bg"])
        self.grid_item = self.canvas.create_window(0, px(8), window=self.grid, anchor="nw")
        self.grid.bind("<Configure>", lambda e: self.canvas.configure(
            scrollregion=(0, 0, e.width, e.height + px(16))))
        self.canvas.bind("<Configure>", self._on_resize)
        self.message = tk.Label(self.canvas, bg=c["bg"], fg=c["muted"], font=("Segoe UI", 11),
                                justify="center", wraplength=px(420))
        win.bind("<MouseWheel>", lambda e: self.canvas.yview_scroll(int(-3 * e.delta / 120),
                                                                     "units"))

        self.search.trace_add("write", lambda *_: self._filter_changed())
        win.bind("<Control-f>", lambda e: self.search_box.focus_set())
        win.protocol("WM_DELETE_WINDOW", self.close)
        self._start_scan()
        ui._center(win)
        win.after(50, lambda: ui._bring_to_front(win, self.search_box))

    def retheme(self):
        """Repaints the tk (non-ttk) parts after a light/dark change."""
        c = self.ui.colors
        self.win.configure(bg=c["bg"])
        self.area.configure(bg=c["bg"], highlightbackground=c["border"])
        self.canvas.configure(bg=c["bg"])
        self.grid.configure(bg=c["bg"])
        self.message.configure(bg=c["bg"], fg=c["muted"])
        for tile in self.tiles.values():
            tile.paint()

    # --- scanning ---

    def _start_scan(self):
        cached = scanner.load_cached_apps()
        self.scanning = True
        self.set_apps(cached or [])

        def work():
            try:
                apps = scanner.scan_apps(progress=lambda t: self.ui.post(self._on_progress, t))
            except Exception:
                log.exception("App scan failed")
                apps = None
            self.ui.post(self._scan_done, apps)

        threading.Thread(target=work, name="AppLockScan", daemon=True).start()

    def _on_progress(self, text):
        if self.win.winfo_exists():
            self.progress = text
            self._update_status()

    def _scan_done(self, apps):
        if not self.win.winfo_exists():
            return
        self.scanning = False
        self.set_apps(apps if apps is not None else self.scanned)

    # --- the icon grid ---

    def set_apps(self, apps):
        self.scanned = apps
        names = {a["name"] for a in apps}
        extra = [a for a in self.config.locked_apps if a["name"] not in names]
        self.apps = sorted(apps + extra, key=lambda a: a["label"].lower())
        tiles = {}
        for app in self.apps:
            tile = self.tiles.pop(app["name"], None)
            if tile is None:
                tile = Tile(self, app)
            else:
                tile.set_app(app)
            tiles[app["name"]] = tile
        for leftover in self.tiles.values():
            leftover.frame.destroy()
        self.tiles = tiles
        self.relayout()

    def relayout(self):
        text = self.search.get().strip().lower()
        only_locked = self.filter.get() == "locked"
        visible = [a for a in self.apps
                   if (not only_locked or a["name"] in self.locked)
                   and (text in a["label"].lower() or text in a["name"])]
        cols = max(1, self.columns)
        for tile in self.tiles.values():
            tile.frame.grid_forget()
        for i, app in enumerate(visible):
            self.tiles[app["name"]].frame.grid(row=i // cols, column=i % cols,
                                               padx=self.ui._px(TILE_GAP),
                                               pady=self.ui._px(TILE_GAP))
        if not visible:
            self.grid.configure(width=1, height=1)  # an emptied grid doesn't shrink by itself

        if self.scanning and not self.apps:
            message = "Scanning your PC for apps…\nThis takes a few seconds the first time."
        elif not visible and text:
            message = f"No apps match “{self.search.get().strip()}”."
        elif not visible and only_locked:
            message = "No apps are locked yet.\nGo to “All apps” and click an app to lock it."
        else:
            message = ""
        if message:
            self.message.configure(text=message)
            self.message.place(relx=0.5, rely=0.35, anchor="center")
        else:
            self.message.place_forget()
        self._update_status()

    def _filter_changed(self):
        self.relayout()
        self.canvas.yview_moveto(0)

    def _on_resize(self, event):
        cols = max(1, event.width // self.cell)
        self.canvas.coords(self.grid_item, (event.width - cols * self.cell) // 2, self.ui._px(8))
        if cols != self.columns:
            self.columns = cols
            self.relayout()

    def _update_status(self):
        if self.hint:
            text = self.hint
        elif self.scanning and self.progress:
            text = self.progress if not self.apps else "Checking for new apps…"
        else:
            text = f"{len(self.apps)} apps found · {len(self.locked)} locked"
        self.status.configure(text=text)

    def show_hint(self, app):
        if app is None:
            self.hint = ""
        elif app["name"] in self.locked:
            self.hint = f"{app['label']} is locked — click to unlock"
        else:
            self.hint = f"{app['label']} — click to lock"
        self._update_status()

    def refresh_locked(self):
        self.locked = self.config.locked_names()
        for tile in self.tiles.values():
            tile.paint()
        self.relayout()

    def toggle(self, app):
        name = app["name"]
        if name in self.locked:
            self.config.remove_app(name)
        else:
            self.config.add_app(name, app["label"], app.get("path", ""))
        self.locked = self.config.locked_names()
        self.ui.push_watcher_config()
        self.tiles[name].paint(hover=True)
        self.show_hint(app)
        if self.filter.get() == "locked":
            self.relayout()

    # --- footer actions ---

    def _browse(self):
        path = filedialog.askopenfilename(parent=self.win, title="Choose a program to lock",
                                          filetypes=[("Programs", "*.exe")])
        if not path:
            return
        app = scanner.app_from_path(os.path.normpath(path))
        if app["name"] in PROTECTED:
            messagebox.showinfo("AppLock", f"{app['label']} can't be locked because Windows "
                                           "or AppLock needs it.", parent=self.win)
            return
        if app["name"] not in self.locked:
            self.config.add_app(app["name"], app["label"], app["path"])
            self.locked = self.config.locked_names()
            self.ui.push_watcher_config()
        self.set_apps(self.scanned)
        self.filter.set("locked")
        self._filter_changed()

    def close(self):
        self.win.destroy()
        self.ui.main_closed()


class Tile:
    """One app in the grid: its icon and name. Blue with a padlock when locked."""

    def __init__(self, window, app):
        self.window = window
        px = window.ui._px
        self.frame = tk.Frame(window.grid, width=px(TILE_W), height=px(TILE_H), cursor="hand2")
        self.frame.pack_propagate(False)
        self.icon = tk.Label(self.frame)
        self.icon.pack(pady=(px(8), px(2)))
        self.name = tk.Label(self.frame, font=("Segoe UI", 9), justify="center",
                             wraplength=px(TILE_W - 12))
        self.name.pack()
        for widget in (self.frame, self.icon, self.name):
            widget.bind("<Button-1>", lambda e: window.toggle(self.app))
            widget.bind("<Enter>", self._on_enter)
            widget.bind("<Leave>", self._on_leave)
        self.set_app(app)

    def set_app(self, app):
        self.app = app
        label = app["label"]
        self.name.configure(text=label if len(label) <= 28 else label[:26].rstrip() + "…")
        self.paint()

    def paint(self, hover=False):
        c = self.window.ui.colors
        locked = self.app["name"] in self.window.locked
        if locked:
            bg = c["locked_hover"] if hover else c["locked"]
        else:
            bg = c["hover"] if hover else c["bg"]
        for widget in (self.frame, self.icon, self.name):
            widget.configure(bg=bg)
        self.name.configure(fg=c["locked_text"] if locked else c["text"])
        self.icon.configure(image=self.window.ui.app_image(self.app, locked))

    def _on_enter(self, event):
        self.paint(hover=True)
        self.window.show_hint(self.app)

    def _on_leave(self, event):
        # Moving between the tile and its own icon/name also fires <Leave>; ignore that.
        if self.frame.winfo_containing(event.x_root, event.y_root) not in (
                self.frame, self.icon, self.name):
            self.paint()
            self.window.show_hint(None)


class SettingsWindow:
    """Appearance, auto re-lock, Windows Hello, startup, password, schedules, history."""

    def __init__(self, ui, parent):
        self.ui = ui
        self.config = ui.config
        px = ui._px
        self.win = win = tk.Toplevel(ui.root, bg=ui.colors["bg"])
        win.title("AppLock settings")
        win.resizable(False, False)
        self.notebook = notebook = ttk.Notebook(win)
        notebook.pack(fill="both", expand=True, padx=px(14), pady=px(14))
        self._build_general(ttk.Frame(notebook, padding=px(16)), notebook)
        self._build_schedules(ttk.Frame(notebook, padding=px(16)), notebook)
        self._build_history(ttk.Frame(notebook, padding=px(16)), notebook)
        ttk.Button(win, text="Close", command=self.close).pack(
            side="bottom", anchor="e", padx=px(18), pady=(0, px(14)))
        win.protocol("WM_DELETE_WINDOW", self.close)
        ui._center(win, parent)
        win.after(50, lambda: ui._bring_to_front(win, win))

    def _build_general(self, tab, notebook):
        notebook.add(tab, text="  General  ")
        px = self.ui._px
        tab.columnconfigure(1, weight=1)
        row = 0

        def section(title):
            nonlocal row
            ttk.Label(tab, text=title, style="Heading.TLabel").grid(
                row=row, column=0, columnspan=2, sticky="w", pady=(px(10) if row else 0, px(4)))
            row += 1

        section("Appearance")
        ttk.Label(tab, text="Theme").grid(row=row, column=0, sticky="w", padx=(0, px(10)))
        theme_names = [name for name, _ in THEME_CHOICES]
        theme_box = ttk.Combobox(tab, values=theme_names, state="readonly", width=20)
        current = self.config.get("theme")
        theme_box.set(next(n for n, v in THEME_CHOICES if v == current))
        theme_box.grid(row=row, column=1, sticky="w", pady=px(3))
        theme_box.bind("<<ComboboxSelected>>", lambda e: self.ui.apply_theme(
            dict((n, v) for n, v in THEME_CHOICES)[theme_box.get()]))
        row += 1

        section("Security")
        ttk.Label(tab, text="Re-lock apps").grid(row=row, column=0, sticky="w", padx=(0, px(10)))
        relock_box = ttk.Combobox(tab, values=[n for n, _ in RELOCK_CHOICES], state="readonly",
                                  width=20)
        relock_box.set(next(n for n, v in RELOCK_CHOICES
                            if v == self.config.get("relock_minutes")))
        relock_box.grid(row=row, column=1, sticky="w", pady=px(3))

        def set_relock(_=None):
            minutes = dict((n, v) for n, v in RELOCK_CHOICES)[relock_box.get()]
            self.config.set("relock_minutes", minutes)
            self.ui.push_watcher_config()

        relock_box.bind("<<ComboboxSelected>>", set_relock)
        ttk.Label(tab, text="A re-locked app asks for the password again even if it's still open.",
                  style="Muted.TLabel", wraplength=px(380)).grid(
            row=row + 1, column=0, columnspan=2, sticky="w", pady=(0, px(4)))
        row += 2

        lockout = tk.BooleanVar(value=self.config.get("lockout_enabled"))
        ttk.Checkbutton(tab, text="Pause for 1 minute after 3 wrong passwords",
                        variable=lockout,
                        command=lambda: self.config.set("lockout_enabled", lockout.get())).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=px(2))
        row += 1

        ttk.Label(tab, text="Unlock with").grid(row=row, column=0, sticky="w", padx=(0, px(10)))
        method_box = ttk.Combobox(tab, values=[n for n, _ in UNLOCK_CHOICES], state="readonly",
                                  width=32)
        method_box.set(next(n for n, v in UNLOCK_CHOICES if v == self.ui.unlock_method()))
        method_box.grid(row=row, column=1, sticky="w", pady=px(3))
        method_box.bind("<<ComboboxSelected>>", lambda e: self.config.set(
            "unlock_method", dict(UNLOCK_CHOICES)[method_box.get()]))
        if self.ui.hello_ok:
            note = "Windows Hello uses your fingerprint, face or Windows PIN."
        else:
            note = "Windows Hello isn't set up on this PC, so only the password is available."
            method_box.state(["disabled"])
        ttk.Label(tab, text=note, style="Muted.TLabel", wraplength=px(380)).grid(
            row=row + 1, column=0, columnspan=2, sticky="w", pady=(0, px(4)))
        row += 2

        pw_row = ttk.Frame(tab)
        pw_row.grid(row=row, column=0, columnspan=2, sticky="w", pady=(px(6), 0))
        ttk.Button(pw_row, text="Change password…", command=self._change_password).pack(
            side="left")
        ttk.Button(pw_row, text="Recovery question…",
                   command=lambda: self.ui.set_recovery_dialog(self.win, allow_skip=True)).pack(
            side="left", padx=(px(8), 0))
        row += 1

        section("Startup")
        self.startup = tk.BooleanVar(value=system.startup_enabled())
        ttk.Checkbutton(tab, text="Start AppLock automatically when I sign in to Windows",
                        variable=self.startup, command=self._toggle_startup).grid(
            row=row, column=0, columnspan=2, sticky="w")

    def _build_schedules(self, tab, notebook):
        notebook.add(tab, text="  Schedules  ")
        px = self.ui._px
        ttk.Label(tab, text="Lock apps only at certain times",
                  style="Heading.TLabel").pack(anchor="w")
        ttk.Label(tab, text="For example, lock games during study hours. Outside the times you "
                            "set, these apps open normally.", style="Muted.TLabel",
                  wraplength=px(440)).pack(anchor="w", pady=(0, px(8)))
        body = ttk.Frame(tab)
        body.pack(fill="both", expand=True)
        self.sched_tree = tree = ttk.Treeview(body, columns=("apps", "when"), height=8,
                                              selectmode="browse")
        tree.heading("#0", text="On/off", anchor="w")
        tree.heading("apps", text="Apps", anchor="w")
        tree.heading("when", text="When", anchor="w")
        tree.column("#0", width=px(70))
        tree.column("apps", width=px(200))
        tree.column("when", width=px(180))
        tree.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(body, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        tree.bind("<Double-1>", lambda e: self._edit_schedule())
        buttons = ttk.Frame(tab)
        buttons.pack(fill="x", pady=(px(10), 0))
        ttk.Button(buttons, text="Add schedule…", command=self._add_schedule).pack(side="left")
        ttk.Button(buttons, text="Edit…", command=self._edit_schedule).pack(
            side="left", padx=(px(8), 0))
        ttk.Button(buttons, text="Remove", command=self._remove_schedule).pack(
            side="left", padx=(px(8), 0))
        self._refresh_schedules()

    def _refresh_schedules(self):
        tree = self.sched_tree
        tree.delete(*tree.get_children())
        for sched in self.config.schedules:
            apps = ", ".join(a["label"] for a in sched.get("apps", [])) or "(no apps)"
            tree.insert("", "end", iid=sched["id"],
                        text="On" if sched.get("enabled", True) else "Off",
                        values=(apps, schedules.describe(sched)))

    def _add_schedule(self):
        if ScheduleEditor(self.ui, self.win, None).saved:
            self._refresh_schedules()
            self.ui.push_watcher_config()

    def _edit_schedule(self):
        sel = self.sched_tree.selection()
        if not sel:
            messagebox.showinfo("AppLock", "Pick a schedule first.", parent=self.win)
            return
        sched = next(s for s in self.config.schedules if s["id"] == sel[0])
        if ScheduleEditor(self.ui, self.win, sched).saved:
            self._refresh_schedules()
            self.ui.push_watcher_config()

    def _remove_schedule(self):
        sel = self.sched_tree.selection()
        if sel:
            self.config.remove_schedule(sel[0])
            self._refresh_schedules()
            self.ui.push_watcher_config()

    def _build_history(self, tab, notebook):
        notebook.add(tab, text="  History  ")
        px = self.ui._px
        ttk.Label(tab, text="Unlock history", style="Heading.TLabel").pack(anchor="w")
        ttk.Label(tab, text="Every time a locked app was opened or someone typed a wrong "
                            "password.", style="Muted.TLabel", wraplength=px(440)).pack(
            anchor="w", pady=(0, px(8)))
        body = ttk.Frame(tab)
        body.pack(fill="both", expand=True)
        self.hist_tree = tree = ttk.Treeview(body, columns=("app", "result"), height=9,
                                             selectmode="none")
        tree.heading("#0", text="When", anchor="w")
        tree.heading("app", text="App", anchor="w")
        tree.heading("result", text="Result", anchor="w")
        tree.column("#0", width=px(150))
        tree.column("app", width=px(170))
        tree.column("result", width=px(140))
        tree.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(body, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        buttons = ttk.Frame(tab)
        buttons.pack(fill="x", pady=(px(10), 0))
        ttk.Button(buttons, text="Refresh", command=self._refresh_history).pack(side="left")
        ttk.Button(buttons, text="Clear history", command=self._clear_history).pack(
            side="left", padx=(px(8), 0))
        self._refresh_history()

    def _refresh_history(self):
        labels = {"unlocked": "Unlocked", "hello": "Unlocked (Hello)",
                  "wrong-password": "Wrong password", "cancelled": "Cancelled"}
        tree = self.hist_tree
        tree.delete(*tree.get_children())
        for event in self.config.events():
            when = datetime.datetime.fromtimestamp(event["time"]).strftime("%d %b %Y, %H:%M")
            tree.insert("", "end", text=when,
                        values=(event["label"], labels.get(event["result"], event["result"])))
        if not self.config.events():
            tree.insert("", "end", text="(nothing yet)", values=("", ""))

    def _clear_history(self):
        if messagebox.askyesno("AppLock", "Clear the whole unlock history?", parent=self.win):
            self.config.clear_events()
            self._refresh_history()

    def _change_password(self):
        if self.ui.ask_new_password("Change password", "Choose a new AppLock password."):
            messagebox.showinfo("AppLock", "Your password has been changed.", parent=self.win)

    def _toggle_startup(self):
        try:
            system.set_startup(self.startup.get())
        except OSError as e:
            self.startup.set(not self.startup.get())
            messagebox.showerror("AppLock", f"Couldn't change this setting:\n{e}", parent=self.win)

    def close(self):
        self.win.destroy()
        self.ui.settings_closed()


class ScheduleEditor:
    """Create or edit one schedule: which apps, which days, and the time window."""

    def __init__(self, ui, parent, sched):
        self.ui = ui
        self.config = ui.config
        self.saved = False
        self.sched = sched or {}
        px = ui._px
        self.win = win = tk.Toplevel(ui.root, bg=ui.colors["bg"])
        win.title("Schedule")
        win.resizable(False, False)
        f = ttk.Frame(win, padding=px(18))
        f.pack(fill="both", expand=True)

        ttk.Label(f, text="Name (optional)").grid(row=0, column=0, sticky="w")
        self.name = ttk.Entry(f, width=36)
        self.name.insert(0, self.sched.get("label", ""))
        self.name.grid(row=1, column=0, columnspan=2, sticky="we", pady=(2, px(10)))

        ttk.Label(f, text="Lock these apps").grid(row=2, column=0, sticky="w")
        self.search = tk.StringVar()
        search_box = ttk.Entry(f, textvariable=self.search, width=36)
        search_box.grid(row=3, column=0, columnspan=2, sticky="we", pady=(2, 4))
        picker = tk.Frame(f, bg=ui.colors["field"], highlightthickness=1,
                          highlightbackground=ui.colors["border"])
        picker.grid(row=4, column=0, columnspan=2, sticky="we")
        self.app_canvas = tk.Canvas(picker, bg=ui.colors["field"], height=px(150),
                                    highlightthickness=0)
        asb = ttk.Scrollbar(picker, orient="vertical", command=self.app_canvas.yview)
        self.app_canvas.configure(yscrollcommand=asb.set)
        asb.pack(side="right", fill="y")
        self.app_canvas.pack(side="left", fill="both", expand=True)
        self.app_list = tk.Frame(self.app_canvas, bg=ui.colors["field"])
        self.app_canvas.create_window(0, 0, window=self.app_list, anchor="nw")
        self.app_list.bind("<Configure>", lambda e: self.app_canvas.configure(
            scrollregion=self.app_canvas.bbox("all")))
        self.app_canvas.bind("<MouseWheel>", lambda e: self.app_canvas.yview_scroll(
            int(-3 * e.delta / 120), "units"))
        self.chosen = {a["name"]: a for a in self.sched.get("apps", [])}
        self._all_apps = self._apps_for_picker()
        self.search.trace_add("write", lambda *_: self._fill_apps())
        self._fill_apps()

        days_frame = ttk.Frame(f)
        days_frame.grid(row=5, column=0, columnspan=2, sticky="w", pady=(px(10), 0))
        ttk.Label(days_frame, text="On these days:").pack(anchor="w")
        self.days = {}
        picker_days = ttk.Frame(days_frame)
        picker_days.pack(anchor="w", pady=(px(2), 0))
        saved_days = set(self.sched.get("days", [0, 1, 2, 3, 4]))
        for i, label in enumerate(schedules.DAY_NAMES):
            var = tk.BooleanVar(value=i in saved_days)
            self.days[i] = var
            ttk.Checkbutton(picker_days, text=label, variable=var).pack(side="left", padx=(0, px(4)))

        time_frame = ttk.Frame(f)
        time_frame.grid(row=6, column=0, columnspan=2, sticky="w", pady=(px(10), 0))
        ttk.Label(time_frame, text="From").pack(side="left")
        self.start = ttk.Combobox(time_frame, values=TIME_VALUES, width=7)
        self.start.set(self.sched.get("start", "09:00"))
        self.start.pack(side="left", padx=px(6))
        ttk.Label(time_frame, text="to").pack(side="left")
        self.end = ttk.Combobox(time_frame, values=TIME_VALUES, width=7)
        self.end.set(self.sched.get("end", "17:00"))
        self.end.pack(side="left", padx=px(6))

        self.enabled = tk.BooleanVar(value=self.sched.get("enabled", True))
        ttk.Checkbutton(f, text="Turn this schedule on", variable=self.enabled).grid(
            row=7, column=0, columnspan=2, sticky="w", pady=(px(10), 0))

        buttons = ttk.Frame(f)
        buttons.grid(row=8, column=0, columnspan=2, sticky="e", pady=(px(14), 0))
        ttk.Button(buttons, text="Cancel", command=win.destroy).pack(side="right")
        ttk.Button(buttons, text="Save", style="Accent.TButton", command=self._save).pack(
            side="right", padx=(0, px(8)))
        f.columnconfigure(0, weight=1)
        win.bind("<Escape>", lambda e: win.destroy())
        ui._center(win, parent)
        win.after(50, lambda: ui._bring_to_front(win, search_box))
        win.grab_set()
        win.wait_window()

    def _apps_for_picker(self):
        apps = {a["name"]: a for a in (scanner.load_cached_apps() or [])
                if a["name"] not in PROTECTED}
        for app in self.chosen.values():      # keep already-chosen apps even if not scanned
            apps.setdefault(app["name"], app)
        return sorted(apps.values(), key=lambda a: a["label"].lower())

    def _fill_apps(self):
        for child in self.app_list.winfo_children():
            child.destroy()
        text = self.search.get().strip().lower()
        c = self.ui.colors
        shown = [a for a in self._all_apps
                 if text in a["label"].lower() or text in a["name"]]
        for app in shown:
            var = tk.BooleanVar(value=app["name"] in self.chosen)
            cb = tk.Checkbutton(self.app_list, text=app["label"], variable=var,
                                bg=c["field"], fg=c["field_text"], selectcolor=c["field"],
                                activebackground=c["field"], activeforeground=c["field_text"],
                                anchor="w", highlightthickness=0, bd=0,
                                command=lambda a=app, v=var: self._pick(a, v))
            cb.pack(fill="x", padx=self.ui._px(6), pady=1)

    def _pick(self, app, var):
        if var.get():
            self.chosen[app["name"]] = {"name": app["name"], "label": app["label"]}
        else:
            self.chosen.pop(app["name"], None)

    def _save(self):
        if not self.chosen:
            messagebox.showinfo("AppLock", "Pick at least one app for this schedule.",
                                parent=self.win)
            return
        days = [i for i, var in self.days.items() if var.get()]
        if not days:
            messagebox.showinfo("AppLock", "Pick at least one day.", parent=self.win)
            return
        sched = {
            "id": self.sched.get("id", ""),
            "label": self.name.get().strip(),
            "apps": list(self.chosen.values()),
            "days": days,
            "start": self.start.get().strip(),
            "end": self.end.get().strip(),
            "enabled": self.enabled.get(),
        }
        self.config.save_schedule(sched)
        self.saved = True
        self.win.destroy()
