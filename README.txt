AppLock - password-protect any app on Windows 11
==================================================

START:      Double-click dist\AppLock.exe
            (first time: choose a password + recovery question, then click apps to lock)
OPEN:       Click the blue padlock in the system tray (near the clock; maybe under the ^ arrow)
TURN OFF:   Right-click the padlock > "Turn off AppLock" (needs your password)

How it works: when a locked app opens, AppLock freezes it and asks for your password
(or Windows Hello). Correct = the app continues. Cancel = the app is closed.

FEATURES
  - Scans your PC and shows every app as an icon. Click an icon to lock/unlock it.
  - Windows Hello: unlock with fingerprint / face / PIN, with the password as backup.
  - Auto re-lock: an unlocked app can lock again after a set time, even if still open.
  - Lock-out: pauses for 1 minute after 3 wrong passwords.
  - Schedules: lock chosen apps only at certain times (e.g. games during study hours).
  - Unlock history: see every unlock and every wrong-password attempt.
  - Dark mode: Settings > General > Theme (Light / Dark / Match Windows).
  - Show/hide button on every password box.
  All of these are under the "Settings..." button in the AppLock window.

FORGOT YOUR PASSWORD?
  - Click "Forgot password?" on any password box and answer your recovery question.
  - No recovery question set? Open Task Manager (Ctrl+Shift+Esc), end AppLock, delete
    %APPDATA%\AppLock\config.json, then start AppLock again and set a new password.

Good to know:
  - AppLock keeps out family members and casual snooping. Someone who knows computers
    can still get around it (e.g. by ending it in Task Manager).
  - Apps that run "as administrator" can only be locked if AppLock also runs as admin.
  - Settings, icons and the log are kept in %APPDATA%\AppLock

Rebuilding the .exe after changing the code (needs the winrt packages for Windows Hello):
  py -m pip install psutil pystray pillow pyinstaller winrt-Windows.Security.Credentials.UI winrt-Windows.Foundation winrt-Windows.Storage winrt-Windows.Foundation.Collections
  py -m PyInstaller --noconfirm --onefile --windowed --name AppLock --icon applock.ico --hidden-import pystray._win32 --collect-all winrt AppLock.py
