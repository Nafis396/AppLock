# 🔒 AppLock

**Password-protect any app on Windows 11.** Put a lock on games, chats, browsers —
anything. When a locked app opens, AppLock pauses it and asks for your password or
Windows Hello before it will run.

> Your apps. Your rules.

---

## Features

- **One-click locking** — scans your PC and shows every app as an icon. Click to lock, click again to unlock.
- **Windows Hello** — unlock with fingerprint, face or PIN, with your password as a backup. Or choose password-only.
- **Choose how you unlock** — Windows Hello, password only, or "ask me each time".
- **Schedules** — lock apps only at certain times (e.g. games during study hours).
- **Auto re-lock** — apps lock again after a set time, even if left open.
- **Unlock history** — see every unlock and every wrong-password attempt.
- **Wrong-guess pause** — AppLock pauses for a minute after 3 wrong passwords.
- **Password recovery** — a security question gets you back in if you forget.
- **Dark mode** — light, dark, or match Windows.
- **Runs in the system tray** and can start automatically with Windows.

See [FEATURES.txt](FEATURES.txt) for the complete list.

---

## Download & run

1. Go to the [**Releases**](../../releases) page.
2. Download `AppLock.exe` from the latest release.
3. Double-click it. If Windows shows a "Windows protected your PC" message, click
   **More info → Run anyway** (it appears because the app is new).
4. First time: choose a password and a recovery question, then click apps to lock.

To open AppLock later, click the blue padlock in the system tray (near the clock).

---

## Run from source

Requires [Python 3](https://www.python.org/downloads/) on Windows 10/11.

```bash
py -m pip install -r requirements.txt
py AppLock.py
```

## Build your own .exe

```bash
py -m pip install pyinstaller
py -m PyInstaller --noconfirm --onefile --windowed --name AppLock --icon applock.ico --hidden-import pystray._win32 --collect-all winrt AppLock.py
```

The finished `AppLock.exe` appears in the `dist` folder.

---

## How it works

AppLock watches the programs running on your PC several times a second. When a
locked program starts, it is **suspended** immediately so it can't be used, and the
unlock box appears. The right password (or Windows Hello) resumes it; Cancel closes
it. Settings, icons and history are stored in `%APPDATA%\AppLock`.

## Good to know

- AppLock keeps out family members and casual snooping. Someone who knows Windows
  well can still get around it (for example, via Task Manager). It does not use
  administrator rights or stop you from closing it.
- Apps that run **as administrator** can only be locked if AppLock also runs as administrator.

## License

[MIT](LICENSE) — free to use, change and share. Remember to put your name in the
`LICENSE` file.
