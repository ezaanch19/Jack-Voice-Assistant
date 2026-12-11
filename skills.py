"""
Extra voice commands for the assistant: files & storage, system, windows & keyboard,
media, web, and utilities.

Each skill is a function  skill(a, cmd) -> bool  that returns True if it handled the command.
`a` is the Assistant (gives speak / listen / confirm / resolve_folder ...).
`dispatch` tries them in order, so put more specific skills first.
"""

import ast
import ctypes
import datetime
import json
import operator
import os
import random
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
import xml.etree.ElementTree as ET

HOME = os.path.expanduser("~")
FILE_SEARCH_ROOTS = [HOME, "D:\\"]
FILE_SEARCH_SECONDS = 20
SKIP_DIRS = {"windows", "program files", "program files (x86)", "programdata", "appdata",
             "$recycle.bin", "system volume information", "node_modules", "__pycache__",
             ".git", "venv", ".venv", "site-packages", "packagecache", ".gradle", "obj", "jbr"}
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) VoiceAssistant/1.0"

SKILLS = []
FALLBACKS = []  # broad patterns ("what is ...", "go to ...") tried only after everything else


def skill(fn):
    SKILLS.append(fn)
    return fn


def fallback(fn):
    FALLBACKS.append(fn)
    return fn


def media_key(vk_code, times=1):
    for _ in range(times):
        ctypes.windll.user32.keybd_event(vk_code, 0, 0, 0)
        ctypes.windll.user32.keybd_event(vk_code, 0, 2, 0)


def dispatch(a, cmd):
    for fn in SKILLS + FALLBACKS:
        try:
            if fn(a, cmd):
                return True
        except Exception as e:  # one broken command shouldn't kill the assistant
            a.speak(f"Something went wrong: {e}")
            return True
    return False


# ======================================================================
# helpers
# ======================================================================
def spoken_filename(text):
    """'notes dot txt' -> 'notes.txt'"""
    text = re.sub(r"\s+dot\s+", ".", text.strip())
    return text.strip(" .'\"")


def human_size(n):
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024


def known_folder(name):
    """Real location of Desktop/Documents/... (they are often moved into OneDrive)."""
    reg_names = {"desktop": "Desktop", "documents": "Personal", "pictures": "My Pictures",
                 "music": "My Music", "videos": "My Video",
                 "downloads": "{374DE290-123F-4565-9164-39C4925E467B}"}
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
            path = os.path.expandvars(winreg.QueryValueEx(k, reg_names[name])[0])
            if os.path.isdir(path):
                return path
    except (OSError, KeyError):
        pass
    return os.path.join(HOME, name.title())


def fetch(url, timeout=8, user_agent=USER_AGENT):
    req = urllib.request.Request(url, headers={"User-Agent": user_agent})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="replace")


def find_items(query, roots=None, dirs=True, files=True, limit=10):
    """Search the PC for files/folders whose name contains every word of `query`.
    Newest first. Stops after FILE_SEARCH_SECONDS."""
    q = spoken_filename(query).lower()
    words = [w for w in re.split(r"[\s._-]+", q) if w]
    if not words:
        return []
    results, deadline = [], time.time() + FILE_SEARCH_SECONDS
    for root in roots or FILE_SEARCH_ROOTS:
        for dirpath, dirnames, filenames in os.walk(root):
            if time.time() > deadline:
                break
            dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIRS and not d.startswith(".")]
            names = (dirnames if dirs else []) + (filenames if files else [])
            for n in names:
                low = n.lower()
                if all(w in low for w in words):
                    results.append(os.path.join(dirpath, n))
    def rank(p):
        name = os.path.basename(p).lower()
        stem = os.path.splitext(name)[0]
        return (name != q and stem != q,               # exact name first
                not p.lower().startswith(HOME.lower()),  # then your own user folders
                p.count(os.sep),                         # then shallow paths
                -os.path.getmtime(p) if os.path.exists(p) else 0)  # then newest
    results = sorted(dict.fromkeys(results), key=rank)
    return results[:limit]


def pick_item(a, query, dirs=True, files=True):
    a.speak(f"Searching for {query}...")
    found = find_items(query, dirs=dirs, files=files)
    if not found:
        a.speak(f"I couldn't find anything called {query}.")
        return None
    if len(found) > 1:
        print("  Matches:\n" + "\n".join(f"   {i + 1}. {p}" for i, p in enumerate(found)))
    return found[0]


def popup(text, title="Jack"):
    """Non-blocking Windows message box (used by timers/reminders)."""
    threading.Thread(target=lambda: ctypes.windll.user32.MessageBoxW(0, text, title, 0x40 | 0x40000),
                     daemon=True).start()


def alert(text):
    try:
        import winsound
        for _ in range(3):
            winsound.Beep(1000, 300)
    except Exception:
        pass
    popup(text)


def hotkey(*keys):
    import pyautogui
    pyautogui.hotkey(*keys)


def run_ps(command):
    return subprocess.run(["powershell", "-NoProfile", "-Command", command],
                          capture_output=True, text=True, creationflags=0x08000000)


