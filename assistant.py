"""
PC Voice Assistant
------------------
Listens to your voice and performs tasks on your Windows PC.

Say the wake word ("jack" by default) followed by a command, e.g.:
    "jack open notepad"
    "jack what time is it"
    "jack search python tutorials"
    "jack play lofi music on youtube"

Run with  --no-wake  to skip the wake word, or  --text  to type commands
instead of speaking (handy for testing without a microphone).
"""

import argparse
import datetime
import difflib
import glob
import json
import os
import re
import string
import subprocess
import sys
import time
import urllib.parse
import webbrowser

import pyttsx3
import speech_recognition as sr

import roman_urdu
import skills

WAKE_WORD = "jack"
ASSISTANT_NAME = "Jack"
# Ways speech recognition may write the wake word. Matched as whole words only,
# so "jacket" or "hijack" won't wake the assistant.
WAKE_ALIASES = ["jak", "jac", "jaak", "jaik", "jake", "jeck"]  # how speech recognition often writes "Jack"
NO_WINDOW = 0x08000000  # subprocess flag: don't flash a console window

# notes, settings etc. live here (works the same when running as Jack.exe)
DATA_DIR = os.environ.get("JACK_DATA_DIR") or os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "Jack")
os.makedirs(DATA_DIR, exist_ok=True)


def make_wake_re(wake_word):
    words = [wake_word.lower()] + (WAKE_ALIASES if wake_word.lower() == "jack" else [])
    return re.compile(r"\b(?:" + "|".join(map(re.escape, words)) + r")\b[,.!]?")
ACTIVE_SECONDS = 8   # after saying only "Jack", the next sentence within this time is the command

# Apps you can open by name. Add your own: "spoken name": "command or path"
APPS = {
    "notepad": "notepad",
    "calculator": "calc",
    "paint": "mspaint",
    "file explorer": "explorer",
    "explorer": "explorer",
    "command prompt": "cmd",
    "powershell": "powershell",
    "task manager": "taskmgr",
    "settings": "start ms-settings:",
    "chrome": "start chrome",
    "edge": "start msedge",
    "word": "start winword",
    "excel": "start excel",
    "vs code": "code",
    "spotify": "start spotify:",
    "camera": "start microsoft.windows.camera:",
}

WEBSITES = {
    "youtube": "https://www.youtube.com",
    "google": "https://www.google.com",
    "gmail": "https://mail.google.com",
    "github": "https://github.com",
    "whatsapp": "https://web.whatsapp.com",
    "instagram": "https://www.instagram.com",
    "facebook": "https://www.facebook.com",
    "twitter": "https://x.com",
    "x": "https://x.com",
    "tiktok": "https://www.tiktok.com",
    "linkedin": "https://www.linkedin.com",
    "netflix": "https://www.netflix.com",
    "amazon": "https://www.amazon.com",
    "daraz": "https://www.daraz.pk",
    "wikipedia": "https://www.wikipedia.org",
    "google maps": "https://maps.google.com",
    "google drive": "https://drive.google.com",
    "outlook": "https://outlook.live.com",
    "chatgpt": "https://chat.openai.com",
    "claude": "https://claude.ai",
}

FOLDERS = {name: skills.known_folder(name)
           for name in ("downloads", "documents", "desktop", "pictures", "music", "videos")}

# Folders searched (2 levels deep) when you ask for a folder that isn't listed above:
# your user folder and the root of every other drive.
SEARCH_ROOTS = [os.path.expanduser("~")] + [f"{d}:\\" for d in "DEFGH" if os.path.exists(f"{d}:\\")]

# Your own folders live in <data folder>\my_folders.json (kept out of the code, so nothing personal
# is shared). Example:
#   {"folders": {"my project": "D:\\Work\\My Project", "projects": "D:\\Work"},
#    "search_roots": ["D:\\Work"]}
# Add the ways speech recognition mishears a name as extra entries pointing at the same folder.
MY_FOLDERS_PATH = os.path.join(DATA_DIR, "my_folders.json")


def load_my_folders():
    if not os.path.exists(MY_FOLDERS_PATH):
        try:
            with open(MY_FOLDERS_PATH, "w", encoding="utf-8") as f:
                json.dump({"folders": {}, "search_roots": []}, f, indent=2)
        except OSError:
            pass
        return
    try:
        with open(MY_FOLDERS_PATH, encoding="utf-8-sig") as f:
            mine = json.load(f)
    except (OSError, ValueError):
        return
    FOLDERS.update({k.lower(): v for k, v in (mine.get("folders") or {}).items()})
    SEARCH_ROOTS.extend(p for p in (mine.get("search_roots") or []) if p not in SEARCH_ROOTS)


