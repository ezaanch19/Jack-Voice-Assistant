"""
JackSetup.exe - installer for Jack Voice Assistant.

Installs the Jack app folder (default D:\\Jack), adds shortcuts, an entry in
Settings > Apps > Installed apps, and optionally "start with Windows".
Moves an older install / data off the C: drive.

Silent install:  JackSetup.exe --silent [--dir "D:\\Jack"] [--no-launch] [--startup]
"""

import ctypes
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import zipfile
from tkinter import filedialog, messagebox, ttk

APP_VERSION = "1.0.0"
NO_WINDOW = 0x08000000
BASE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
ZIP_PATH = os.path.join(BASE_DIR, "Jack.zip")
ICON_PATH = os.path.join(BASE_DIR, "jack.ico")
DEFAULT_DIR = r"D:\Jack" if os.path.exists("D:\\") else os.path.join(os.environ["LOCALAPPDATA"], "Programs", "Jack")
OLD_INSTALL_DIR = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Jack")
OLD_DATA_DIR = os.path.join(os.environ.get("APPDATA", ""), "Jack")
START_MENU_LNK = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Jack.lnk")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\JackVoiceAssistant"
C = {"bg": "#0f172a", "panel": "#1e293b", "panel2": "#273449", "text": "#e2e8f0", "muted": "#94a3b8",
     "accent": "#38bdf8"}


# ----------------------------------------------------------------------------- helpers
def desktop_dir():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
            path = os.path.expandvars(winreg.QueryValueEx(k, "Desktop")[0])
            if os.path.isdir(path):
                return path
    except OSError:
        pass
    return os.path.join(os.path.expanduser("~"), "Desktop")


def create_shortcut(lnk_path, target, args=""):
    ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk_path}');"
          f"$s.TargetPath='{target}';$s.Arguments='{args}';$s.WorkingDirectory='{os.path.dirname(target)}';"
          f"$s.IconLocation='{target},0';$s.Description='Jack voice assistant';$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], creationflags=NO_WINDOW, capture_output=True)


def jack_running():
    out = subprocess.run('tasklist /fi "imagename eq Jack.exe" /fo csv /nh', shell=True, capture_output=True,
                         text=True, creationflags=NO_WINDOW).stdout
    return "Jack.exe" in out


def close_jack():
    subprocess.run("taskkill /im Jack.exe /f", shell=True, capture_output=True, creationflags=NO_WINDOW)
    for _ in range(20):
        if not jack_running():
            return
        time.sleep(0.25)


def is_jack_folder(path):
    return os.path.isfile(os.path.join(path, "Jack.exe"))


def pick_target(folder):
    """If the chosen folder already has other stuff in it (e.g. D:\\), install into a 'Jack' subfolder."""
    folder = os.path.abspath(folder)
    if os.path.isdir(folder) and os.listdir(folder) and not is_jack_folder(folder):
        folder = os.path.join(folder, "Jack")
    return folder