# ======================================================================
# FILES & STORAGE
# ======================================================================
@skill
def storage(a, cmd):
    if not re.search(r"\b(storage|disk space|free space|space left|drive space|hard disk)\b", cmd) \
            or re.search(r"\b(largest|biggest|taking|settings)\b", cmd):
        return False
    parts = []
    for letter in "CDEFGHIJ":
        root = f"{letter}:\\"
        if os.path.exists(root):
            try:
                u = shutil.disk_usage(root)
            except OSError:
                continue
            parts.append(f"Drive {letter} has {human_size(u.free)} free of {human_size(u.total)}")
    a.speak(". ".join(parts) + ".")
    return True


@skill
def largest_files(a, cmd):
    m = re.search(r"\b(?:largest|biggest) files?(?: in| on)? ?(.*)$", cmd) or \
        re.search(r"what(?:'s| is) taking (?:up )?space(?: in| on)? ?(.*)$", cmd)
    if not m:
        return False
    where = m.group(1).strip()
    folder = a.resolve_folder(where) if where else HOME
    if not folder:
        a.speak(f"I couldn't find the folder {where}.")
        return True
    a.speak(f"Checking {os.path.basename(folder.rstrip(os.sep)) or folder}...")
    sizes, deadline = [], time.time() + FILE_SEARCH_SECONDS
    for dirpath, dirnames, filenames in os.walk(folder):
        if time.time() > deadline:
            break
        dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIRS]
        for f in filenames:
            p = os.path.join(dirpath, f)
            try:
                sizes.append((os.path.getsize(p), p))
            except OSError:
                pass
    sizes.sort(reverse=True)
    top = sizes[:5]
    for s, p in top:
        print(f"   {human_size(s):>10}  {p}")
    a.speak("The largest are: " + ", ".join(f"{os.path.basename(p)}, {human_size(s)}" for s, p in top))
    return True


@skill
def find_file(a, cmd):
    m = re.match(r"^(?:find|search for|search|locate|where is|where's) (?:the |my )?(?:file|document|folder) (?:called |named )?(.+)$", cmd) \
        or re.match(r"^(?:find|locate) (?:the |my )?(.+?) (?:file|document)$", cmd)
    if not m:
        return False
    path = pick_item(a, m.group(1))
    if path:
        a.speak(f"Found {os.path.basename(path)}. Showing it in File Explorer.")
        subprocess.Popen(f'explorer /select,"{path}"')
    return True


@skill
def open_file(a, cmd):
    m = re.match(r"^open (?:the |my )?(?:file|document|pdf|photo|picture|video) (?:called |named )?(.+)$", cmd) \
        or re.match(r"^open (?:the |my )?(.+?) (?:file|document)$", cmd)
    if not m:
        return False
    path = pick_item(a, m.group(1), dirs=False)
    if path:
        a.speak(f"Opening {os.path.basename(path)}")
        os.startfile(path)
    return True


@skill
def latest_download(a, cmd):
    if not re.search(r"\b(latest|last|recent|newest) download", cmd):
        return False
    dl = known_folder("downloads")
    files = [os.path.join(dl, f) for f in os.listdir(dl) if os.path.isfile(os.path.join(dl, f))]
    if not files:
        a.speak("Your Downloads folder is empty.")
        return True
    newest = max(files, key=os.path.getmtime)
    a.speak(f"Opening {os.path.basename(newest)}")
    os.startfile(newest)
    return True


def _target_folder(a, where):
    if not where:
        return known_folder("desktop")
    return a.resolve_folder(where)


@skill
def create_folder(a, cmd):
    m = re.match(r"^(?:create|make) (?:a )?(?:new )?folder(?: called| named)? (.+?)(?: (?:in|on|inside) (.+))?$", cmd)
    if not m:
        return False
    name, where = spoken_filename(m.group(1)), m.group(2)
    parent = _target_folder(a, where)
    if not parent:
        a.speak(f"I couldn't find {where}.")
        return True
    path = os.path.join(parent, name)
    os.makedirs(path, exist_ok=True)
    a.speak(f"Created folder {name} in {os.path.basename(parent.rstrip(os.sep))}")
    os.startfile(parent)
    return True


@skill
def create_file(a, cmd):
    m = re.match(r"^(?:create|make) (?:a )?(?:new )?(text |word |python |html |excel )?file(?: called| named)? (.+?)(?: (?:in|on|inside) (.+))?$", cmd)
    if not m:
        return False
    kind = (m.group(1) or "text ").strip()
    name, where = spoken_filename(m.group(2)), m.group(3)
    if "." not in name:
        name += {"text": ".txt", "word": ".docx", "python": ".py", "html": ".html", "excel": ".xlsx"}[kind]
    parent = _target_folder(a, where)
    if not parent:
        a.speak(f"I couldn't find {where}.")
        return True
    path = os.path.join(parent, name)
    if os.path.exists(path):
        a.speak(f"{name} already exists. Opening it.")
    else:
        open(path, "a").close()
        a.speak(f"Created {name} in {os.path.basename(parent.rstrip(os.sep))}")
    if not name.endswith((".docx", ".xlsx")):  # empty Office files can't be opened
        os.startfile(path)
    return True


