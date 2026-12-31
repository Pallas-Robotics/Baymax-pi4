"""Start in the language Ember spoke last time.

[LANGUAGE] in the persona has every conversation start in English, so a Japanese-speaking
home was greeted in English after each restart. Ember's own replies show which language a
home speaks: once two replies in a row are in the same one, its name is saved on the robot
(ember_language.json in BAYMAX_DATA_DIR), and the next session's instructions say to start
in it. One reply isn't enough, so a single answer to misheard noise changes nothing.
Someone who speaks another language is asked first, as [LANGUAGE] says.

- Input: Ember's played replies, from runtime_monitor's transcript listeners. A reply that
  was held back never gets there.
- The language is judged here, from the script and common words (`detect`): Japanese,
  Korean, Chinese, Hindi (also in Latin letters), Bengali, Tamil, Telugu, Thai, Arabic,
  Hebrew, Greek, Russian, Ukrainian, English, Spanish, French, German, Italian, Portuguese
  and Dutch. Anything else, or a mix, leaves the saved language as it is.
- Only the language's name is stored, never what was said. Nothing new is sent except that
  name inside the session's instructions.
- BAYMAX_REMEMBER_LANGUAGE=0 turns it off; deleting the file goes back to English.
Tests: tests/test_language_memory.py.
"""
import copy
import json
import os
from pathlib import Path
import re

import runtime_monitor as monitor

MARKER = "[LANGUAGE LAST TIME]"
INSTRUCTION = """

[LANGUAGE LAST TIME]
The people here last spoke {language} with you. Start in {language}, not English: your
greeting, reminders and anything else you say first are in {language}, also when the message
asking for it is in English. This replaces "every conversation starts in English" in [LANGUAGE];
{language} is already agreed, so never ask about it, and everything else there still holds.
"""
REPLIES_IN_A_ROW = 2
JUDGED_CHARACTERS = 400

SCRIPTS = (("Korean", "\uac00-\ud7a3"), ("Hindi", "\u0900-\u097f"), ("Bengali", "\u0980-\u09ff"),
           ("Tamil", "\u0b80-\u0bff"), ("Telugu", "\u0c00-\u0c7f"), ("Thai", "\u0e00-\u0e7f"),
           ("Arabic", "\u0600-\u06ff"), ("Hebrew", "\u0590-\u05ff"), ("Greek", "\u0370-\u03ff"),
           ("Russian", "\u0400-\u04ff"))
KANA, HAN = "\u3040-\u30ff", "\u4e00-\u9fff"
URDU_LETTERS, UKRAINIAN_LETTERS = "ٹڈڑںےگچپ", "іїєґ"
WORDS = {
    "English": ("the and is are you your it's i'm i that that's this to of in for what how with have has do would like my "
                "a been was can be at on it me not all about always just so we there some or if out up"),
    "Spanish": "el la los las que de es está y en un una por para con cómo qué tu te me muy pero más estoy hola",
    "French": "le la les des est et un une que qui pour avec vous je tu dans pas c'est comment très sur mais suis",
    "German": "der die das und ist ein eine nicht ich du sie mit für auf wie was dir es zu den aber sehr bin",
    "Italian": "il lo la gli che di è e un una per con come sono non ti mi molto ma della oggi sei ciao",
    "Portuguese": "o a os as que de é e um uma para com como não você eu muito mas está estou em do da olá",
    "Dutch": "de het een en is niet ik je jij met voor op hoe wat van zijn maar heel ben dat ook",
    "Hindi": "hai hain hoon main mein aap kya nahi nahin bahut aur ka ki ke ko se bhi accha theek raha rahi namaste",
}
WORDS = {language: frozenset(words.split()) for language, words in WORDS.items()}
LANGUAGES = frozenset(WORDS) | {name for name, _ in SCRIPTS} | {"Japanese", "Chinese", "Ukrainian"}


def _count(text, characters):
    return len(re.findall(f"[{characters}]", text))


def detect(text):
    """The language of one reply, or None when it isn't clear."""
    letters = sum(character.isalpha() for character in text)
    if not letters:
        return None
    kana, han = _count(text, KANA), _count(text, HAN)
    if kana + han > letters / 2:
        return "Japanese" if kana >= 2 else "Chinese" if han >= 4 and not kana else None
    for language, characters in SCRIPTS:
        if _count(text, characters) > letters / 2 and letters >= 4:
            if language == "Arabic" and _count(text, URDU_LETTERS):
                return None
            if language == "Russian" and _count(text.lower(), UKRAINIAN_LETTERS):
                return "Ukrainian"
            return language
    words = re.findall(r"[^\W\d_]+(?:'[^\W\d_]+)?", text.lower().replace("’", "'"))
    scores = sorted(((sum(word in common for word in words), language) for language, common in WORDS.items()),
                    reverse=True)
    (best, language), (second, _) = scores[:2]
    return language if best >= 3 and best >= len(words) / 5 and best >= second * 1.4 else None


def enabled():
    return os.getenv("BAYMAX_REMEMBER_LANGUAGE", "1") != "0"


def _path():
    return Path(os.getenv("BAYMAX_DATA_DIR", Path(__file__).resolve().parents[2])) / "ember_language.json"


class LanguageMemory:
    def __init__(self, path=None):
        self.path = path
        self.replies = []
        self.language = self._load()

    def _file(self):
        return Path(self.path) if self.path is not None else _path()

    def _load(self):
        try:
            language = json.loads(self._file().read_text(encoding="utf-8"))["language"]
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return language if language in LANGUAGES else None

    def _save(self):
        target = self._file()
        temporary = target.with_suffix(".tmp")
        try:
            temporary.write_text(json.dumps({"language": self.language}), encoding="utf-8")
            os.replace(temporary, target)
            print(f"[LANGUAGE] Next start will be in {self.language}.", flush=True)
        except OSError as error:
            print(f"[LANGUAGE] Could not save the language ({error}).", flush=True)

    def observe(self, speaker, message):
        """A transcript listener: `message` is {'id', 'text'} with the reply's text so far."""
        if speaker != "ember" or not enabled():
            return
        language = detect(message["text"][-JUDGED_CHARACTERS:])
        if self.replies and self.replies[-1][0] == message["id"]:
            self.replies.pop()
        self.replies = (self.replies + [(message["id"], language)])[-REPLIES_IN_A_ROW:]
        agreed = {name for _, name in self.replies}
        known = self.language or "English"
        if len(self.replies) == REPLIES_IN_A_ROW and len(agreed) == 1 and language not in (None, known):
            self.language = language
            self._save()

    def apply(self, config):
        """Add the section once to the MVP persona; leave other prompts, and English, alone."""
        from features.persona import PERSONA
        instruction = config.get("system_instruction", "")
        if (not enabled() or self.language in (None, "English") or PERSONA not in instruction
                or MARKER in instruction):
            return config
        result = copy.deepcopy(config)
        result["system_instruction"] = instruction + INSTRUCTION.format(language=self.language)
        return result


memory = LanguageMemory()


def apply(config):
    return memory.apply(config)


def register(listeners=None):
    listeners = monitor.transcript_listeners if listeners is None else listeners
    if memory.observe not in listeners:
        listeners.append(memory.observe)


register()
