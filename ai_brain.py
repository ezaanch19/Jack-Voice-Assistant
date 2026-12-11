"""
Jack's AI brain (Claude).

- Free-form requests ("mujhe cheema ka gaana sunao", "make a folder for my school work") are turned
  into Jack's own commands through the `jack_command` tool, so the PC actions (and their yes/no
  safety questions) stay exactly the same.
- Anything else (questions, chat, advice) gets a short spoken answer.

Credentials: an API key saved in Jack's Settings, or else ANTHROPIC_API_KEY / an `ant auth login` profile.
"""

import datetime

import anthropic

MODEL = "claude-opus-5-5"
MAX_HISTORY_TURNS = 8      # earlier question/answer pairs kept for follow-up questions
MAX_TOOL_ROUNDS = 5

SYSTEM_PROMPT = """You are {name}, a friendly voice assistant running on the user's Windows PC.
The user's words come from speech recognition, so they may contain misheard or misspelled words,
mixed English and Roman Urdu, or missing punctuation. Work out what they most likely meant
(for example "you tube" is YouTube, "chalao" means play or run, "kholo" means open, "band karo" means
close or turn off). Only ask a short question back if the request really can't be understood.
Everything you write is read aloud by a text-to-speech voice, so:
- Answer in 1 to 3 short sentences unless the user asks for more detail.
- Plain sentences only: no markdown, lists, emojis, URLs or code blocks.
- Reply in the language the user spoke. If they use Urdu or Hindi, reply in Roman Urdu written with
  English letters (the voice cannot read Urdu script).

You can control the PC with the jack_command tool. It runs one of Jack's built-in English commands.
Use it whenever the user wants something done on the PC or the web, rewriting their request into
the simplest matching command. Useful commands:
  open <app, website or folder> | close <app> | play <song or video> | search <query> |
  search <query> on youtube/amazon/maps/images | go to <site> | directions to <place> |
  weather in <city> | news about <topic> | translate <text> to <language> |
  find file <name> | open file <name> | create folder <name> in <folder> | create file <name> |
  delete file <name> | rename file <a> to <b> | move file <a> to <folder> | largest files in <folder> |
  how much storage is left | battery | cpu usage | what's running | my ip address |
  volume up | volume down | set volume to <n> | mute | brightness up/down | dark mode | light mode |
  open <wifi/bluetooth/sound/display> settings | screenshot | lock the computer | sleep |
  shut down | restart | minimize | maximize | show desktop | switch window | new tab | close tab |
  type <text> | press <keys> | pause | next song | set a timer for <time> |
  remind me to <task> in <time> | set alarm for <time> | take a note | read my notes
You may call it more than once for multi-step requests. Jack speaks each command's result aloud
himself and the tool returns what he said. Jack asks the user before anything risky (deleting,
shutting down), so just send the command.
After using the tool, do not repeat what Jack already said. Reply with an empty message, or one short
sentence only if something important is missing (for example the command failed).
Never invent PC information such as file names, battery level or storage; get it with the tool."""

JACK_TOOL = {
    "name": "jack_command",
    "description": "Run one of Jack's built-in commands on the user's PC (open apps, files, websites, "
                   "system settings, media, timers and more). Returns what Jack said aloud.",
    "input_schema": {
        "type": "object",
        "properties": {
            "command": {"type": "string",
                        "description": "A single simple English command, e.g. 'open youtube' or "
                                       "'play brownie by cheema'."},
        },
        "required": ["command"],
        "additionalProperties": False,
    },
    "strict": True,
}


class AIBrain:
    def __init__(self, api_key=None):
        self.client = anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()
        self.history = []  # [{"role": "user"/"assistant", "content": str}], text only

    def ask(self, assistant, text):
        """Answer `text`, running PC commands through `assistant` when needed.
        Returns the final text for Jack to speak ('' if there is nothing more to say)."""
        now = datetime.datetime.now().strftime("%A %d %B %Y, %I:%M %p")
        messages = self.history + [{"role": "user", "content": f"[Local time: {now}]\n{text}"}]
        final_text = ""
        for _ in range(MAX_TOOL_ROUNDS):
            response = self.client.beta.messages.create(
                model=MODEL,
                max_tokens=4000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                output_config={"effort": "low"},  # fast replies for voice
                system=SYSTEM_PROMPT.format(name=assistant.name),
                tools=[JACK_TOOL],
                messages=messages,
            )
            if response.stop_reason == "refusal":
                final_text = "Sorry, I can't help with that."
                break
            messages.append({"role": "assistant", "content": response.content})
            final_text = " ".join(b.text for b in response.content if b.type == "text").strip()
            tool_uses = [b for b in response.content if b.type == "tool_use"]
            if response.stop_reason != "tool_use" or not tool_uses:
                break
            results = []
            for tu in tool_uses:
                said = assistant.run_tool_command(str(tu.input.get("command", "")))
                results.append({"type": "tool_result", "tool_use_id": tu.id,
                                "content": said or "(done; Jack said nothing)"})
            messages.append({"role": "user", "content": results})

        # remember this exchange as plain text for follow-up questions
        self.history += [{"role": "user", "content": text},
                         {"role": "assistant", "content": final_text or "(done)"}]
        self.history = self.history[-2 * MAX_HISTORY_TURNS:]
        return final_text