@skill
def delete_item(a, cmd):
    m = re.match(r"^(?:delete|remove|trash) (?:the |my )?(file|folder)? ?(?:called |named )?(.+)$", cmd)
    if not m or re.search(r"\b(temp|temporary|recycle)\b", cmd):
        return False
    kind, query = m.group(1), m.group(2)
    path = pick_item(a, query, dirs=kind != "file", files=kind != "folder")
    if path and a.confirm(f"Move {path} to the recycle bin?"):
        from send2trash import send2trash
        send2trash(path)
        a.speak("Moved to the recycle bin. You can restore it from there.")
    elif path:
        a.speak("Okay, I left it alone.")
    return True


@skill
def rename_item(a, cmd):
    m = re.match(r"^rename (?:the )?(?:file |folder )?(.+?) (?:to|as) (.+)$", cmd)
    if not m:
        return False
    path = pick_item(a, m.group(1))
    if not path:
        return True
    new = spoken_filename(m.group(2))
    ext = os.path.splitext(path)[1]
    if os.path.isfile(path) and not os.path.splitext(new)[1]:
        new += ext
    dest = os.path.join(os.path.dirname(path), new)
    if os.path.exists(dest):
        a.speak(f"{new} already exists there.")
    elif a.confirm(f"Rename {os.path.basename(path)} to {new}?"):
        os.rename(path, dest)
        a.speak("Renamed.")
    return True


@skill
def move_copy(a, cmd):
    m = re.match(r"^(move|copy) (?:the )?(?:file |folder )?(.+?) (?:to|into) (?:the |my )?(.+)$", cmd)
    if not m or m.group(2) in ("this", "that", "it"):
        return False
    action, query, where = m.groups()
    path = pick_item(a, query)
    if not path:
        return True
    dest_dir = a.resolve_folder(where.replace(" folder", ""))
    if not dest_dir:
        a.speak(f"I couldn't find the folder {where}.")
        return True
    if not a.confirm(f"{action.title()} {os.path.basename(path)} to {dest_dir}?"):
        return True
    dest = os.path.join(dest_dir, os.path.basename(path))
    if action == "move":
        shutil.move(path, dest)
    elif os.path.isdir(path):
        shutil.copytree(path, dest, dirs_exist_ok=True)
    else:
        shutil.copy2(path, dest)
    a.speak(f"Done. {action.title()}d to {os.path.basename(dest_dir.rstrip(os.sep))}.")
    return True


@skill
def recycle_bin(a, cmd):
    if "recycle bin" not in cmd and "trash" not in cmd.split():
        return False
    if re.search(r"\b(empty|clear|clean)\b", cmd):
        if a.confirm("Empty the recycle bin? Files in it will be deleted forever."):
            run_ps("Clear-RecycleBin -Force -ErrorAction SilentlyContinue")
            a.speak("Recycle bin emptied.")
    else:
        a.speak("Opening the recycle bin")
        subprocess.Popen("explorer shell:RecycleBinFolder")
    return True


@skill
def clean_temp(a, cmd):
    if not re.search(r"\b(clean|clear|delete) (?:the )?(temp|temporary|junk)", cmd):
        return False
    temp = os.environ.get("TEMP")
    if not temp or not a.confirm("Delete temporary files? Files that are in use will be skipped."):
        return True
    freed = 0
    for entry in os.scandir(temp):
        try:
            size = entry.stat().st_size if entry.is_file() else 0
            shutil.rmtree(entry.path) if entry.is_dir() else os.remove(entry.path)
            freed += size
        except OSError:
            pass
    a.speak(f"Cleaned up about {human_size(freed)} of temporary files.")
    return True


# ======================================================================
# SYSTEM
# ======================================================================
@skill
def battery(a, cmd):
    if not re.search(r"\b(battery|charging|charge level)\b", cmd) or "settings" in cmd:
        return False
    import psutil
    b = psutil.sensors_battery()
    if not b:
        a.speak("This PC doesn't have a battery.")
    else:
        state = "and charging" if b.power_plugged else "on battery"
        a.speak(f"Battery is at {b.percent:.0f} percent {state}.")
    return True


@skill
def cpu_ram(a, cmd):
    if not re.search(r"\b(cpu|processor|ram|memory|system status|system info|pc status|performance)\b", cmd):
        return False
    import platform
    import psutil
    cpu = psutil.cpu_percent(interval=1)
    mem = psutil.virtual_memory()
    a.speak(f"CPU usage is {cpu:.0f} percent. Memory usage is {mem.percent:.0f} percent, "
            f"{human_size(mem.used)} of {human_size(mem.total)}.")
    if "info" in cmd:
        a.speak(f"You're running {platform.system()} {platform.release()} on {os.cpu_count()} processor threads.")
    return True


@skill
def running_apps(a, cmd):
    if not re.search(r"\b(running apps|running programs|what's running|what is running|list processes|open apps)\b", cmd):
        return False
    import psutil
    usage = {}
    for p in psutil.process_iter(["name", "memory_info"]):
        try:
            name = p.info["name"].replace(".exe", "")
            usage[name] = usage.get(name, 0) + p.info["memory_info"].rss
        except (psutil.Error, TypeError, AttributeError):
            pass
    top = sorted(usage.items(), key=lambda x: -x[1])[:6]
    for n, m in top:
        print(f"   {human_size(m):>10}  {n}")
    a.speak("Using the most memory: " + ", ".join(n for n, _ in top))
    return True


