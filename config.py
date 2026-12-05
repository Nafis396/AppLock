"""Saves and loads everything AppLock remembers: the password, locked apps,
settings, schedules, the recovery question, and a history of unlock attempts.

Settings live in %APPDATA%\\AppLock\\config.json. Neither the password nor the
recovery answer is saved, only a salted PBKDF2 hash of each.
"""
import hashlib
import hmac
import json
import os
import secrets
import time

APP_DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "AppLock")
CONFIG_PATH = os.path.join(APP_DIR, "config.json")
_ITERATIONS = 200_000
_MAX_EVENTS = 500        # unlock-history entries to keep
LOCKOUT_SECONDS = 60     # how long a lockout lasts after too many wrong tries

# Programs that must never be locked: parts of Windows itself, and AppLock.
PROTECTED = {
    "system", "registry", "idle", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe",
    "services.exe", "lsass.exe", "svchost.exe", "dwm.exe", "explorer.exe", "fontdrvhost.exe",
    "sihost.exe", "ctfmon.exe", "conhost.exe", "runtimebroker.exe", "applicationframehost.exe",
    "searchhost.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe",
    "textinputhost.exe", "logonui.exe", "lockapp.exe",
    "applock.exe", "python.exe", "pythonw.exe", "py.exe", "pyw.exe",
}

_DEFAULTS = {
    "salt": "", "hash": "", "locked_apps": [], "schedules": [], "events": [],
    "tray_tip_shown": False,
    "relock_minutes": 0,          # 0 = never re-lock while an app stays open
    "lockout_enabled": True,      # pause after too many wrong passwords
    "lockout_until": 0,           # epoch seconds; 0 = not locked out
    "theme": "system",            # "light", "dark" or "system"
    "unlock_method": "hello",     # "hello" (password as backup), "password" or "ask"
    "recovery_question": "", "recovery_salt": "", "recovery_hash": "",
}


def _hash(text, salt):
    return hashlib.pbkdf2_hmac("sha256", text.encode("utf-8"), salt, _ITERATIONS)


class Config:
    def __init__(self):
        self.data = {**_DEFAULTS}
        try:
            with open(CONFIG_PATH, encoding="utf-8") as f:
                loaded = json.load(f)
            self.data.update(loaded)
            # Older versions had an on/off Windows Hello switch instead of a method.
            if "unlock_method" not in loaded and "hello_enabled" in loaded:
                self.data["unlock_method"] = "hello" if loaded["hello_enabled"] else "password"
        except (OSError, ValueError):
            pass  # first run (or an unreadable file): start with the defaults

    def save(self):
        os.makedirs(APP_DIR, exist_ok=True)
        tmp = CONFIG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=2)
        os.replace(tmp, CONFIG_PATH)

    def get(self, key):
        return self.data.get(key, _DEFAULTS.get(key))

    def set(self, key, value):
        self.data[key] = value
        self.save()

    # --- password ---

    @property
    def has_password(self):
        return bool(self.data["hash"])

    def set_password(self, password):
        salt = secrets.token_bytes(16)
        self.data["salt"] = salt.hex()
        self.data["hash"] = _hash(password, salt).hex()
        self.save()

    def check_password(self, password):
        if not self.has_password:
            return False
        digest = _hash(password, bytes.fromhex(self.data["salt"]))
        return hmac.compare_digest(digest.hex(), self.data["hash"])

    # --- recovery (a security question in case the password is forgotten) ---

    @property
    def has_recovery(self):
        return bool(self.data["recovery_hash"])

    @property
    def recovery_question(self):
        return self.data["recovery_question"]

    def set_recovery(self, question, answer):
        salt = secrets.token_bytes(16)
        self.data["recovery_question"] = question.strip()
        self.data["recovery_salt"] = salt.hex()
        self.data["recovery_hash"] = _hash(self._normalize(answer), salt).hex()
        self.save()

    def clear_recovery(self):
        self.data["recovery_question"] = ""
        self.data["recovery_salt"] = ""
        self.data["recovery_hash"] = ""
        self.save()

    def check_recovery(self, answer):
        if not self.has_recovery:
            return False
        digest = _hash(self._normalize(answer), bytes.fromhex(self.data["recovery_salt"]))
        return hmac.compare_digest(digest.hex(), self.data["recovery_hash"])

    @staticmethod
    def _normalize(answer):
        return " ".join(answer.lower().split())  # ignore case and extra spaces

    # --- lockout after too many wrong tries ---

    def lockout_remaining(self):
        if not self.data["lockout_enabled"]:
            return 0
        return max(0, int(self.data["lockout_until"] - time.time()))

    def start_lockout(self):
        if self.data["lockout_enabled"]:
            self.set("lockout_until", time.time() + LOCKOUT_SECONDS)

    def clear_lockout(self):
        if self.data["lockout_until"]:
            self.set("lockout_until", 0)

    # --- locked apps ---
    # Each app is {"name": "chrome.exe", "label": "Google Chrome", "path": "C:\\...\\chrome.exe"}.
    # Apps are matched by their program file name ("name"), always lowercase.

    @property
    def locked_apps(self):
        return list(self.data["locked_apps"])

    def locked_names(self):
        return {app["name"] for app in self.data["locked_apps"]}

    def display_label(self, name):
        """A friendly name for an app, looking in the locked list and the schedules."""
        for app in self.data["locked_apps"]:
            if app["name"] == name:
                return app["label"]
        for sched in self.data["schedules"]:
            for app in sched.get("apps", []):
                if app["name"] == name:
                    return app["label"]
        return name

    def add_app(self, name, label, path=""):
        """Returns False if the app is already locked or must not be locked."""
        name = name.lower()
        if name in PROTECTED or name in self.locked_names():
            return False
        self.data["locked_apps"].append({"name": name, "label": label, "path": path})
        self.save()
        return True

    def remove_app(self, name):
        self.data["locked_apps"] = [a for a in self.data["locked_apps"] if a["name"] != name]
        self.save()

    # --- schedules ---
    # Each schedule locks its apps only during a daily time window:
    #   {"id", "label", "apps": [ {name,label}, ... ],
    #    "days": [0..6, Monday=0], "start": "HH:MM", "end": "HH:MM", "enabled": bool}

    @property
    def schedules(self):
        return list(self.data["schedules"])

    def save_schedule(self, sched):
        schedules = self.data["schedules"]
        if not sched.get("id"):
            sched["id"] = secrets.token_hex(6)
            schedules.append(sched)
        else:
            for i, existing in enumerate(schedules):
                if existing["id"] == sched["id"]:
                    schedules[i] = sched
                    break
            else:
                schedules.append(sched)
        self.save()

    def remove_schedule(self, sched_id):
        self.data["schedules"] = [s for s in self.data["schedules"] if s["id"] != sched_id]
        self.save()

    # --- unlock history ---

    def log_event(self, name, result):
        """result is "unlocked", "wrong-password", "cancelled" or "hello"."""
        self.data["events"].append({
            "time": time.time(), "name": name,
            "label": self.display_label(name), "result": result,
        })
        del self.data["events"][:-_MAX_EVENTS]
        self.save()

    def events(self):
        return list(reversed(self.data["events"]))  # newest first

    def clear_events(self):
        self.data["events"] = []
        self.save()
