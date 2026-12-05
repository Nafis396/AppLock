"""Finds every app on this PC that can be locked, and gets each app's icon.

Apps come from three places:
  - Microsoft Store apps (Notepad, Calculator, WhatsApp, ...), read from their package manifests
  - Start menu shortcuts (normal desktop programs like Chrome or Word)
  - Programs that have a window open right now (catches portable apps)

Icons are saved as PNG files in %APPDATA%\\AppLock\\icons, and the app list in
apps.json, so the next scan only has to fetch icons for newly installed apps.
"""
import base64
import ctypes
import json
import logging
import os
import re
import subprocess
import zlib
from ctypes import wintypes

import psutil
from PIL import Image, ImageDraw, ImageFont

from config import APP_DIR, PROTECTED

ICON_SIZE = 64
ICON_DIR = os.path.join(APP_DIR, "icons")
CACHE_PATH = os.path.join(APP_DIR, "apps.json")

log = logging.getLogger("applock")

_STORE_APPS_SCRIPT = r"""
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$names = @{}
Get-StartApps | ForEach-Object { $names[$_.AppID] = $_.Name }
$apps = foreach ($pkg in Get-AppxPackage) {
    if ($pkg.IsFramework -or $pkg.IsResourcePackage -or -not $pkg.InstallLocation) { continue }
    try {
        $manifest = [xml](Get-Content -LiteralPath (Join-Path $pkg.InstallLocation 'AppxManifest.xml') -Raw)
    } catch { continue }
    foreach ($app in $manifest.Package.Applications.Application) {
        $label = $names["$($pkg.PackageFamilyName)!$($app.Id)"]
        if (-not $label -or -not $app.Executable) { continue }
        $visual = $app.VisualElements
        @{ label = $label; path = Join-Path $pkg.InstallLocation $app.Executable
           logo = if ($visual.Square44x44Logo) { Join-Path $pkg.InstallLocation $visual.Square44x44Logo } else { '' }
           background = "$($visual.BackgroundColor)" }
    }
}
ConvertTo-Json @($apps) -Compress
"""

# Lists every Start menu shortcut that points at a program (skipping Windows admin tools).
_SHORTCUTS_SCRIPT = r"""
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$shell = New-Object -ComObject WScript.Shell
$dirs = [Environment]::GetFolderPath('CommonStartMenu'), [Environment]::GetFolderPath('StartMenu')
$apps = Get-ChildItem -Path $dirs -Recurse -Filter *.lnk -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -notmatch '\\(Administrative Tools|Windows Tools|Startup)\\' } |
    ForEach-Object {
        $target = $shell.CreateShortcut($_.FullName).TargetPath
        if ($target -like '*.exe') { @{ label = $_.BaseName; path = $target } }
    }
ConvertTo-Json @($apps) -Compress
"""


def _powershell(script):
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            capture_output=True, timeout=120, creationflags=subprocess.CREATE_NO_WINDOW,
        ).stdout
        return json.loads(out.decode("utf-8-sig").strip() or "[]")
    except (OSError, subprocess.SubprocessError, ValueError):
        log.exception("PowerShell scan failed")
        return []


# --- friendly program names ---

_version = ctypes.WinDLL("version")
_version.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, wintypes.LPDWORD]
_version.GetFileVersionInfoSizeW.restype = wintypes.DWORD
_version.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                         wintypes.LPVOID]
_version.GetFileVersionInfoW.restype = wintypes.BOOL
_version.VerQueryValueW.argtypes = [wintypes.LPCVOID, wintypes.LPCWSTR,
                                    ctypes.POINTER(wintypes.LPVOID), ctypes.POINTER(wintypes.UINT)]
_version.VerQueryValueW.restype = wintypes.BOOL


def _description(path):
    """The friendly name stored inside a program file, e.g. "Google Chrome"."""
    try:
        size = _version.GetFileVersionInfoSizeW(path, None)
        if not size:
            return ""
        buf = ctypes.create_string_buffer(size)
        if not _version.GetFileVersionInfoW(path, 0, size, buf):
            return ""
        ptr, length = wintypes.LPVOID(), wintypes.UINT()
        if (not _version.VerQueryValueW(buf, r"\VarFileInfo\Translation",
                                        ctypes.byref(ptr), ctypes.byref(length))
                or length.value < 4):
            return ""
        lang, codepage = ctypes.cast(ptr, ctypes.POINTER(wintypes.WORD * 2)).contents
        key = rf"\StringFileInfo\{lang:04x}{codepage:04x}\FileDescription"
        if (_version.VerQueryValueW(buf, key, ctypes.byref(ptr), ctypes.byref(length))
                and length.value):
            return ctypes.wstring_at(ptr.value, length.value).rstrip("\0").strip()
    except OSError:
        pass
    return ""


