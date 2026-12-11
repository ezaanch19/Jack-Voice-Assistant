"""
Jack - Windows desktop app for the voice assistant.

Window with a chat log, mic on/off, "Talk now", a box to type commands, settings,
a system-tray icon, "start with Windows", and a built-in installer/uninstaller
(when running as Jack.exe).
"""

import ctypes
import json
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk

APP_TITLE = "Jack - Voice Assistant"
APP_VERSION = "1.0.0"
NO_WINDOW = 0x08000000
FROZEN = getattr(sys, "frozen", False)
BASE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
ICON_PATH = os.path.join(BASE_DIR, "assets", "jack.ico")
APP_DIR = os.path.dirname(os.path.abspath(sys.executable)) if FROZEN else os.path.dirname(os.path.abspath(__file__))
# Installed app: keep settings and notes next to Jack.exe (e.g. D:\Jack\data), not on the C: drive
DATA_DIR = os.path.join(APP_DIR, "data") if FROZEN else os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "Jack")
os.environ["JACK_DATA_DIR"] = DATA_DIR  # assistant.py reads this
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
START_MENU_LNK = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Jack.lnk")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\JackVoiceAssistant"

DEFAULTS = {
    "name": "Jack",
    "wake_word": "jack",
    "use_wake_word": True,
    "voice_name": "",
    "voice_rate": 1,
    "listen_on_start": True,
    "start_with_windows": False,
    "start_minimized": False,
    "close_to_tray": True,
    "ai_enabled": True,
    "api_key": "",
    "voice_lock": True,
    "voice_threshold": 0.45,
    "speech_lang": "en-IN",
    "user_title": "boss",
}
SPEECH_LANGS = {  # shown in Settings -> Google speech language code
    "English (Pakistan / India accent) - best for Roman Urdu": "en-IN",
    "English (US)": "en-US",
    "English (UK)": "en-GB",
    "Urdu": "ur-PK",
    "Hindi": "hi-IN",
}

COLORS = {
    "bg": "#0f172a", "panel": "#1e293b", "panel2": "#273449", "text": "#e2e8f0", "muted": "#94a3b8",
    "accent": "#38bdf8", "you": "#a5b4fc", "jack": "#5eead4", "warn": "#fbbf24", "bad": "#f87171",
}
STATUS = {  # status -> (label, dot color)
    "off": ("Microphone off", "#64748b"),
    "waiting": ("Waiting for wake word", "#38bdf8"),
    "listening": ("Listening...", "#22c55e"),
    "thinking": ("Understanding...", "#a78bfa"),
    "speaking": ("Speaking", "#5eead4"),
    "offline": ("No internet", "#fbbf24"),
    "nomic": ("No microphone found", "#f87171"),
    "starting": ("Starting...", "#64748b"),
}


# ----------------------------------------------------------------------------- config
def load_config():
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg):
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


# ----------------------------------------------------------------------------- windows helpers
def launch_command():
    """How to start this app (used for shortcuts and 'start with Windows')."""
    if FROZEN:
        return sys.executable, ""
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return (pythonw if os.path.exists(pythonw) else sys.executable), f'"{os.path.abspath(__file__)}"'


def set_start_with_windows(enabled):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if enabled:
            exe, args = launch_command()
            winreg.SetValueEx(k, "JackVoiceAssistant", 0, winreg.REG_SZ, f'"{exe}" {args} --autostart'.replace("  ", " "))
        else:
            try:
                winreg.DeleteValue(k, "JackVoiceAssistant")
            except FileNotFoundError:
                pass


def create_shortcut(lnk_path, target, args="", icon=None):
    ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk_path}');"
          f"$s.TargetPath='{target}';$s.Arguments='{args}';"
          f"$s.WorkingDirectory='{os.path.dirname(target)}';"
          f"$s.IconLocation='{icon or target},0';$s.Description='Jack voice assistant';$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], creationflags=NO_WINDOW, capture_output=True)


def desktop_dir():
    try:
        import skills
        return skills.known_folder("desktop")
    except Exception:
        return os.path.join(os.path.expanduser("~"), "Desktop")