@skill
def ip_internet(a, cmd):
    if re.search(r"\b(ip address|my ip)\b", cmd):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            local = s.getsockname()[0]
        except OSError:
            local = "unknown"
        finally:
            s.close()
        msg = f"Your local IP address is {local}."
        if "public" in cmd:
            try:
                msg += f" Your public IP is {fetch('https://api.ipify.org', 5).strip()}."
            except Exception:
                msg += " I couldn't get your public IP."
        a.speak(msg)
        return True
    if re.search(r"\b(internet|online|connected)\b", cmd) and re.search(r"\b(check|am i|is|working)\b", cmd):
        try:
            urllib.request.urlopen("https://www.google.com", timeout=4)
            a.speak("Yes, you're connected to the internet.")
        except Exception:
            a.speak("No, the internet doesn't seem to be working.")
        return True
    return False


@skill
def volume_set(a, cmd):
    m = re.search(r"\b(?:set )?volume (?:to |at )?(\d{1,3})\s*(?:percent|%)?$", cmd)
    if not m:
        return False
    level = max(0, min(100, int(m.group(1))))
    media_key(0xAE, 50)          # all the way down (each press = 2%)
    media_key(0xAF, level // 2)  # back up to the level
    a.speak(f"Volume set to {level} percent")
    return True


@skill
def brightness(a, cmd):
    if "brightness" not in cmd and "screen brighter" not in cmd and "screen darker" not in cmd:
        return False
    cur = run_ps("(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness).CurrentBrightness").stdout.strip()
    if not cur.isdigit():
        a.speak("I can't change the brightness of this screen. That usually only works on laptops.")
        return True
    m = re.search(r"(\d{1,3})", cmd)
    if m:
        level = int(m.group(1))
    elif re.search(r"\b(up|increase|raise|brighter|more)\b", cmd):
        level = int(cur) + 20
    elif re.search(r"\b(down|decrease|lower|darker|less|dim)\b", cmd):
        level = int(cur) - 20
    else:
        a.speak(f"Brightness is at {cur} percent.")
        return True
    level = max(0, min(100, level))
    run_ps(f"(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods)"
           f" | Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{{Timeout=1;Brightness={level}}}")
    a.speak(f"Brightness set to {level} percent")
    return True


@skill
def dark_mode(a, cmd):
    m = re.search(r"\b(dark|light) (?:mode|theme)\b", cmd)
    if not m:
        return False
    import winreg
    light = 0 if m.group(1) == "dark" else 1
    if "off" in cmd.split():
        light = 1 - light
    key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                         r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", 0, winreg.KEY_SET_VALUE)
    winreg.SetValueEx(key, "AppsUseLightTheme", 0, winreg.REG_DWORD, light)
    winreg.SetValueEx(key, "SystemUsesLightTheme", 0, winreg.REG_DWORD, light)
    winreg.CloseKey(key)
    a.speak("Switched to " + ("light" if light else "dark") + " mode")
    return True


@skill
def power(a, cmd):
    if re.search(r"\b(sleep|hibernate)\b", cmd) and re.search(r"\b(pc|computer|laptop|mode|go to)\b", cmd):
        if a.confirm("Put the computer to sleep?"):
            a.speak("Going to sleep")
            subprocess.run("rundll32.exe powrprof.dll,SetSuspendState 0,1,0", creationflags=0x08000000)
        return True
    if re.search(r"\b(sign out|log out|logout|log off)\b", cmd):
        if a.confirm("Sign out of Windows? Unsaved work will be lost."):
            subprocess.run("shutdown /l", creationflags=0x08000000)
        return True
    return False


SETTINGS_PAGES = {
    "wifi": "network-wifi", "wi-fi": "network-wifi", "network": "network", "internet": "network",
    "bluetooth": "bluetooth", "display": "display", "sound": "sound", "battery": "batterysaver",
    "power": "powersleep", "update": "windowsupdate", "updates": "windowsupdate",
    "apps": "appsfeatures", "storage": "storagesense", "wallpaper": "personalization-background",
    "background": "personalization-background", "theme": "themes", "mouse": "mousetouchpad",
    "keyboard": "typing", "printer": "printers", "privacy": "privacy", "notifications": "notifications",
    "date": "dateandtime", "time": "dateandtime", "language": "regionlanguage", "accounts": "yourinfo",
    "default apps": "defaultapps", "camera": "privacy-webcam", "microphone": "privacy-microphone",
}


@skill
def settings_page(a, cmd):
    if re.search(r"\b(check for|install|windows) updates?\b", cmd):
        a.speak("Opening Windows Update")
        os.startfile("ms-settings:windowsupdate")
        return True
    m = re.search(r"\b(?:open )?(.+?) settings\b", cmd)
    if not m:
        return False
    words = " ".join(w for w in m.group(1).split() if w not in ("open", "the", "my", "go", "to"))
    page = SETTINGS_PAGES.get(words) or next((v for k, v in SETTINGS_PAGES.items() if k in words.split()), None)
    if not page:
        return False
    a.speak(f"Opening {words} settings")
    os.startfile(f"ms-settings:{page}")
    return True


# ======================================================================
# WINDOWS, KEYBOARD & MEDIA
# ======================================================================
WINDOW_ACTIONS = [
    (r"\b(minimi[sz]e all|show (?:the )?desktop|hide all windows)\b", ("win", "d"), "Showing the desktop"),
    (r"\bminimi[sz]e\b", ("win", "down"), "Minimized"),
    (r"\bmaximi[sz]e\b", ("win", "up"), "Maximized"),
    (r"\b(switch|next|change) (window|app)\b", ("alt", "tab"), "Switched window"),
    (r"\bclose (?:this |the )?(window|app)\b", ("alt", "f4"), "Closed the window"),
    (r"\b(snap|move) (?:window )?left\b", ("win", "left"), "Snapped left"),
    (r"\b(snap|move) (?:window )?right\b", ("win", "right"), "Snapped right"),
    (r"\btask view\b", ("win", "tab"), "Task view"),
    (r"\bnew tab\b", ("ctrl", "t"), "New tab"),
    (r"\bclose (?:this )?tab\b", ("ctrl", "w"), "Closed tab"),
    (r"\b(reopen|restore) (?:the )?(?:closed |last )?tab\b", ("ctrl", "shift", "t"), "Reopened tab"),
    (r"\bnext tab\b", ("ctrl", "tab"), "Next tab"),
    (r"\bprevious tab\b", ("ctrl", "shift", "tab"), "Previous tab"),
    (r"\b(refresh|reload)\b", ("f5",), "Refreshed"),
    (r"^(?:go )?back$", ("alt", "left"), "Going back"),
    (r"^(?:go )?forward$", ("alt", "right"), "Going forward"),
    (r"^undo\b", ("ctrl", "z"), "Undone"),
    (r"^redo\b", ("ctrl", "y"), "Redone"),
    (r"^copy( this| that| it)?$", ("ctrl", "c"), "Copied"),
    (r"^cut( this| that| it)?$", ("ctrl", "x"), "Cut"),
    (r"^paste( it)?$", ("ctrl", "v"), "Pasted"),
    (r"^select all$", ("ctrl", "a"), "Selected all"),
    (r"^save( this| it| file)?$", ("ctrl", "s"), "Saved"),
    (r"\bzoom in\b", ("ctrl", "+"), "Zoomed in"),
    (r"\bzoom out\b", ("ctrl", "-"), "Zoomed out"),
    (r"\b(open )?(start menu|start)$", ("win",), "Start menu"),
    (r"\bclipboard history\b", ("win", "v"), "Clipboard history"),
    (r"\bemoji\b", ("win", "."), "Emoji panel"),
    (r"\b(open )?run (?:box|dialog)\b", ("win", "r"), "Run box"),
]


@skill
def window_keys(a, cmd):
    for pattern, keys, said in WINDOW_ACTIONS:
        if re.search(pattern, cmd):
            hotkey(*keys)
            a.speak(said)
            return True
    return False


@skill
def scroll(a, cmd):
    m = re.match(r"^scroll (up|down)(?: (a lot|more))?$", cmd)
    if not m:
        return False
    import pyautogui
    amount = 1500 if m.group(2) else 500
    pyautogui.scroll(amount if m.group(1) == "up" else -amount)
    return True


@skill
def type_text(a, cmd):
    m = re.match(r"^(?:type|write|dictate) (.+)$", cmd)
    if not m or re.match(r"^(?:a |an )?(?:new )?(note|email|mail)\b", m.group(1)):
        return False
    import pyautogui
    text = m.group(1)
    text = re.sub(r"\s*\b(full stop|period)\b", ".", text)
    text = re.sub(r"\s*\bcomma\b", ",", text)
    text = re.sub(r"\s*\bquestion mark\b", "?", text)
    text = re.sub(r"\s*\b(new line|next line)\b\s*", "\n", text)
    time.sleep(0.3)
    pyautogui.write(text, interval=0.01)
    return True


KEY_NAMES = {"control": "ctrl", "windows": "win", "window": "win", "escape": "esc", "return": "enter",
             "delete": "delete", "backspace": "backspace", "back space": "backspace", "space": "space",
             "page up": "pageup", "page down": "pagedown", "print screen": "printscreen",
             "caps lock": "capslock", "up arrow": "up", "down arrow": "down", "left arrow": "left",
             "right arrow": "right", "plus": "+", "minus": "-"}


@skill
def press_key(a, cmd):
    m = re.match(r"^(?:press|hit) (.+)$", cmd)
    if not m:
        return False
    text = m.group(1)
    for spoken, key in sorted(KEY_NAMES.items(), key=lambda kv: -len(kv[0])):
        text = re.sub(rf"\b{spoken}\b", key, text)
    keys = [k for k in re.split(r"\s+(?:and|plus)\s+|\s+|\+", text) if k]
    times = 1
    if len(keys) >= 3 and keys[-1] == "times" and keys[-2].isdigit():
        times, keys = int(keys[-2]), keys[:-2]
    import pyautogui
    bad = [k for k in keys if k not in pyautogui.KEYBOARD_KEYS]
    if bad:
        a.speak(f"I don't know the key {' '.join(bad)}.")
        return True
    for _ in range(min(times, 50)):
        pyautogui.hotkey(*keys)
    return True


@skill
def media(a, cmd):
    if re.fullmatch(r"(pause|resume|play|stop)( music| song| video| media)?|play pause", cmd):
        media_key(0xB3)
        a.speak("Done")
        return True
    if re.fullmatch(r"(next|skip)( song| track| video)?", cmd):
        media_key(0xB0)
        return True
    if re.fullmatch(r"previous( song| track| video)?", cmd):
        media_key(0xB1)
        return True
    return False


# ======================================================================
# WEB
# ======================================================================
SEARCH_SITES = {
    "youtube": "https://www.youtube.com/results?search_query={}",
    "google": "https://www.google.com/search?q={}",
    "amazon": "https://www.amazon.com/s?k={}",
    "github": "https://github.com/search?q={}",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search={}",
    "stack overflow": "https://stackoverflow.com/search?q={}",
    "reddit": "https://www.reddit.com/search/?q={}",
    "images": "https://www.google.com/search?tbm=isch&q={}",
    "maps": "https://www.google.com/maps/search/{}",
    "news": "https://news.google.com/search?q={}",
    "spotify": "https://open.spotify.com/search/{}",
}


@skill
def search_on_site(a, cmd):
    m = re.match(r"^(?:search|look up|find)(?: for)? (.+) on (youtube|google|amazon|github|wikipedia|stack overflow|reddit|images|maps|news|spotify)$", cmd)
    if not m:
        return False
    query, site = m.groups()
    a.speak(f"Searching {site} for {query}")
    webbrowser.open(SEARCH_SITES[site].format(urllib.parse.quote(query)))
    return True


@skill
def go_to_website(a, cmd):
    m = re.match(r"^(?:go to|open|visit|browse) (?:the )?(?:website )?([a-z0-9\- ]+?(?:\.| dot )(?:com|org|net|io|ai|dev|edu|gov|co|in|pk|uk|me|app)(?:\.[a-z]{2})?)(?:/\S*)?$", cmd)
    if m:
        domain = re.sub(r"\s+dot\s+", ".", m.group(1)).replace(" ", "")
        a.speak(f"Opening {domain}")
        webbrowser.open("https://" + domain)
        return True
    return False


@fallback
def go_to_any_site(a, cmd):
    m = re.match(r"^go to (?:the )?(?:website )?(.+)$", cmd)
    if m:
        # DuckDuckGo's "!ducky" jumps straight to the first result
        a.speak(f"Going to {m.group(1)}")
        webbrowser.open("https://duckduckgo.com/?q=" + urllib.parse.quote("!ducky " + m.group(1)))
        return True
    return False


@skill
def directions(a, cmd):
    m = re.match(r"^(?:directions to|navigate to|how do i get to|show me (?:the )?(?:way|route) to) (.+)$", cmd) \
        or re.match(r"^(?:show|find) (.+) on (?:the )?map$", cmd)
    if not m:
        return False
    place = m.group(1)
    a.speak(f"Showing {place} on Google Maps")
    webbrowser.open("https://www.google.com/maps/search/" + urllib.parse.quote(place))
    return True


@skill
def weather(a, cmd):
    if not re.search(r"\b(weather|temperature|forecast)\b", cmd) or "settings" in cmd:
        return False
    m = re.search(r"\b(?:weather|temperature|forecast)\b.*?\b(?:in|at|for|of) ([a-z][a-z ]*?)(?: today| tomorrow| now| like| right now)?$", cmd)
    city = (m.group(1) if m else "").strip()
    try:
        text = fetch(f"https://wttr.in/{urllib.parse.quote(city)}?m&format=%C,+%t,+feels+like+%f,+humidity+%h",
                     user_agent="curl/8.0")  # wttr.in returns plain text only to command-line clients
        if "unknown location" in text.lower() or len(text) > 200:
            raise ValueError
        text = text.replace("+", "").replace("°C", " degrees")
        a.speak(f"Weather{' in ' + city if city else ''}: {text.strip()}")
    except Exception:
        a.speak("I couldn't get the weather. Opening it in the browser.")
        webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote(f"weather {city}"))
    return True