def app_from_path(path, label=""):
    name = os.path.basename(path).lower()
    label = label or _description(path) or os.path.splitext(os.path.basename(path))[0]
    return {"name": name, "label": label, "path": path}


# --- the three sources of apps ---

def store_apps():
    apps = []
    for entry in _powershell(_STORE_APPS_SCRIPT):
        app = app_from_path(entry["path"], entry["label"])
        app["logo"] = entry.get("logo") or ""
        app["background"] = entry.get("background") or ""
        apps.append(app)
    return apps


def installed_apps():
    apps = {}
    for entry in _powershell(_SHORTCUTS_SCRIPT):
        app = app_from_path(entry["path"], entry["label"])
        if app["name"].startswith("unins") or "uninstall" in app["label"].lower():
            continue
        # Several shortcuts can start the same program ("VLC media player" and "VLC
        # media player - reset preferences"); the shortest name is usually the main one.
        if app["name"] not in apps or len(app["label"]) < len(apps[app["name"]]["label"]):
            apps[app["name"]] = app
    return list(apps.values())


def _window_pids():
    """Process ids that own a visible window with a title (what you see on the taskbar)."""
    user32 = ctypes.windll.user32
    pids = set()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def on_window(hwnd, _):
        if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            pids.add(pid.value)
        return True

    user32.EnumWindows(on_window, 0)
    return pids


def open_apps():
    with_window = _window_pids()
    apps = []
    for proc in psutil.process_iter(["pid", "name", "exe"]):
        if proc.info["pid"] in with_window and proc.info["exe"] and proc.pid != os.getpid():
            apps.append(app_from_path(proc.info["exe"]))
    return apps