load_my_folders()
SKIP_DIRS = {"windows", "program files", "program files (x86)", "programdata", "appdata",
             "$recycle.bin", "system volume information", "node_modules", "__pycache__"}

FILLER_WORDS = {"the", "my", "a", "app", "application", "website", "site", "please", "folder",
                "directory", "on", "in", "from", "local", "disc", "disk", "drive", "and", "is"}


# app names that speech recognition commonly gets wrong
SPOKEN_NAME_FIXES = [
    (r"\b(?:cloud|clod|claud|cloude|clowd|plod|clawed|clouds|cloth|clothe|clothes|cloud ai)(?: ai)?\b", "claude"),
    (r"\b(?:what'?s ?app|whats ?up|what'?s up|watsapp|whatsap|what sap)\b", "whatsapp"),
    (r"\byou ?tube\b", "youtube"),
    (r"\bv ?s ?code\b|\bvisual studio code\b", "vs code"),
    (r"\bspot ?ify\b", "spotify"),
    (r"\btele ?gram\b", "telegram"),
    (r"\binsta ?gram\b|\binsta\b", "instagram"),
    (r"\bface ?book\b", "facebook"),
    (r"\bchrom\b|\bcrome\b|\bchrome browser\b", "chrome"),
]


def fix_spoken_names(text):
    for pattern, repl in SPOKEN_NAME_FIXES:
        text = re.sub(pattern, repl, text)
    return text


def squash(text):
    """Lowercase and drop spaces/punctuation so 'chat gpt' == 'ChatGPT' == 'chat-gpt'."""
    return "".join(ch for ch in text.lower() if ch.isalnum())


def best_match(spoken, names, cutoff=0.8):
    """Return the key in `names` that best matches what was spoken, or None."""
    lookup = {squash(n): n for n in names}
    key = squash(spoken)
    if key in lookup:
        return lookup[key]
    close = difflib.get_close_matches(key, lookup.keys(), n=1, cutoff=cutoff)
    return lookup[close[0]] if close else None