@skill
def news(a, cmd):
    if not re.search(r"\b(news|headlines)\b", cmd) or re.search(r"\b(search|open|go to)\b", cmd):
        return False
    m = re.search(r"\b(?:news|headlines)\b.*?\b(?:about|on|for) ([a-z0-9][a-z0-9 ]*?)(?: today| now)?$", cmd)
    topic = m.group(1) if m else None
    url = ("https://news.google.com/rss/search?hl=en&q=" + urllib.parse.quote(topic)) if topic \
        else "https://news.google.com/rss?hl=en"
    try:
        items = ET.fromstring(fetch(url)).findall("./channel/item")[:5]
        titles = [re.sub(r"\s+-\s+[^-]+$", "", i.findtext("title")) for i in items]
    except Exception:
        titles = []
    if not titles:
        a.speak("I couldn't load the news right now.")
        return True
    a.speak("Here are the top headlines.")
    for t in titles:
        a.speak(t)
    return True


@skill
def translate(a, cmd):
    m = re.match(r"^translate (.+?) (?:to|into) ([a-z]+)$", cmd)
    if not m:
        return False
    text, lang = m.groups()
    codes = {"urdu": "ur", "hindi": "hi", "arabic": "ar", "english": "en", "french": "fr", "spanish": "es",
             "german": "de", "chinese": "zh-CN", "japanese": "ja", "turkish": "tr", "russian": "ru",
             "punjabi": "pa", "italian": "it", "korean": "ko", "portuguese": "pt", "persian": "fa"}
    code = codes.get(lang, lang[:2])
    a.speak(f"Translating to {lang}")
    webbrowser.open(f"https://translate.google.com/?sl=auto&tl={code}&text={urllib.parse.quote(text)}&op=translate")
    return True