# ----------------------------------------------------------------------------- install steps
def install(target, startup=False, desktop=True, start_menu=True, progress=lambda pct, msg: None):
    import winreg
    target = pick_target(target)
    exe = os.path.join(target, "Jack.exe")

    progress(5, "Closing Jack if it's running...")
    if jack_running():
        close_jack()

    progress(10, "Copying files...")
    os.makedirs(target, exist_ok=True)
    internal = os.path.join(target, "_internal")
    if os.path.isdir(internal):  # remove old program files, keep the data folder
        shutil.rmtree(internal, ignore_errors=True)
    with zipfile.ZipFile(ZIP_PATH) as z:
        members = z.infolist()
        for i, m in enumerate(members):
            z.extract(m, target)
            if i % 50 == 0:
                progress(10 + int(70 * i / len(members)), "Copying files...")

    progress(82, "Moving your notes and settings...")
    data = os.path.join(target, "data")
    os.makedirs(data, exist_ok=True)
    if os.path.isdir(OLD_DATA_DIR) and os.path.normcase(OLD_DATA_DIR) != os.path.normcase(data):
        for name in os.listdir(OLD_DATA_DIR):
            src, dst = os.path.join(OLD_DATA_DIR, name), os.path.join(data, name)
            if os.path.isfile(src) and not os.path.exists(dst):
                shutil.copy2(src, dst)
        shutil.rmtree(OLD_DATA_DIR, ignore_errors=True)
    cfg_path = os.path.join(data, "config.json")
    try:
        with open(cfg_path, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        cfg = {}
    cfg["start_with_windows"] = startup
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)

    progress(88, "Removing the old copy from the C: drive...")
    if (os.path.normcase(OLD_INSTALL_DIR) != os.path.normcase(target) and is_jack_folder(OLD_INSTALL_DIR)):
        shutil.rmtree(OLD_INSTALL_DIR, ignore_errors=True)

    progress(92, "Creating shortcuts...")
    if start_menu:
        create_shortcut(START_MENU_LNK, exe)
    if desktop:
        create_shortcut(os.path.join(desktop_dir(), "Jack.lnk"), exe)
    size_kb = sum(os.path.getsize(os.path.join(dp, f)) for dp, _, fs in os.walk(target) for f in fs) // 1024
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as k:
        for name, value in {"DisplayName": "Jack Voice Assistant", "DisplayVersion": APP_VERSION,
                            "Publisher": "Jack Assistant", "DisplayIcon": exe, "InstallLocation": target,
                            "UninstallString": f'"{exe}" --uninstall'}.items():
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
        for name, value in {"NoModify": 1, "NoRepair": 1, "EstimatedSize": size_kb}.items():
            winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, value)
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if startup:
            winreg.SetValueEx(k, "JackVoiceAssistant", 0, winreg.REG_SZ, f'"{exe}" --autostart')
        else:
            try:
                winreg.DeleteValue(k, "JackVoiceAssistant")
            except FileNotFoundError:
                pass
    progress(100, "Done!")
    return exe


