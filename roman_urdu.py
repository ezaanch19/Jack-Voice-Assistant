"""
Turns common Roman Urdu / Hindi commands into Jack's English commands, so they work even without
the AI brain.  e.g.  "youtube kholo" -> "open youtube",  "cheema ka gaana lagao" -> "play cheema".
"""

import re

_V_OPEN = r"(?:kholo|khol do|khol dein|khol den|khol|open karo|open kar do|open kro|chalu karo|start karo)"
_V_CLOSE = r"(?:band karo|band kar do|band kro|bnd karo|bnd kro|close karo|close kar do|close kro)"
_V_PLAY = r"(?:chalao|chala do|lagao|laga do|bajao|baja do|sunao|suna do|play karo|play kar do|play kro)"
_V_SEARCH = r"(?:search karo|search kar do|search kro|dhundo|dhoondo|dhundho|talash karo|google karo)"
_V_DO = r"(?:karo|kar do|kro|kardo|kijiye|karein|karen)"
_PLEASE = r"(?:\s+(?:please|plz|zara|jaldi|abhi|na))*"

RULES = [
    # system
    (rf"^(?:computer|pc|laptop|system) (?:ko )?(?:band|shut ?down) {_V_DO}?{_PLEASE}$", "shut down"),
    (rf"^(?:computer|pc|laptop|system) (?:ko )?restart {_V_DO}?{_PLEASE}$", "restart"),
    (rf"^(?:computer|pc|laptop|screen) (?:ko )?lock {_V_DO}?{_PLEASE}$", "lock the computer"),
    (rf"^(?:awaz|aawaz|awaaz|volume|sound) (?:ko )?(?:barhao|badhao|bado|tez {_V_DO}|zyada {_V_DO}|ziada {_V_DO}|upar {_V_DO}|up {_V_DO}|full {_V_DO}){_PLEASE}$", "volume up"),
    (rf"^(?:awaz|aawaz|awaaz|volume|sound) (?:ko )?(?:kam {_V_DO}|dheemi {_V_DO}|dheema {_V_DO}|ahista {_V_DO}|neeche {_V_DO}|down {_V_DO}|ghatao){_PLEASE}$", "volume down"),
    (rf"^(?:awaz|aawaz|awaaz|volume|sound) (?:ko )?(?:band {_V_DO}|mute {_V_DO}){_PLEASE}$|^mute {_V_DO}$", "mute"),
    (r"^(?:awaz|aawaz|volume) (\d{1,3})(?: percent| %)? (?:par |pe )?(?:karo|kar do|set karo|rakho)$", r"set volume to \1"),
    (r"^screen ?shot (?:lo|le lo|lelo|lena|kheencho|khencho)$", "take a screenshot"),
    (r"^(?:battery|charging) (?:kitni|kitna|kitne) (?:hai|he|h|reh gayi|bachi)", "battery"),
    (r"^(?:storage|jagah|space|memory) (?:kitni|kitna) (?:hai|he|h|bachi|baqi|khali)", "how much storage is left"),
    # time / date / info
    (r"^(?:aaj|aj) (?:ki )?(?:date|tareekh|tarikh) (?:kya|kia) (?:hai|he|h)|^(?:date|tareekh|tarikh) (?:kya|kia|batao)", "what's the date"),
    (r"^(?:aaj|aj) (?:kaun ?sa|konsa|kon sa) din (?:hai|he|h)", "what day is it"),
    (r"^(.+?) (?:ka|ki|ke) mausam(?: kaisa| kesa)?(?: hai| he| h| batao)?$", r"weather in \1"),
    (r"^mausam(?: kaisa| kesa)?(?: hai| he| h| batao)?$", "weather"),
    (r"^(?:aaj ki )?(?:khabrein|khabren|khabar|news) (?:sunao|batao|suna do)$", "news"),
    (r"^(.+?) (?:ki|ke bare mein|ke baare mein) (?:khabrein|khabren|news) (?:sunao|batao)$", r"news about \1"),
    (r"^(?:koi )?(?:joke|latifa|lateefa|lateefay|chutkula) (?:sunao|suna do|batao)$", "tell me a joke"),
    (r"^(\d+) (?:minute|minat|mint|minutes|mins?) (?:ka|ki) (?:timer|alarm) (?:lagao|laga do|set karo|set kro)$", r"set a timer for \1 minutes"),
    (r"^(?:note|yaad dasht) (?:likho|likh lo|likh do|banao|bana lo)$", "take a note"),
    (r"^(?:mere |meri )?notes? (?:sunao|parho|padho|parh do)$", "read my notes"),
    (r"^(?:next|agla) (?:gaana|gana|song|video)?(?: lagao| chalao| karo)?$", "next song"),
    (r"^(?:pichla|previous) (?:gaana|gana|song|video)?(?: lagao| chalao| karo)?$", "previous song"),
    (r"^(?:gaana|gana|song|video|music) (?:roko|rok do|band karo|pause karo)$", "pause"),
    # files
    (r"^(.+?) (?:naam ka |nam ka )?folder (?:banao|bana do|bnao|create karo)$", r"create folder \1"),
    (r"^(.+?) (?:naam ki |nam ki )?file (?:banao|bana do|bnao|create karo)$", r"create file \1"),
    (rf"^(.+?) (?:file )?(?:dhundo|dhoondo|dhundho|talash karo|kahan hai|kaha hai)$", r"find file \1"),
    (r"^(.+?) (?:ko )?(?:delete karo|delete kar do|mita do|hata do)$", r"delete file \1"),
    # generic "X kholo / X band karo / X lagao / X search karo"
    (rf"^(.+?) (?:ka |ki |ke )?(?:gaana|gana|gane|song|songs|video|naat|music) {_V_PLAY}{_PLEASE}$", r"play \1"),
    (rf"^(?:gaana|gana|song) (.+?) {_V_PLAY}{_PLEASE}$", r"play \1"),
    (rf"^(.+?) {_V_PLAY}{_PLEASE}$", r"play \1"),
    (rf"^(.+?) (?:ko )?{_V_OPEN}{_PLEASE}$", r"open \1"),
    (rf"^(.+?) (?:ko )?{_V_CLOSE}{_PLEASE}$", r"close \1"),
    (rf"^(.+?) (?:ko |ke bare mein |ke baare mein )?{_V_SEARCH}{_PLEASE}$", r"search \1"),
    (r"^(.+?) (?:kya|kia) (?:hai|he|h|hota hai|hoti hai)$", r"what is \1"),
    (r"^(.+?) (?:kaun|kon) (?:hai|he|h|tha|thi)$", r"who is \1"),
]
_COMPILED = [(re.compile(p), r) for p, r in RULES]
_ENGLISH_START = re.compile(r"^(open|close|play|search|find|create|make|delete|rename|move|copy|set|what|who|how|"
                            r"take|read|tell|go|turn|show|type|press|translate|directions|lock|shut|restart)\b")


def to_english(cmd):
    """Return the English command for a Roman Urdu one, or the input unchanged."""
    c = cmd.strip().lower().rstrip("?.! ")
    c = re.sub(r"^(?:jack |jaik |jak )?(?:zara |please |plz |bhai |yaar |yar )+", "", c)
    if _ENGLISH_START.match(c):
        return cmd
    for pattern, repl in _COMPILED:
        m = pattern.search(c)
        if m:
            out = m.expand(repl) if "\\" in repl else repl
            return re.sub(r"\s+(?:ko|ka|ki|ke|wala|wali)$", "", out.strip())
    return cmd