def is_installed_copy():
    """True when running as an installed Jack.exe (folder app made by JackSetup)."""
    return FROZEN and os.path.isdir(os.path.join(APP_DIR, "_internal"))


def already_running():
    ctypes.windll.kernel32.CreateMutexW(None, False, "JackVoiceAssistant_SingleInstance")
    return ctypes.windll.kernel32.GetLastError() == 183  # ERROR_ALREADY_EXISTS


SHOW_EVENT = "JackVoiceAssistant_ShowWindow"


def ask_running_jack_to_show():
    """Tell the Jack that's already running to bring its window to the front."""
    k32 = ctypes.windll.kernel32
    h = k32.OpenEventW(0x0002, False, SHOW_EVENT)  # EVENT_MODIFY_STATE
    if h:
        k32.SetEvent(h)
        k32.CloseHandle(h)
        return True
    return False


# ----------------------------------------------------------------------------- uninstall
def uninstall():
    import winreg
    set_start_with_windows(False)
    for lnk in (START_MENU_LNK, os.path.join(desktop_dir(), "Jack.lnk")):
        try:
            os.remove(lnk)
        except OSError:
            pass
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY)
    except OSError:
        pass
    # Safety: only delete a folder that really is Jack's (has Jack.exe + _internal) and isn't a drive root
    folder = os.path.abspath(APP_DIR)
    if (os.path.isfile(os.path.join(folder, "Jack.exe")) and os.path.isdir(os.path.join(folder, "_internal"))
            and len(folder) > 3):
        # the running Jack.exe can't delete itself, so remove the folder a moment after we exit
        subprocess.Popen(f'cmd /c timeout /t 3 /nobreak >nul & rmdir /s /q "{folder}"',
                         creationflags=NO_WINDOW | 0x00000008, close_fds=True)  # DETACHED_PROCESS


def run_uninstall_flow():
    """Handles 'Jack.exe --uninstall'. Returns True if the app should start normally."""
    if "--uninstall" not in sys.argv[1:]:
        return True
    root = tk.Tk()
    root.withdraw()
    if already_running():
        messagebox.showwarning("Uninstall Jack", "Please quit Jack first (right-click its tray icon > Quit), "
                                                 "then run Uninstall again.")
    elif messagebox.askyesno("Uninstall Jack", f"Remove Jack Voice Assistant from this PC?\n\n"
                                               f"This deletes {APP_DIR}, including your notes and settings."):
        uninstall()
        messagebox.showinfo("Uninstall Jack", "Jack has been removed.")
    root.destroy()
    return False

