"""Hindi and Hinglish: understanding commands said in Hindi (Devanagari), romanised Hindi, or a mix with English.

Whisper writes Hindi speech in Devanagari and Hinglish mostly in Latin letters. This module
  1. transliterates Devanagari into Latin letters (an approximation, good enough to recognise known words),
  2. replaces Hindi number words, and
  3. maps the common command phrasings onto the English commands NEO already understands.

It is a phrase table, not a translator: sentences it does not recognise are passed on unchanged (a model or the clarifying
question handles them), and it never invents a command. The table is small on purpose; add phrases to it as you meet them.
"""

import re

# ---- Devanagari to Latin ---------------------------------------------------------------------------------------------------
_INDEPENDENT = {"अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo", "ऋ": "ri", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au",
                "अं": "an"}
_MATRA = {"ा": "aa", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo", "ृ": "ri", "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ं": "n", "ँ": "n",
          "ः": "h"}
_CONSONANT = {"क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "ng", "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n", "ट": "t",
              "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n", "प": "p", "फ": "f",
              "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh", "ष": "sh", "स": "s", "ह": "h",
              "क़": "q", "ख़": "kh", "ग़": "g", "ज़": "z", "ड़": "d", "ढ़": "dh", "फ़": "f"}
_VIRAMA = "्"
_DIGITS = {"०": "0", "१": "1", "२": "2", "३": "3", "४": "4", "५": "5", "६": "6", "७": "7", "८": "8", "९": "9"}


def has_devanagari(text: str) -> bool:
    return any("ऀ" <= ch <= "ॿ" for ch in text)


def devanagari_to_latin(text: str) -> str:
    """"समय क्या हुआ है" -> "samay kya hua hai". An approximation: the inherent "a" is dropped at the end of a word."""
    out: list[str] = []
    for word in re.split(r"(\s+)", text):
        if not has_devanagari(word):
            out.append(word)
            continue
        letters: list[str] = []
        chars = list(word)
        i = 0
        while i < len(chars):
            ch = chars[i]
            nxt = chars[i + 1] if i + 1 < len(chars) else ""
            if ch in _DIGITS:
                letters.append(_DIGITS[ch])
            elif ch in _INDEPENDENT:
                letters.append(_INDEPENDENT[ch])
            elif ch in _CONSONANT or (ch + nxt) in _CONSONANT:
                if (ch + nxt) in _CONSONANT:
                    ch, i = ch + nxt, i + 1
                    nxt = chars[i + 1] if i + 1 < len(chars) else ""
                base = _CONSONANT[ch]
                if nxt == _VIRAMA:
                    letters.append(base)
                    i += 1
                elif nxt in _MATRA:
                    letters.append(base)                    # the matra adds its own vowel on the next turn
                else:
                    letters.append(base + "a")              # inherent vowel
            elif ch in _MATRA:
                letters.append(_MATRA[ch])
            elif ch == _VIRAMA or ch in "ऺ़":
                pass
            elif ch in "।":
                letters.append(".")
            else:
                letters.append(ch)
            i += 1
        latin = "".join(letters)
        latin = re.sub(r"a$", "", latin) if len(latin) > 3 else latin       # "samaya" -> "samay"
        out.append(latin)
    return "".join(out)


# ---- number words ----------------------------------------------------------------------------------------------------------
_NUMBERS = {"ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "chhe": 6, "chhah": 6, "che": 6, "saat": 7,
            "aath": 8, "nau": 9, "das": 10, "gyarah": 11, "barah": 12, "pandrah": 15, "bees": 20, "pachchis": 25, "tees": 30,
            "chalis": 40, "pachas": 50, "saath": 60, "sau": 100}


def _hindi_numbers(text: str) -> str:
    """"paanch minute" -> "5 minute". A number word is changed only when a unit follows, so "do" (two, but also "do it") is safe."""
    words = "|".join(sorted(_NUMBERS, key=len, reverse=True))
    return re.sub(rf"\b({words})\b(?=\s+(?:minute|minutes|min|mint|second|seconds|sec|ghante|ghanta|hour|hours|baje))",
                  lambda m: str(_NUMBERS[m.group(1).lower()]), text, flags=re.I)


