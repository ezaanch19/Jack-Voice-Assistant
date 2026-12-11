# Jack - PC Voice Assistant for Windows

Jack listens through your microphone and does things on your Windows PC: opens apps, folders and
websites, manages files, controls the system and media, answers questions, and more.
It understands English and Roman Urdu ("youtube kholo", "awaz barhao").

## Features

- **Wake word**: every command starts with "Jack" ("Jack, open WhatsApp"). Anything else is ignored.
  Say just "Jack" and the next sentence is the command.
- **Voice lock**: learns your voice (read 6 sentences) and ignores other people and the TV.
  Runs offline on your PC with the WeSpeaker ResNet34 speaker model.
- **Installed apps first**: opens desktop and Microsoft Store apps (WhatsApp, Claude, Teams...)
  before falling back to websites.
- **Roman Urdu**: common Urdu/Hindi commands are turned into Jack's commands.
- **AI brain (optional)**: with a Claude API key, Jack answers any question and understands any request.
- **Windows app**: chat window, system tray, start with Windows (shown or hidden), installer.
- Calls you "boss" (change it in Settings > "Jack calls me").

## Install (Windows app)

1. Build the installer (below), or download `JackSetup.exe` from this repo's Releases if there is one.
2. Run **JackSetup.exe**. The install folder defaults to **D:\Jack** when a D: drive exists
   (use Browse to change it). Silent install: `JackSetup.exe --silent --dir "D:\Jack" --startup`.
3. Turn the **Mic ON** and say "Jack, ...", press **Talk now**, or type a command.
4. Closing the window keeps Jack running in the system tray (near the clock).

**Settings**: name, wake word, voice and speed, language, start with Windows, start hidden,
voice lock and strictness, AI brain and Claude API key ("Get a key" opens the Claude Console).

## Your data stays on your PC

Everything personal lives in the `data` folder next to Jack.exe (`%APPDATA%\Jack` when run from source)
and is **not** part of this repository:

| File | What |
|---|---|
| `config.json` | Settings, including your Claude API key |
| `voice_profile.json` | Your voice print for the voice lock |
| `my_folders.json` | Your own folder names (see Customize) |
| `history.log` | What Jack heard and said, to check misunderstandings |
| `notes.txt` | Your notes |

## Build from source

Needs Windows, Python 3.10+ and an internet connection.

```powershell
git clone <this repository's URL>
cd <repository folder>
powershell -ExecutionPolicy Bypass -File build.ps1
```

`build.ps1` installs the requirements, downloads the voice-lock model (about 26 MB) the first time,
and creates `dist\Jack\Jack.exe` and the installer `dist\JackSetup.exe`.
To use a specific Python: `build.ps1 -Python C:\Path\To\python.exe`.

Run from source without building:

```powershell
python -m pip install -r requirements.txt
python jack_app.py          # the Windows app
python assistant.py --text  # command line, type commands instead of speaking
```

`assistant.py` options: `--no-wake` (no wake word), `--text` (type instead of speak).
Speech recognition, weather, news and the AI brain need an internet connection.
Say **"help"** at any time to print the full command list.

## Commands

Anything that deletes, moves, renames, empties, sleeps, signs out, restarts or shuts down **asks "yes or no" first**.
Deleted files go to the Recycle Bin, so you can restore them.

### Files & storage
| Say | Does |
|---|---|
| how much storage is left | Free space on every drive |
| largest files in downloads | Lists the 5 biggest files in a folder |
| find file resume | Searches your PC and shows it in File Explorer |
| open file report pdf | Searches and opens the file |
| open latest download | Opens the newest file in Downloads |
| create folder photos in documents | New folder (Desktop if no place given) |
| create file notes dot txt / create python file test | New file and opens it |
| delete file old notes | Moves it to the Recycle Bin (asks first) |
| rename file a to b | Renames (asks first) |
| move / copy file x to documents | Moves or copies (asks first) |
| open recycle bin / empty recycle bin | Empty asks first |
| clean temp files | Deletes temporary files (asks first) |
| open downloads / documents / projects / *any name* folder | Opens the folder |
| open local disk D / D drive | Opens the drive |