@skill
def compose_email(a, cmd):
    m = re.match(r"^(?:write|compose|send|new) (?:an )?(?:email|mail)(?: to (.+))?$", cmd)
    if not m:
        return False
    to = (m.group(1) or "").replace(" at ", "@").replace(" dot ", ".").replace(" ", "")
    a.speak("Opening a new email in Gmail" + (f" to {m.group(1)}" if to else ""))
    webbrowser.open("https://mail.google.com/mail/?view=cm&to=" + urllib.parse.quote(to))
    return True


# ======================================================================
# UTILITIES
# ======================================================================
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow, ast.Mod: operator.mod, ast.USub: operator.neg, ast.UAdd: operator.pos}


def _safe_eval(node):
    if isinstance(node, ast.Expression):
        return _safe_eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        if isinstance(node.op, ast.Pow) and abs(_safe_eval(node.right)) > 100:
            raise ValueError("too big")
        return _OPS[type(node.op)](_safe_eval(node.left), _safe_eval(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_safe_eval(node.operand))
    if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "sqrt" and len(node.args) == 1:
        return _safe_eval(node.args[0]) ** 0.5
    raise ValueError("not math")


@skill
def calculate(a, cmd):
    m = re.match(r"^(?:calculate|compute|what is|what's|how much is|solve) (.+?)\??$", cmd)
    if not m:
        return False
    expr = " " + re.sub(r"\bthe\b", " ", m.group(1).lower()) + " "
    for words, sym in [(r"square root of (\d+(?:\.\d+)?)", r"sqrt(\1)"), (r"(\d+(?:\.\d+)?) squared", r"(\1**2)"),
                       (r"(\d+(?:\.\d+)?) cubed", r"(\1**3)"), (r"(\d+(?:\.\d+)?) percent of", r"\1/100*"),
                       (r"to the power of|raised to|power", "**"), (r"multiplied by|times|into| x ", "*"),
                       (r"divided by|over", "/"), (r"plus|add", "+"), (r"minus|subtract", "-"),
                       (r"mod(?:ulo)?", "%"), (r"×", "*"), (r"÷", "/")]:
        expr = re.sub(words, sym, expr)
    expr = expr.replace(",", "").strip()
    if not re.fullmatch(r"[\d\s.+\-*/%()sqrt]+", expr) or not re.search(r"\d", expr) \
            or not re.search(r"[+\-*/%]|sqrt", expr):
        return False  # not maths: let "what is ..." fall through to the encyclopedia
    try:
        result = _safe_eval(ast.parse(expr, mode="eval"))
    except ZeroDivisionError:
        a.speak("You can't divide by zero.")
        return True
    except Exception:
        return False
    result = round(result, 6)
    if float(result).is_integer():
        result = int(result)
    a.speak(f"The answer is {result}")
    return True


@fallback
def wiki_answer(a, cmd):
    m = re.match(r"^(?:who is|who was|what is|what are|what was|tell me about|wikipedia|define) (?:a |an |the )?(.+?)\??$", cmd)
    if not m or (getattr(a, "_allow_ai", False) and a.ai_ready()):
        return False  # with AI set up, Claude answers questions instead of Wikipedia
    query = m.group(1)
    try:
        hits = json.loads(fetch("https://en.wikipedia.org/w/api.php?action=opensearch&limit=1&format=json&search="
                                + urllib.parse.quote(query)))
        title = hits[1][0]
        summary = json.loads(fetch("https://en.wikipedia.org/api/rest_v1/page/summary/"
                                   + urllib.parse.quote(title.replace(" ", "_"))))
        extract = summary.get("extract", "")
        if not extract or summary.get("type") == "disambiguation":
            raise ValueError
        sentences = re.split(r"(?<=[.!?])\s+", extract)
        a.speak(" ".join(sentences[:2]))
    except Exception:
        a.speak(f"Searching the web for {query}")
        webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote(query))
    return True