# ----------------------------------------------------------------------------- the app
class JackApp:
    def __init__(self, start_hidden=False):
        self.cfg = load_config()
        self.events = queue.Queue()     # worker/tray thread -> GUI
        self.commands = queue.Queue()   # GUI -> worker (typed text or callables)
        self.typed = queue.Queue()      # typed yes/no answers while a question is open
        self.mic_on = self.cfg["listen_on_start"]
        self.assistant = None
        self.quitting = False
        self.confirm_win = None
        self.tray = None
        self.tray_hint_shown = False

        self.root = tk.Tk()
        self.root.title(APP_TITLE)
        self.root.geometry("560x640")
        self.root.minsize(420, 420)
        self.root.configure(bg=COLORS["bg"])
        try:
            self.root.iconbitmap(ICON_PATH)
        except tk.TclError:
            pass
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.build_ui()
        self.start_tray()
        # another launch of Jack (e.g. the Desktop shortcut) sets this event to show our window
        self.show_event = ctypes.windll.kernel32.CreateEventW(None, False, False, SHOW_EVENT)
        if start_hidden:
            self.root.withdraw()
        else:
            self.root.after(300, self.show_window)

        threading.Thread(target=self.worker, daemon=True).start()
        self.root.after(100, self.poll_events)

    # ------------------------------------------------------------------ UI
    def build_ui(self):
        C = COLORS
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Vertical.TScrollbar", background=C["panel2"], troughcolor=C["panel"],
                        bordercolor=C["panel"], arrowcolor=C["muted"])

        top = tk.Frame(self.root, bg=C["panel"], padx=14, pady=10)
        top.pack(fill="x")
        self.dot = tk.Canvas(top, width=16, height=16, bg=C["panel"], highlightthickness=0)
        self.dot_id = self.dot.create_oval(2, 2, 14, 14, fill="#64748b", outline="")
        self.dot.pack(side="left")
        title = tk.Frame(top, bg=C["panel"])
        title.pack(side="left", padx=10)
        self.title_lbl = tk.Label(title, text=self.cfg["name"], font=("Segoe UI Semibold", 16),
                                  fg=C["text"], bg=C["panel"])
        self.title_lbl.pack(anchor="w")
        self.status_lbl = tk.Label(title, text="Starting...", font=("Segoe UI", 9), fg=C["muted"], bg=C["panel"])
        self.status_lbl.pack(anchor="w")
        for text, cmd in (("Help", self.show_help), ("Settings", self.show_settings)):
            self.flat_button(top, text, cmd).pack(side="right", padx=(6, 0))

        # big "read this sentence" banner shown while learning the owner's voice
        self.train_frame = tk.Frame(self.root, bg="#1d4ed8", padx=16, pady=12)
        self.train_title = tk.Label(self.train_frame, text="Learning your voice", font=("Segoe UI", 9),
                                    fg="#bfdbfe", bg="#1d4ed8")
        self.train_title.pack(anchor="w")
        self.train_text = tk.Label(self.train_frame, text="", font=("Segoe UI Semibold", 15), fg="white",
                                   bg="#1d4ed8", wraplength=500, justify="left")
        self.train_text.pack(anchor="w")

        body = tk.Frame(self.root, bg=C["bg"], padx=12, pady=10)
        body.pack(fill="both", expand=True)
        self.body = body
        self.log = tk.Text(body, wrap="word", bg=C["bg"], fg=C["text"], relief="flat", font=("Segoe UI", 11),
                           padx=6, pady=6, insertbackground=C["text"], state="disabled", cursor="arrow")
        sb = ttk.Scrollbar(body, command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)
        self.log.tag_configure("you_name", foreground=C["you"], font=("Segoe UI Semibold", 11))
        self.log.tag_configure("jack_name", foreground=C["jack"], font=("Segoe UI Semibold", 11))
        self.log.tag_configure("info", foreground=C["muted"], font=("Segoe UI", 9, "italic"))
        self.log.tag_configure("msg", spacing3=8)

        bottom = tk.Frame(self.root, bg=C["panel"], padx=12, pady=12)
        bottom.pack(fill="x")
        row1 = tk.Frame(bottom, bg=C["panel"])
        row1.pack(fill="x")
        self.mic_btn = tk.Button(row1, command=self.toggle_mic, relief="flat", font=("Segoe UI Semibold", 10),
                                 padx=14, pady=6, cursor="hand2", bd=0)
        self.mic_btn.pack(side="left")
        self.talk_btn = tk.Button(row1, text="Talk now", command=self.talk_now, relief="flat",
                                  font=("Segoe UI Semibold", 10), padx=14, pady=6, cursor="hand2", bd=0,
                                  bg=C["accent"], fg="#0b1220", activebackground="#7dd3fc")
        self.talk_btn.pack(side="left", padx=8)
        self.hint_lbl = tk.Label(row1, text="", font=("Segoe UI", 9), fg=C["muted"], bg=C["panel"])
        self.hint_lbl.pack(side="left", padx=4)

        row2 = tk.Frame(bottom, bg=C["panel"], pady=0)
        row2.pack(fill="x", pady=(10, 0))
        self.entry = tk.Entry(row2, bg=C["panel2"], fg=C["text"], insertbackground=C["text"], relief="flat",
                              font=("Segoe UI", 11))
        self.entry.pack(side="left", fill="x", expand=True, ipady=7, padx=(0, 8))
        self.entry.bind("<Return>", lambda e: self.send_text())
        self.flat_button(row2, "Send", self.send_text).pack(side="right")
        self.update_mic_button()
        self.add_info("Type a command below, or turn the microphone on and say "
                      f"\"{self.cfg['wake_word']}\" followed by a command.")

    def flat_button(self, parent, text, cmd):
        return tk.Button(parent, text=text, command=cmd, relief="flat", bd=0, padx=12, pady=5, cursor="hand2",
                         bg=COLORS["panel2"], fg=COLORS["text"], activebackground="#334155",
                         activeforeground=COLORS["text"], font=("Segoe UI", 10))

    def update_mic_button(self):
        if self.mic_on:
            self.mic_btn.configure(text="Mic ON", bg="#16a34a", fg="white", activebackground="#22c55e")
            hint = f"Say \"{self.cfg['wake_word']}, ...\"" if self.cfg["use_wake_word"] else "Just speak a command"
        else:
            self.mic_btn.configure(text="Mic OFF", bg="#475569", fg="white", activebackground="#64748b")
            hint = "Microphone is off"
        self.hint_lbl.configure(text=hint)
        if self.tray:
            self.tray.update_menu()

    def add_line(self, who, text):
        self.log.configure(state="normal")
        tag = "jack_name" if who != "You" else "you_name"
        self.log.insert("end", f"{who}: ", tag)
        self.log.insert("end", text + "\n", "msg")
        self.log.configure(state="disabled")
        self.log.see("end")

    def add_info(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n", ("info", "msg"))
        self.log.configure(state="disabled")
        self.log.see("end")

    def show_training(self, text):
        if text == "start":
            self.show_window()
            self.train_text.configure(text="Get ready...")
            self.train_frame.pack(fill="x", before=self.body)
        elif text == "end":
            self.train_frame.pack_forget()
        else:
            step, _, phrase = text.partition(": ")
            self.train_title.configure(text=f"Learning your voice - read sentence {step} aloud")
            self.train_text.configure(text=f"“{phrase}”")

    def set_status(self, status):
        label, color = STATUS.get(status, (status, "#64748b"))
        self.status_lbl.configure(text=label)
        self.dot.itemconfigure(self.dot_id, fill=color)

    # ------------------------------------------------------------------ actions
    def send_text(self):
        text = self.entry.get().strip()
        if not text:
            return
        self.entry.delete(0, "end")
        self.add_line("You", text)
        if self.confirm_win is not None:
            self.typed.put(text.lower())
        else:
            self.commands.put(text.lower())

    def toggle_mic(self):
        self.mic_on = not self.mic_on
        self.update_mic_button()
        if not self.mic_on:
            self.set_status("off")

    def talk_now(self):
        if not self.mic_on:
            self.mic_on = True
            self.update_mic_button()

        def wake(a):
            a._titled = False
            a.speak("Yes?")
            a.active_until = time.time() + 10  # one command without saying "Jack"
        self.commands.put(wake)

    def apply_settings(self, cfg):
        self.cfg = cfg
        save_config(cfg)
        try:
            set_start_with_windows(cfg["start_with_windows"])
        except OSError as e:
            messagebox.showerror("Settings", f"Couldn't change 'start with Windows': {e}")
        self.title_lbl.configure(text=cfg["name"])
        self.update_mic_button()

        def update(a):
            import assistant as A
            a.name = cfg["name"]
            a.wake_word = cfg["wake_word"].lower()
            a.wake_re = A.make_wake_re(a.wake_word)
            a.use_wake_word = cfg["use_wake_word"]
            a.speech_lang = cfg["speech_lang"]
            a.user_title = cfg["user_title"]
            a.set_voice(cfg["voice_rate"], cfg["voice_name"] or None)
            if cfg["voice_lock"] and a.voice_lock is None:
                try:
                    from voice_lock import VoiceLock
                    if VoiceLock.model_available():
                        a.voice_lock = VoiceLock(A.DATA_DIR, cfg["voice_threshold"])
                except ImportError:
                    pass
            elif not cfg["voice_lock"]:
                a.voice_lock = None  # the saved voice stays on disk for later
            if a.voice_lock is not None:
                a.voice_lock.threshold = cfg["voice_threshold"]
            if (a.ai_enabled, a.api_key) != (cfg["ai_enabled"], cfg["api_key"] or None):
                a.ai_enabled, a.api_key = cfg["ai_enabled"], cfg["api_key"] or None
                a.ai, a._ai_setup_warned = None, False  # reconnect with the new key
        self.commands.put(update)
        self.add_info("Settings saved.")

    # ------------------------------------------------------------------ worker thread (mic + speech)
    def post(self, kind, text=""):
        self.events.put((kind, text))

    def worker(self):
        try:
            import assistant as A
        except Exception as e:
            self.post("say", f"Couldn't start: {e}")
            return
        a = A.Assistant(name=self.cfg["name"], wake_word=self.cfg["wake_word"],
                        use_wake_word=self.cfg["use_wake_word"], voice_rate=self.cfg["voice_rate"],
                        voice_name=self.cfg["voice_name"] or None, on_event=self.post,
                        ai_enabled=self.cfg["ai_enabled"], api_key=self.cfg["api_key"] or None,
                        voice_lock_on=self.cfg["voice_lock"], voice_threshold=self.cfg["voice_threshold"],
                        speech_lang=self.cfg["speech_lang"], user_title=self.cfg["user_title"])
        a.typed = self.typed
        self.assistant = a
        a.greet()
        auto_train_done = False
        while not self.quitting:
            # first time with the mic on: learn the owner's voice automatically
            if (not auto_train_done and self.mic_on and a.voice_lock is not None and not a.voice_lock.trained
                    and self.commands.empty()):
                auto_train_done = True
                try:
                    a.train_voice()
                except OSError:
                    pass
                self.post("voice_state", "")
                continue
            try:
                item = self.commands.get_nowait()
            except queue.Empty:
                item = None
            try:
                if callable(item):
                    item(a)
                elif isinstance(item, str):
                    a.log_history("You (typed)", item)
                    a.handle(item)  # typed commands don't need the wake word
                elif self.mic_on:
                    a.process_heard(a.listen(timeout=2, gate=True))
                else:
                    self.post("status", "off")
                    time.sleep(0.15)
                    continue
            except OSError:
                self.post("status", "nomic")
                self.post("info", "No microphone found. Plug one in, then turn the mic on again.")
                self.mic_on = False
                self.post("mic", "")
                continue
            except Exception as e:
                self.post("info", f"Error: {e}")
            if not a.running:  # "goodbye" -> turn the mic off instead of quitting the app
                a.running = True
                self.mic_on = False
                self.post("mic", "")
            if not self.mic_on:
                self.post("status", "off")

    # ------------------------------------------------------------------ events from other threads
    def poll_events(self):
        try:
            while True:
                kind, text = self.events.get_nowait()
                if kind == "say":
                    self.add_line(self.cfg["name"], text)
                elif kind == "heard":
                    self.add_line("You", text)
                elif kind == "status":
                    self.set_status("off" if not self.mic_on and text in ("waiting", "listening") else text)
                elif kind == "info":
                    self.add_info(text)
                elif kind == "ignored":  # status line only: the chat stays clean
                    self.status_lbl.configure(text=f"Ignored: not your voice ({text} match)")
                    self.dot.itemconfigure(self.dot_id, fill=COLORS["warn"])
                elif kind == "training":
                    self.show_training(text)
                elif kind == "voice_state":
                    pass
                elif kind == "need_ai_key":  # show where to add the Claude API key
                    self.show_window()
                    self.show_settings()
                elif kind == "mic":
                    self.update_mic_button()
                elif kind == "confirm":
                    self.show_confirm(text)
                elif kind == "confirm_done":
                    self.close_confirm()
                elif kind == "show":
                    self.show_window()
                elif kind == "toggle_mic":
                    self.toggle_mic()
                elif kind == "quit":
                    self.quit()
                    return
        except queue.Empty:
            pass
        if self.show_event and ctypes.windll.kernel32.WaitForSingleObject(self.show_event, 0) == 0:
            self.show_window()
        self.root.after(100, self.poll_events)

    # ------------------------------------------------------------------ dialogs
    def show_confirm(self, question):
        self.close_confirm()
        C = COLORS
        w = tk.Toplevel(self.root, bg=C["panel"], padx=20, pady=16)
        w.title(self.cfg["name"])
        w.resizable(False, False)
        w.attributes("-topmost", True)
        try:
            w.iconbitmap(ICON_PATH)
        except tk.TclError:
            pass
        tk.Label(w, text=question, wraplength=360, justify="left", font=("Segoe UI", 11),
                 fg=C["text"], bg=C["panel"]).pack(anchor="w")
        tk.Label(w, text="Click, type, or say yes / no", font=("Segoe UI", 9), fg=C["muted"],
                 bg=C["panel"]).pack(anchor="w", pady=(4, 12))
        row = tk.Frame(w, bg=C["panel"])
        row.pack(anchor="e")

        def answer(v):
            if self.assistant:
                self.assistant.ui_answer = v
            self.close_confirm()
        tk.Button(row, text="No", command=lambda: answer(False), relief="flat", bd=0, padx=18, pady=6,
                  bg=C["panel2"], fg=C["text"], font=("Segoe UI", 10)).pack(side="right")
        tk.Button(row, text="Yes", command=lambda: answer(True), relief="flat", bd=0, padx=18, pady=6,
                  bg="#dc2626", fg="white", font=("Segoe UI Semibold", 10)).pack(side="right", padx=8)
        w.protocol("WM_DELETE_WINDOW", lambda: answer(False))
        self.confirm_win = w

    def close_confirm(self):
        if self.confirm_win is not None:
            try:
                self.confirm_win.destroy()
            except tk.TclError:
                pass
            self.confirm_win = None

    def show_help(self):
        import skills
        C = COLORS
        w = tk.Toplevel(self.root, bg=C["bg"])
        w.title(f"{self.cfg['name']} - Commands")
        w.geometry("860x560")
        try:
            w.iconbitmap(ICON_PATH)
        except tk.TclError:
            pass
        t = tk.Text(w, bg=C["bg"], fg=C["text"], font=("Consolas", 10), relief="flat", padx=14, pady=14)
        t.insert("1.0", f"Say \"{self.cfg['wake_word']}\" and then a command, or type it below the chat.\n"
                        + skills.HELP_TEXT)
        t.configure(state="disabled")
        t.pack(fill="both", expand=True)

    def show_settings(self):
        import assistant as A
        C = COLORS
        cfg = dict(self.cfg)
        w = tk.Toplevel(self.root, bg=C["panel"], padx=20, pady=16)
        w.title("Settings")
        w.resizable(False, False)
        w.transient(self.root)
        try:
            w.iconbitmap(ICON_PATH)
        except tk.TclError:
            pass

        def label(text, r):
            tk.Label(w, text=text, font=("Segoe UI", 10), fg=C["text"], bg=C["panel"]).grid(
                row=r, column=0, sticky="w", pady=5, padx=(0, 12))

        def entry(value, r):
            e = tk.Entry(w, bg=C["panel2"], fg=C["text"], insertbackground=C["text"], relief="flat",
                         font=("Segoe UI", 10), width=30)
            e.insert(0, value)
            e.grid(row=r, column=1, sticky="we", ipady=4)
            return e

        def check(text, value, r):
            v = tk.BooleanVar(value=value)
            tk.Checkbutton(w, text=text, variable=v, font=("Segoe UI", 10), fg=C["text"], bg=C["panel"],
                           selectcolor=C["panel2"], activebackground=C["panel"], activeforeground=C["text"]
                           ).grid(row=r, column=0, columnspan=2, sticky="w", pady=2)
            return v

        label("Assistant name", 0)
        name_e = entry(cfg["name"], 0)
        label("Wake word", 1)
        wake_e = entry(cfg["wake_word"], 1)
        use_wake = check("Only respond after the wake word", cfg["use_wake_word"], 2)
        label("Jack calls me", 15)
        title_e = entry(cfg["user_title"], 15)
        label("I speak", 17)
        lang_names = list(SPEECH_LANGS)
        lang_cb = ttk.Combobox(w, values=lang_names, state="readonly", width=44)
        lang_cb.set(next((n for n, c in SPEECH_LANGS.items() if c == cfg["speech_lang"]), lang_names[0]))
        lang_cb.grid(row=17, column=1, sticky="we")
        label("Voice", 3)
        voices = A.Assistant.list_voices()
        voice_cb = ttk.Combobox(w, values=voices, state="readonly", width=28)
        voice_cb.set(cfg["voice_name"] or (voices[0] if voices else ""))
        voice_cb.grid(row=3, column=1, sticky="we")
        label("Speaking speed", 4)
        rate = tk.Scale(w, from_=-5, to=5, orient="horizontal", bg=C["panel"], fg=C["text"],
                        highlightthickness=0, troughcolor=C["panel2"], length=200)
        rate.set(cfg["voice_rate"])
        rate.grid(row=4, column=1, sticky="we")
        listen = check("Turn the microphone on when Jack starts", cfg["listen_on_start"], 5)
        startup = check("Start with Windows", cfg["start_with_windows"], 6)
        minimized = check("Start hidden in the system tray", cfg["start_minimized"], 7)
        tray = check("Closing the window keeps Jack running in the tray", cfg["close_to_tray"], 8)
        ai_on = check("AI brain (Claude): answer anything and understand any request", cfg["ai_enabled"], 9)
        label("Claude API key", 10)
        key_e = tk.Entry(w, bg=C["panel2"], fg=C["text"], insertbackground=C["text"], relief="flat",
                         font=("Segoe UI", 10), width=30, show="•")
        key_e.insert(0, cfg["api_key"])
        key_e.grid(row=10, column=1, sticky="we", ipady=4)
        key_row = tk.Frame(w, bg=C["panel"])
        key_row.grid(row=11, column=0, columnspan=2, sticky="we")
        tk.Label(key_row, text="Create a key in the Claude Console, paste it here, then Save. Saved only on this PC.",
                 font=("Segoe UI", 8), fg=C["muted"], bg=C["panel"]).pack(side="left")
        self.flat_button(key_row, "Get a key",
                         lambda: webbrowser.open("https://platform.claude.com/settings/keys")).pack(side="right")
        vlock = check("Voice lock: only respond to my voice", cfg["voice_lock"], 12)
        label("Voice lock strictness", 13)
        strict = tk.Scale(w, from_=30, to=70, orient="horizontal", bg=C["panel"], fg=C["text"],
                          highlightthickness=0, troughcolor=C["panel2"], length=200)
        strict.set(int(round(cfg["voice_threshold"] * 100)))
        strict.grid(row=13, column=1, sticky="we")
        a = self.assistant
        trained = bool(a and a.voice_lock and a.voice_lock.trained)
        vrow = tk.Frame(w, bg=C["panel"])
        vrow.grid(row=14, column=0, columnspan=2, sticky="we", pady=(2, 0))
        tk.Label(vrow, text=("Your voice is saved. Higher strictness = rejects others more, but may miss you."
                             if trained else "Your voice isn't trained yet."),
                 font=("Segoe UI", 8), fg=C["muted"], bg=C["panel"]).pack(side="left")

        def train_now():
            w.destroy()
            if not self.mic_on:
                self.mic_on = True
                self.update_mic_button()
            self.commands.put(lambda a: a.train_voice())

        def forget_voice():
            if self.assistant and self.assistant.voice_lock and messagebox.askyesno(
                    "Voice lock", "Forget your saved voice? Jack will answer anyone until you train again.", parent=w):
                self.assistant.voice_lock.forget()
                messagebox.showinfo("Voice lock", "Your voice was forgotten.", parent=w)
        if trained:
            self.flat_button(vrow, "Forget", forget_voice).pack(side="right")
        self.flat_button(vrow, "Train my voice", train_now).pack(side="right", padx=6)

        def test_voice():
            v = voice_cb.get()
            r = rate.get()
            self.commands.put(lambda a: (a.set_voice(r, v or None), a.speak("Hello, this is how I sound."),
                                         a.set_voice(self.cfg["voice_rate"], self.cfg["voice_name"] or None)))

        def save():
            new = dict(cfg, name=name_e.get().strip() or "Jack", wake_word=wake_e.get().strip().lower() or "jack",
                       use_wake_word=use_wake.get(), voice_name=voice_cb.get(), voice_rate=int(rate.get()),
                       listen_on_start=listen.get(), start_with_windows=startup.get(),
                       start_minimized=minimized.get(), close_to_tray=tray.get(),
                       ai_enabled=ai_on.get(), api_key=key_e.get().strip(),
                       voice_lock=vlock.get(), voice_threshold=strict.get() / 100,
                       speech_lang=SPEECH_LANGS.get(lang_cb.get(), "en-IN"),
                       user_title=title_e.get().strip())
            self.apply_settings(new)
            w.destroy()

        def desktop_shortcut():
            exe, args = launch_command()
            create_shortcut(os.path.join(desktop_dir(), "Jack.lnk"), exe, args, ICON_PATH if not FROZEN else None)
            messagebox.showinfo("Settings", "Shortcut created on your Desktop.", parent=w)

        row = tk.Frame(w, bg=C["panel"])
        row.grid(row=18, column=0, columnspan=2, sticky="we", pady=(14, 0))
        self.flat_button(row, "Test voice", test_voice).pack(side="left")
        self.flat_button(row, "Desktop shortcut", desktop_shortcut).pack(side="left", padx=6)
        tk.Button(row, text="Save", command=save, relief="flat", bd=0, padx=18, pady=5, cursor="hand2",
                  bg=C["accent"], fg="#0b1220", font=("Segoe UI Semibold", 10)).pack(side="right")
        if is_installed_copy():
            tk.Label(w, text="To uninstall: Windows Settings > Apps > Installed apps > Jack Voice Assistant",
                     font=("Segoe UI", 8), fg=C["muted"], bg=C["panel"]).grid(row=19, column=0, columnspan=2,
                                                                             sticky="w", pady=(10, 0))

    # ------------------------------------------------------------------ tray & window
    def start_tray(self):
        try:
            import pystray
            from PIL import Image
        except ImportError:
            return
        try:
            image = Image.open(ICON_PATH)
        except OSError:
            image = Image.new("RGB", (64, 64), "#2563eb")
        menu = pystray.Menu(
            pystray.MenuItem("Show Jack", lambda: self.post("show"), default=True),
            pystray.MenuItem("Microphone on", lambda: self.post("toggle_mic"), checked=lambda item: self.mic_on),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", lambda: self.post("quit")),
        )
        self.tray = pystray.Icon("Jack", image, APP_TITLE, menu)
        self.tray.run_detached()

    def show_window(self):
        self.root.deiconify()
        self.root.state("normal")
        self.root.attributes("-topmost", True)  # briefly on top so it really comes forward
        self.root.lift()
        self.root.focus_force()
        self.root.after(500, lambda: self.root.attributes("-topmost", False))

    def on_close(self):
        if self.cfg["close_to_tray"] and self.tray:
            self.root.withdraw()
            if not self.tray_hint_shown:
                self.tray_hint_shown = True
                try:
                    self.tray.notify("Jack is still running here. Right-click the icon to quit.", APP_TITLE)
                except Exception:
                    pass
        else:
            self.quit()

    def quit(self):
        self.quitting = True
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def main():
    if not run_uninstall_flow():
        return
    if already_running():
        if not ask_running_jack_to_show():
            root = tk.Tk()
            root.withdraw()
            messagebox.showinfo(APP_TITLE, "Jack is already running.\nLook for its icon in the taskbar tray "
                                           "(near the clock).")
            root.destroy()
        return
    try:  # sharp text on high-DPI screens
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    cfg = load_config()
    JackApp(start_hidden="--minimized" in sys.argv or cfg["start_minimized"]).run()


if __name__ == "__main__":
    main()