def load_cached_apps():
    try:
        with open(CACHE_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def scan_apps(extra=(), progress=lambda text: None):
    """Finds all lockable apps and makes sure each has an icon. Takes a few seconds."""
    progress("Scanning your PC for apps…")
    found = {}
    for app in [*store_apps(), *installed_apps(), *open_apps(), *extra]:
        if app["name"] not in PROTECTED:
            found.setdefault(app["name"], app)
    apps = sorted(found.values(), key=lambda a: a["label"].lower())

    missing = [app for app in apps if not os.path.exists(icon_path(app["name"]))]
    for i, app in enumerate(missing, 1):
        if i % 10 == 1:
            progress(f"Getting app icons… {i} of {len(missing)}")
        make_icon_file(app)

    try:
        with open(CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(apps, f)
    except OSError:
        log.exception("Couldn't save the app list")
    return apps


# --- icons ---

def icon_path(name):
    return os.path.join(ICON_DIR, name + ".png")


def make_icon_file(app):
    """Saves the app's icon as a PNG (once) and returns its path."""
    path = icon_path(app["name"])
    if os.path.exists(path):
        return path
    img = None
    try:
        if app.get("logo"):
            img = _store_icon(app["logo"], app.get("background", ""))
        if img is None and app.get("path"):
            img = _exe_icon(app["path"])
    except Exception:
        log.exception("Couldn't get the icon for %s", app["name"])
    if img is None:
        img = placeholder_icon(app["label"])
    os.makedirs(ICON_DIR, exist_ok=True)
    img.save(path)
    return path


def placeholder_icon(label, size=ICON_SIZE):
    """A coloured square with the app's first letter, for apps without an icon."""
    colors = ["#2563eb", "#7c3aed", "#db2777", "#ea580c", "#16a34a", "#0891b2", "#4f46e5"]
    big = size * 4
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((8, 8, big - 8, big - 8), radius=big // 5,
                        fill=colors[zlib.crc32(label.encode()) % len(colors)])
    try:
        font = ImageFont.truetype("segoeuib.ttf", big // 2)
    except OSError:
        font = ImageFont.load_default()
    d.text((big / 2, big / 2), (label[:1] or "?").upper(), fill="white", font=font, anchor="mm")
    return img.resize((size, size), Image.LANCZOS)


def _store_icon(logo, background):
    """Picks the best of a Store app's logo files (they come in many sizes and styles)."""
    folder, filename = os.path.split(logo)
    stem, ext = os.path.splitext(filename)
    try:
        files = [f for f in os.listdir(folder)
                 if f.lower().startswith(stem.lower()) and f.lower().endswith(ext.lower())]
    except OSError:
        return None
    if not files:
        return None

    def rank(f):
        f = f.lower()
        if m := re.search(r"targetsize-(\d+)", f):
            size = int(m.group(1))
        elif m := re.search(r"scale-(\d+)", f):
            size = 44 * int(m.group(1)) // 100
        else:
            size = 44
        too_small = size < ICON_SIZE
        return ("contrast-" in f, "unplated" not in f, too_small, abs(size - ICON_SIZE))

    best = min(files, key=rank)
    img = Image.open(os.path.join(folder, best)).convert("RGBA")
    img.thumbnail((ICON_SIZE, ICON_SIZE), Image.LANCZOS)

    # "Plated" logos are drawn in white and meant to sit on a coloured square.
    pixels = [p for p in img.getdata() if p[3] > 128]
    is_white = pixels and sum(p[0] + p[1] + p[2] for p in pixels) / (3 * len(pixels)) > 230
    tile = Image.new("RGBA", (ICON_SIZE, ICON_SIZE), (0, 0, 0, 0))
    if "unplated" not in best.lower() or is_white:
        color = background if background.startswith("#") else "#2563eb"
        ImageDraw.Draw(tile).rounded_rectangle((0, 0, ICON_SIZE - 1, ICON_SIZE - 1),
                                               radius=ICON_SIZE // 5, fill=color)
        img.thumbnail((ICON_SIZE * 3 // 4, ICON_SIZE * 3 // 4), Image.LANCZOS)
    tile.alpha_composite(img, ((ICON_SIZE - img.width) // 2, (ICON_SIZE - img.height) // 2))
    return tile


class _ICONINFO(ctypes.Structure):
    _fields_ = [("fIcon", wintypes.BOOL), ("xHotspot", wintypes.DWORD),
                ("yHotspot", wintypes.DWORD), ("hbmMask", wintypes.HBITMAP),
                ("hbmColor", wintypes.HBITMAP)]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD)]


_user32 = ctypes.WinDLL("user32")
_gdi32 = ctypes.WinDLL("gdi32")
_user32.PrivateExtractIconsW.argtypes = [
    wintypes.LPCWSTR, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    ctypes.POINTER(wintypes.HICON), ctypes.POINTER(wintypes.UINT), wintypes.UINT, wintypes.UINT]
_user32.PrivateExtractIconsW.restype = wintypes.UINT
_user32.GetIconInfo.argtypes = [wintypes.HICON, ctypes.POINTER(_ICONINFO)]
_user32.GetIconInfo.restype = wintypes.BOOL
_user32.DestroyIcon.argtypes = [wintypes.HICON]
_user32.GetDC.argtypes = [wintypes.HWND]
_user32.GetDC.restype = wintypes.HDC
_user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
_gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
                             wintypes.LPVOID, ctypes.POINTER(_BITMAPINFOHEADER), wintypes.UINT]
_gdi32.GetDIBits.restype = ctypes.c_int
_gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]


def _bitmap_bytes(hdc, bitmap, size):
    header = _BITMAPINFOHEADER(biSize=ctypes.sizeof(_BITMAPINFOHEADER), biWidth=size,
                               biHeight=-size, biPlanes=1, biBitCount=32)
    buf = ctypes.create_string_buffer(size * size * 4)
    if not _gdi32.GetDIBits(hdc, bitmap, 0, size, buf, ctypes.byref(header), 0):
        return None
    return buf.raw


def _exe_icon(path, size=ICON_SIZE):
    """Reads the icon built into a program file."""
    hicon = wintypes.HICON()
    count = _user32.PrivateExtractIconsW(path, 0, size, size, ctypes.byref(hicon), None, 1, 0)
    if count in (0, 0xFFFFFFFF) or not hicon:
        return None
    info = _ICONINFO()
    try:
        if not _user32.GetIconInfo(hicon, ctypes.byref(info)) or not info.hbmColor:
            return None
        hdc = _user32.GetDC(None)
        try:
            color = _bitmap_bytes(hdc, info.hbmColor, size)
            mask = _bitmap_bytes(hdc, info.hbmMask, size)
        finally:
            _user32.ReleaseDC(None, hdc)
        if color is None:
            return None
        img = Image.frombuffer("RGBA", (size, size), color, "raw", "BGRA", 0, 1).copy()
        if not any(color[3::4]) and mask:
            # Old-style icon with no transparency info: use its mask instead.
            alpha = Image.frombuffer("RGBA", (size, size), mask, "raw", "BGRA", 0, 1)
            img.putalpha(alpha.convert("L").point(lambda v: 0 if v else 255))
        return img
    finally:
        if info.hbmColor:
            _gdi32.DeleteObject(info.hbmColor)
        if info.hbmMask:
            _gdi32.DeleteObject(info.hbmMask)
        _user32.DestroyIcon(hicon)