def _parse_duration(text):
    total = 0
    for num, unit in re.findall(r"(\d+(?:\.\d+)?|an?|one|half an?)\s*(second|sec|minute|min|hour|hr)s?", text):
        n = {"a": 1, "an": 1, "one": 1}.get(num, None)
        if num.startswith("half"):
            n = 0.5
        n = float(num) if n is None else n
        total += n * {"s": 1, "m": 60, "h": 3600}[unit[0]]
    return total


def _say_duration(sec):
    if sec >= 3600:
        return f"{sec / 3600:g} hour" + ("s" if sec != 3600 else "")
    if sec >= 60:
        return f"{sec / 60:g} minute" + ("s" if sec != 60 else "")
    return f"{sec:g} seconds"


@skill
def timer(a, cmd):
    if not re.search(r"\btimer\b", cmd) and not re.match(r"^remind me", cmd):
        return False
    m = re.match(r"^remind me (?:to )?(.+?) in (.+)$", cmd) or re.match(r"^remind me in (.+?) to (.+)$", cmd)
    if m and cmd.startswith("remind me in"):
        when, what = m.groups()
    elif m:
        what, when = m.groups()
    else:
        what, when = "Time's up!", cmd
    seconds = _parse_duration(when)
    if not seconds:
        a.speak("For how long? For example, set a timer for 5 minutes.")
        return True
    message = what if what == "Time's up!" else f"Reminder: {what}"
    threading.Timer(seconds, alert, args=(message,)).start()
    a.speak(f"Okay, I'll alert you in {_say_duration(seconds)}.")
    return True