# ---- phrases -------------------------------------------------------------------------------------------------------------------
# (pattern on romanised, lower-cased text, replacement English command). The first match wins.
_PHRASES: list[tuple[str, str]] = [
    # before the general "X chalao" (open X) rule below: "gaana chalao" is music, not an app called gaana
    (r"\b(?:gaana|gana|gaane|gane|geet|songs?|music|sangeet)\b.*\b(?:chalao|chala do|chala de|bajao|baja do|baja de|sunao|suna do|laga do|lagao|play karo|play kar do)\b", "play some music"),
    (r"\bkal\b.*\b(?:mausam|weather|baarish|barish)\b|\b(?:mausam|weather|baarish|barish)\b.*\bkal\b", "what's the weather tomorrow"),
    (r"\b(?:mausam|baarish|barish)\b|\bweather\b.*\b(?:kaisa|kya|batao)\b", "what's the weather like"),
    (r"\b(?:abhi )?(?:kya )?(?:time|samay|waqt|vakt)\b.*\b(?:hua|hai|ho gaya|ho gya|kitna)\b|\bkitne baje\b|\btime batao\b|\bsamay batao\b", "what time is it"),
    (r"\b(?:aaj )?(?:ki |ka )?(?:tareekh|date|taarikh|din)\b.*\b(?:kya|batao|hai)\b|\baaj kya (?:din|date)\b", "what is the date"),
    (r"\b(?:battery|bijli)\b.*\b(?:kitni|kitna|kya|batao|percent)\b|\bkitni battery\b", "battery level"),
    (r"\b(\d+) (?:minute|min|mint)\b.*\btimer\b.*\b(?:lagao|laga do|laga de|set kar|chalu)\b|\btimer\b.*\b(\d+) (?:minute|min|mint)\b", "set a timer for {n} minutes"),
    (r"\b(\d+) (?:second|sec)\b.*\btimer\b|\btimer\b.*\b(\d+) (?:second|sec)\b", "set a timer for {n} seconds"),
    (r"\b(\d+) (?:ghante|ghanta|hour)\b.*\btimer\b|\btimer\b.*\b(\d+) (?:ghante|ghanta|hour)\b", "set a timer for {n} hours"),
    (r"\b(?:awaaz|avaaz|volume)\b.*\b(?:badhao|badha do|badha de|zyada|tez|upar|increase)\b", "volume up"),
    (r"\b(?:awaaz|avaaz|volume)\b.*\b(?:kam|dheere|neeche|ghatao|ghata do|decrease|dheema)\b", "volume down"),
    (r"\b(?:mute|chup|awaaz band)\b.*\b(?:karo|kar do|kar de)\b|\bmute kar\b", "mute"),
    (r"\bnote (?:kar lo|kar do|karo|kar le|likh lo|likho)\b[ ,:]*(.*)|\b(.+?) (?:note kar lo|note kar do|yaad rakhna|likh lo)\b", "take a note {rest}"),
    (r"\b(?:joke|chutkula|chutkule|mazak)\b.*\b(?:sunao|suna do|batao|bolo)\b|\bkoi joke\b|\bhasao\b", "tell me a joke"),
    (r"\bshukriya\b|\bdhanyavaad\b|\bdhanyavad\b|\bbahut accha\b|\bthank you\b", "thanks"),
    (r"\bnamaste\b|\bnamaskar\b|\bpranam\b|\bhello\b", "hello"),
    (r"\bkaise ho\b|\bkya haal\b|\bkaisa hai\b|\bkya hal hai\b", "how are you"),
    (r"\b(?:ruko|rukiye|ruk jao|bas karo|band karo|chup)\b", "stop"),
    (r"\bscreenshot\b.*\b(?:lo|le|karo|kheencho)\b", "take a screenshot"),
    (r"\b(?:screen )?lock\b.*\b(?:karo|kar do|kar de)\b", "lock"),
    (r"\b(?:mera )?(?:desktop|documents|downloads)\b.*\b(?:dikhao|dikha do|dikha de|dekhao|list)\b", "list {place}"),
    (r"\b(.+?) (?:kholo|khol do|khol de|khol dijiye|open karo|chalu karo|chalao|chala do|shuru karo)\b", "open {rest}"),
    (r"\b(?:khojo|dhundo|dhoondo|search karo|talash karo)\b (.+)|\b(.+?) (?:khojo|dhundo|dhoondo|dhundh do)\b", "find {rest}"),
    (r"\b(?:google|web|internet) (?:par|pe|mein) (.+?) (?:search karo|khojo|dhundo)\b|\b(.+?) (?:google|internet) (?:par|pe) (?:search karo|khojo)\b", "search the web for {rest}"),
    (r"\bmujhe (?:yaad )?dilao\b|\byaad dilana\b|\breminder\b.*\b(?:lagao|laga do|set karo)\b", "remind me {rest}"),
    (r"\b(?:mera )?(?:kaam|din) (?:shuru|start)\b|\bsubah ka routine\b", "get ready for work"),
    (r"\bmain (?:bahut )?(?:thaka|thak gaya|thaki|thak gayi)\b", "I'm so tired"),
    (r"\bmain (?:bahut )?(?:pareshan|tension mein|stress mein)\b|\btension ho rahi\b|\bstress ho raha\b", "I'm so stressed"),
    (r"\bmain (?:bahut )?(?:khush|happy)\b", "I'm so happy"),
]
# words that are Hindi and nothing else in English: one of them is enough to treat the sentence as Hindi or Hinglish
_STRONG_HINDI = {"hai", "hain", "kya", "kaise", "kaisa", "karo", "kar", "mein", "aur", "yeh", "woh", "mera", "meri", "mere", "mujhe", "abhi",
                 "aaj", "nahi", "nahin", "haan", "bhi", "kholo", "khol", "dikhao", "dikha", "batao", "sunao", "suna", "lagao", "laga", "chalu",
                 "rakhna", "kitna", "kitni", "kaun", "kahan", "kyun", "namaste", "namaskar", "shukriya", "dhanyavad", "dhanyavaad", "ruko",
                 "awaaz", "avaaz", "badhao", "dhundo", "khojo", "likho", "chalao", "thaka", "pareshan", "khush", "kaam", "subah", "haal",
                 "mausam", "gaana", "gaane", "bajao", "baarish", "barish"}
