"""Keywords of one job ad, found locally on this computer.

No language model, no tokens, no network: rules, the own glossary (``jobfilter/data/glossary.yaml``), the ESCO skill
labels when their table is built (``esco.py``), simplemma for base forms (MIT) and the ad's own words.

The ad is read in five steps:
1. Lines: hard line breaks inside a sentence are joined; an ad on one line gets breaks before its headings and
   bullets (``sections._flat_breaks``).
2. Sections, German and English: about us, tasks, must, nice to have, offer, application and legal text, and
   "what you do not need". Offers, company text, legal text and the application process are never read for keywords.
3. Items and clauses: each bullet or sentence; a cue in a clause overrides its section ("idealerweise", "is a plus"
   make it nice to have, "zwingend", "is a must" make it must-have); a negated clause ("keine ABAP-Kenntnisse
   erforderlich", "We do NOT expect you to know Kotlin") gives no keyword; a benefit or legal sentence inside a
   requirement section is skipped.
4. Keywords per clause: glossary tools and skills, ESCO labels, then noun phrases ("relationale Datenbanken",
   "Trial Master File"); compounds kept ("Vertriebs- und Kundendaten" gives "Vertriebsdaten" and "Kundendaten") and
   split for matching; alternatives ("Python oder R") form one group; title words alone ("Analyst", "Manager"),
   benefits and generic ad words are no keywords; gendered titles are normalised ("Werkstudent:in", "(m/w/d)").
5. Every keyword gets its canonical form, its ESCO id when there is one, its kind (tool, skill, task, soft, field),
   its priority (must, nice, task, title) and its weight; at most ``MAX_KEYWORDS`` are kept, strongest first.

Languages with their level, the degree and the years of experience are read apart. A must-have with a cue such as
"zwingend" or "required", a required language level and a required licence are knock-out conditions.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Sequence

import yaml

DATA = Path(__file__).resolve().parent.parent / "data"
GLOSSARY_PATH = DATA / "glossary.yaml"
MAX_KEYWORDS = 40
PRIORITY_WEIGHT = {"must": 1.0, "title": 1.0, "task": 0.8, "nice": 0.45, "body": 0.35, "not": 0.0}
PRIORITY_RANK = {"must": 5, "title": 4, "task": 3, "nice": 2, "body": 1, "not": 0}
KIND_FACTOR = {"tool": 1.15, "skill": 1.0, "task": 0.85, "soft": 0.5, "field": 0.6}
READ = {"tasks": "task", "must": "must", "nice": "nice"}
_FOLD = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})


# ------------------------------------------------------------------------------------------------- normalising


def fold(text: object) -> str:
    return unicodedata.normalize("NFC", str(text or "")).casefold().translate(_FOLD)


@lru_cache(maxsize=60000)
def lemma(word: str, language: str = "de") -> str:
    """Base form with simplemma (the ad's language first): "Dashboards" -> "Dashboard", "analyses" -> "analysis".

    simplemma's dictionaries are loaded on first use (about one second for German); without the package the word
    is returned as it is."""
    try:
        import simplemma
    except ImportError:  # pragma: no cover - simplemma is a default dependency
        return word
    languages = ("de", "en") if language == "de" else ("en", "de")
    if word.casefold().endswith("daten"):
        return word       # "Daten", "Stammdaten": data, not the plural of "Datum"
    try:
        found = simplemma.lemmatize(word, lang=languages)
        if found == word and language == "de" and word[:1].isupper() and len(word) > 7 and \
                not simplemma.is_known(word, lang="de"):
            modifier, head = split_head(word)
            if modifier:
                base = simplemma.lemmatize(head.capitalize(), lang="de").lower()
                found = modifier + (head if head.casefold() == "daten" else base)
    except (ValueError, KeyError):  # pragma: no cover
        return word
    # simplemma writes some German base forms in the old spelling ("Abschluß"): keep the word's own ss.
    return found.replace("ß", "ss") if "ss" in word and "ß" in found else found


def technical(word: str) -> bool:
    return any(char in word for char in "+#/&") or (word.startswith(".") and len(word) > 1)


def key(text: str, language: str = "de") -> str:
    """Comparison key of a term: base forms, folded, no spaces or hyphens ("Data-Warehouses" = "Data Warehouse")."""
    words = []
    for raw in unicodedata.normalize("NFKC", str(text or "")).split():
        word = raw.strip(",;:()[]{}\"'!?“”„").rstrip(".")
        if not word:
            continue
        if technical(word):
            words.append(word.casefold())
            continue
        parts = [part for part in word.split("-") if part]
        if not parts:
            continue
        parts[-1] = lemma(parts[-1], language)
        words.append("".join(parts).casefold())
    return "".join(words).translate(_FOLD)


GENDER = re.compile(
    r"\s*[(\[]\s*(?:[mwfdxi*]\s*[/|,]\s*){1,3}[mwfdxi*]\s*[)\]]|\s*\((?:all genders|alle geschlechter|gn\*?|w/m/d|m/w/d)\)",
    re.IGNORECASE)
_GENDER_SUFFIX = re.compile(r"(?<=[a-zäöüß])(?::in|:innen|\*in|\*innen|_in|_innen|/-?in|/-?innen|In|Innen)\b")


def ungender(text: str) -> str:
    """Gendered endings of nouns removed inside running text: "Ansprechpartner/in", "Kolleg:innen",
    "Kaufmann/-frau", "Gesundheits- und Krankenpfleger/in"."""
    value = GENDER.sub("", str(text or ""))
    value = re.sub(r"(?<=[a-zäöüß])(?::|\*|_)(?:in|innen)\b", "", value)
    value = re.sub(r"(?<=[a-zäöüß])/-?(?:in|innen|frau|mann|r|e)\b", "", value)
    value = re.sub(r"(?<=[a-zäöüß])\(in\)", "", value)
    return value


def strip_gender(text: str) -> str:
    """"Werkstudent:in Content (w/m/d)" -> "Werkstudent Content"."""
    value = GENDER.sub("", str(text or ""))
    value = re.sub(r"(?<=[a-zäöüß]):(?:in|innen)\b|\*(?:in|innen)\b|/-?(?:in|frau)\b", "", value)
    return " ".join(value.split())


# ------------------------------------------------------------------------------------------------- glossary


@dataclass(frozen=True)
class Entry:
    concept: str            # "tool:microsoftexcel", "g:12", "soft:3"
    kind: str               # tool, skill, soft
    canonical: dict         # {"de": ..., "en": ...} or {"": name} for tools
    aliases: tuple          # ((written alias, exact), ...)


@dataclass
class Glossary:
    entries: dict[str, Entry]
    lemma_keys: dict[str, dict[str, str]]       # language -> key() of a multi-word alias -> concept
    never_phrases: frozenset[str]               # alias keys of words that are never a keyword ("IG Metall")
    by_key: dict[str, str]                      # folded alias key -> concept (case-insensitive aliases)
    exact: dict[str, str]                       # alias as written -> concept (case-sensitive aliases)
    never: frozenset[str]
    titles: frozenset[str]
    max_words: int


def _alias_key(alias: str) -> str:
    """Case-insensitive key of a glossary alias: tokens folded and joined ("MS-Excel" = "MS Excel" = "ms excel")."""
    return re.sub(r"[\s\-]+", "", fold(alias))


@lru_cache(maxsize=4)
def glossary(path: str = str(GLOSSARY_PATH)) -> Glossary:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    entries: dict[str, Entry] = {}
    by_key: dict[str, str] = {}
    exact: dict[str, str] = {}
    max_words = 1

    def add(concept: str, kind: str, canonical: dict, aliases: list[str]) -> None:
        nonlocal max_words
        pairs = []
        for alias in aliases:
            alias = str(alias).strip().strip('"').strip()
            strict = alias.startswith("!")
            alias = alias.lstrip("!").strip()
            if not alias:
                continue
            pairs.append((alias, strict))
            max_words = max(max_words, len(_split_words(alias)))
            if strict:
                exact.setdefault(alias, concept)
            else:
                by_key.setdefault(_alias_key(alias), concept)
        entries[concept] = Entry(concept, kind, canonical, tuple(pairs))

    for line in raw.get("tools") or []:
        names = [part.strip() for part in str(line).split("|") if part.strip()]
        first = names[0].strip('"').lstrip("!").strip()
        add(f"tool:{_alias_key(first)}", "tool", {"": first}, names)
    for kind, section in (("skill", "skills"), ("soft", "soft")):
        for number, item in enumerate(raw.get(section) or [], 1):
            german = [str(value) for value in item.get("de") or []]
            english = [str(value) for value in item.get("en") or []]
            canonical = {"de": german[0].strip('"').lstrip("!") if german else "",
                         "en": english[0].strip('"').lstrip("!") if english else ""}
            add(f"{'g' if kind == 'skill' else 's'}:{number}", kind, canonical, german + english)
    never = {fold(word) for words in (raw.get("never") or {}).values() for word in words}
    titles = {fold(word) for words in (raw.get("titles") or {}).values() for word in words}
    lemma_keys: dict[str, dict[str, str]] = {"de": {}, "en": {}}
    for concept, entry in entries.items():
        for alias, strict in entry.aliases:
            if not strict and " " in alias:
                for language in ("de", "en"):
                    lemma_keys[language].setdefault(key(alias, language), concept)
    never_phrases = set()
    for phrase in raw.get("never_phrases") or []:
        never_phrases.add(_alias_key(str(phrase)))
        max_words = max(max_words, len(_split_words(str(phrase))))
    return Glossary(entries, lemma_keys, frozenset(never_phrases), by_key, exact, frozenset(never), frozenset(titles),
                    max_words)


# ------------------------------------------------------------------------------------------------- tokens

TOKEN = re.compile(r"\.[A-Za-z]+|[^\W_](?:[\w+#&/.\-:'’]*[\w+#])?")


@dataclass
class Tok:
    text: str
    start: int
    end: int

    @property
    def folded(self) -> str:
        return fold(self.text)


def _split_words(text: str) -> list[str]:
    return [match.group(0) for match in TOKEN.finditer(text)]


def toks(text: str) -> list[Tok]:
    found = []
    for match in TOKEN.finditer(text):
        word = match.group(0)
        # "S/4HANA", "CI/CD" and "A/B-Tests" stay one token; "Pflegefachfrau/Pflegefachmann" is two words.
        if "/" in word and not technical_slash(word):
            offset = match.start()
            for part in word.split("/"):
                if part:
                    found.append(Tok(part, offset, offset + len(part)))
                offset += len(part) + 1
            continue
        found.append(Tok(word, match.start(), match.end()))
    return found


def technical_slash(word: str) -> bool:
    parts = [part for part in re.split(r"[/-]", word) if part]
    return any(len(part) <= 2 or part.isupper() or any(char.isdigit() for char in part) for part in parts[:2])


# ------------------------------------------------------------------------------------------------- lines


def _p(text: str) -> str:
    out = text
    for umlaut, plain in (("ä", "a"), ("ö", "o"), ("ü", "u")):
        out = out.replace(umlaut, f"(?:{plain}e|{plain}|{umlaut})")
    return out.replace("ß", "(?:ss|s|ß)")


# Headings the requirement matrix does not know, mostly English and "what you do not need" (checked first).
EXTRA_HEADINGS: tuple[tuple[str, str], ...] = (
    ("not", _p(r"(?:was (?:du|sie) nicht (?:brauchst|brauchen|mitbringen musst|mitbringen müssen)|nicht erforderlich|"
               r"no need to bring|what you don'?t need|you don'?t need)")),
    ("offer", _p(r"(?:what(?:'s| is) in it for you|what you(?:'ll)? get|what we offer|we offer|our offer|(?:our )?benefits|"
                 r"perks|why join us|why us|why [a-z][\w-]+\??|warum [a-zäöü][\w-]+\??|wir bieten(?: (?:dir|ihnen))?|"
                 r"was wir (?:dir |ihnen )?bieten|unser angebot|darum [a-zäöü][\w-]+|das bieten wir(?: dir| ihnen)?|"
                 r"what's in it for you|(?:ihre |deine |unsere )?(?:perspektiven|benefits|vorteile))")),
    ("tasks", _p(r"(?:(?:your |key |main )?(?:tasks|responsibilities|duties)|your key responsibilities|your research|"
                 r"in this role you will|what you(?:'ll| will) (?:be )?do(?:ing)?|the job|the role|the mission|your mission|"
                 r"your role|(?:ihre |deine )?(?:aufgaben|verantwortung)(?: im überblick| bei uns)?|aufgabengebiet|"
                 r"in dieser funktion|das wird dein job|das erwartet (?:sie|dich)|was (?:sie|du) bei uns (?:tun|tust)|"
                 r"ihre verantwortung|deine mission)")),
    ("nice", _p(r"(?:nice[- ]to[- ]haves?|bonus points?|(?:it'?s )?a plus|preferred qualifications|wünschenswert)")),
    ("must", _p(r"(?:must[- ]haves?|requirements|qualifications|your (?:profile|qualifications|skills)|about you|you bring|"
                r"what (?:you(?:'ll)? (?:bring|need)|we(?:'re| are) looking for)|we wish for|you have|your background|"
                r"(?:ihr |dein )?profil|anforderungsprofil|was (?:sie|du) mitbringen|(?:das )?bringen sie mit|"
                r"(?:das )?bringst du mit|sie bringen mit|wir wünschen uns|was (?:sie|du) mitbringst)")),
    ("about", _p(r"(?:about (?:us|[a-z][\w-]+)|who we are|wer wir sind|über uns|hi, we'?re [\w-]+)")),
    ("apply", _p(r"(?:how to apply|interested\??|apply now|bewerbung|kontakt|contact|haben wir (?:ihr|dein) interesse geweckt\??|"
                 r"klingt nach dir\??|interesse\??|excited\??)")),
)
_EXTRA = [(name, re.compile(rf"^\s*(?:{pattern})\s*[?!.]?\s*(?::|$)", re.IGNORECASE)) for name, pattern in EXTRA_HEADINGS]
_EXTRA_INLINE = [(name, re.compile(rf"^\s*(?:{pattern})\s*:\s*(\S.*)$", re.IGNORECASE)) for name, pattern in EXTRA_HEADINGS]
BULLET = re.compile(r"^\s*(?:[-*•·▪►▸‣✓✔○●◦–—+→]|\d{1,2}[.)]|[a-z][)])\s+")


def heading(line: str) -> tuple[str, str] | None:
    """(section, rest of the line) when the line starts with a heading; rest is empty for a heading line."""
    from . import sections as requirements
    text = re.sub(r"^#+\s*|\*\*", "", line).strip()
    words = len(text.split())
    for name, pattern in _EXTRA_INLINE:
        match = pattern.match(text)
        if match and len(text.split(":", 1)[0].split()) <= 6:
            return name, match.group(1).strip()
    if words <= 7:
        for name, pattern in _EXTRA:
            if pattern.match(text):
                return name, ""
    found = requirements._heading(text)
    if found is not None:
        name, rest = found
        if rest or words <= 8:
            return ("about" if name == "about" else name), rest
    # A short line in capitals ("IHRE AUFGABEN") or a short line ending in a colon is a heading of an unknown kind.
    if 1 <= words <= 6 and (text.isupper() or text.endswith(":")) and not BULLET.match(line):
        lowered = text.casefold()
        lowered_found = requirements._heading(lowered.capitalize())
        if lowered_found is not None:
            return lowered_found[0], ""
        for name, pattern in _EXTRA:
            if pattern.match(lowered):
                return name, ""
    return None


def lines_of(text: str) -> list[str]:
    """The ad's logical lines: wrapped sentences joined, an ad on one line cut before headings and bullets."""
    from . import sections as requirements
    source = unicodedata.normalize("NFC", str(text or "")).replace("\r", "\n").replace(" ", " ")
    source = re.sub(r"https?://\S+|www\.\S+|\S+@\S+", " ", source)
    raw = [line.rstrip() for line in source.split("\n")]
    if sum(1 for line in raw if line.strip()) < 4 and len(source.split()) >= 30:
        flat = requirements._flat_breaks(" ".join(source.split()))
        # A line cut at a heading keeps its mark, so a heading without a colon on a line of its
        # own content ("Ihre Aufgaben Beschaffung von ...") is read as that heading (clauses_of).
        return [line.strip() for line in flat.split("\n") if line.strip(requirements.HEADING_MARK).strip()]
    out: list[str] = []
    for line in raw:
        stripped = line.strip()
        if not stripped:
            out.append("")
            continue
        previous = out[-1] if out else ""
        joined = False
        if previous and not BULLET.match(line) and heading(stripped) is None:
            indented = line[:1] == " " and len(line) - len(line.lstrip()) >= 2
            # A line that continues the sentence of the line before it: the earlier line is near the wrap width
            # without a closing mark, ends with a word that cannot end a sentence, or the line starts in lower case.
            last_word = fold(previous.rstrip().split()[-1]) if previous.split() else ""
            previous_heading = heading(previous.strip())
            open_end = not re.search(r"[.!?:;|]\s*$", previous) and (previous_heading is None or bool(previous_heading[1]))
            continues = stripped[:1].islower() or stripped[:1] in "(&,"
            if open_end and (continues or len(previous) >= 90 or last_word in CONTINUATION
                             or (indented and BULLET.match(previous))):
                out[-1] = previous.rstrip() + " " + stripped
                joined = True
            elif previous.rstrip().endswith(("-", ",")) and not previous.rstrip().endswith(" -"):
                out[-1] = previous.rstrip() + " " + stripped
                joined = True
        if not joined:
            out.append(line.rstrip())
    return [line for line in out if line.strip()]


def raw_lines(text: str) -> list[str]:
    """The ad's lines as written; an ad kept on one line (the job lists store the text so) or on a few lines is cut
    before its headings and inline bullets, whatever its length ."""
    from . import sections as requirements
    lines = [line for line in str(text or "").replace("\r", "\n").split("\n") if line.strip()]
    if len(lines) >= 4:
        return lines
    flat = requirements._flat_breaks(" ".join(str(text or "").split()))
    return [line.lstrip(requirements.HEADING_MARK).strip() for line in flat.split("\n") if line.strip()]


CONTINUATION = frozenset(fold(word) for word in """und oder sowie mit der die das den dem des in im von zu zur zum für bei
auf an als einer eines einem unserer unseres ihrer deiner sowie inkl. einschließlich the and or of to with for a an
our your in on at by from as including""".split())
LEGAL = re.compile(_p(
    r"\b(?:bewerb\w*|bewerbung\w*|datenschutz\w*|dsgvo|schwerbehindert\w*|gleicher eignung|chancengleich\w*|"
    r"vielfalt|unabhängig von (?:geschlecht|herkunft)|diskriminier\w*|frauenanteil\w*|apply\w*|applicant\w*|"
    r"application\w*|equal opportunity|discriminat\w*|diversity|kein anschreiben|no cover letter|reply to every|"
    r"we review every|ansprechpartner\w*|contact:?|referenzen|referees|tel\.)"), re.IGNORECASE)
BENEFIT = re.compile(_p(
    r"(?:^(?:wir bieten|we offer|unser angebot|das bieten wir|what we offer|our offer)\b|"
    r"\b(?:urlaubstage?|tage urlaub|days? (?:off|of (?:holiday|leave|vacation))|vacation days?|annual leave|"
    r"jobrad|bike[- ]?leasing|fahrradleasing|deutschlandticket|jobticket|bahncard|urban sports club|egym|wellpass|"
    r"betriebliche (?:altersvorsorge|krankenversicherung)|altersvorsorge|company pension|pension (?:plan|scheme)|"
    r"weihnachtsgeld|urlaubsgeld|13\. gehalt|kantine|canteen|firmenwagen|dienstwagen|company car|"
    r"weiterbildungsbudget|learning budget|lernbudget|training budget|sabbatical|esop|vsop|virtual shares|"
    r"equity|ote\b|commission|gehaltspaket|bonus scheme|performance bonus|corporate benefits|mitarbeiterrabatt\w*|"
    r"kita|childcare|daycare|hundefreundlich|dog-friendly|hund (?:im büro|willkommen)|free (?:drinks|parking|lunch|games)|"
    r"relocation|visa sponsorship|team (?:events?|lunch|trip)|teamevents?|offsites?|workation|4-tage-woche|"
    r"4-day week|gleitzeit|flexible working hours|mobiles arbeiten|home office (?:budget|allowance|equipment)|"
    r"zuschuss|subsidi[sz]ed|vergütung nach|tvöd|tv-l|tv-v|tarifvertrag|tarifbindung|collective agreement|"
    r"betriebsarzt|company doctor|gesundheits\w*management|altersversorgung|erfolgsbeteiligung|profit sharing|"
    r"freibier|mentor\b|kaffee|obst))"), re.IGNORECASE)
NICE_CUE = re.compile(_p(
    r"\b(?:wünschenswert|von vorteil|vorteilhaft|idealerweise|ideal wären?|wäre(?:n)? (?:schön|toll|ideal|wünschenswert|ein plus)|"
    r"(?:ist|sind|wäre|wären) ein plus|ein plus|ein großes plus|gerne? (?:auch|gesehen)|gern gesehen|willkommen|erwünscht|"
    r"hilfreich|(?:ist|sind|wäre) (?:schön|super)|is nice|optional|pluspunkt\w*|nice[- ]to[- ]have|nice bonus|preferred|preferably|(?:is|are|would be) a plus|"
    r"a (?:big |nice )?plus|(?:is|are) (?:a )?bonus|bonus\b|desirable|ideally|(?:would be|is) (?:great|ideal|welcome)|"
    r"(?:is|are) welcome|welcome|an advantage|advantageous|helpful|highly desirable|(?:is|are) preferred)"), re.IGNORECASE)
MUST_CUE = re.compile(_p(
    r"\b(?:zwingend(?! erforderlich)|unabdingbar|unerlässlich|setzen wir voraus|voraussetzung(?:en)?\b(?! ist)|"
    r"ein muss\b|(?:is|are) a must|must[- ]have|required|mandatory|erforderlich|vorausgesetzt|essential)"),
    re.IGNORECASE)
NEGATION = re.compile(_p(
    r"(?:\bkeine?\b[^.;]{0,40}\b(?:erforderlich|notwendig|nötig|voraussetzung|muss)\b|"
    r"\bnicht (?:erforderlich|notwendig|nötig|zwingend|vorausgesetzt|voraussetzung)\b|\bkein muss\b|"
    r"\bbrauchs?t (?:du|sie) nicht\b|\bbrauchen sie nicht\b|\bkein problem\b|"
    r"\bnot (?:required|necessary|needed|mandatory|a requirement|expected)\b|\bdo(?:n'?t| not) (?:need|expect)\b|"
    r"\bno need\b|\bnot necessary\b|\bis not\b[^.;]{0,20}\b(?:required|necessary)\b|\bwe do not expect\b|"
    r"\bwe will teach you\b|\bbringen wir (?:ihnen|dir) bei\b|\bwir arbeiten (?:sie|dich) ein\b)"), re.IGNORECASE)
# A negation after a nice cue in the same item keeps it nice-to-have ("wünschenswert, aber keine Voraussetzung").
SOFT_NOT = re.compile(r"\b(?:aber|but|jedoch|however)\b", re.IGNORECASE)
# benefit and boilerplate text is never a must-have or a keyword, also without a
# "Wir bieten" heading. A line with these words and no word of a requirement is a benefit (folded text: ä = ae).
# The words are kept narrow so that a task ("Abrechnung von Lohn und Gehalt", "Anbindung von Schnittstellen") or a
# requirement ("Diskretion") never reads as a benefit.
OFFER_WORDS = re.compile(
    r"(?:attraktiv|leistungsgerecht|leistungsorientiert|fair|gut|ueberdurchschnittlich|marktgerecht|marktueblich|"
    r"tariflich|uebertariflich|sicher|puenktlich|fest)\w*\s+(?:gehalt|verguetung|bezahlung|entlohnung|einkommen)|"
    r"\b(?:gehalt|verguetung|bezahlung|entlohnung)\s+(?:nach|gemaess|von|ab|bis|zwischen|in hoehe|plus|zzgl)\b|"
    r"(?:jahres|monats|brutto|einstiegs|grund|fest|fix)gehalt|\bfixum\b|gehaltsband|gehaltsspanne|"
    r"\bprovision(?:en)?\b|provisions(?:modell|system|regelung|anteil|basis|beteiligung)|umsatzbeteiligung|"
    r"\bbonus(?:zahlung\w*|system\w*|programm\w*|regelung\w*)?\b|\bboni\b|sonderzahlung|"
    r"(?:leistungs|verkaufs|ziel|wechsel|willkommens|antritts|empfehlungs|jahres|erfolgs)praemie|"
    r"praemien(?:system|modell|programm)|attraktive\w* praemie|"
    r"arbeitsvertrag\b|festanstellung|\bunbefristet|befristung|"
    r"uebernahme(?:option|chance|moeglichkeit|garantie)|option auf (?:eine )?uebernahme|"
    r"home-?office|mobiles arbeiten|hybrides arbeiten|remote-anteil|oepnv|\bs-bahn|\bu-bahn|bus und bahn|"
    r"bus, bahn|verkehrsanbindung|(?:gute|sehr gute|beste|zentrale|optimale) (?:verkehrs)?anbindung|"
    r"anbindung an (?:den |die |das )?(?:oepnv|oeffentlich|autobahn|bahn|nahverkehr)|"
    r"(?:gute|beste) erreichbarkeit|haltestelle|parkpl(?:atz|aetze)|zentrale lage|fahrtkosten|fahrtkostenzuschuss|"
    r"zuschuss|uebertariflich|tarifliche (?:verguetung|bezahlung|entlohnung|sonderzahlung|leistungen)|"
    r"(?:schicht|nacht|wochenend|feiertags)zulage|kostenlose\w* (?:getraenke|parkpl|mitgliedschaft|nutzung|kaffee|"
    r"obst|verpflegung|weiterbildung|fortbildung|schulung)|(?:freie|gratis) getraenke|servicefahrzeug|"
    r"firmenfahrzeug|firmenwagen|dienstwagen|firmenhandy|diensthandy|weihnachtsgeld|urlaubsgeld|\burlaub\b|"
    r"persoenliche betreuung (?:durch|waehrend|im|von anfang)|(?:ihre|deine) persoenliche betreuung|"
    r"betreuung durch unser|karrierechance|aufstiegs(?:moeglichkeit|chance)|entwicklungsmoeglichkeit|"
    r"weiterbildungsmoeglichkeit|unternehmensanteil|mitarbeiterbeteiligung|firmenfeier|betriebsfeier|teamevent|"
    r"flache hierarchie|moderne\w* (?:arbeitspl|ausstattung|buero)|"
    r"familiaer\w* (?:arbeits)?(?:atmosphaere|klima|umfeld|kultur|betrieb|unternehmen)|"
    r"wertschaetzend\w* (?:arbeits)?(?:atmosphaere|klima|umfeld|kultur|miteinander)|"
    r"kollegial\w* (?:arbeits)?(?:atmosphaere|klima|umfeld|team|miteinander)|mitarbeiterverkauf|"
    r"mitarbeiterrabatt|personalrabatt|mitarbeiterkonditionen|verguenstigung|corporate benefit|betriebsrente|"
    r"betriebliche altersvorsorge|kantine|gleitzeit|jobrad|jobticket|deutschlandticket|essenszuschuss|gutschein|"
    r"sachbezug|freizeitausgleich|arbeitszeitkonto|vertrauensarbeitszeit|strukturierte einarbeitung|"
    r"intensive einarbeitung|mitgestaltung von anfang|sicherer arbeitsplatz|krisensicher|zukunftssicher|"
    r"flexible\w* arbeitszeit|flexibel einteilbar|tage (?:jahres)?urlaub|"
    # benefits of agency ads that stood as requirements.
    r"tarifvertraglich\w* (?:bezahlung|verguetung)|arbeitsausstattung|weiterbildungsmassnahmen|"
    r"wir unterstuetzen (?:ihre|deine) (?:berufliche )?entwicklung|von zu hause aus|"
    r"perspektiven in den bereichen|walk of fame")
REQUIREMENT_WORDS = re.compile(
    r"erfahrung|kenntnis|ausbildung|studium|abschluss|umgang|faehigkeit|bereitschaft|fuehrerschein|"
    r"deutsch(?!land)|englisch|(?<![a-z])sprach|fremdsprach|muttersprach|landessprach|verstaendnis|"
    r"talent(?!\w*(?:programm|foerder|pool))|freude|interesse|staerke|denken|arbeitsweise|teamfaehig|belastbar|"
    r"zuverlaessig|engagement|motivation|selbststaendig|eigenstaendig|(?<!weiter)qualifi(?:kation|ziert|ed|cation)|"
    r"zertifi|nachweis|examen|vorkenntnis|routine|know-how|affinitaet|gespuer|"
    r"strukturiert(?!\w* einarbeitung)|sorgfalt|flexibilitaet|(?:sind|bist|zeitlich|raeumlich) flexibel|"
    r"flexibel einsetzbar|(?<!leistungs)orientier|verhandlungs|souveraen|auftreten|mitbring|vertraut|beherrsch|"
    r"sicher im|experience|knowledge|degree|(?<!up)skill|\babilit|fluent|proficien|familiar|understanding|"
    r"licen[cs]e|background|certif|track record|proven|bachelor|master|apprenticeship")
# A nice-to-have cue: "is a nice bonus" asks for something, "Bonus" alone is a benefit.
_NICE_ASK = re.compile(
    r"\b(?:wuenschenswert|von vorteil|vorteilhaft|idealerweise|ein plus|pluspunkt|gerne? gesehen|hilfreich|"
    r"nice[- ]to[- ]have|(?:is|are|would be|ist|sind|waere) (?:a |an |ein |eine )?(?:nice |big |great |kleiner |"
    r"grosser )?(?:plus|bonus|advantage|vorteil)|preferred|preferably|desirable|ideally|an advantage)")
# Lines of an agency or a board that say nothing about the job: slogans, reference numbers, the call to apply.
REFERENCE_LINE = re.compile(
    r"^(?:referenz|kennziffer|stellen-?id|job-?id|ref\.|ref-?nr|referenznummer|ausschreibungsnummer|chiffre|"
    r"stellennummer)\b|unter angabe (?:der|des|ihrer|deiner) (?:referenz|kennziffer|stellen)")
BOILERPLATE = re.compile(
    r"kostenfrei|kostenlos fuer (?:sie|bewerber)|(?:absolute|volle|hoechste|garantierte|vertrauliche) diskretion|"
    r"diskretion (?:ist|wird|garantiert|zugesichert)|menschen und unternehmen|unser antrieb|"
    r"die zu (?:ihnen|dir) passt|ihr partner fuer|ihr personaldienstleister|wir freuen uns auf (?:ihre|deine)|"
    r"jetzt (?:online )?bewerben|bewerben sie sich (?:jetzt|gleich|noch heute)|karriere ist unser")
# A reference code alone ("MK-2026-4711", "ZW-77-120") is never a keyword; a certificate ("PL-300", "ISO 27001") is.
REFERENCE_CODE = re.compile(r"^(?!(?:ISO|IEC|DIN|EN|VDE|VDI)\d)[A-Z]{1,5}-?(?:\d{4,}|\d{2,}-\d+)(?:-\d+)*$")
# A sentence of an ad without headings that asks for something, or that names a task (read as the headings would).
REQUIREMENT_CUE = re.compile(
    r"\b(?:sie (?:haben|verfuegen|bringen|besitzen|beherrschen|sprechen|arbeiten sicher)|"
    r"du (?:hast|verfuegst|bringst|besitzt|beherrschst|sprichst)|wir erwarten|wir setzen voraus|wir wuenschen uns|"
    r"vorausgesetzt|voraussetzung|abgeschlossene\w* (?:\w+ )?(?:ausbildung|studium)|"
    r"(?:\d+|ein|zwei|drei|vier|fuenf|mehrjaehrige\w*|erste\w*) (?:\w+ )?(?:jahre? )?(?:berufs)?erfahrung|"
    r"erfahrung (?:in|im|mit|als|aus)\b|kenntnisse (?:in|im|der|von)\b|sicher(?:er|en)? umgang|"
    r"(?:ist|sind) (?:ihnen|dir) vertraut|you (?:have|bring|hold)|experience (?:in|with)|knowledge of)")
TASK_CUE = re.compile(
    r"\b(?:sie (?:betreuen|erstellen|uebernehmen|kuemmern|bearbeiten|verantworten|unterstuetzen|planen|wickeln|"
    r"beraten|pflegen|koordinieren|organisieren|analysieren|entwickeln|sind (?:erste\w* )?ansprechp)|"
    r"du (?:betreust|erstellst|uebernimmst|kuemmerst|bearbeitest|verantwortest|unterstuetzt|planst|wickelst)|"
    r"zu (?:ihren|deinen) aufgaben|bei uns (?:bearbeiten|betreuen|erstellen|uebernehmen)|you will|in this role)")


def offer_line(text: str) -> bool:
    """A benefit or boilerplate line: never a requirement and never a keyword (also without "Wir bieten")."""
    folded = fold(BULLET.sub("", text)).strip()
    if REFERENCE_LINE.search(folded):
        return True
    # A bullet whose label is a benefit ("Home-Office: Ein Teil Ihrer Arbeit ...") is a benefit.
    label = folded.split(":", 1)[0] if ":" in folded[:45] else ""
    if label and (OFFER_WORDS.search(label) or BENEFIT_CUE.search(folded)):
        return True
    if REQUIREMENT_WORDS.search(folded) or _NICE_ASK.search(folded):
        return False
    return bool(BOILERPLATE.search(folded) or OFFER_WORDS.search(folded) or BENEFIT_CUE.search(folded))


BENEFIT_CUE = re.compile(r"profitieren (?:sie|du) von|um (?:ihnen|dir) .{0,60}zu bieten|wir unterstuetzen (?:ihre|deine)|"
                         r"(?:sie|du) erhalten? (?:eine|einen|ein) (?:zeitgemaesse|moderne|attraktive|faire)")


def _offer_tail(lines: Sequence[str]) -> int:
    """Where the benefits begin in one list of tasks or requirements (len(lines) when they do not): the first benefit
    line after which no line asks for anything and at least half of the lines (two or more) are benefits. The
    benefits follow the requirements; a lone benefit word in the middle of the list ends nothing."""
    offers = [offer_line(line) for line in lines]
    # A benefit that names a requirement word ("Bezahlung unter Berücksichtigung einschlägiger Berufserfahrung") asks
    # for nothing.
    asks = [bool(REQUIREMENT_WORDS.search(fold(line))) and not OFFER_WORDS.search(fold(line)) for line in lines]
    for start in range(len(lines)):
        if not offers[start] or any(asks[start:]):
            continue
        count = sum(offers[start:])
        if count >= 2 and count * 2 >= len(lines) - start:
            return start
    return len(lines)


@dataclass
class Clause:
    text: str
    section: str          # tasks, must, nice, body, title
    priority: str         # task, must, nice, body, title
    item: str             # the whole item (sentence or bullet) the clause belongs to
    knockout: bool = False


def _sentences(line: str) -> list[str]:
    text = BULLET.sub("", line).strip()
    parts = re.split(r"(?<=[.!?;])\s+(?=[\"'(]?[A-ZÄÖÜ0-9])|\s+\|\s+|\s+→\s+|(?<=[a-zäöüß)])\s+[•·▪]\s+", text)
    return [part.strip(" |") for part in parts if part.strip(" |")]


_ABBREV = re.compile(r"\b(?:z\.\s?B|u\.\s?a|inkl|ca|bzw|v\.\s?a|e\.\s?g|i\.\s?e|etc|evtl|ggf|mind|max|min|Dr|Prof|Nr|Std|Tel)\.$")


def _join_abbreviations(parts: list[str]) -> list[str]:
    out: list[str] = []
    for part in parts:
        if out and _ABBREV.search(out[-1]):
            out[-1] = out[-1] + " " + part
        else:
            out.append(part)
    return out


def _clauses(item: str) -> list[str]:
    """Clauses of an item: cut at semicolons, dashes between words and ", aber" / ", but" / ", idealerweise"."""
    pieces = re.split(r";\s+|\s+[–—]\s+|,\s+(?=(?:aber|but|jedoch|however|idealerweise|ideally|preferably|"
                      r"vorzugsweise|gerne?|bestenfalls|insbesondere|v\. a\.|ideal)\b)", item)
    return [piece.strip(" ,") for piece in pieces if piece and piece.strip(" ,")]


def clauses_of(text: str, title: str = "") -> tuple[list[Clause], dict[str, list[str]], str]:
    """Every clause of the ad that can hold keywords, with its section and priority; the lines per section; and
    "sections" or "flat" (no heading of tasks or requirements found).

    In a section of tasks or requirements, a benefit or boilerplate line (offer_line) is
    the offer even without a "Wir bieten" heading, and so is the end of a list made of benefits (_offer_tail)."""
    runs: list[tuple[str, list[str]]] = []
    current = "intro"
    seen_requirement = False
    from . import sections as requirements
    for line in lines_of(text):
        if line.startswith(requirements.HEADING_MARK):
            line = line.lstrip(requirements.HEADING_MARK).strip()
            marked = requirements._heading(line, flat=True)
            head = (("about" if marked[0] == "about" else marked[0]), marked[1]) if marked else heading(line)
        else:
            head = heading(line)
        if head is not None:
            current, rest = head
            runs.append((current, []))
            if current in {"tasks", "must", "nice"}:
                seen_requirement = True
            if not rest:
                continue
            line = rest
        if not runs or runs[-1][0] != current:
            runs.append((current, []))
        runs[-1][1].append(line)
    found: dict[str, list[str]] = {}
    for section, lines in runs:
        tail = _offer_tail(lines) if section in {"tasks", "must", "nice"} else len(lines)
        for index, line in enumerate(lines):
            benefit = section in {"tasks", "must", "nice"} and (index >= tail or offer_line(line))
            found.setdefault("offer" if benefit else section, []).append(line)
    mode = "sections" if seen_requirement else "flat"
    clauses: list[Clause] = []
    for section, lines in found.items():
        if mode == "sections" and section not in READ:
            continue
        if mode == "flat" and section not in {"intro", "body", "tasks", "must", "nice"}:
            continue
        for line in lines:
            for item in _join_abbreviations(_sentences(line)):
                pieces = _long_split(item) if section in {"tasks", "must", "nice"} else [item]
                for piece in pieces:
                    clauses += _item_clauses(piece, section, mode)
    return clauses, found, mode


# First words of English terms written in German ads ("Data Catalog", "Customer Success"): no new entry after them.
_ENGLISH_FIRST = frozenset("""data customer service business sales account key supply product project machine cloud
social media content performance online digital human quality process change risk software web mobile user test
big deep power real""".split())


def _long_split(item: str) -> list[str]:
    """A long entry without punctuation (an ad the lists store as one line, its bullets lost: "Beschaffung von
    Zukaufteilen und Rohmaterial Angebotsvergleich und Preisverhandlungen mit Lieferanten Lieferantenbewertung ...";
    split) cut where a new entry starts: the requirement matrix's starter words, and two nouns side by
    side with nothing between them ("Rohmaterial Angebotsvergleich"), never inside a tool's name ("SAP MM", "Power
    BI") or after the first word of an entry ("Abgeschlossenes Studium")."""
    from . import sections as requirements
    from .germantext import tokens
    if len(item.split()) < 12 or re.search(r"[,;:.]\s", item) or language_of(item) == "en":
        return [item]
    known = glossary()
    out: list[str] = []
    for part in requirements._starter_split(item):
        toks = tokens(part)
        if len(toks) < 8:
            out.append(part)
            continue
        folded = [token.folded for token in toks]
        inside: set[int] = set()
        for parts, _ in requirements._catalogue(()):
            if len(parts) < 2:
                break
            for start in range(len(toks) - len(parts) + 1):
                if tuple(folded[start:start + len(parts)]) == parts:
                    inside.update(range(start + 1, start + len(parts)))
        cuts = [0]
        for index in range(2, len(toks)):
            token, previous = toks[index], toks[index - 1]
            if index in inside or index - 1 == 0:
                continue
            nouns = all(item_.text[:1].isupper() and item_.text.isalpha() and len(item_.text) >= 4 and not item_.text.isupper()
                        for item_ in (token, previous))
            gap = part[previous.end:token.start]
            # A term of the glossary is one name ("Data Warehouse", "Customer Service"): never cut inside it.
            pair = _alias_key(f"{previous.text} {token.text}")
            if pair in known.by_key or any(pair in keys for keys in known.lemma_keys.values()) \
                    or previous.folded in _ENGLISH_FIRST:
                continue
            if nouns and gap == " " and previous.folded not in requirements.FUNCTION_WORDS \
                    and index - 1 > next(position for position, value in enumerate(toks) if value.start >= cuts[-1]):
                cuts.append(token.start)
        bounds = cuts + [len(part)]
        out += [part[start:end].strip() for start, end in zip(bounds, bounds[1:]) if part[start:end].strip()]
    return out or [item]


def _item_clauses(item: str, section: str, mode: str) -> list[Clause]:
    base = READ.get(section, "body")
    if mode == "flat":
        # An ad without headings : a sentence that asks for something is read as a
        # requirement, one that names a task as a task, the rest as the body ("Few requirements could be read" only
        # when none asks).
        folded_item = fold(item)
        base = "must" if REQUIREMENT_CUE.search(folded_item) else "task" if TASK_CUE.search(folded_item) else "body"
    if LEGAL.search(item) and base != "task":
        return []
    if BENEFIT.search(item) or offer_line(item):
        return []
    if section == "not":
        return [Clause(item, section, "not", item)]
    if item.rstrip().endswith("?"):
        # "Keine Kenntnisse in medatixx?" names what is not needed; other questions are no requirement.
        return [Clause(item, section, "not", item)] if re.match(r"\s*(?:keine?|no|kein)\b", item, re.I) else []
    folded = fold(item)
    item_nice = bool(NICE_CUE.search(folded))
    item_must = bool(MUST_CUE.search(folded)) and not NEGATION.search(folded)
    out: list[Clause] = []
    pieces = _clauses(item)
    for index, piece in enumerate(pieces):
        text = piece
        folded_piece = fold(piece)
        negated = bool(NEGATION.search(folded_piece))
        nice = bool(NICE_CUE.search(folded_piece))
        priority = base
        if negated and not nice and not item_nice:
            # "Englisch ist nicht erforderlich", "Keine ABAP-Kenntnisse erforderlich": no keyword here, and a tool
            # named here is no keyword anywhere in the ad. A negation in a clause of its own after a nice cue
            # ("..., aber keine Voraussetzung") changes nothing.
            if _has_words(piece):
                out.append(Clause(text, section, "not", item))
            continue
        if nice or (item_nice and len(pieces) == 1) or (negated and item_nice):
            priority = "nice" if base != "body" or mode == "flat" else "body"
        elif item_nice and index and NICE_CUE.search(fold(pieces[index - 1])) is None and _cue_after(pieces, index):
            priority = "nice"
        elif base == "nice" and MUST_CUE.search(folded_piece) and not negated:
            priority = "must"
        if base == "body" and mode == "flat":
            priority = "nice" if nice else "body"
        elif mode == "flat" and nice and base == "must":
            priority = "nice"
        knockout = priority == "must" and (item_must or bool(MUST_CUE.search(folded_piece))) and not negated
        # A clause that only carries the cue ("Kotlin-Erfahrung ist kein Muss, aber gern gesehen") keeps the item.
        out.append(Clause(text, section, priority, item, knockout))
    # "Erfahrung mit X ist von Vorteil, Berufsanfänger sind willkommen": a nice cue in the first clause makes the
    # whole item nice to have; a cue later in the item makes only its own clause nice ("..., idealerweise im Handel").
    if out and NICE_CUE.search(fold(pieces[0])):
        for clause in out:
            if clause.priority in {"must", "task"}:
                clause.priority = "nice"
    return out


def _cue_after(pieces: Sequence[str], index: int) -> bool:
    return any(NICE_CUE.search(fold(piece)) for piece in pieces[index:index + 1])


def _has_words(piece: str) -> bool:
    """A clause with more than its cue: "Keine ABAP-Kenntnisse erforderlich" names a tool, "aber kein Muss" not."""
    cue_words = {"aber", "but", "kein", "keine", "muss", "not", "required", "voraussetzung", "nicht", "zwingend",
                 "erforderlich", "notwendig", "a", "requirement", "jedoch", "however", "necessary", "mandatory",
                 "is", "ist", "sind", "are", "no", "problem", "problem.", "wir", "sie", "dich", "ihnen", "dir"}
    return any(fold(word).strip(".,!?") not in cue_words for word in piece.split())


# ------------------------------------------------------------------------------------------------- keywords


@dataclass
class Keyword:
    term: str                 # as the ad writes it (first mention), gendered endings removed
    canonical: str            # glossary or ESCO name in the ad's language, else the base form
    kind: str                 # tool, skill, task, soft, field
    priority: str             # must, title, task, nice, body (the strongest it has)
    weight: float
    concept: str              # tool:<key>, g:<n> (glossary), s:<n> (soft), esco:<id>, or t:<key> (the ad's own word)
    esco: str = ""            # ESCO concept id when there is one
    group: str = ""           # "g1" for alternatives ("Python oder R")
    mentions: int = 1
    sections: list[str] = field(default_factory=list)
    where: str = ""           # the first sentence that names it (at most 200 characters)
    knockout: bool = False
    forms: list[str] = field(default_factory=list)   # comparison keys of every way it is written
    parts: list[str] = field(default_factory=list)   # keys of the compound's parts ("vertrieb", "datenanalyse")
    source: str = ""          # glossary, esco, phrase
    noise: str = ""           # why a must-have of the ad's text is no requirement (then priority "body")

    @property
    def is_must(self) -> bool:
        return self.priority in {"must", "title"}

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Extraction:
    title: str
    employer: str
    language: str
    structure: str
    keywords: list[Keyword]
    languages: list[dict[str, str]]
    degree: dict[str, Any]
    years: int | None
    knockouts: list[str]
    dropped: int = 0          # keywords beyond MAX_KEYWORDS

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["keywords"] = [item.as_dict() for item in self.keywords]
        return data

    def get(self, concept: str) -> Keyword | None:
        return next((item for item in self.keywords if item.concept == concept), None)


ENGLISH_HINT = frozenset("the and you your with for our we of to in are will be this is as on".split())
GERMAN_HINT = frozenset("der die das und sie ihre mit für von wir du ist im den zu bei auf ein eine".split())


def language_of(text: str) -> str:
    words = [fold(word) for word in re.findall(r"[A-Za-zÄÖÜäöüß]+", text)]
    english = sum(word in ENGLISH_HINT for word in words)
    german = sum(word in {fold(value) for value in GERMAN_HINT} for word in words)
    return "en" if english > german else "de"


# German words: generic nouns and evaluating adjectives that never start a keyword phrase.
GENERIC_DE = frozenset(fold(word) for word in """
Erfahrung Erfahrungen Berufserfahrung Praxiserfahrung Kenntnis Kenntnisse Grundkenntnisse Fachkenntnisse Know-how
Fähigkeit Fähigkeiten Bereich Bereiche Aufgabe Aufgaben Profil Unternehmen Firma Team Teams Kollege Kollegen
Kollegin Kolleginnen Mitarbeitende Möglichkeit Möglichkeiten Arbeit Umfeld Rahmen Thema Themen Art Weise Jahr Jahre
Monat Monate Woche Stunden Tag Tage Freude Spaß Interesse Leidenschaft Begeisterung Lust Motivation Stelle Position
Job Rolle Standort Gehalt Vergütung Unterstützung Mitarbeit Mitwirkung Durchführung Erstellung Aufbau Begleitung
Weiterentwicklung Umsetzung Einsatz Verantwortung Basis Grundlage Vorteil Plus Chance Perspektive Teil Ziel Ziele
Menschen Person Personen Alltag Wert Werte Kultur Homeoffice Vollzeit Teilzeit Beginn Start Herausforderung
Vertrag Kontakt Vielzahl Reihe Mix Kombination Umgang Einblick Einarbeitung Schwerpunkt Hand Sinne Form Fall Bedarf
Qualifikation Qualifikationen Ausbildung Studium Abschluss Hochschulabschluss Studiengang Universität Hochschule
Fach Wort Schrift Niveau Sprache Sprachen Ergebnis Ergebnisse Muss Bereitschaft Kunde Kunden Kundinnen Arbeitsplatz
Zusammenarbeit Ansprechperson Ansprechpartner Überblick Tool Tools Anwendung Ideen Idee Trends Gespür Sinn Blick
Ebene Stück Kopf Partner Partnerunternehmen Netzwerk Generation Generationen Zentrale Verstärkung Zeitpunkt Std
Fragen Anliegen Bezug Anleitung Programme Programm Werkzeug Werkzeuge Grundlagen Hintergrund Wissen Fachwissen
Sicherheit Projekt Projekte Abstimmung Fachbereich Fachbereichen Fachbereiche Organisation Entwicklung Beitrag Dinge
Lösungen Lösung Mehrwert Verständnis Affinität Praxis Bedarfe Anforderungen Anforderung Vergleichbares Beruf Ablauf
Plattform Software Daten Prozesse Prozess Systeme System Strukturen Struktur Leute Ende Anfang Mitte Seite Seiten
Einstellung Austritt Fragen Rückfragen Betrieb Gewerbe Industrie Branche Markt Märkte Zeit Zeiten Hälfte Kleinigkeit
Kriterien Kriterium Weg Wege Laufen Samstag Samstage Samstagen Sonntag Sonntage Sonntagen Feiertag Feiertage
Feiertagen Wochenende Wochenenden Wer Jemand Tisch Tisches Entsprechung Bedingung Bedingungen Hilfreich Schnittstelle
Effizienz Interne Bericht Berichte Wirksamkeit Arbeitsstrang Arbeitsstrangs Situation Situationen Herausforderungen
Doku Kolleg Mitarbeiterkreis Teilnahme Berufsausbildung Früh Spät Nacht Konzernsprache Profi PC Fremdsprachen
Fremdsprache Maßnahmen Routine Zusatzqualifikation Masterabschluss Bachelorabschluss Diplom Bachelor Master
Abschlussnote Hochschulabschluss Uni Studiengänge Berufserfahrungen Maß Know Expertenwissen Fachwissen Gefühl
Vertretung Anerkennung Kommunikation Checks Interessiert Student Studentin Studierende Studierender Verständnis Weitblick Allrounder Engagement Eigenverantwortung Ehrgeiz Lernbereitschaft Hands Mentalität
""".split())
EVALUATIVE_DE = frozenset(fold(word) for word in """
gut gute guten guter gutes sehr sicher sichere sicheren sicherer sicheres fundiert fundierte fundierten fundierter
fundiertes erst erste ersten erster erstes mehrjährig mehrjährige mehrjährigen mehrjähriger langjährige langjährigen
abgeschlossen abgeschlossene abgeschlossenen abgeschlossener abgeschlossenes ausgeprägt ausgeprägte ausgeprägten
ausgeprägtes hohe hohen hoher hohes stark starke starken starker starkes vergleichbar vergleichbare vergleichbaren
vergleichbarer vergleichbares entsprechend entsprechende entsprechenden einschlägig einschlägige einschlägigen umfassend
umfassende umfassenden solide soliden tiefe tiefes breite breites praktisch praktische praktischen praktischer
gängig gängige gängigen modern moderne modernen neu neue neuen neuer neues eigen eigene eigenen eigener jeweilige
regelmäßig regelmäßige wöchentlich wöchentliche wöchentlichen monatlich monatliche monatlichen jährlich jährliche
jährlichen täglich tägliche komplex komplexe komplexen verschieden verschiedene verschiedenen weitere weiteren
ganz ganze ganzen klein kleine kleinen kleiner groß große großen großer großes ideal idealerweise erfolgreich
erfolgreiche überdurchschnittlich überdurchschnittlicher überdurchschnittlichen verhandlungssicher verhandlungssichere
verhandlungssicheres fließend fließende fließendes exzellent exzellente exzellenter hervorragend hervorragende
selbstverständlich selbstverständliche wichtig wichtige wichtigen relevante relevanten relevant zentrale zentralen
interdisziplinäre interdisziplinären international internationale internationalen eng enge engen digitale
digitalen bezahlte bezahlter flexible flexiblen attraktive attraktives echte echten gängigen jeweiligen alle allen
mindestens maximal insbesondere bestehende bestehenden laufende laufenden kontinuierlich kontinuierliche zuständige
""".split())
DE_FUNCTION = frozenset(fold(word) for word in """
der die das den dem des ein eine einen einem einer eines kein keine keinen keinem keiner ich du er sie es wir ihr
mich dich sich uns euch mir dir ihm ihnen ihn man unser unsere unseren unserem unserer dein deine deinen deinem
deiner deines ihres seines meines unseres eures ihre ihren ihrem ihrer und oder sowie aber denn sondern doch bzw sowohl als auch weder noch entweder ob dass
damit in im ins an am ans auf aus bei beim mit nach seit von vom vor zu zum zur über unter um durch für gegen ohne
neben zwischen während wegen trotz innerhalb gemäß laut per pro via ab bis samt inkl ist sind war waren sein wird
werden hat haben kann können muss müssen soll sollen sollte sollten will wollen nicht nur auch noch schon sehr mehr
gerne gern bereits zudem dabei dazu wenn wie so da dort hier heute jetzt immer oft etwa ca rund usw etc z b zb ggf
evtl idealerweise insbesondere diese dieser dieses diesen diesem jede jeder jedes alle allen einige mehrere viele
einschließlich inklusive inkl. ggf. bzw. sowohl je wo welche welcher welches welchen außerdem zusätzlich ebenso
ebenfalls später zunächst anschließend gemeinsam zusammen dann zuerst danach dafür deshalb daher
""".split())
ACTION_DE = frozenset(fold(word) for word in """
Aufbau Weiterentwicklung Entwicklung Erstellung Durchführung Pflege Sicherstellung Unterstützung Mitwirkung Mitarbeit
Begleitung Vorbereitung Bearbeitung Betreuung Steuerung Überwachung Optimierung Planung Analyse Auswertung Einführung
Umsetzung Koordination Organisation Verhandlung Abstimmung Definition Prüfung Identifikation Teilnahme Übernahme
Verfassen Aufbereitung Isolation Kultivierung Moderation Ableitung Gestaltung Konzeption Implementierung
Einhaltung Verantwortung Leitung Führung Vergabe Anpassung Anpassungen Bewertung Auswahl Erfassung
""".split())
TITLE_TAILS = ("referent", "referentin", "leiter", "leiterin", "berater", "beraterin", "entwickler", "entwicklerin",
               "analyst", "analystin", "manager", "managerin", "techniker", "technikerin", "ingenieur", "ingenieurin",
               "mechaniker", "elektroniker", "kaufmann", "kauffrau", "fachkraft", "assistent", "assistentin",
               "spezialist", "spezialistin", "koordinator", "sachbearbeiter", "buchhalter", "controller", "einkaeufer",
               "disponent", "generalist", "praktikant", "werkstudent", "mitarbeiter", "mitarbeiterin", "developer",
               "engineer", "owner", "consultant", "scientist", "architekt", "designer", "administrator", "bauleiter",
               "polier", "poliere", "polieren")
CONTEXT_DE = frozenset({"fuer", "gemeinsam", "zusammen", "gegenueber", "mit"})
CONTEXT_EN = frozenset({"together", "against", "among", "alongside"})
DEPARTMENTS = frozenset(fold(word) for word in """Vertrieb Marketing Einkauf Controlling Logistik Finance Finanzen HR IT
Sales Produktion Entwicklung Geschäftsführung Operations Engineering Product Support Qualitätssicherung Disposition
Lager Kundenservice Personal Buchhaltung""".split())
LANGUAGE_ADJ_EN = frozenset("german english european international french spanish polish italian".split())
TRAILING_EN = frozenset("""experience knowledge skills skill expertise understanding opportunities opportunity company
themselves yourself ourselves
role team teams background profile field provider providers staff side technologies technology customers clients degree
cycle""".split())
TAIL_IF_KNOWN_EN = frozenset("""tool tools platform system systems package packages data projects project cases case
analyses methods method level knowledge experience skills certification""".split())
TIME_EN = frozenset("""monday tuesday wednesday thursday friday saturday sunday together twice month months week weeks
line time times front nice extra hour hours year years minute minutes asap""".split())
DETERMINERS_EN = frozenset("the our your a an other their its these those".split())
DEPARTMENTS_EN = frozenset("""sales marketing support product engineering finance operations hr legal it design
procurement purchasing production quality leadership management""".split())
DEGREE_EN = frozenset("""master's bachelor's degree degrees phd ph.d msc bsc mba apprenticeship programme semester
diploma university""".split())
EN_TITLES = frozenset("""analyst scientist engineer developer manager consultant specialist associate assistant
coordinator director head lead principal intern trainee student representative executive officer partner generalist
technician researcher accountant planner architect administrator owner designer recruiter advisor expert leader""".split())
PLURAL_NOUNS_EN = frozenset("""reviews reports plans leads tests processes designs supports results needs works
forecasts budgets models drives runs builds sets ships tracks shapes lines records orders""".split())
NOT_ADVERBS = frozenset("supply assembly family anomaly monopoly italy july rally reply apply comply rely ally".split())
ACTION_EN = frozenset("""preparation creation development support maintenance implementation coordination execution
definition analysis review isolation cultivation evaluation organisation organization""".split())
NOUN_ISE = frozenset("expertise enterprise exercise premise merchandise franchise promise noise size prize".split())
GENERIC_TAILS = ("erfahrung", "erfahrungen", "kenntnisse", "kenntnis", "-tool", "tool", "tools", "profi",
                 "-know-how", "know-how", "wissen")
OBJECT_MARKERS = frozenset(fold(word) for word in "der des von vom eines einer unserer unseres ihrer seiner deren".split())
CONTEXT_PREPOSITIONS = frozenset(fold(word) for word in "für mit bei zu zur zum gemeinsam zusammen an am per gegenüber".split())
EVALUATIVE_EN = frozenset("""
strong solid advanced excellent good great basic first clear clean deep proven hands-on professional relevant similar
comparable regular weekly monthly annual yearly daily new modern own key main whole full large small high higher low
various different other further additional several many multiple complex simple fast quick good very well
outstanding exceptional extensive broad wide practical sound thorough working fluent native near-native
comfortable confident eager able willing keen independent independently close closely clear clearly early timely
reliable relevant related equivalent ideally preferably mid-sized fastest-growing growing leading international
global european own current existing ongoing overall true real big another major valid paid extra fine
helpful mandatory required necessary desirable welcome preferred senior junior plus
""".split())
STOP_EN = frozenset("""
a an the and or but if of to in on at by for from with without into onto over under about as is are was were be
been being have has had do does did will would shall should can could may might must you your yours we our ours they
their them it its this that these those who whom whose which what where when why how all any both each few more most
some such no nor not only same so than too very just also well up out via per across within around after before
between during through until while like plus etc including include includes e.g i.e us me my i he she his her
there here then now once every everything something anything nothing one two three four five six seven eight nine ten
least minimum maximum least top end way part kind lot lots bit really yet still even ever always never often already
you'll you're we'll we're we've it's they're that's there's what's don't won't i'm you've let's s
""".split())
GENERIC_ALONE_EN = frozenset({"business", "businesses", "commercial"})
# A generic word of the job title is no keyword on its own . Words that name a field stay keywords ("Marketing", "Sales").
TITLE_GENERIC = frozenset({"business", "data", "it", "digital", "global", "international", "general", "technical",
                           "technology", "tech", "corporate", "solutions"})
SUBJECTS_EN = frozenset("""you we they i who that which can will must should may could would""".split())
MORE_VERBS_EN = frozenset("""read test tests forecast forecasts speak speaks fix fixes debug answer answers grow solve
solves sit sits write""".split())
VERBS_EN = frozenset("""
own build builds building maintain maintains design designs evaluate write writes run runs turn turns help helps define
develop develops implement implements operate operates support supports conduct conducts perform performs ensure
ensures check checks escalate escalates plan plans translate translates monitor monitors trigger triggers coordinate
coordinates prepare prepares drive drives analyse analyses analyze analyzes explain explains contribute contributes
partner partners coach coaches lead leads shape shapes handle handles derive derives work works manage manages track
tracks launch launches brief briefs steer steers discover discovers prioritise prioritises prioritize prioritizes
measure measures align aligns research researches qualify qualifies book books keep keeps collect collects identify
identifies review reviews improve improves automate automates take takes participate participates join joins use
uses love loves care cares communicate communicates bring brings need needs expect expects know knows learn learns
enjoy enjoys apply applies send sends tell tells make makes get gets give gives become becomes provide provides
deliver delivers create creates set sets serve serves process processes see sees share shares sell sells grow grows
plan plans move moves think thinks write writing do doing go going come comes find finds hire hires hiring reply
offer offers receive receives listen speak speaks lead mentor mentors present presents report reports produce
produces develop maintaining building designing working running making helping using supporting creating driving
managing owning leading sharing improving delivering ensuring writing taking bringing growing helping joining
looking seeking hire want wants feel feels matter matters decide decides proud promise excited interested
cultivate perform document documents assist assists isolate isolates order orders curate curates publish publishes
co-supervise supervise supervises conduct invest invests teach teaches welcome welcomes compile operate keep
established is are was were be been am being authorise authorize settle reconcile execute sharpen follow escalate
assess calculate negotiate advise answer resolve schedule organise organize visit attend travel speak understand
fit love enjoy include contribute partner collaborate thrive grow scale ship influence engage inspire empower
meet meets ingest ingests count counts book books reply replies
""".split())
ING_NOUNS = frozenset("""
forecasting budgeting marketing accounting engineering programming scripting monitoring alerting testing reporting
planning recruiting onboarding prototyping storytelling modelling modeling training consulting pricing staffing
warehousing banking auditing coaching sorting staining welding sourcing learning processing networking
containerisation containerization positioning messaging farming engineering mentoring offboarding controlling invoicing bookkeeping financing scheduling
routing packaging labelling labeling sequencing cloning screening imaging sampling dispatching retargeting
copywriting branding advertising merchandising purchasing billing debugging deploying deployment tracking
fundraising lobbying nursing teaching tutoring cleaning
""".split())
DOMAIN_ADJ_EN = frozenset("""
statistical relational distributed causal financial functional technical qualitative quantitative organisational
organizational operational clinical automated continuous regulated mechanical electrical structural agile digital
predictive descriptive exploratory analytical environmental social mobile cloud big strategic tactical commercial
industrial chemical biological molecular cellular primary human outbound inbound internal external interactive
visual graphic economic econometric experimental computational scientific medical pharmaceutical regulatory legal
fiscal sterile intercompany fixed balance local month-end year-end end-to-end full-stack backend frontend
""".split())


@dataclass
class _Found:
    term: str
    canonical: str
    kind: str
    concept: str
    esco: str
    source: str
    start: int
    end: int
    parts: tuple[str, ...] = ()


class Extractor:
    def __init__(self, language: str, extra_tools: Iterable[str] = (), *, esco_keywords: bool = False) -> None:
        """``esco_keywords``: an ESCO label in the text counts as a term of its own. Off for ads ; on for the person's facts,
        so that a German fact and an English keyword of one ESCO concept match (jobfilter/atsmatch.py)."""
        from . import esco
        self.language = language
        self.glossary = glossary()
        self.esco = esco.table()
        self.esco_keywords = esco_keywords
        self.extra = {}
        for name in extra_tools:
            name = str(name).strip()
            if name and _alias_key(name) not in self.glossary.by_key:
                self.extra[_alias_key(name)] = name

    # -- dictionary matches --------------------------------------------------------------------------

    def _lookup(self, words: Sequence[Tok], text: str) -> tuple[str, str, str, str] | None:
        """(concept, kind, canonical, esco id) for a run of tokens, or None."""
        written = text[words[0].start:words[-1].end]
        glossary = self.glossary
        concept = glossary.exact.get(written)
        if concept is None:
            concept = glossary.by_key.get(_alias_key(written))
        if concept is None and " " in written:
            concept = glossary.lemma_keys.get(self.language, {}).get(key(written, self.language))
        if concept is not None:
            entry = glossary.entries[concept]
            canonical = entry.canonical.get("") or entry.canonical.get(self.language) or \
                entry.canonical.get("de") or entry.canonical.get("en") or written
            return concept, entry.kind, canonical, ""
        if _alias_key(written) in self.extra:
            name = self.extra[_alias_key(written)]
            return f"tool:{_alias_key(name)}", "tool", name, ""
        if self.esco is not None and self.esco_keywords:
            hit = self.esco.lookup(written, self.language, preferred_only=True)
            if hit is not None:
                return f"esco:{hit.id}", ("skill" if hit.kind != "soft" else "soft"), hit.label(self.language), hit.id
        return None

    def dictionary(self, text: str, words: list[Tok]) -> tuple[list[_Found], list[bool]]:
        used = [False] * len(words)
        found: list[_Found] = []
        limit = max(self.glossary.max_words, 6 if self.esco is not None else 1)
        for size in range(min(limit, len(words)), 0, -1):
            for index in range(len(words) - size + 1):
                if any(used[index:index + size]):
                    continue
                run = words[index:index + size]
                # A phrase never crosses a comma, a bracket or a dash between its words.
                if size > 1 and any(re.search(r"[,;()\[\]:|]|\s[–—-]\s", text[a.end:b.start]) for a, b in zip(run, run[1:])):
                    continue
                written = text[run[0].start:run[-1].end]
                if _alias_key(written) in self.glossary.never_phrases:
                    for position in range(index, index + size):
                        used[position] = True     # "IG Metall", "Urban Sports Club": never a keyword
                    continue
                hit = self._lookup(run, text)
                if hit is None and size == 1 and "/" in run[0].text:
                    # "Hibernate/JPA", "SAP FI/CO" where both sides are glossary words: two keywords.
                    parts = [part for part in run[0].text.split("/") if part]
                    found_parts = [self._lookup([Tok(part, 0, len(part))], part) for part in parts]
                    if len(parts) >= 2 and all(found_parts):
                        offset = run[0].start
                        for part, (concept, kind, canonical, esco_id) in zip(parts, found_parts):
                            found.append(_Found(part, canonical, kind, concept, esco_id, "glossary", offset,
                                                offset + len(part)))
                            offset += len(part) + 1
                        used[index] = True
                    continue
                if hit is None:
                    continue
                concept, kind, canonical, esco_id = hit
                if size == 1 and len(run[0].text) == 1 and not _list_context(text, run[0]):
                    continue  # "R", "C" only in a list of tools ("Python oder R")
                written = text[run[0].start:run[-1].end]
                found.append(_Found(written, canonical, kind, concept, esco_id,
                                    "esco" if esco_id else "glossary", run[0].start, run[-1].end))
                for position in range(index, index + size):
                    used[position] = True
        # Tools inside hyphenated words: "SQL-Kenntnisse", "Power-BI-Dashboards", "Kotlin-Erfahrung".
        for index, word in enumerate(words):
            if used[index] or "-" not in word.text or technical(word.text.replace("-", "")):
                continue
            parts = [part for part in word.text.split("-") if part]
            for size in range(len(parts) - 1, 0, -1):
                hit = None
                for start in range(0, len(parts) - size + 1):
                    name = " ".join(parts[start:start + size])
                    candidate = self._lookup([Tok(name, 0, len(name))], name)
                    rest_parts = parts[:start] + parts[start + size:]
                    if candidate is not None and candidate[1] == "tool" and len(name) <= 3 and rest_parts and \
                            all(part.islower() for part in rest_parts):
                        continue    # "Go-live", "R-Wert": a short tool name in an ordinary word is no tool
                    if candidate is not None and (candidate[1] == "tool" or size > 1):
                        hit = (candidate, start, size)
                        break
                if hit is None:
                    continue
                (concept, kind, canonical, esco_id), start, size = hit
                rest = parts[:start] + parts[start + size:]
                found.append(_Found(" ".join(parts[start:start + size]), canonical, kind, concept, esco_id, "glossary",
                                    word.start, word.end))
                tail = rest[-1] if rest and start == 0 else ""
                if tail and fold(tail) not in GENERIC_DE and fold(tail) not in self.glossary.never and \
                        tail[:1].isupper() and len(tail) > 3 and fold(lemma(tail, "de")) not in GENERIC_DE:
                    found.append(_Found(tail, lemma(tail, self.language), "task", f"t:{key(tail, self.language)}", "",
                                        "phrase", word.start, word.end))
                used[index] = True
                break
        return found, used

    # -- phrases --------------------------------------------------------------------------------------

    def phrases(self, text: str, words: list[Tok], used: list[bool], clause: Clause,
                hits: list[_Found] | None = None) -> list[_Found]:
        english = _english_clause(text) if self.language == "de" else not _german_clause(text)
        if english:
            return self._english(text, words, used, clause, hits or [])
        return self._german(text, words, used, clause)

    def _skip(self, word: str) -> bool:
        folded = fold(word)
        return folded in self.glossary.never or folded in self.glossary.titles or folded in GENERIC_DE

    def _title_like(self, word: str) -> bool:
        """"Personalreferent", "Oberbauleiter", "Developer": a role, not a skill."""
        folded = fold(word)
        if folded in self.glossary.titles or fold(lemma(word, "en")) in self.glossary.titles:
            return True
        return len(folded) > 6 and folded.endswith(TITLE_TAILS)

    def _german(self, text: str, words: list[Tok], used: list[bool], clause: Clause) -> list[_Found]:
        found: list[_Found] = []
        degree = _degree_item(clause.item)
        index = 0
        context = False      # inside "für ...", "gemeinsam mit ..." of a task clause: those nouns are context
        context_noun = False
        while index < len(words):
            word = words[index]
            folded = word.folded
            gap = text[words[index - 1].end:word.start] if index else ""
            if re.search(r"[;:()]|\s[–—-]\s", gap):
                context = False
            if used[index]:
                context_noun = context_noun or context
                index += 1
                continue
            if not word.text[:1].isupper() or folded in DE_FUNCTION:
                if folded in CONTEXT_DE and clause.priority in {"task", "body"}:
                    context, context_noun = True, False
                elif folded in {"in", "im", "auf", "von", "vom", "zwischen"}:
                    context = False
                elif context and context_noun and folded not in DE_FUNCTION and not self._adjective(folded):
                    context = False     # a verb after the context's noun: "mit dem Betriebsrat zusammen"
                index += 1
                continue
            if index and re.fullmatch(r"[\d.,]+", words[index - 1].text):
                index += 1          # "35 Fahrzeuge", "180 Filialen": a count, not a keyword
                continue
            if _sentence_start(text, word) and (self._adjective(folded) or folded in EVALUATIVE_DE or
                                                folded in DE_FUNCTION or folded in VERBS_EN):
                index += 1
                continue
            # Capitalised words in a row are one term in a German ad: "Data Catalog", "Star Schema",
            # "Key Account Management" (at most four; a function word, a title word or punctuation ends the run).
            end = index
            while end + 1 < len(words) and not used[end + 1] and words[end + 1].text[:1].isupper() \
                    and words[end + 1].folded not in DE_FUNCTION and end + 1 - index < 3 \
                    and text[words[end].end:words[end + 1].start] == " ":
                end += 1
            if end > index and not any(_english_word(item.text) for item in words[index:end + 1]) and \
                    not all(_english_known(item.text) for item in words[index:end + 1]):
                end = index         # "Warengruppen Leiterplatten", "Stelle Voraussetzung": German nouns stay apart
                # (an English product term stays whole: "Universal Journal", "Migration Cockpit")
            while end > index and fold(lemma(words[end].text, "de")) in GENERIC_DE | {"checks", "check"}:
                end -= 1
            while end > index and fold(lemma(words[index].text, "de")) in GENERIC_DE:
                index += 1
                word, folded = words[index], words[index].folded
            run = words[index:end + 1]
            following = words[end + 1].folded if end + 1 < len(words) else ""
            if context:
                context_noun = True
                index = end + 1
                continue
            if any(self._title_like(item.text) for item in run) and not degree:
                index = end + 1     # "HR Generalist", "Backend Developer", "Personalreferent"
                continue
            if len(run) == 1 and (_gender_noise(word.text) or word.text.isdigit() or (
                    self._skip(word.text) and not (degree and self._title_like(word.text)))):
                index += 1
                continue
            base = lemma(run[-1].text, "de")
            if len(run) == 1 and (fold(base) in GENERIC_DE or fold(base) in self.glossary.never):
                index += 1
                continue
            if len(run) == 1 and (folded in ACTION_DE or fold(base) in ACTION_DE):
                # "Pflege der Sachkonten", "Aufbau von Dashboards", "Steuerung und Überwachung der Fahrer": the
                # object is the keyword, not the activity.
                after = words[index + 2] if index + 2 < len(words) else None
                third = words[index + 3].folded if index + 3 < len(words) else ""
                genitive = index + 2 < len(words) and not words[index + 1].text[:1].isupper() and \
                    self._adjective(following) and words[index + 2].text[:1].isupper()
                coordinated = following in {"und", "sowie", "oder"} and after is not None and \
                    fold(lemma(after.text, "de")) in ACTION_DE and third in OBJECT_MARKERS
                described = index and not words[index - 1].text[:1].isupper() and \
                    self._adjective(words[index - 1].folded) and words[index - 1].folded not in EVALUATIVE_DE
                if not described and (following in OBJECT_MARKERS or (index + 1 < len(words) and used[index + 1])
                                      or coordinated or genitive):
                    index += 1
                    continue
            if len(run) == 1:
                head = self._generic_tail(word.text)
                if head is not None:
                    if head:
                        found.append(_Found(head.term, head.canonical, head.kind, head.concept, head.esco, head.source,
                                            word.start, word.end))
                    index += 1
                    continue
            start = run[0].start
            term = text[start:run[-1].end]
            if index and not used[index - 1] and len(run) == 1:
                previous = words[index - 1]
                # An adjective right before the noun belongs to it: "relationale Datenbanken", "strukturierte
                # Arbeitsweise"; a verb does not ("erstellen Arbeitsverträge").
                if not previous.text[:1].isupper() and self._adjective(previous.folded) and \
                        previous.folded not in EVALUATIVE_DE and previous.folded not in DE_FUNCTION and \
                        not re.search(r"[,;:()]", text[previous.end:word.start]):
                    start = previous.start
                    term = f"{previous.text} {word.text}"
            while len(term.split()) > 1 and fold(term.split()[-1]) in GENERIC_DE | {"checks"} - {"checks"}:
                term = term.rsplit(" ", 1)[0]
            if " " in term and len(run) == 1:
                canonical = _adjective_base(term)
            elif len(run) > 1:
                canonical = " ".join(item.text for item in run[:-1]) + " " + base
            else:
                canonical = base
            hit = self._lookup([Tok(term, 0, len(term))], term)
            if hit is not None:
                concept, kind, canonical, esco_id = hit
                found.append(_Found(term, canonical, kind, concept, esco_id, "glossary", start, run[-1].end))
            else:
                found.append(_Found(term, canonical, "task", f"t:{key(canonical, 'de')}", "", "phrase", start,
                                    run[-1].end))
            index = end + 1
        return found

    @staticmethod
    def _adjective(folded: str) -> bool:
        """A lower-case word used as an adjective: an inflected form ("strategischen", "strukturierte",
        "beatmeter") or an unknown word with an adjective ending ("relationalen"); a verb in its base form is not
        one ("erstellen", "unterstützen")."""
        if folded in DE_FUNCTION or len(folded) < 4 or not folded.endswith(("e", "er", "es", "en", "em")):
            return False
        try:
            import simplemma
            known = simplemma.is_known(folded, lang="de")
        except Exception:  # noqa: BLE001 - without simplemma the endings decide
            known = False
        base = lemma(folded, "de").casefold().translate(_FOLD)
        if known:
            return base != folded and not (base.endswith("en") and folded.endswith("en") and len(base) == len(folded))
        return _adjective(folded)

    def _generic_tail(self, word: str) -> _Found | None | str:
        """A compound ending in a generic word ("Dispositionserfahrung", "BI-Tool", "Excel-Profi"): its head when
        the head is a dictionary word, nothing when it is not and the tail says nothing ("BI-Tool"); None when the
        word has no generic tail."""
        folded = fold(word)
        for tail in GENERIC_TAILS:
            if folded.endswith(tail) and len(folded) > len(tail) + 2:
                head = word[: len(word) - len(tail)].rstrip("-")
                for candidate in (head, head[:-1] if head.endswith("s") else head):
                    hit = self._lookup([Tok(candidate, 0, len(candidate))], candidate) if len(candidate) >= 2 else None
                    if hit is not None:
                        concept, kind, canonical, esco_id = hit
                        return _Found(candidate, canonical, kind, concept, esco_id, "glossary", 0, 0)
                return "" if tail in {"tool", "tools", "-tool", "profi", "wissen", "-wissen"} else None
        return None

    def _english(self, text: str, words: list[Tok], used: list[bool], clause: Clause,
                 hits: list[_Found]) -> list[_Found]:
        """Noun phrases of an English clause. A glossary skill inside a longer phrase joins it ("patient
        recruitment"); the whole phrase is looked up first ("willingness to travel", "analytical skills"), then
        without evaluating words and generic tails ("Advanced SQL skills" -> SQL); tools stay apart."""
        found: list[_Found] = []
        degree = _degree_item(clause.item)
        skills = [hit for hit in hits if hit.kind != "tool"]
        consumed: set[int] = set()
        dropped: set[int] = set()     # words that are a verb or a team, never a keyword, even as a glossary skill
        run: list[Tok] = []
        context = False

        def skill_of(word: Tok) -> _Found | None:
            return next((hit for hit in skills if hit.start <= word.start < hit.end), None)

        def emit(pieces: list[Tok], whole: tuple | None) -> None:
            start, end = pieces[0].start, pieces[-1].end
            term = text[start:end]
            if whole is not None:
                concept, kind, canonical, esco_id = whole
                found.append(_Found(term, canonical, kind, concept, esco_id, "glossary", start, end))
            else:
                last = pieces[-1].text
                base = lemma(last, "en") if not technical(last) and not last.isupper() else last
                canonical = (text[start:pieces[-1].start] + base) if len(pieces) > 1 else base
                found.append(_Found(term, canonical, "task", f"t:{key(canonical, 'en')}", "", "phrase", start, end))
            consumed.update(piece.start for piece in pieces)

        def lookup(pieces: list[Tok]) -> tuple | None:
            if not pieces:
                return None
            term = text[pieces[0].start:pieces[-1].end]
            return self._lookup([Tok(term, 0, len(term))], term)

        def close() -> None:
            nonlocal run
            pieces = list(run)
            run = []
            while pieces and (pieces[0].folded in STOP_EN or pieces[0].folded in EVALUATIVE_EN):
                pieces.pop(0)
            if not pieces:
                return
            whole = lookup(pieces)
            if whole is not None:
                emit(pieces, whole)
                return
            while pieces and pieces[0].folded in LANGUAGE_ADJ_EN:
                pieces.pop(0)
            if len(pieces) > 1 and (pieces[-1].folded in TAIL_IF_KNOWN_EN or lemma(pieces[-1].text, "en").casefold()
                                    in TAIL_IF_KNOWN_EN):
                known = lookup(pieces[:-1])
                if known is not None:
                    emit(pieces[:-1], known)
                    return
            while pieces and len(pieces) > 1 and (
                    pieces[-1].folded in TRAILING_EN or lemma(pieces[-1].text, "en").casefold() in TRAILING_EN):
                pieces.pop()
            while pieces and (pieces[-1].folded in EVALUATIVE_EN or pieces[-1].folded in DOMAIN_ADJ_EN):
                if len(pieces) == 1 and skill_of(pieces[0]) is not None:
                    break
                pieces.pop()
            if not pieces:
                return
            whole = lookup(pieces)
            if whole is not None:
                emit(pieces, whole)
                return
            if len(pieces) > 3:
                pieces = pieces[-3:]
            single = pieces[0] if len(pieces) == 1 else None
            if single is not None and (single.folded in self.glossary.never or single.folded in TRAILING_EN
                                       or lemma(single.text, "en").casefold() in self.glossary.never
                                       or (single.folded in GENERIC_ALONE_EN and not degree)):
                return          # "business" left from "business partners", "support the business"
            if self._title_like(pieces[-1].text) and (not degree or fold(lemma(pieces[-1].text, "en")) in EN_TITLES):
                return          # "Account Executives", "ML engineer", "student": a role, not a skill
            if any(len(piece.text) < 2 for piece in pieces) and not any(technical(piece.text) for piece in pieces):
                return
            inner = [skill_of(piece) for piece in pieces]
            if len(pieces) == 1 and inner[0] is not None:
                found.append(inner[0])
                consumed.add(pieces[0].start)
                return
            emit(pieces, None)

        for index, word in enumerate(words):
            folded = word.folded
            gap = text[words[index - 1].end:word.start] if index else ""
            if re.search(r"[,;:()\[\]|]|\s[–—-]\s", gap):
                close()
                context = False
            previous = words[index - 1].folded if index else ""
            next_word = words[index + 1].folded if index + 1 < len(words) else ""
            if previous in SUBJECTS_EN and not word.text[:1].isupper() and not next_word.endswith("ly") and (
                    lemma(word.text, "en").casefold() in VERBS_EN | MORE_VERBS_EN or folded in VERBS_EN | MORE_VERBS_EN):
                close()             # "you test changes", "models that forecast rider demand", "can read debug output"
                dropped.add(word.start)
                continue
            if folded == "from" and clause.priority in {"task", "body"} and index + 1 < len(words) and \
                    words[index + 1].text[:1].isupper() and words[index + 1].folded in DEPARTMENTS_EN | {"customer"}:
                close()             # "requirements from Sales and Customer Service": the teams are context
                context = True
                continue
            if context and word.text[:1].isupper() and folded in DEPARTMENTS_EN | {"customer", "service"}:
                dropped.add(word.start)
            if word.text[:1].isupper() and folded in DEPARTMENTS_EN and index and not _sentence_start(text, word) and \
                    any(item.folded in {"with", "to", "for", "across", "and", "between", "from", "like"}
                        for item in words[max(0, index - 3):index]):
                close()             # "work closely with Sales and Marketing": teams, not skills
                dropped.add(word.start)
                continue
            in_skill = skill_of(word) is not None
            if in_skill and clause.priority == "task" and word.text[:1].isupper() and folded in DEPARTMENTS_EN \
                    and index and not re.search(r"[.!?:]\s*$", text[:word.start]):
                close()             # "work with Sales on renewals": a team, not a skill
                continue
            if in_skill and not context:
                if run and skill_of(run[-1]) is None and re.search(r"\S", gap.strip()):
                    close()
                run.append(word)
                continue
            if used[index]:
                close()
                continue
            following = words[index + 1].folded if index + 1 < len(words) else ""
            if clause.priority in {"task", "body"} and (
                    folded in CONTEXT_EN or (folded == "with" and following in DETERMINERS_EN)):
                close()
                context = True
                continue
            if folded in {"in", "on", "of", "for", "to", "at", "by", "from", "via", "into"}:
                context = False
            first = not run and (index == 0 or bool(re.search(r"(?:^|[.!?:;•|→]\s*)$", text[:word.start])))
            base = lemma(word.text, "en").casefold()
            verb = (folded in VERBS_EN and not run) or (folded in VERBS_EN and folded not in PLURAL_NOUNS_EN
                                                        and folded.endswith("s") and base in VERBS_EN) \
                or (folded.endswith(("ise", "ize")) and folded not in NOUN_ISE and not run) \
                or (first and clause.priority in {"task", "body"} and base in VERBS_EN) \
                or (index and words[index - 1].folded == "to" and base in VERBS_EN and not run)
            if folded in STOP_EN or verb or re.fullmatch(r"[\d.,%+–-]+|\d+(?:st|nd|rd|th)|\d+[km]", folded) \
                    or _gender_noise(word.text) or folded in TIME_EN or folded in DEGREE_EN or _language_word(word.text) \
                    or (degree and folded in {"master", "bachelor", "diploma"}):
                close()
                continue
            if context or (clause.priority == "task" and word.text[:1].isupper() and folded in DEPARTMENTS_EN
                           and not first):
                close()
                continue
            if folded.endswith("ing") and "-" not in folded and folded not in ING_NOUNS and not run:
                continue
            if folded.endswith("ed") and len(folded) > 4 and folded not in DOMAIN_ADJ_EN and "-" not in folded:
                content_next = following and following not in STOP_EN and following not in VERBS_EN \
                    and not re.search(r"[,;:()]", text[word.end:words[index + 1].start] if index + 1 < len(words) else ",")
                if first or not content_next:
                    close()
                    continue
            if folded.endswith("ly") and len(folded) > 4 and folded not in NOT_ADVERBS and "-" not in folded:
                close()
                continue
            run.append(word)
            if index + 1 < len(words) and words[index + 1].folded == "of" and folded in ACTION_EN and len(run) == 1:
                run.pop()           # "preparation of reporting packages": the object is the keyword
        close()
        # Skills that no phrase took up stay as they are.
        for hit in skills:
            if hit.start not in consumed and hit.start not in dropped and \
                    not any(item.start <= hit.start < item.end for item in found):
                found.append(hit)
        return found


def _in_context(text: str, start: int) -> bool:
    """A department after "für" or "mit" in a German task clause ("für Vertrieb und Filialleitung"): context."""
    before = fold(text[:start])
    cut = max(before.rfind(";"), before.rfind(":"), before.rfind("("), before.rfind(" – "))
    tail = before[cut + 1:]
    tail = re.split(r",\s+(?=[a-zäöüß])", tail)[-1]
    words = re.findall(r"[a-zäöüß]+", tail)
    for word in reversed(words):
        if word in {"in", "im", "auf", "von", "vom", "zwischen"}:
            return False
        if word in CONTEXT_DE:
            return True
    return False


def _english_clause(text: str) -> bool:
    words = [fold(word) for word in re.findall(r"[A-Za-zÄÖÜäöüß']+", text)]
    german = sum(word in {fold(value) for value in GERMAN_HINT} for word in words)
    english = sum(word in ENGLISH_HINT for word in words)
    return english > german and english >= 2


def _english_word(word: str) -> bool:
    """A word of an English phrase inside a German ad ("Data Catalog", "Customer Operations")."""
    folded = word.casefold()
    if folded in ENGLISH_GLUE:
        return True
    try:
        import simplemma
        return simplemma.is_known(folded, lang="en") and not simplemma.is_known(word, lang="de")
    except Exception:  # noqa: BLE001
        return False


def _english_known(word: str) -> bool:
    """A word English knows as it is written ("Journal", "Cockpit", "Universal"), even when German knows it too."""
    try:
        import simplemma
        return word[:1].isupper() and simplemma.is_known(word.casefold(), lang="en")
    except Exception:  # noqa: BLE001
        return False


ENGLISH_GLUE = frozenset("""data business intelligence analytics science quality customer success account key user
management operations engineering product owner process mining supply chain demand planning machine learning deep
learning cloud platform warehouse lake pipeline pipelines catalog schema star self service reporting performance
marketing content social media search engine change project lead people experience design thinking""".split())


def _german_clause(text: str) -> bool:
    words = [fold(word) for word in re.findall(r"[A-Za-zÄÖÜäöüß]+", text)]
    german = sum(word in {fold(value) for value in GERMAN_HINT} for word in words)
    english = sum(word in ENGLISH_HINT for word in words)
    return german > english


def _list_context(text: str, word: Tok) -> bool:
    before = text[max(0, word.start - 9):word.start]
    after = text[word.end:word.end + 9]
    return bool(re.search(r"(?:\b(?:in|mit|und|sowie|oder|or|and|with)\s+|[,/(]\s*)$", before)
                or re.match(r"\s*(?:,|und\b|oder\b|or\b|and\b|sowie\b|\)|/|-)", after))


def _sentence_start(text: str, word: Tok) -> bool:
    return word.start == 0 or bool(re.search(r"(?:^|[.!?:;•|→]\s*)$", text[:word.start].rstrip() + " ")) \
        or not text[:word.start].strip()


_ADJ = re.compile(r"(?:isch|lich|ig|bar|iert|sam|haft|los|ell|al|iv|är|ant|ent|end|ert|ische|ierte)(?:e|es|er|en|em)?$")


def _adjective(folded: str) -> bool:
    return bool(_ADJ.search(folded)) or folded.endswith(("ige", "iges", "igen", "iger", "lichen", "liche", "liches",
                                                         "ische", "isches", "ischen", "ischer", "ierte", "ierten",
                                                         "ale", "ales", "alen", "ive", "iven", "ives", "elle", "ellen"))


def _adjective_base(phrase: str) -> str:
    """"relationalen Datenbanken" -> "relationale Datenbank" (the noun's base form, the adjective's e-form)."""
    adjective, noun = phrase.split(" ", 1)
    base = lemma(noun, "de")
    for ending in ("en", "es", "er", "em"):
        if adjective.endswith(ending) and len(adjective) > 5:
            adjective = adjective[: -len(ending)] + "e"
            break
    return f"{adjective} {base}"


def _gender_noise(word: str) -> bool:
    return bool(re.fullmatch(r"[mwfdxi](?:/[mwfdxi]){1,3}|all|genders|gn", word, re.IGNORECASE))


# ------------------------------------------------------------------------------------------------- the ad


def _groups(clause_text: str, found: Sequence[_Found]) -> dict[int, str]:
    """Index -> group label for alternatives: "Python oder R", "Snowflake, BigQuery or Redshift"."""
    groups: dict[int, str] = {}
    ordered = sorted(range(len(found)), key=lambda index: found[index].start)
    run: list[int] = []
    alternative = False

    def flush() -> None:
        nonlocal run, alternative
        if len(run) >= 2 and alternative:
            label = f"{found[run[0]].concept}|{found[run[-1]].concept}"
            for index in run:
                groups[index] = label
        run, alternative = [], False

    for index in ordered:
        if not run:
            run = [index]
            continue
        gap = fold(clause_text[found[run[-1]].end:found[index].start])
        if re.fullmatch(r"\s*(?:,|/|oder|or|bzw\.?|und/oder|and/or)\s*(?:(?:,\s*)?(?:oder|or|bzw\.?)\s*)?", gap):
            run.append(index)
            if re.search(r"oder|or|bzw|/", gap):
                alternative = True
            continue
        flush()
        run = [index]
    flush()
    return groups


# Raised whenever the extraction rules change: stored keyword lists of ads are read again then.
EXTRACTION_VERSION = "2026-12-10"

_HTML_TAG = re.compile(r"<\s*/?\s*(?:p|div|br|li|ul|ol|h[1-6]|strong|b|em|i|span|section|article|table|tr|td)\b[^>]*>", re.I)


def html_text(text: str) -> str:
    """An ad saved as HTML (many boards: one line, <p>, <li>) as plain lines: a list item becomes a
    bullet line, a block ends a line, other tags go, entities are decoded. Plain text is returned unchanged."""
    if len(_HTML_TAG.findall(text)) < 3:
        return text
    import html as _html
    value = re.sub(r"(?is)<(script|style)\b.*?</\1\s*>", " ", text)
    value = re.sub(r"(?i)<\s*li\b[^>]*>", "\n- ", value)
    value = re.sub(r"(?i)<\s*br\s*/?\s*>", "\n", value)
    value = re.sub(r"(?i)</\s*(?:p|div|li|ul|ol|h[1-6]|section|article|tr|table)\s*>", "\n", value)
    value = re.sub(r"(?i)<\s*(?:p|div|ul|ol|h[1-6]|section|article|table|tr)\b[^>]*>", "\n", value)
    value = re.sub(r"<[^>]{0,400}>", " ", value)
    value = _html.unescape(value).replace("\xa0", " ")
    lines = [" ".join(line.split()) for line in value.split("\n")]
    out: list[str] = []
    for line in lines:
        if line in {"", "-"}:
            if out and out[-1] != "":
                out.append("")
            continue
        out.append(line)
    # A list stays one list: no empty line between two of its items.
    out = [line for index, line in enumerate(out)
           if line or not (0 < index < len(out) - 1 and out[index - 1].startswith("- ") and out[index + 1].startswith("- "))]
    return "\n".join(out).strip()


# What is no requirement : words of the application process, the address, the company's
# description of itself and its benefits, a heading, or a fragment that names no skill, tool, qualification, language
# or task. Judged on the first sentence that names the word (Keyword.where).
_PROCESS = re.compile(r"\b(?:bewerbung\w*|bewirb|bewerben|unterlagen|eintrittstermin\w*|gehaltsvorstellung\w*|"
                      r"k(?:ü|ue)ndigungsfrist\w*|lebenslauf|anschreiben|zeugnisse|per e-?mail|e-?mail an|"
                      r"please (?:include|send|apply)|in your e-?mail|application|apply|datenschutz\w*|"
                      r"einwilligung|zustimmung|ansprechpartner\w*)\b", re.I)
_ADDRESS = re.compile(r"(?:stra(?:ß|ss)e|str\.)$|\b\d{5}\s+[A-ZÄÖÜ][a-zäöüß]+", re.I)
# The formal "Sie"/"Ihr" in the middle of a sentence speaks to the applicant ("das erwartet Sie bei uns: ...").
_FORMAL = re.compile(r"(?<=[a-zäöüß,:;)\-] )(?:Sie|Ihnen|Ihr|Ihre|Ihren|Ihrem|Ihrer)\b")
_WE = re.compile(r"(?:^|[.!?:]\s*|\b(?:deshalb|daher|dabei|so|heute|seit\s+\d+\s+jahren)\s+)"
                 r"(?:wir|uns|unser\w*|we|our|über\s+\S+)\b|\bwir\s+(?:sind|bieten|machen|arbeiten|treffen|"
                 r"entwickeln|steigern|haben|halten|stehen|freuen)\b|\bwe\s+(?:are|offer|filter|build)\b", re.I)
_APPLICANT = re.compile(r"\b(?:du|dich|dir|dein\w*|sie\s+(?:haben|verfügen|bringen|sind|kennen|arbeiten|gehen)|"
                        r"ihr(?:e|en|em|er)?\s+(?:erfahrung|kenntnisse|ausbildung|studium|profil)|you|your|"
                        r"wir\s+(?:erwarten|wünschen|setzen\s+voraus|suchen))\b", re.I)
_WE_ANYWHERE = re.compile(r"\b(?:wir|uns|unser\w*|we|our|us)\b", re.I)
# A sentence that asks something of the applicant even in the company's words ("Erfahrung mit unseren Produkten").
_ASKS = re.compile(r"erfahrung|kenntniss|ausbildung|studium|abschluss|qualifikation|umgang mit|experience|degree|"
                   r"knowledge|proficien|skills?\b|voraussetzung|erwarten|requirement", re.I)
_FRAGMENT_START = frozenset(fold(word) for word in """denen deren dessen welche welcher welches aufzubauen zu weniger
mehr sowie und oder auch dass wenn als wie die der das den dem des ein eine einen einem einer""".split())
_NO_SKILL = frozenset(fold(word) for word in """recht talent title titel sekunden prioritaet zustimmung gmbh ag kg
moeglichkeit moeglichkeiten zukunft spass freude team teams kollegen""".split())


def not_a_requirement(keyword: "Keyword") -> str:
    """Why this must-have is no requirement, or "" (tools, glossary skills and ESCO skills are only refused when
    they come from the process, the address or the company's own sentences)."""
    term = " ".join(str(keyword.term or "").split())
    where = " ".join(str(keyword.where or "").split())
    folded = fold(term)
    own_word = str(keyword.concept).startswith("t:")
    speaks_to_her = bool(_APPLICANT.search(where) or _FORMAL.search(where))
    if _PROCESS.search(where) and not _APPLICANT.search(where):   # process lines address her too ("Ihrem Eintrittstermin")
        return "application process"
    if own_word and _ADDRESS.search(term):
        return "address"
    if (_WE.search(where) or _WE_ANYWHERE.search(where)) and not speaks_to_her and not _ASKS.search(where):
        return "about the company or its benefits"
    if not own_word:
        return ""
    words = folded.replace("-", " ").split()
    if not words:
        return "empty"
    if len(term) >= 5 and term.isupper() and not re.search(r"\d", term):
        return "a heading"
    if words[0] in _FRAGMENT_START or term.endswith("-") or set(words) <= _NO_SKILL:
        return "a fragment, no skill"
    if re.search(r"\bzu\s+recht\b", fold(where)) and "recht" in words:
        return "a fragment, no skill"
    return ""


# ads saved from the Arbeitsagentur page came as one line with the page's own
# text around them ("Jobsuche der BA ... Quelle: XING GmbH & Co. KG Fußbereich ... Verstoß melden"). Without line
# breaks the sections were not found: the company's self-description, the benefits and the agency's closing line
# ("Ihr Berufsweg zum persönlichen Walk of Fame") became requirements, and "GmbH", "Quelle" or "Fame" were asked of her.
PORTAL_HEAD = re.compile(r"(?is)^.{0,2500}?\bVersto(?:ß|ss) melden\b(?:\s*null)*\s*")
PORTAL_TAIL = re.compile(r"(?is)\s*(?:Jetzt bewerben|Zur Bewerbung|Externe Seite öffnen)\s*$")
PORTAL_WORDS = frozenset(fold(word) for word in """gmbh co kg ag se ohg mbh ug quelle fußbereich fussbereich referenz-nr
    referenznummer verstoß verstoss stellenbeschreibung kooperationspartner vormerken notiz startseite jobsuche
    veröffentlichungsdatum stellenangebot
    erste ersten gute guter gutes sehr mehrjährige mehrjähriger strukturierte strukturierter darüber richtung inside
    internationales internationale ä ö ü
    berufsweg fame arbeitgeber-website arbeitgeber zukunft raum fokus erfolg austausch verbesserung innovation
    informationen zahlen enge cross normalisiert funktion ausgeprägte ausgepraegte sicherer sichere einrichten bedienen
    überwachen ueberwachen lesen""".split())
INLINE_HEADINGS = _p(
    r"(?:Ihre Aufgaben(?: im Überblick)?|Deine Aufgaben(?: im Überblick)?|Ihr Aufgabengebiet|Dein Aufgabengebiet|"
    r"Das erwartet (?:Sie|dich)|Was (?:Sie|dich) erwartet|Ihre Verantwortung|Deine Verantwortung|"
    r"Ihr Profil|Dein Profil|Ihre Qualifikationen?|Deine Qualifikationen?|Das bringen Sie mit|Das bringst du mit|"
    r"Was (?:Sie|du) mitbringen|Was (?:Sie|du) mitbringst|Wir wünschen uns|Anforderungsprofil|"
    r"Ihre Vorteile|Deine Vorteile|Vorteile|Wir bieten(?: Ihnen| dir)?|Was wir (?:Ihnen |dir )?bieten|Das bieten wir(?: Ihnen| dir)?|"
    r"Unser Angebot|Darauf (?:kannst du dich|können Sie sich) freuen|Benefits|Interessiert\?|"
    r"Ihre Perspektiven|Deine Perspektiven|Ihre Benefits|Deine Benefits|Unsere Benefits|"
    r"Haben wir (?:Ihr|dein) Interesse geweckt\?|Kontakt zu uns|Über uns|Wer wir sind|Du siehst dich)")
_INLINE_HEADING = re.compile(rf"(?<=[\s.!?:])({INLINE_HEADINGS})\s*:?(?=\s+[A-ZÄÖÜ0-9•\-–])")


def restore_lines(text: str) -> str:
    """An ad saved as one line, as plain lines again: the portal's page text around it goes, each heading and each
    bullet starts a line. An ad that already has its lines is returned unchanged (apart from the portal text)."""
    value = PORTAL_TAIL.sub("", PORTAL_HEAD.sub("", text, count=1) if re.search(r"Versto(?:ß|ss) melden", text[:4000]) else text)
    if value.count("\n") >= 6 or len(value) < 400:
        return value
    value = re.sub(r"\s*[•▪►●◦]\s*", "\n- ", value)
    # A dash bullet with spaces on both sides before a capital ("... Power BI - Analyse der ...": a
    # flat ad kept its whole profile in one line, and the benefits sentence in it dropped SQL and Python).
    value = re.sub(r"\s+[-–]\s+(?=[A-ZÄÖÜ])", "\n- ", value)
    value = _INLINE_HEADING.sub(lambda match: "\n" + match.group(1) + "\n", value)
    return "\n".join(" ".join(line.split()) for line in value.split("\n") if line.strip())


def extract(ad: str, title: str = "", employer: str = "", *, tools: Iterable[str] = ()) -> Extraction:
    """The keywords of one ad (see the module text). ``tools`` adds the person's own tool names to the glossary."""
    text = restore_lines(html_text(unicodedata.normalize("NFC", str(ad or ""))))
    # Typographic apostrophes and quotes as plain ones: "What you’ll do" is the heading "What you'll do".
    text = text.translate(str.maketrans({"\u2019": "'", "\u2018": "'", "\u201c": '"', "\u201d": '"', "\u201e": '"'}))
    title_text = strip_gender(title)
    language = language_of(text)
    extractor = Extractor(language, tools)
    clauses, found_sections, mode = clauses_of(text, title_text)
    # The employer's own name is no keyword ("Velocar", "Kontorsoft"); common nouns in it are ("Hausarztpraxis",
    # "Logistik" in "Weserland Logistik AG").
    employer_words = {fold(word) for word in re.findall(r"[\wÄÖÜäöüß]+", employer or "")
                      if len(word) > 2 and not _common_word(word)}
    collected: dict[str, Keyword] = {}
    order: list[str] = []
    group_labels: dict[str, str] = {}

    title_words = {fold(word) for word in re.findall(r"[\wÄÖÜäöüß]+", title_text)}

    def add(item: _Found, clause: Clause, group: str = "") -> None:
        if not item.term.strip() or fold(item.term) in employer_words or REFERENCE_CODE.match(item.term.strip()):
            return
        if fold(item.term).strip(" .") in PORTAL_WORDS:
            return
        term = strip_gender(item.term)
        if not term or _language_word(term) or (_title_only(term, extractor.glossary) and not _degree_item(clause.item)):
            return
        if " " not in term.strip() and fold(term) in TITLE_GENERIC and fold(term) in title_words:
            return
        kind = item.kind
        if kind == "task" and clause.section in {"must", "nice"}:
            kind = "skill"
        if kind != "tool" and _degree_item(clause.item):
            kind = "field" if kind in {"task", "skill"} and item.source == "phrase" else kind
        concept = item.concept
        priority = clause.priority
        existing = collected.get(concept)
        weight = PRIORITY_WEIGHT[priority] * KIND_FACTOR.get(kind, 1.0)
        form_keys = sorted({key(term, language), key(item.canonical, language)} - {""})
        if existing is None:
            collected[concept] = Keyword(
                term=term, canonical=strip_gender(item.canonical), kind=kind, priority=priority,
                weight=round(weight, 4), concept=concept, esco=item.esco or _esco_id(extractor, term, item.canonical),
                group=group,
                sections=[clause.section], where=clause.item[:200], knockout=clause.knockout, forms=form_keys,
                parts=_parts(item.canonical, language), source=item.source)
            order.append(concept)
            return
        existing.mentions += 1
        if clause.section not in existing.sections:
            existing.sections.append(clause.section)
        if PRIORITY_RANK[priority] > PRIORITY_RANK[existing.priority]:
            existing.priority = priority
            existing.where = clause.item[:200]
        existing.weight = max(existing.weight, round(weight, 4))
        existing.knockout = existing.knockout or clause.knockout
        existing.forms = sorted(set(existing.forms) | set(form_keys))
        if existing.kind == "task" and kind in {"skill", "tool", "soft"}:
            existing.kind = kind
        if group and not existing.group:
            existing.group = group

    title_hits: list[_Found] = []
    if title_text:
        title_hits = extractor.dictionary(title_text, toks(title_text))[0]
    negated: set[str] = set()
    for clause in clauses:
        source = _expand(ungender(clause.text))
        words = toks(source)
        hits, used = extractor.dictionary(source, words)
        if clause.priority == "not":
            negated |= {item.concept for item in hits}
            continue
        if clause.priority == "task" and language == "de":
            hits = [item for item in hits if item.kind == "tool" or fold(item.term) not in DEPARTMENTS
                    or not _in_context(source, item.start)]
        phrases = extractor.phrases(source, words, used, clause, hits)
        english_phrases = any(item.source == "phrase" for item in phrases) and _english_clause(source) \
            if language == "de" else language == "en"
        items = phrases if english_phrases or (language == "en" and not _german_clause(source)) else hits + phrases
        if language == "en" or english_phrases:
            items = [item for item in hits if item.kind == "tool"] + phrases
        if clause.priority == "body" and mode == "sections":
            continue
        if clause.priority == "body":
            items = [item for item in items if item.source != "phrase"]  # a flat ad: dictionary words only
        labels = _groups(source, items)
        for index, item in enumerate(items):
            label = labels.get(index, "")
            if label:
                group_labels.setdefault(label, f"g{len(group_labels) + 1}")
            add(item, clause, group_labels.get(label, ""))
    for concept in negated:
        if concept in collected:
            del collected[concept]
            order.remove(concept)
    # The title's skills and tools count as the title's when the ad names them too ("Demand Planning").
    for item in title_hits:
        if item.concept in collected:
            add(item, Clause(title_text, "title", "title", title_text))
    keywords = [collected[concept] for concept in order]
    for keyword in keywords:
        why = not_a_requirement(keyword)
        if why and keyword.priority == "must":
            # a requirement is something the applicant must have or be able to do.
            keyword.noise = why
            keyword.weight = round(keyword.weight * PRIORITY_WEIGHT["body"] / PRIORITY_WEIGHT["must"], 4)
            keyword.priority = "body"
    for keyword in keywords:
        emphasis = 1.0 + 0.25 * min(keyword.mentions - 1, 4)
        keyword.weight = round(keyword.weight * emphasis, 4)
    ranked = sorted(keywords, key=lambda item: (-PRIORITY_RANK[item.priority] * 0 - item.weight, order.index(item.concept)))
    kept = ranked[:MAX_KEYWORDS]
    dropped = len(ranked) - len(kept)
    kept_set = {id(item) for item in kept}
    keywords = [item for item in keywords if id(item) in kept_set]
    keywords.sort(key=lambda item: (-item.weight, order.index(item.concept)))
    languages = _languages(clauses, found_sections, mode, language)
    degree = _degree(clauses, language)
    years = _years(clauses)
    knockouts = [item.canonical for item in keywords if item.knockout]
    knockouts += [f"{entry['name']} {entry['level']}".strip() for entry in languages if entry.get("knockout")]
    return Extraction(title_text, str(employer or ""), language, mode, keywords, languages, degree, years,
                      knockouts, dropped)


def _esco_id(extractor: "Extractor", *forms: str) -> str:
    """The ESCO concept id of a keyword found by the glossary or the ad's own words (a German and an English label of
    one concept share it), or "". ESCO never makes a keyword; it only names the concept of one."""
    if extractor.esco is None:
        return ""
    for form in forms:
        # The ad's language first; esco.lookup tries the other one itself, without reading a word of the ad's language
        # with the other language's base forms (the English "plant" is no German "planen").
        hit = extractor.esco.lookup(form, extractor.language, preferred_only=True) if form else None
        if hit is not None:
            return hit.id
    return ""


def _language_word(term: str) -> bool:
    """"Deutschkenntnisse", "Englisch", "B1-Niveau", "C1": languages and levels are read apart."""
    folded = fold(term).replace("-", " ")
    if folded in {"native level", "near native", "fluency", "native", "company language", "konzernsprache"}:
        return True
    if re.fullmatch(r"(?:[abc][12])(?: ?niveau| level)?", folded):
        return True
    return any(folded == name or (folded.startswith(name) and folded.endswith(("kenntnisse", "kenntnis", "sprachig")))
               for name in LANGUAGE_NAMES)


def _title_only(term: str, glossary: Glossary) -> bool:
    words = [fold(word) for word in re.findall(r"[\wÄÖÜäöüß+#./&-]+", term)]
    return bool(words) and all(word in glossary.titles or word in {"senior", "junior", "data", "business", "it"}
                               for word in words) and any(word in glossary.titles for word in words)


def _common_word(word: str) -> bool:
    if _known(word) or _known(word.capitalize()) or split_head(word)[0]:
        return True
    try:
        import simplemma
        return simplemma.is_known(word.casefold(), lang="en")
    except Exception:  # noqa: BLE001
        return False


def _known(word: str) -> bool:
    try:
        import simplemma
        return simplemma.is_known(word, lang="de")
    except Exception:  # noqa: BLE001
        return False


def split_head(word: str, force: bool = False) -> tuple[str, str]:
    """(modifier, head) of a German compound: "Kostenträgerrechnung" -> ("Kostenträger", "rechnung"); the head is the
    longest known noun at the end whose modifier is a known word too (a linking s or n removed). ("", word) when the
    word does not split."""
    best = ("", word)
    if _known(word) and len(word) < 12 and not force:
        return best     # a known word stays whole, except where an ellipsis needs its head ("Vertriebs- und Kundendaten")
    for cut in range(3, len(word) - 3):
        modifier, head = word[:cut], word[cut:]
        if not _known(head.capitalize()):
            continue
        # A modifier may lack its final "e" ("Filialebene": "Filial(e)" + "ebene", not "Filiale" + "bene").
        stems = [modifier, modifier + "e"] + [modifier[:-len(link)] for link in ("s", "es", "n", "en", "e")
                                             if modifier.endswith(link)]
        if any(len(stem) >= 3 and (_known(stem) or _known(stem.capitalize())) for stem in stems):
            return modifier, head        # the first cut from the left gives the longest head
    return best


ELLIPSIS_HEADS_EN = r"(?:closing|close|design|testing|tests|analysis|management|planning|reporting|accounting|review|Belt)"


def _expand_english(text: str) -> str:
    """"Month-end and year-end closing" -> "month-end closing and year-end closing"; "Yellow or Green Belt" ->
    "Yellow Belt or Green Belt"; "welded and sheet metal design" -> "welded design and sheet metal design"."""
    return re.sub(rf"\b((?:[\w-]+-end|\w+ed|\w+al|[A-Z]\w+|unit|integration|performance|salary)) (and|or) "
                  rf"([\w-]+(?: [\w-]+)?) ({ELLIPSIS_HEADS_EN})\b",
                  lambda match: f"{match.group(1)} {match.group(4)} {match.group(2)} {match.group(3)} {match.group(4)}",
                  text)


def _expand(text: str) -> str:
    """German ellipses written out: "Vertriebs- und Kundendaten" -> "Vertriebsdaten und Kundendaten",
    "Monats-, Quartals- und Jahresabschlüsse" -> all three, "Lieferantenauswahl und -bewertung" ->
    "Lieferantenauswahl und Lieferantenbewertung"."""
    def forward(match: re.Match) -> str:
        firsts = re.findall(r"([A-ZÄÖÜ][\wäöüß]*)-", match.group(1))
        joiner, last = match.group(2), match.group(3)
        if any(fold(word) in LANGUAGE_NAMES or fold(word).rstrip("s") in LANGUAGE_NAMES for word in firsts):
            return match.group(0)
        modifier, head = split_head(last, force=True)
        if not modifier:
            return match.group(0)
        written = [f"{first}{head}" for first in firsts]
        return ", ".join(written[:-1]) + (" und " if len(written) > 1 else "") + written[-1] + f" {joiner} {last}" \
            if len(written) > 1 else f"{written[0]} {joiner} {last}"

    value = re.sub(r"((?:[A-ZÄÖÜ][\wäöüß]*-,?\s+)+)(und|oder|sowie|bis)\s+([A-ZÄÖÜ][\wäöüß]{3,})", forward, text)

    def backward(match: re.Match) -> str:
        first, joiner, tail = match.group(1), match.group(2), match.group(3)
        modifier, _ = split_head(first)
        if not modifier:
            return match.group(0)
        return f"{first} {joiner} {modifier}{tail}"

    value = re.sub(r"([A-ZÄÖÜ][\wäöüß]{5,})\s+(und|oder|sowie)\s+-([a-zäöüß]{3,})", backward, value)
    return _expand_english(value)


def leaves(word: str) -> list[str]:
    """The known words a German compound is made of, every piece four letters or more:
    "Vertriebsdatenanalyse" -> ["Vertrieb", "Daten", "Analyse"]."""
    for cut in range(4, len(word) - 3):
        modifier, head = word[:cut], word[cut:]
        if len(head) < 4 or not _known(head.capitalize()):
            continue
        stems = [modifier] + [modifier[:-len(link)] for link in ("s", "es", "n", "en", "e") if modifier.endswith(link)]
        stem = next((value for value in stems if len(value) >= 4 and (_known(value) or _known(value.capitalize()))), "")
        if stem:
            return [*leaves(stem), *leaves(head.capitalize())]
    return [word]


def _parts(term: str, language: str) -> list[str]:
    """Keys of a compound's parts, for matching ("Vertriebsdatenanalyse" -> "vertrieb", "daten", "analyse")."""
    words = [word for word in re.findall(r"[\wÄÖÜäöüß]+", term) if len(word) > 3]
    if len(words) != 1 or language != "de":
        return []
    parts = leaves(words[0])
    return [key(part, "de") for part in parts] if len(parts) >= 2 else []


BASE_PARTS = ("Daten", "Analyse", "Vertrieb", "Kunden", "Bericht", "Prozess", "Projekt", "Qualität", "Steuerung",
              "Planung", "Management", "System", "Modell", "Prognose", "Kosten", "Lieferant", "Material", "Stamm")


# ------------------------------------------------------------------------------------------------- languages, degree, years

LANGUAGE_NAMES = {
    "deutsch": ("de", "Deutsch"), "german": ("de", "Deutsch"), "englisch": ("en", "Englisch"),
    "english": ("en", "Englisch"), "französisch": ("fr", "Französisch"), "french": ("fr", "Französisch"),
    "spanisch": ("es", "Spanisch"), "spanish": ("es", "Spanisch"), "italienisch": ("it", "Italienisch"),
    "italian": ("it", "Italienisch"), "polnisch": ("pl", "Polnisch"), "polish": ("pl", "Polnisch"),
    "russisch": ("ru", "Russisch"), "russian": ("ru", "Russisch"), "arabisch": ("ar", "Arabisch"),
    "arabic": ("ar", "Arabisch"), "chinesisch": ("zh", "Chinesisch"), "chinese": ("zh", "Chinesisch"),
    "türkisch": ("tr", "Türkisch"), "turkish": ("tr", "Türkisch"), "niederländisch": ("nl", "Niederländisch"),
    "dutch": ("nl", "Niederländisch"), "portugiesisch": ("pt", "Portugiesisch"), "portuguese": ("pt", "Portugiesisch"),
}
LEVELS = (  # most demanding first; folded words next to a language name
    (r"muttersprach\w*|native(?:-level)?|near-native|erstsprache", "Muttersprache"),
    (r"verhandlungssicher\w*|business fluent|fliessend\w*|fluent|fluency|excellent|sehr gut\w*|very good|"
     r"in wort und schrift|professional level|\bc1\b|\bc2\b", "C1"),
    (r"\bb2\b|\bgut\w*|\bgood\b|\bsolid\b", "B2"),
    (r"\bb1\b", "B1"),
    (r"grundkenntnis\w*|\bbasic\b|\ba2\b|\ba1\b", "A2"),
)
_LEVEL = re.compile(r"\b([ABC][12])\b")
# What may follow a language name when it is the language asked for ("German drug law" is no requirement).
_AFTER_LANGUAGE = frozenset("""and or und oder sowie skills skill language languages is are at level required a would as on
in wort mindestens auf kenntnisse ist sind wäre sein would is we our c1 c2 b1 b2 a1 a2 fluent fließend
verhandlungssicher speaking spoken written also reicht genügt ausreichend enough sufficient als""".split())


def _language_mentions(part: str) -> list[tuple[str, str]]:
    names = []
    for match in re.finditer(r"[A-Za-zÄÖÜäöüß-]+", part):
        word = match.group(0).casefold()
        rest = part[match.end():].lstrip()
        following = fold(re.match(r"[\wÄÖÜäöüß]*", rest).group(0)) if rest else ""
        for name, value in LANGUAGE_NAMES.items():
            if word.endswith(("kenntnisse", "kenntnis", "sprachig")) and word.startswith(name):
                names.append(value)
            elif word == name and (not following or following in _AFTER_LANGUAGE or rest[:1] in ",;.()-–"):
                names.append(value)
    return names


def _languages(clauses: Sequence[Clause], sections: dict, mode: str, language: str) -> list[dict[str, str]]:
    found: dict[str, dict[str, Any]] = {}
    refused: set[str] = set()
    seen_items: set[str] = set()
    for clause in clauses:
        if clause.priority not in {"must", "nice", "not"} or clause.item in seen_items:
            continue
        item = ungender(clause.item)
        seen_items.add(clause.item)
        carried = ""
        for part in re.split(r";|,|\s+[–—]\s+|\.\s+|\b(?:und|and|oder|or|sowie|aber|but|while)\b", item):
            folded = fold(part)
            names = _language_mentions(part)
            hit = _LEVEL.search(part)
            level = hit.group(1).upper() if hit else ""
            if not level:
                for pattern, value in LEVELS:
                    if re.search(pattern, folded):
                        level = value
                        break
            if not names:
                carried = level if part.rstrip().endswith("-") or (level and not re.search(r"[a-z]{4,}", folded.replace(
                    "fluent", "").replace("native", "").replace("business", "").replace("near-", ""))) else ""
                continue
            negated = bool(NEGATION.search(folded)) and not NICE_CUE.search(folded)
            nice = bool(NICE_CUE.search(folded)) or clause.section == "nice" or (
                not level and bool(NICE_CUE.search(fold(item))) and not MUST_CUE.search(folded))
            # "Fluent German and English", "Deutsch- und Englischkenntnisse": a bare name takes the level before it.
            first_word = re.match(r"\s*([A-Za-zÄÖÜäöüß]+)", part)
            bare = not level and not nice and (len(re.findall(r"[A-Za-zÄÖÜäöüß]{3,}", part)) <= 2 or (
                first_word is not None and first_word.group(1).casefold() in LANGUAGE_NAMES))
            level = level or (carried if bare or part.rstrip().endswith("-") else "")
            carried = level
            for code, name in names:
                if negated:
                    refused.add(code)
                    found.pop(code, None)
                    continue
                if code in refused:
                    continue
                entry = found.setdefault(code, {"code": code, "name": name, "level": "", "priority": "must"})
                if nice and not (entry["level"] and entry["priority"] == "must" and entry.get("seen")):
                    entry["priority"] = "nice"
                if not nice:
                    entry["priority"] = "must"
                if level and not entry["level"]:
                    entry["level"] = level
                entry["seen"] = True
                entry["knockout"] = bool(MUST_CUE.search(folded)) and not negated and not nice
    out = []
    for code, entry in found.items():
        entry.pop("seen", None)
        if entry["priority"] == "nice":
            entry["level"] = entry["level"] if entry["level"] else ""
        out.append(entry)
    return out


DEGREE_LEVELS = (
    ("enrolled", r"eingeschrieben\w*|immatrikuliert\w*|enrolled|student:?in\b|studierende\w*"),
    ("doctorate", r"\bphd\b|ph\.d|promotion\b|doktor\w*|doctorate"),
    ("master", r"master\w*|\bm\.?\s?sc\b|diplom\b(?!,)"),
    ("bachelor", r"bachelor\w*|\bb\.?\s?sc\b|studium\w*|hochschulabschluss|hochschulstudium|universitätsstudium|"
                 r"\bdegree\b|bauingenieurstudium|informatikstudium"),
    ("vocational", r"ausbildung\w*|apprenticeship|training as|berufsausbildung|gesell\w*"),
)
DEGREE_WORD = re.compile(r"studium|studien|abschluss|degree|bachelor|master|phd|promotion|ausbildung|apprenticeship|"
                         r"eingeschrieben|enrolled|training as|immatrikul|hochschul|diplom", re.IGNORECASE)


def _degree_item(item: str) -> bool:
    return bool(DEGREE_WORD.search(fold(item)))


def _degree(clauses: Sequence[Clause], language: str) -> dict[str, Any]:
    for clause in clauses:
        if clause.priority not in {"must", "nice", "body"} or not _degree_item(clause.item):
            continue
        folded = fold(clause.item)
        if NEGATION.search(folded):
            return {"level": "", "text": clause.item[:200], "required": False}
        best, position = "", len(folded) + 1
        for name, pattern in DEGREE_LEVELS:
            match = re.search(pattern, folded)
            if match and match.start() < position:
                best, position = name, match.start()
        if best:
            return {"level": best, "text": clause.item[:200], "required": clause.priority == "must"}
    return {}


WORD_NUMBERS = {"ein": 1, "einem": 1, "one": 1, "zwei": 2, "two": 2, "drei": 3, "three": 3, "vier": 4, "four": 4,
                "fünf": 5, "five": 5, "sechs": 6, "six": 6}
_YEARS = re.compile(r"(?:(?:mindestens|min\.?|mehr als|über|at least|over)\s+)?(\d{1,2}|ein|zwei|drei|vier|fünf|sechs|"
                    r"one|two|three|four|five|six)\s*(?:\+|\s*[–-]\s*\d{1,2})?\s*(?:\(\d\+\)\s*)?"
                    r"(?:jahre?n?|jährige\w*|years?)\b", re.IGNORECASE)


def _years(clauses: Sequence[Clause]) -> int | None:
    for clause in clauses:
        if clause.priority not in {"must", "nice"}:
            continue
        text = clause.item
        folded = fold(text)
        if not re.search(r"erfahrung|experience|berufs|praxis|as an?|als |\d\+? *years? (?:of|in|as)\b|"
                         r"jahre? (?:im|in|als)\b", folded):
            continue
        match = _YEARS.search(text)
        if match:
            raw = match.group(1).casefold()
            return int(raw) if raw.isdigit() else WORD_NUMBERS.get(raw)
        match = re.search(r"several years \((\d)\+\)", text, re.IGNORECASE)
        if match:
            return int(match.group(1))
        if re.search(r"mehrjährig\w*|several years", text, re.IGNORECASE):
            return 3
        if re.search(r"langjährig\w*", text, re.IGNORECASE):
            return 5
    return None