### System
| Say | Does |
|---|---|
| battery / cpu usage / system info / what's running | PC status |
| what is my ip address / check internet | Network info |
| volume up / volume down / mute / set volume to 40 | Volume |
| brightness up / brightness 70 | Screen brightness (laptops only) |
| dark mode / light mode | Switches the Windows theme |
| open wifi / bluetooth / display / sound / ... settings | Opens that Settings page |
| check for updates | Opens Windows Update |
| take a screenshot | Saves to Pictures |
| lock the computer / sleep / sign out | Sleep and sign out ask first |
| shut down / restart / cancel shutdown | Asks first |

### Apps, windows & keyboard
| Say | Does |
|---|---|
| open notepad / chrome / vs code / *any installed app* | Opens it |
| close chrome / notepad ... | Closes the app |
| minimize / maximize / show desktop / switch window / close window | Window control |
| snap left / snap right / task view | Window layout |
| new tab / close tab / next tab / reopen tab / refresh / go back | Browser control |
| type hello world comma how are you | Types the text where your cursor is |
| press enter / press control c / press tab 3 times | Presses keys |
| copy / paste / cut / undo / redo / select all / save | Shortcuts |
| scroll up / scroll down / zoom in / zoom out | Scroll and zoom |

### Media
| Say | Does |
|---|---|
| play *song name* | Searches YouTube |
| pause / resume / next song / previous song | Media keys (any player) |

### Web
| Say | Does |
|---|---|
| search *anything* | Google search |
| search cats on youtube / amazon / github / maps / images / reddit | Searches that site |
| go to instagram dot com / go to *site name* | Opens the website |
| directions to *place* | Google Maps |
| weather / weather in london | Speaks the weather |
| news / news about technology | Reads the top 5 headlines |
| who is / what is *anything* | Speaks a short Wikipedia answer |
| translate good morning to urdu | Google Translate |
| write an email to ali at gmail dot com | Opens a Gmail draft |

### Utilities
| Say | Does |
|---|---|
| what time is it / what's the date | Time and date |
| calculate 25 times 4 / what is 15 percent of 200 | Calculator |
| set a timer for 5 minutes | Beeps and shows a popup |
| remind me to drink water in 20 minutes | Reminder popup |
| set alarm for 7:30 am | Alarm (keep the assistant running) |
| take a note / read my notes | Notes in `notes.txt` |
| read clipboard | Reads copied text aloud |
| tell me a joke / flip a coin / roll a dice | Fun |
| exit / goodbye | Stops the assistant |

## Customize

- **Your folders**: edit `my_folders.json` in the data folder, then restart Jack:

  ```json
  {
    "folders": {"my project": "D:\\Work\\My Project", "projects": "D:\\Work"},
    "search_roots": ["D:\\Work"]
  }
  ```

  If speech recognition keeps mishearing a name, add the misheard version as another entry.
- `assistant.py`: `APPS`, `WEBSITES`, `SPOKEN_NAME_FIXES` (misheard app names), `WAKE_WORD`, `ASSISTANT_NAME`.
- `roman_urdu.py`: Roman Urdu phrases and the English commands they become.
- `skills.py`: every other command. To add your own, write a function decorated with `@skill` that
  returns `True` when it handled the command. `FILE_SEARCH_ROOTS` sets where file search looks.
- `ai_brain.py`: the Claude model and the instructions the AI follows.

## Project files

| File | What |
|---|---|
| `jack_app.py` | Windows app: window, tray, settings, start with Windows |
| `assistant.py` | Listening, wake word, commands, opening apps and folders |
| `skills.py` | About 70 extra commands (files, system, web, utilities) |
| `roman_urdu.py` | Roman Urdu to English commands |
| `voice_lock.py` | Voice lock (speaker recognition) |
| `ai_brain.py` | Optional AI brain (Claude API) |
| `jack_setup.py` | The installer |
| `make_icon.py` | Draws the app icon |
| `build.ps1` | Builds the app and the installer |

## Credits

- Voice lock model: [WeSpeaker ResNet34 (VoxCeleb)](https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM),
  licensed CC BY 4.0. It is downloaded by `build.ps1` and bundled into the built app.
- Speech recognition: the [SpeechRecognition](https://pypi.org/project/SpeechRecognition/) library (Google Web Speech).
- AI brain: [Claude](https://platform.claude.com) by Anthropic, through the `anthropic` Python SDK.