# ----------------------------------------------------------------------------- GUI
class SetupWindow:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Jack Setup")
        self.root.configure(bg=C["bg"])
        self.root.resizable(False, False)
        try:
            self.root.iconbitmap(ICON_PATH)
        except tk.TclError:
            pass
        r = self.root
        tk.Label(r, text="Install Jack Voice Assistant", font=("Segoe UI Semibold", 16), fg=C["text"],
                 bg=C["bg"]).pack(anchor="w", padx=24, pady=(20, 2))
        tk.Label(r, text="Your voice assistant for Windows. Choose where to install it.", font=("Segoe UI", 10),
                 fg=C["muted"], bg=C["bg"]).pack(anchor="w", padx=24)

        box = tk.Frame(r, bg=C["panel"], padx=16, pady=14)
        box.pack(fill="x", padx=24, pady=16)
        tk.Label(box, text="Install folder", font=("Segoe UI", 10), fg=C["text"], bg=C["panel"]).pack(anchor="w")
        row = tk.Frame(box, bg=C["panel"])
        row.pack(fill="x", pady=(4, 10))
        self.dir_var = tk.StringVar(value=DEFAULT_DIR)
        tk.Entry(row, textvariable=self.dir_var, bg=C["panel2"], fg=C["text"], insertbackground=C["text"],
                 relief="flat", font=("Segoe UI", 10), width=42).pack(side="left", ipady=5, fill="x", expand=True)
        tk.Button(row, text="Browse...", command=self.browse, relief="flat", bd=0, padx=10, pady=4,
                  bg=C["panel2"], fg=C["text"], font=("Segoe UI", 10)).pack(side="left", padx=(8, 0))
        self.free_lbl = tk.Label(box, text="", font=("Segoe UI", 9), fg=C["muted"], bg=C["panel"])
        self.free_lbl.pack(anchor="w")
        self.dir_var.trace_add("write", lambda *a: self.update_free())

        self.desktop = self.check(box, "Create a Desktop shortcut", True)
        self.start_menu = self.check(box, "Add to the Start menu", True)
        self.startup = self.check(box, "Start Jack when Windows starts", False)
        self.launch = self.check(box, "Open Jack when setup finishes", True)

        self.bar = ttk.Progressbar(r, length=440, mode="determinate")
        self.bar.pack(padx=24)
        self.status = tk.Label(r, text="", font=("Segoe UI", 9), fg=C["muted"], bg=C["bg"])
        self.status.pack(anchor="w", padx=24, pady=(4, 0))
        btns = tk.Frame(r, bg=C["bg"])
        btns.pack(fill="x", padx=24, pady=(10, 20))
        self.install_btn = tk.Button(btns, text="Install", command=self.start, relief="flat", bd=0, padx=24,
                                     pady=7, bg=C["accent"], fg="#0b1220", font=("Segoe UI Semibold", 11),
                                     cursor="hand2")
        self.install_btn.pack(side="right")
        tk.Button(btns, text="Cancel", command=r.destroy, relief="flat", bd=0, padx=16, pady=7, bg=C["panel2"],
                  fg=C["text"], font=("Segoe UI", 10)).pack(side="right", padx=8)
        self.update_free()

    def check(self, parent, text, value):
        v = tk.BooleanVar(value=value)
        tk.Checkbutton(parent, text=text, variable=v, font=("Segoe UI", 10), fg=C["text"], bg=C["panel"],
                       selectcolor=C["panel2"], activebackground=C["panel"],
                       activeforeground=C["text"]).pack(anchor="w")
        return v

    def update_free(self):
        drive = os.path.splitdrive(self.dir_var.get())[0] + "\\"
        try:
            free = shutil.disk_usage(drive).free / 1024 ** 3
            self.free_lbl.configure(text=f"Needs about 120 MB.  Free space on {drive[:2]}  {free:.1f} GB")
        except OSError:
            self.free_lbl.configure(text="Needs about 120 MB.")

    def browse(self):
        d = filedialog.askdirectory(initialdir=os.path.dirname(self.dir_var.get()) or "D:\\",
                                    title="Choose where to install Jack")
        if d:
            d = os.path.normpath(d)
            self.dir_var.set(d if os.path.basename(d).lower() == "jack" else os.path.join(d, "Jack"))

    def progress(self, pct, msg):
        self.root.after(0, lambda: (self.bar.configure(value=pct), self.status.configure(text=msg)))

    def start(self):
        target = self.dir_var.get().strip()
        if not target or not os.path.splitdrive(target)[0]:
            messagebox.showerror("Jack Setup", "Please choose a full folder path, like D:\\Jack.")
            return
        if jack_running() and not messagebox.askyesno("Jack Setup", "Jack is running. Close it and continue?"):
            return
        self.install_btn.configure(state="disabled")
        opts = dict(startup=self.startup.get(), desktop=self.desktop.get(), start_menu=self.start_menu.get())
        threading.Thread(target=self.run_install, args=(target, opts), daemon=True).start()

    def run_install(self, target, opts):
        try:
            exe = install(target, progress=self.progress, **opts)
        except Exception as e:
            self.root.after(0, lambda: (messagebox.showerror("Jack Setup", f"Install failed:\n{e}"),
                                        self.install_btn.configure(state="normal")))
            return

        def finish():
            messagebox.showinfo("Jack Setup", f"Jack is installed in\n{os.path.dirname(exe)}")
            if self.launch.get():
                subprocess.Popen([exe], close_fds=True)
            self.root.destroy()
        self.root.after(0, finish)

    def run(self):
        self.root.mainloop()


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    args = sys.argv[1:]
    if "--silent" in args:
        target = args[args.index("--dir") + 1] if "--dir" in args else DEFAULT_DIR
        exe = install(target, startup="--startup" in args, progress=lambda p, m: print(f"{p:3d}% {m}"))
        print("Installed:", exe)
        if "--no-launch" not in args:
            subprocess.Popen([exe], close_fds=True)
        return
    SetupWindow().run()


if __name__ == "__main__":
    main()
