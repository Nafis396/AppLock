"""Light and dark colour schemes, and how to paint the ttk widgets with them.

AppLock uses the "clam" ttk theme because, unlike the default Windows theme, it
lets us recolour every control, which is what makes a real dark mode possible.
"""
import winreg
from tkinter import ttk

PALETTES = {
    "light": {
        "bg": "#ffffff", "hover": "#f1f5f9", "locked": "#e8f0fe",
        "locked_hover": "#d6e4fd", "border": "#d7dce3", "text": "#1f2937",
        "muted": "#5f6368", "locked_text": "#1d4ed8", "field": "#ffffff",
        "field_text": "#1f2937", "error": "#c42b1c", "accent": "#2563eb",
        "accent_text": "#ffffff", "button": "#f3f4f6", "button_hover": "#e5e7eb",
        "selected": "#dbe7fe",
    },
    "dark": {
        "bg": "#1f2024", "hover": "#2b2d33", "locked": "#1d3a5f",
        "locked_hover": "#254b78", "border": "#3a3d44", "text": "#e8eaed",
        "muted": "#9aa0a6", "locked_text": "#7fb2ff", "field": "#2a2c32",
        "field_text": "#e8eaed", "error": "#ff6b5e", "accent": "#3b82f6",
        "accent_text": "#ffffff", "button": "#33363d", "button_hover": "#3f434b",
        "selected": "#2a4a73",
    },
}


def windows_prefers_dark():
    """True if Windows itself is set to a dark app theme."""
    try:
        key = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False


def resolve(mode):
    """Turns a saved setting ("light"/"dark"/"system") into "light" or "dark"."""
    if mode == "system":
        return "dark" if windows_prefers_dark() else "light"
    return mode if mode in PALETTES else "light"


def apply(root, style, mode):
    """Paints every ttk control for the chosen mode and returns the colour palette."""
    c = PALETTES[resolve(mode)]
    style.theme_use("clam")
    style.configure(".", background=c["bg"], foreground=c["text"],
                    fieldbackground=c["field"], font=("Segoe UI", 10))
    style.configure("TFrame", background=c["bg"])
    style.configure("TLabel", background=c["bg"], foreground=c["text"])
    style.configure("Title.TLabel", font=("Segoe UI Semibold", 14))
    style.configure("Muted.TLabel", foreground=c["muted"])
    style.configure("Error.TLabel", foreground=c["error"])
    style.configure("Heading.TLabel", font=("Segoe UI Semibold", 11))

    style.configure("TButton", background=c["button"], foreground=c["text"],
                    bordercolor=c["border"], focuscolor=c["accent"], relief="flat",
                    padding=(12, 6))
    style.map("TButton", background=[("active", c["button_hover"]),
                                     ("pressed", c["button_hover"])])
    style.configure("Accent.TButton", background=c["accent"], foreground=c["accent_text"])
    style.map("Accent.TButton", background=[("active", c["accent"]), ("pressed", c["accent"])])

    style.configure("TEntry", fieldbackground=c["field"], foreground=c["field_text"],
                    bordercolor=c["border"], insertcolor=c["field_text"], padding=4)
    style.configure("TCombobox", fieldbackground=c["field"], foreground=c["field_text"],
                    background=c["button"], bordercolor=c["border"], arrowcolor=c["text"],
                    padding=4)
    style.map("TCombobox", fieldbackground=[("readonly", c["field"])],
              foreground=[("readonly", c["field_text"])])
    root.option_add("*TCombobox*Listbox.background", c["field"])
    root.option_add("*TCombobox*Listbox.foreground", c["field_text"])
    root.option_add("*TCombobox*Listbox.selectBackground", c["accent"])
    root.option_add("*TCombobox*Listbox.selectForeground", c["accent_text"])

    for widget in ("TCheckbutton", "TRadiobutton"):
        style.configure(widget, background=c["bg"], foreground=c["text"], focuscolor=c["bg"])
        style.map(widget, background=[("active", c["bg"])],
                  indicatorcolor=[("selected", c["accent"]), ("!selected", c["field"])])

    style.configure("Toolbutton", background=c["button"], foreground=c["text"],
                    relief="flat", padding=(12, 4))
    style.map("Toolbutton", background=[("selected", c["accent"]), ("active", c["button_hover"])],
              foreground=[("selected", c["accent_text"])])

    style.configure("Treeview", background=c["field"], fieldbackground=c["field"],
                    foreground=c["field_text"], bordercolor=c["border"], rowheight=24)
    style.map("Treeview", background=[("selected", c["accent"])],
              foreground=[("selected", c["accent_text"])])
    style.configure("Treeview.Heading", background=c["button"], foreground=c["text"],
                    relief="flat")
    style.configure("TScrollbar", background=c["button"], troughcolor=c["bg"],
                    bordercolor=c["bg"], arrowcolor=c["text"])
    style.configure("TSeparator", background=c["border"])
    style.configure("TLabelframe", background=c["bg"], bordercolor=c["border"])
    style.configure("TLabelframe.Label", background=c["bg"], foreground=c["muted"])
    return c