# words that are also English ("do", "to", "main", "band"): two of them together count
_WEAK_HINDI = {"do", "me", "ko", "ka", "ki", "ke", "se", "ye", "toh", "to", "par", "pe", "wala", "ji", "kal", "kab", "main", "band", "bas"}


def romanise(text: str) -> str:
    """Latin-letter version of the sentence, whatever script it came in."""
    return devanagari_to_latin(text) if has_devanagari(text) else text


def looks_hindi(text: str) -> bool:
    """Devanagari, or romanised Hindi (two or more very common Hindi words)."""
    if has_devanagari(text):
        return True
    words = re.findall(r"[a-z]+", text.lower())
    return any(w in _STRONG_HINDI for w in words) or sum(w in _WEAK_HINDI for w in words) >= 3


def to_english_command(text: str) -> tuple[str, str]:
    """(an English command NEO understands, or the original text if no phrase matched; the language: "hi", "hinglish", "en").

    "समय क्या हुआ है" -> ("what time is it", "hi"); "desktop kholo" -> ("open desktop", "hinglish"); "open the folder" -> unchanged."""
    original = text.strip()
    romanised = romanise(original)
    hindi = looks_hindi(original)
    language = "en"
    if has_devanagari(original):
        language = "hi"
    elif hindi:
        language = "hinglish"
    if not hindi:
        return original, "en"
    lowered = _hindi_numbers(re.sub(r"[^\w\s']", " ", romanised.lower()))
    lowered = re.sub(r"\s+", " ", lowered).strip()
    for pattern, command in _PHRASES:
        found = re.search(pattern, lowered)
        if not found:
            continue
        groups = [g for g in found.groups() if g]
        rest = (groups[0] if groups else "").strip()
        rest = re.sub(r"^(?:mera|meri|mere|ye|yeh|is|us|woh)\s+", "", rest)
        number = next((g for g in groups if g.isdigit()), "")
        place = next((p for p in ("desktop", "documents", "downloads") if p in lowered), "")
        if "{n}" in command and not number:
            continue
        if "{rest}" in command and not rest:
            continue
        if "{place}" in command and not place:
            continue
        return command.format(n=number, rest=rest, place=place), language
    return original, language