class Assistant:
    def __init__(self, text_mode=False, use_wake_word=True, name=ASSISTANT_NAME, wake_word=WAKE_WORD,
                 voice_rate=1, voice_name=None, on_event=None, ai_enabled=True, api_key=None,
                 voice_lock_on=True, voice_threshold=0.45, speech_lang="en-IN", user_title="boss"):
        self.speech_lang = speech_lang or "en-IN"
        self.user_title = (user_title or "").strip()   # Jack calls you this once per reply ("Done, boss.")
        self._titled = False
        self.text_mode = text_mode
        self.ai_enabled = ai_enabled
        self.api_key = api_key or None
        self.ai = None                # created on first use (ai_brain.AIBrain)
        self._ai_setup_warned = False
        self._capture = None          # list while a command runs for the AI tool
        self.use_wake_word = use_wake_word and not text_mode
        self.name = name
        self.wake_word = wake_word.lower()
        self.wake_re = make_wake_re(self.wake_word)
        self.on_event = on_event      # GUI callback: on_event(kind, text)
        self.typed = None             # GUI puts typed answers here (queue.Queue)
        self.ui_answer = None         # GUI sets True/False when a yes/no button is clicked
        self.active_until = 0.0       # while active, commands work without the wake word
        self.voice = None
        self.set_voice(voice_rate, voice_name)
        self.recognizer = sr.Recognizer()
        self.recognizer.pause_threshold = 0.8
        self.running = True
        self.notes_path = os.path.join(DATA_DIR, "notes.txt")
        self.voice_lock = None
        if voice_lock_on and not text_mode:
            try:
                from voice_lock import VoiceLock
                if VoiceLock.model_available():
                    self.voice_lock = VoiceLock(DATA_DIR, voice_threshold)
            except ImportError:
                pass

    def emit(self, kind, text=""):
        if self.on_event:
            self.on_event(kind, text)

    def set_voice(self, rate=1, voice_name=None):
        """Windows' built-in voice (SAPI). Reliable for many sentences in a row."""
        try:
            import comtypes
            import comtypes.client
            comtypes.CoInitialize()  # needed when running in a background thread
            self.voice = comtypes.client.CreateObject("SAPI.SpVoice", dynamic=True)
            self.voice.Rate = int(rate)
            if voice_name:
                voices = self.voice.GetVoices()
                for i in range(voices.Count):
                    if voices.Item(i).GetDescription() == voice_name:
                        self.voice.Voice = voices.Item(i)
                        break
        except Exception:
            self.voice = None

    @staticmethod
    def list_voices():
        try:
            import comtypes.client
            v = comtypes.client.CreateObject("SAPI.SpVoice", dynamic=True)
            voices = v.GetVoices()
            return [voices.Item(i).GetDescription() for i in range(voices.Count)]
        except Exception:
            return []

    def resolve_folder(self, name):
        """Turn a spoken folder name into a path (known folders, drives, then a search)."""
        name = " ".join(w for w in name.lower().split() if w not in ("the", "my", "folder")).strip()
        m = re.fullmatch(r"(?:local )?(?:disc|disk|drive) ([a-z])|([a-z]) (?:drive|disc|disk)", name)
        if m:
            root = (m.group(1) or m.group(2)).upper() + ":\\"
            return root if os.path.exists(root) else None
        key = best_match(name, FOLDERS)
        if key:
            return FOLDERS[key]
        return self.find_folder(name, SEARCH_ROOTS) if name else None

    # ---------- speech in / out ----------
    # ---------- AI (Claude) ----------
    def ask_ai(self, text):
        """Send something Jack doesn't know to Claude. Returns False if AI isn't available."""
        if not self.ai_enabled:
            return False
        try:
            import anthropic
            from ai_brain import AIBrain
        except ImportError:
            return False
        self.emit("status", "thinking")
        try:
            if self.ai is None:
                self.ai = AIBrain(self.api_key)
            reply = self.ai.ask(self, text)
        except TypeError as e:  # no API key / sign-in found (nothing was sent)
            if "authentication" not in str(e).lower():
                raise
            if not self._ai_setup_warned:
                self._ai_setup_warned = True
                self.speak("My AI brain isn't set up yet. I've opened Settings: add your Claude API key there.")
                self.emit("need_ai_key")
            return False
        except anthropic.AuthenticationError:
            self.speak("My AI key isn't working. Please check the API key in Settings.")
            return True
        except anthropic.PermissionDeniedError:
            self.speak("This API key isn't allowed to use the AI model.")
            return True
        except anthropic.RateLimitError:
            self.speak("The AI is busy right now. Please try again in a minute.")
            return True
        except anthropic.APIConnectionError:
            self.speak("I can't reach the AI. Check your internet connection.")
            return True
        except anthropic.APIStatusError as e:
            self.speak(f"The AI had a problem, error {e.status_code}. Please try again.")
            return True
        if reply:
            self.speak(reply)
        return True

    def ai_ready(self):
        """True if the AI is on and some credential exists (so broad questions should go to it)."""
        if not self.ai_enabled or self._ai_setup_warned:
            return False
        return bool(self.api_key or os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")
                    or os.path.isdir(os.path.join(os.path.expanduser("~"), ".config", "anthropic")))

    def run_tool_command(self, command):
        """Run one of Jack's own commands for the AI and return what Jack said."""
        self._capture = []
        try:
            self.handle(command, allow_ai=False)
        except Exception as e:
            self._capture.append(f"Error: {e}")
        said, self._capture = " ".join(self._capture), None
        return said

    def log_history(self, who, text):
        """Keep a record of what Jack heard and said (data/history.log) to see what went wrong."""
        try:
            path = os.path.join(DATA_DIR, "history.log")
            if os.path.exists(path) and os.path.getsize(path) > 1_000_000:  # keep it small
                os.replace(path, path + ".old")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}  {who}: {text}\n")
        except OSError:
            pass

    def add_title(self, text):
        """'Opening WhatsApp' -> 'Opening WhatsApp, boss.'  (once per command)"""
        title = self.user_title
        if self._titled or not title or not text.strip():
            return text
        self._titled = True
        if re.search(r"\b" + re.escape(title.lower()) + r"\b", text.lower()):
            return text
        if len(text) > 110:   # long answers: put it in front
            return f"Okay {title}. {text}"
        m = re.match(r"^(.*?)([.!?]*)\s*$", text, re.S)
        body, end = m.group(1), m.group(2) or "."
        return f"{body}, {title}{end[0]}"

    def speak(self, text):
        text = self.add_title(text)
        if self._capture is not None:
            self._capture.append(text)
        self.log_history(self.name, text)
        print(f"{self.name}: {text}")
        self.emit("say", text)
        self.emit("status", "speaking")
        if self.voice is not None:
            try:
                self.voice.Speak(text)  # waits until finished speaking
                return
            except Exception:
                pass
        # fallback: a fresh pyttsx3 engine each time (a reused one goes silent on Windows)
        try:
            engine = pyttsx3.init()
            engine.setProperty("rate", 175)
            engine.say(text)
            engine.runAndWait()
            engine.stop()
        except Exception as e:
            print(f"(speech error: {e})")

    def record(self, timeout=6, phrase_limit=8):
        """Record one phrase from the microphone (AudioData), or None if nobody spoke."""
        with sr.Microphone() as source:
            self.recognizer.adjust_for_ambient_noise(source, duration=0.3)
            try:
                return self.recognizer.listen(source, timeout=timeout, phrase_time_limit=phrase_limit)
            except sr.WaitTimeoutError:
                return None

    # ---------- voice lock ----------
    TRAINING_PHRASES = [
        "Hello Jack, this is my voice.",
        "Open YouTube and play my favourite song.",
        "What is the weather like in Lahore today?",
        "Set a timer for ten minutes please.",
        "Jack, how much storage is left on my computer?",
        "Take a note: buy milk and bread tomorrow.",
    ]

    def train_voice(self):
        """Ask the owner to read a few sentences and save their voice print."""
        if self.voice_lock is None:
            self.speak("The voice lock isn't available on this installation.")
            return False
        if self.text_mode:
            self.speak("Voice training needs the microphone.")
            return False
        self.emit("training", "start")
        self._titled = False
        self.speak("Let's learn your voice. Please read each sentence I show, in your normal voice.")
        embeddings = []
        for i, phrase in enumerate(self.TRAINING_PHRASES, 1):
            for attempt in range(2):
                self.emit("training", f"{i}/{len(self.TRAINING_PHRASES)}: {phrase}")
                self.speak(f"Sentence {i}." if attempt == 0 else "Once more please.")
                self.emit("status", "listening")
                audio = self.record(timeout=8, phrase_limit=10)
                emb = self.voice_lock.embed_audio(audio) if audio is not None else None
                if emb is not None:
                    embeddings.append(emb)
                    break
        self.emit("training", "end")
        if self.voice_lock.train(embeddings):
            self.speak("Done! I know your voice now. I will only answer you.")
            return True
        self.speak("I couldn't hear you clearly enough. Please try again in a quieter place.")
        return False

    def voice_matches(self, audio):
        """True if the voice lock is off/untrained or the audio is the owner's voice."""
        if audio is None or self.voice_lock is None or not self.voice_lock.trained:
            return True
        ok, score = self.voice_lock.check(audio)
        self._last_score = score
        if not ok:
            print(f"(ignored: not your voice, match {score:.0%})")
            self.log_history("(ignored)", f"said '{self.wake_word}' but the voice didn't match ({score:.0%})")
            self.emit("ignored", f"{score:.0%}")  # status line only, nothing in the chat
        return ok

    def listen(self, prompt=None, timeout=6, gate=False):
        """Return what the user said (lowercase) or '' if nothing understood.
        gate=True (main loop): just return the words; process_heard() decides whether it's for Jack
        and checks the voice only then. Otherwise (yes/no answers, notes) the voice is checked here."""
        if self.text_mode:
            try:
                return input(prompt or "You: ").strip("﻿ \t").lower()
            except EOFError:
                return "exit"

        self.emit("status", "listening" if time.time() < self.active_until or not self.use_wake_word
                  else "waiting")
        print("Listening..." if not prompt else prompt)
        audio = self.record(timeout)
        self._last_audio = audio
        if audio is None:
            return ""
        if not gate and not self.voice_matches(audio):
            return ""
        try:
            text = self.recognizer.recognize_google(audio, language=self.speech_lang).lower()
            if not gate:
                print(f"You: {text}")
                self.emit("heard", text)
                self.log_history("You (voice)", text)
            return text
        except sr.UnknownValueError:
            return ""
        except sr.RequestError:
            self.emit("status", "offline")
            if time.time() - getattr(self, "_last_net_warning", 0) > 60:  # don't repeat every few seconds
                self._last_net_warning = time.time()
                self.speak("I can't reach the speech service. Check your internet connection.")
            return ""

    def confirm(self, question):
        if self.on_event:
            return self._confirm_gui(question)
        self.speak(question + " Say yes or no.")
        for _ in range(3):  # give a few chances to answer
            answer = self.listen("(yes / no) ")
            if re.search(r"\b(yes|yeah|yep|yup|sure|ok|okay|do it|confirm|haan|han|ha|ji)\b", answer):
                return True
            if re.search(r"\b(no|nope|nahi|nahin|cancel|stop|don't)\b", answer):
                self.speak("Okay, cancelled.")
                return False
            if answer:
                self.speak("Please say yes or no.")
        self.speak("No answer, so I cancelled it.")
        return False

    def _confirm_gui(self, question):
        """Ask yes/no: answer by clicking the dialog, typing, or saying yes / no."""
        self.ui_answer = None
        self.emit("confirm", question)
        self.speak(question + " Say yes or no.")
        yes_re = r"\b(yes|yeah|yep|yup|sure|ok|okay|do it|confirm|haan|han|ha|ji)\b"
        no_re = r"\b(no|nope|nahi|nahin|cancel|stop|don't)\b"
        result, deadline = None, time.time() + 25
        while result is None and time.time() < deadline and self.running:
            if self.ui_answer is not None:
                result = self.ui_answer
                break
            answer = ""
            if self.typed is not None and not self.typed.empty():
                item = self.typed.get_nowait()
                answer = item if isinstance(item, str) else ""
                if answer:
                    self.emit("heard", answer)
            else:
                try:
                    answer = self.listen("(yes / no) ", timeout=3)
                except Exception:
                    time.sleep(0.5)
            if re.search(yes_re, answer):
                result = True
            elif re.search(no_re, answer):
                result = False
        self.emit("confirm_done")
        if not result:
            self.speak("Okay, cancelled." if result is False else "No answer, so I cancelled it.")
        return bool(result)

    # ---------- command handling ----------
    def handle(self, cmd, allow_ai=True):
        self._allow_ai = allow_ai
        self._titled = False  # the first reply to this command gets "boss"
        cmd = " ".join(self.wake_re.sub(" ", cmd).split())
        # drop filler at the start: "and play ...", "i say open chrome", "please open ..."
        cmd = re.sub(r"^(?:(?:and|then|ok|okay|so|now|please|i said|i say|can you|could you|will you)\s+)+",
                     "", cmd).strip()
        original = cmd
        cmd = roman_urdu.to_english(cmd)  # "youtube kholo" -> "open youtube"
        if cmd != original:
            self.log_history("(understood as)", cmd)
        if not cmd:
            self.speak("Yes?")
            return

        # greetings / info
        words = cmd.split()
        if words[0] in ("hello", "hi", "hey") and len(words) <= 3:
            self.speak("Hello! How can I help you?")
        elif "your name" in cmd:
            self.speak(f"I am {self.name}, your PC assistant.")
        elif re.search(r"\b(who am i|know who i am|who i am|main kaun hoon|mai kon hu|main kon hun)\b", cmd):
            self.speak(f"You are my {self.user_title}! I only listen to you." if self.user_title
                       else "You are my owner! I only listen to you.")
        elif re.search(r"\b(hear me|listening)\b", cmd):
            self.speak("Yes, I can hear you.")
        elif re.search(r"\b(train|learn|remember|set|record)( my)? (voice|awaz|aawaz)\b", cmd):
            self.train_voice()
        elif re.search(r"\b(forget|delete|reset)( my)? (voice|awaz|aawaz)\b", cmd):
            if self.voice_lock and self.confirm("Forget your voice? Then I will answer anyone."):
                self.voice_lock.forget()
                self.speak("Okay, I forgot your voice. I will answer everyone until you train me again.")
        elif cmd in ("time", "the time") or re.search(
                r"\b(what(?:'s| is)? (?:the )?time|time (?:is it|now|please|kya|batao)|kitne baje|tell me the time|current time)\b", cmd) \
                or ("time" in cmd and "what" in cmd and "timer" not in cmd):
            now = datetime.datetime.now()
            self.speak("It's " + now.strftime("%I:%M %p").lstrip("0"))
        elif re.search(r"\b(date|what day|which day)\b", cmd) and "update" not in cmd:
            self.speak("Today is " + datetime.datetime.now().strftime("%A, %d %B %Y"))
        elif re.search(r"\b(write|take|make) a note\b", cmd):
            self.take_note()

        # all the extra commands in skills.py
        elif skills.dispatch(self, cmd):
            pass

        # play on youtube
        elif cmd.startswith("play "):
            query = cmd[5:].replace("on youtube", "").strip()
            self.speak(f"Playing {query} on YouTube")
            webbrowser.open("https://www.youtube.com/results?search_query=" + urllib.parse.quote(query))

        # web search
        elif cmd.startswith(("search ", "google ")) or "search for" in cmd:
            query = cmd.split("search for", 1)[-1] if "search for" in cmd else cmd.split(" ", 1)[1]
            query = query.replace("on google", "").strip()
            self.speak(f"Searching for {query}")
            webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote(query))

        # open things
        elif cmd.startswith("open "):
            self.open_target(cmd[5:].strip())
        elif cmd.startswith("close "):
            self.close_app(cmd[6:].strip())

        # system
        elif "volume up" in cmd or "increase volume" in cmd:
            self.press_media_key(0xAF, 5)
            self.speak("Volume up")
        elif "volume down" in cmd or "decrease volume" in cmd:
            self.press_media_key(0xAE, 5)
            self.speak("Volume down")
        elif "mute" in cmd:
            self.press_media_key(0xAD, 1)
            self.speak("Toggled mute")
        elif "screenshot" in cmd:
            self.take_screenshot()
        elif "lock" in cmd and ("pc" in cmd or "computer" in cmd or "screen" in cmd):
            self.speak("Locking the computer")
            subprocess.run("rundll32.exe user32.dll,LockWorkStation", creationflags=NO_WINDOW)
        elif "cancel shutdown" in cmd or "abort shutdown" in cmd:
            subprocess.run("shutdown /a", creationflags=NO_WINDOW)
            self.speak("Shutdown cancelled")
        elif "shutdown" in cmd or "shut down" in cmd:
            if self.confirm("Are you sure you want to shut down the computer?"):
                self.speak("Shutting down in 10 seconds")
                subprocess.run("shutdown /s /t 10", creationflags=NO_WINDOW)
        elif "restart" in cmd:
            if self.confirm("Are you sure you want to restart the computer?"):
                self.speak("Restarting in 10 seconds")
                subprocess.run("shutdown /r /t 10", creationflags=NO_WINDOW)

        # exit
        elif re.search(r"\b(exit|quit|goodbye|bye|stop listening)\b", cmd):
            self.speak("Goodbye!")
            self.running = False
        elif len(cmd.split()) <= 3 and len(cmd) >= 4 and any(
                best_match(fix_spoken_names(cmd), names, cutoff=0.85)
                for names in (APPS, WEBSITES, self.installed_apps())):
            self.open_target(cmd)  # just an app name: "jack whatsapp" -> open WhatsApp
        elif allow_ai and self.ask_ai(original):
            pass
        else:
            self.speak("Sorry, I don't know how to do that yet. Say help to hear what I can do.")

    def open_target(self, phrase):
        """Open an app, website, drive or folder from a loosely spoken phrase.
        Order: built-in apps -> known folders -> installed apps (incl. Store apps) -> websites -> web search."""
        phrase = fix_spoken_names(phrase.translate(str.maketrans("", "", string.punctuation)).lower().strip())
        wants_web = bool(re.search(r"\b(website|site|web|browser|online|in chrome|on chrome|in edge)\b", phrase))
        wants_app = not wants_web and bool(re.search(r"\b(app|application|desktop|software|program)\b", phrase))
        phrase = re.sub(r"\b(?:on (?:the )?(?:web|website|internet)|in (?:the )?(?:browser|chrome|edge)|on chrome|"
                        r"website|site|online|desktop|software|program)\b", " ", phrase)
        phrase = re.sub(r"\s+", " ", phrase).strip()

        # "local disc d", "disk d", "d drive" -> D:\
        drive = None
        m = (re.search(r"\b(?:local\s+)?(?:disc|disk|drive)\s+([a-z])\b", phrase)
             or re.search(r"\b([a-z])\s+(?:drive|disc|disk)\b", phrase))
        if m and os.path.exists(m.group(1).upper() + ":\\"):
            drive = m.group(1).upper() + ":\\"
            phrase = (phrase[:m.start()] + " " + phrase[m.end():]).strip()

        wants_folder = drive is not None or "folder" in phrase.split()
        light = " ".join(w for w in phrase.split()
                         if w not in {"the", "my", "folder", "app", "application", "website"})
        heavy = " ".join(w for w in phrase.split() if w not in FILLER_WORDS)
        candidates = [c for c in dict.fromkeys([light, heavy]) if c]

        if not candidates:
            if drive:
                self.speak(f"Opening drive {drive[0]}")
                os.startfile(drive)
            else:
                self.speak("Open what?")
            return

        def open_site(key):
            self.speak(f"Opening {key} website")
            webbrowser.open(WEBSITES[key])

        if wants_web and not wants_folder:  # "open whatsapp website", "open youtube in chrome"
            for name in candidates:
                key = best_match(name, WEBSITES)
                if key:
                    return open_site(key)

        for name in candidates:
            if not wants_folder and not wants_web:
                key = best_match(name, APPS)
                if key:
                    self.speak(f"Opening {key}")
                    subprocess.Popen(APPS[key], shell=True, creationflags=NO_WINDOW)
                    return
            if not wants_app:
                key = best_match(name, FOLDERS)
                if key:
                    self.speak(f"Opening {os.path.basename(FOLDERS[key].rstrip(os.sep))} folder")
                    os.startfile(FOLDERS[key])
                    return

        if not wants_folder and not wants_web:
            for name in candidates:  # apps installed on this PC win over websites
                app = self.find_installed_app(name)
                if app:
                    title, target = app
                    self.speak(f"Opening {title}")
                    if target.startswith("shell:"):
                        subprocess.Popen(["explorer.exe", target], creationflags=NO_WINDOW)
                    else:
                        os.startfile(target)
                    return

        if not wants_folder and not wants_app:
            for name in candidates:
                key = best_match(name, WEBSITES)
                if key:
                    return open_site(key)

        if not wants_app:
            for name in candidates:
                path = self.find_folder(name, [drive] if drive else SEARCH_ROOTS)
                if path:
                    self.speak(f"Opening {os.path.basename(path)} folder")
                    os.startfile(path)
                    return

        name = candidates[-1]
        if wants_folder:
            self.speak(f"Sorry, I couldn't find {name}.")
        elif wants_app:
            self.speak(f"I couldn't find an app called {name} on this computer.")
        else:
            self.speak(f"{name} isn't installed, so I'm opening it on the web.")
            webbrowser.open("https://duckduckgo.com/?q=" + urllib.parse.quote("!ducky " + name))

    @staticmethod
    def find_folder(name, roots, depth=2):
        """Search a couple of levels under each root for a folder with a similar name."""
        found = {}
        for root in roots:
            level = [root]
            for _ in range(depth):
                nxt = []
                for parent in level:
                    try:
                        entries = list(os.scandir(parent))
                    except OSError:
                        continue
                    for e in entries:
                        if e.is_dir(follow_symlinks=False) and e.name.lower() not in SKIP_DIRS \
                                and not e.name.startswith("."):
                            found.setdefault(e.name, e.path)
                            nxt.append(e.path)
                level = nxt
        key = best_match(name, found, cutoff=0.75)
        return found[key] if key else None

    _apps_cache = (0.0, {})

    @classmethod
    def installed_apps(cls):
        """{title: target} for every app in the Start menu, including Microsoft Store apps
        (WhatsApp, Claude, Teams...). Store apps open through 'shell:AppsFolder\\<AppID>'."""
        stamp, apps = cls._apps_cache
        if apps and time.time() - stamp < 600:
            return apps
        apps = {}
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
                capture_output=True, timeout=20, creationflags=NO_WINDOW).stdout.decode("utf-8", "ignore")
            items = json.loads(out) if out.strip() else []
            for it in items if isinstance(items, list) else [items]:
                title, app_id = it.get("Name") or "", it.get("AppID") or ""
                if title and app_id and not app_id.lower().startswith("http") and "uninstall" not in title.lower():
                    apps.setdefault(title, "shell:AppsFolder\\" + app_id)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        dirs = [os.path.join(os.environ.get("PROGRAMDATA", ""), r"Microsoft\Windows\Start Menu\Programs"),
                os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs")]
        for d in dirs:  # fallback if Get-StartApps isn't available
            for lnk in glob.glob(os.path.join(d, "**", "*.lnk"), recursive=True):
                title = os.path.splitext(os.path.basename(lnk))[0]
                if "uninstall" not in title.lower():
                    apps.setdefault(title, lnk)
        cls._apps_cache = (time.time(), apps)
        return apps

    @classmethod
    def find_installed_app(cls, name):
        """Find an installed app by spoken name: 'chrome' -> ('Google Chrome', target), or None."""
        apps = cls.installed_apps()
        key = best_match(name, apps, cutoff=0.75)
        if not key and len(squash(name)) >= 3:  # 'chrome' is a word in 'Google Chrome', 'code' in 'Visual Studio Code'
            word = re.compile(r"\b" + re.escape(name.lower()) + r"\b")
            hits = [t for t in apps if word.search(t.lower())]
            key = min(hits, key=len) if hits else None
        return (key, apps[key]) if key else None

    def close_app(self, name):
        name = fix_spoken_names(name.lower())
        wants_tab = bool(re.search(r"\b(tab|website|site|web)\b", name))
        name = " ".join(w for w in name.split()
                        if w not in ("the", "my", "on", "app", "application", "website", "site", "web", "tab"))
        if not wants_tab and self.close_running_app(name):
            return
        site = best_match(name, WEBSITES)
        if site and not best_match(name, APPS):
            skills.hotkey("ctrl", "w")  # websites live in browser tabs: close the current tab
            self.speak(f"Closed the {site} tab")
            return
        if name in ("all", "everything", "all windows", "all apps"):
            skills.hotkey("win", "d")
            self.speak("I've minimized everything. I won't force-close all apps, so you don't lose work.")
            return
        exe = {
            "notepad": "notepad.exe", "calculator": "CalculatorApp.exe", "paint": "mspaint.exe",
            "chrome": "chrome.exe", "edge": "msedge.exe", "word": "WINWORD.EXE",
            "excel": "EXCEL.EXE", "spotify": "Spotify.exe", "vs code": "Code.exe",
        }.get(name, name.replace(" ", "") + ".exe")
        result = subprocess.run(f"taskkill /im {exe} /f", shell=True, capture_output=True, creationflags=NO_WINDOW)
        self.speak(f"Closed {name}" if result.returncode == 0 else f"{name} doesn't seem to be running")

    def close_running_app(self, name):
        """Close a running desktop app (e.g. WhatsApp, Claude) by name. True if something was closed."""
        try:
            import psutil
        except ImportError:
            return False
        target = squash(name)
        if len(target) < 3 or target in ("jack", "all", "everything"):
            return False
        me = {os.getpid(), os.getppid()}
        procs = []
        for p in psutil.process_iter(["name", "pid"]):
            pname = squash(os.path.splitext(p.info["name"] or "")[0])
            if p.info["pid"] not in me and pname and (pname == target or pname.startswith(target)):
                procs.append(p)
        if not procs:
            return False
        for p in procs:
            try:
                p.terminate()
            except psutil.Error:
                pass
        self.speak(f"Closed {name}")
        return True

    @staticmethod
    def press_media_key(vk_code, times):
        import ctypes
        for _ in range(times):
            ctypes.windll.user32.keybd_event(vk_code, 0, 0, 0)
            ctypes.windll.user32.keybd_event(vk_code, 0, 2, 0)

    def take_screenshot(self):
        try:
            from PIL import ImageGrab
        except ImportError:
            self.speak("Install the Pillow package to take screenshots.")
            return
        folder = FOLDERS["pictures"]
        path = os.path.join(folder, datetime.datetime.now().strftime("screenshot_%Y%m%d_%H%M%S.png"))
        ImageGrab.grab().save(path)
        self.speak("Screenshot saved in your Pictures folder")

    def take_note(self):
        self.speak("What should I write?")
        note = self.listen("Note: ")
        if not note:
            self.speak("I didn't catch that.")
            return
        with open(self.notes_path, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.datetime.now():%Y-%m-%d %H:%M}] {note}\n")
        self.speak("Note saved")

    # ---------- main loop ----------
    def greet(self):
        hour = datetime.datetime.now().hour
        greeting = "Good morning" if hour < 12 else "Good afternoon" if hour < 18 else "Good evening"
        hint = f" Say '{self.wake_word}' followed by a command." if self.use_wake_word else ""
        title = f" {self.user_title}" if self.user_title else ""
        self._titled = True
        self.speak(f"{greeting}{title}! I am {self.name}.{hint}")

    def process_heard(self, heard):
        """Apply the wake-word rules to something heard, and run it if it's a command."""
        if not heard:
            return
        audio, self._last_audio = getattr(self, "_last_audio", None), None
        said = heard
        if self.use_wake_word:
            if self.wake_re.search(heard):
                heard = " ".join(self.wake_re.sub(" ", heard).split()).strip(" ,.")
            elif time.time() > self.active_until:
                print(f"(ignored, no '{self.wake_word}': {heard})")
                return  # not for Jack: ignore quietly, no voice check, nothing shown
        # it's for Jack: now make sure it's really your voice
        if not self.voice_matches(audio):
            return
        self.emit("status", "thinking")
        print(f"You: {said}")
        self.emit("heard", said)
        score = getattr(self, "_last_score", None)
        self._last_score = None
        self.log_history("You (voice)", said + (f"   [voice match {score:.0%}]" if score is not None else ""))
        if self.use_wake_word and not heard:
            # just "Jack": the very next sentence (within a few seconds) is the command
            self._titled = False
            self.speak("Yes?")
            self.active_until = time.time() + ACTIVE_SECONDS
            return
        self.active_until = 0.0  # one command per "Jack"
        self.handle(heard)

    def run(self):
        self.greet()
        while self.running:
            self.process_heard(self.listen(gate=True))


def main():
    parser = argparse.ArgumentParser(description="PC voice assistant")
    parser.add_argument("--text", action="store_true", help="type commands instead of speaking")
    parser.add_argument("--no-wake", action="store_true", help="don't require the wake word")
    args = parser.parse_args()
    cfg = {}
    try:  # share the AI settings saved by the Jack app
        import json
        with open(os.path.join(DATA_DIR, "config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        pass
    try:
        Assistant(text_mode=args.text, use_wake_word=not args.no_wake,
                  ai_enabled=cfg.get("ai_enabled", True), api_key=cfg.get("api_key"),
                  voice_lock_on=cfg.get("voice_lock", True),
                  voice_threshold=cfg.get("voice_threshold", 0.45),
                  speech_lang=cfg.get("speech_lang", "en-IN"),
                  user_title=cfg.get("user_title", "boss")).run()
    except KeyboardInterrupt:
        print("\nBye!")
        sys.exit(0)


if __name__ == "__main__":
    main()