@skill
def alarm(a, cmd):
    m = re.search(r"\balarm (?:for |at )?(\d{1,2})(?:[:. ](\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?", cmd)
    if not m:
        return False
    hour, minute = int(m.group(1)), int(m.group(2) or 0)
    ampm = (m.group(3) or "").replace(".", "")
    if ampm == "pm" and hour < 12:
        hour += 12
    if ampm == "am" and hour == 12:
        hour = 0
    now = datetime.datetime.now()
    at = now.replace(hour=hour % 24, minute=minute, second=0, microsecond=0)
    if at <= now:
        at += datetime.timedelta(days=1)
    threading.Timer((at - now).total_seconds(), alert, args=(f"Alarm! It's {at:%I:%M %p}",)).start()
    a.speak(f"Alarm set for {at:%I:%M %p}. Keep me running so I can ring it.")
    return True


@skill
def read_notes(a, cmd):
    if not re.search(r"\b(read|show|what are) (?:my )?notes\b", cmd):
        return False
    if not os.path.exists(a.notes_path):
        a.speak("You don't have any notes yet.")
        return True
    with open(a.notes_path, encoding="utf-8") as f:
        notes = f.read().strip().splitlines()[-5:]
    a.speak("Your latest notes: " + ". ".join(n.split("] ", 1)[-1] for n in notes))
    return True


@skill
def clipboard(a, cmd):
    if re.search(r"\b(read|what's in|what is in) (?:my |the )?clipboard\b", cmd):
        text = run_ps("Get-Clipboard -Raw").stdout.strip()
        a.speak(("Your clipboard says: " + text[:300]) if text else "Your clipboard is empty.")
        return True
    return False


JOKES = [
    "Why do programmers prefer dark mode? Because light attracts bugs.",
    "Why did the computer go to the doctor? It had a virus.",
    "I told my computer I needed a break, and it said: no problem, I'll go to sleep.",
    "Why was the computer cold? It left its Windows open.",
    "There are 10 kinds of people: those who understand binary and those who don't.",
    "What do you call a computer that sings? A Dell.",
]


@skill
def fun(a, cmd):
    if re.search(r"\b(joke|make me laugh|something funny)\b", cmd):
        a.speak(random.choice(JOKES))
    elif re.search(r"\b(flip|toss) a coin\b", cmd):
        a.speak("It's " + random.choice(["heads", "tails"]))
    elif re.search(r"\broll (?:a )?(?:die|dice)\b", cmd):
        a.speak(f"You rolled a {random.randint(1, 6)}")
    elif m := re.match(r"^(?:say|repeat after me|repeat) (.+)$", cmd):
        a.speak(m.group(1))
    elif re.search(r"\bhow are you\b", cmd):
        a.speak("I'm running smoothly, thanks for asking! How can I help?")
    elif re.search(r"\b(thank you|thanks)\b", cmd):
        a.speak("You're welcome!")
    else:
        return False
    return True


HELP_TEXT = """
FILES & STORAGE   storage left | largest files in downloads | find file resume | open file report pdf
                  create folder photos in documents | create file notes dot txt | latest download
                  delete file old notes | rename file a to b | move/copy file x to documents
                  open / empty recycle bin | clean temp files | open <folder> folder | open d drive
SYSTEM            battery | cpu / memory / system info | running apps | my ip | check internet
                  volume up/down | set volume to 40 | mute | brightness up / 70 | dark mode / light mode
                  wifi / bluetooth / display / sound ... settings | lock | sleep | sign out
                  shut down | restart | cancel shutdown | screenshot
APPS & WINDOWS    open/close <app> | minimize | maximize | show desktop | switch window | close window
                  snap left/right | new tab | close tab | next tab | refresh | go back | zoom in/out
KEYBOARD          type <text> | press enter | press control c | press tab 3 times
                  copy | paste | cut | undo | redo | select all | save | scroll up/down
MEDIA             play <song> (YouTube) | pause | resume | next song | previous song
WEB               search <x> | search <x> on youtube/amazon/github/maps/images/reddit
                  go to instagram dot com | go to <site name> | directions to <place>
                  weather (in <city>) | news (about <topic>) | translate <text> to urdu | write email
                  who is / what is <thing> (Wikipedia answer)
UTILITIES         what time is it | date | calculate 25 times 4 | set a timer for 5 minutes
                  remind me to drink water in 20 minutes | set alarm for 7:30 am
                  take a note | read my notes | read clipboard | joke | flip a coin | roll a dice
                  exit / goodbye
"""


@skill
def help_skill(a, cmd):
    if not re.search(r"\b(help|what can you do|commands|list of commands)\b", cmd):
        return False
    print(HELP_TEXT)
    a.speak("I can manage your files and storage, control the system, windows, keyboard and media, "
            "search the web, get weather and news, answer questions, calculate, and set timers and alarms. "
            "I've printed the full list of commands.")
    return True
