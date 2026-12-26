"""The sections of a job ad: tasks, must-haves, nice-to-haves, the offer, and text about the company."""
from __future__ import annotations

import re
from typing import Any, Iterable, Sequence

from .germantext import fold, tokens

TOOLS = (
    "python", "r", "sql", "sas", "spss", "ibm spss", "stata", "matlab", "scala", "java", "javascript", "typescript",
    "c++", "c#", "php", "rust", "kotlin", "vba", "dax", "excel", "microsoft excel", "ms excel", "powerpoint",
    "microsoft word", "ms word", "word", "outlook", "access", "microsoft teams", "ms teams", "sharepoint", "visio",
    "power bi", "powerbi", "power query", "power automate", "power apps", "tableau", "qlik", "qlikview",
    "qlik sense", "looker", "looker studio", "google data studio", "metabase", "superset", "grafana", "kibana",
    "sap", "sap hana", "sap bw", "sap s/4hana", "s/4hana", "sap erp", "sap ariba", "sap analytics cloud", "oracle",
    "mysql", "postgresql", "postgres", "sql server", "microsoft sql server", "sqlite", "mongodb", "cassandra",
    "redis", "snowflake", "databricks", "bigquery", "redshift", "synapse", "azure", "microsoft azure", "aws",
    "amazon web services", "gcp", "google cloud", "spark", "pyspark", "hadoop", "hive", "kafka", "airflow", "dbt",
    "docker", "kubernetes", "terraform", "git", "github", "gitlab", "bitbucket", "jenkins", "jira", "confluence",
    "trello", "asana", "notion", "salesforce", "hubspot", "google analytics", "ga4", "adobe analytics", "matomo",
    "qualtrics", "soscisurvey", "nvivo", "maxqda", "pandas", "numpy", "scipy", "scikit-learn", "sklearn",
    "tensorflow", "pytorch", "keras", "xgboost", "lightgbm", "statsmodels", "matplotlib", "seaborn", "plotly",
    "ggplot2", "tidyverse", "dplyr", "shiny", "streamlit", "flask", "django", "fastapi", "selenium",
    "beautifulsoup", "scrapy", "jupyter", "anaconda", "rstudio", "r studio", "vs code", "linux", "bash",
    "powershell", "uipath", "alteryx", "knime", "rapidminer", "datarobot", "celonis", "signavio", "aris", "camunda",
    "workday", "successfactors", "datev", "lexware", "navision", "dynamics 365", "microsoft dynamics", "odoo",
    "shopify", "wordpress", "figma", "photoshop", "adobe photoshop", "illustrator", "indesign", "latex", "eviews",
    "gurobi", "cplex", "pyomo", "simpy", "anylogic", "minitab", "jmp", "palantir", "langchain", "hugging face",
    "spacy", "nltk", "gensim", "opencv", "d3.js", "react", "angular", "vue", "node.js", "informatica", "talend",
    "ssis", "ssrs", "ssas", "cognos", "microstrategy", "anaplan", "jedox", "tm1", "chatgpt", "copilot", "sap fiori",
    "abap", "servicenow", "zendesk", "pipedrive", "monday.com", "miro", "lucidchart", "smartsheet", "ms project",
    "microsoft project", "primavera",
)
def _p(text: str) -> str:
    """A heading pattern written with umlauts matches "ü", "ue" and "u" (the 1:1 folding below)."""
    out = text
    for umlaut, plain in (("ä", "a"), ("ö", "o"), ("ü", "u")):
        out = out.replace(umlaut, f"(?:{plain}e|{plain})")
    return out.replace("ß", "(?:ss|s)")


HEADINGS: tuple[tuple[str, str], ...] = (
    ("nice", _p(r"kann[- ]?anforderungen|(?:das |was )?(?:ist |wäre |wären )?(?:wünschenswert(?: (?:sind|ist|wäre|wären))?|von vorteil|nice[- ]to[- ]haves?|pluspunkte|"
                r"bonuspunkte|idealerweise (?:bringst du|bringen sie|hast du|haben sie)(?: (?:noch )?mit)?|ein plus|"
                r"darüber freuen wir uns|was uns (?:noch |besonders )?freut|"
                r"(?:das |was )?(?:wäre|ist) (?:schön|toll|ein plus)|(?:preferred|desirable|bonus)(?: qualifications| skills| points)?|"
                r"darüber hinaus (?:wünschenswert|von vorteil)|optional)")),
    ("tasks", _p(r"(?:ihre|deine|eure|unsere|die|deine neuen|ihre neuen|ihre zukünftigen|deine zukünftigen)?\s*"
                 r"(?:haupt)?aufgaben(?:gebiet|bereich|bereiche|schwerpunkte|feld|felder|beschreibung)?|"
                 r"(?:ihr|dein) (?:aufgabengebiet|tätigkeitsfeld|tätigkeitsbereich|aufgabenbereich)|"
                 r"tätigkeit(?:en|sbereich|sfeld|sbeschreibung)?|(?:ihre|deine) tätigkeiten|"
                 r"(?:das|was) erwartet (?:dich|sie)(?: bei uns)?|was (?:dich|sie) (?:bei uns )?erwartet|"
                 r"was (?:du|sie) (?:bei uns )?(?:bewegst|bewegen|tust|tun|machst|machen|gestaltest|gestalten)|"
                 r"(?:dein|ihr|deine|ihre) (?:job|rolle|aufgabe|mission|beitrag|verantwortung|verantwortungsbereich)|"
                 r"(?:ihre |deine )?verantwortlichkeiten|stellenbeschreibung|(?:diese|das) (?:sind|werden) (?:deine|ihre) aufgaben|"
                 r"(?:das|dies) gehört zu (?:deinen|ihren) aufgaben|(?:ihre|deine) herausforderung(?:en)?|"
                 r"das (?:machst du|machen sie|wirst du (?:tun|machen|bewegen)|werden sie (?:tun|machen|bewegen))|"
                 r"hier (?:bringst du dich|bringen sie sich) ein|"
                 r"wofür (?:du|sie) (?:zuständig|verantwortlich) (?:bist|sind)|"
                 r"(?:your |key |main |the )?(?:tasks|responsibilities|duties)|what you(?:'ll| will) do|"
                 r"(?:the|your) role|your impact|about the (?:role|job|position)|what awaits you")),
    ("must", _p(r"muss[- ]?anforderungen|(?:ihr|dein|euer|unser wunsch|das) profil|profil|anforderungen|anforderungsprofil|"
                r"(?:ihre|deine) (?:qualifikation|qualifikationen|kenntnisse|skills|stärken|kompetenzen|erfahrungen?)|"
                r"qualifikation(?:en)?|voraussetzungen|was (?:du|sie|ihr) mitbring(?:st|en|t)(?: solltest| sollten| solltet)?|"
                r"(?:das|was) (?:bringst du|bringen sie) mit|(?:das|was) wir (?:erwarten|uns wünschen|von (?:dir|ihnen) erwarten)|"
                r"damit (?:überzeugst du|überzeugen sie)(?: uns)?|was (?:du|sie) (?:brauchst|benötigst|benötigen)|"
                r"(?:wen|wer|was) wir suchen|(?:dein|ihr) (?:skillset|background|hintergrund)|must[- ]haves?|"
                r"(?:das|was) (?:solltest du|sollten sie) mitbringen|(?:das|was) wünschen wir uns|unsere anforderungen|"
                r"damit (?:begeisterst du|begeistern sie|punktest du|punkten sie)(?: uns)?|"
                r"was (?:dich|sie) auszeichnet|(?:das|was) zeichnet (?:dich|sie) aus|(?:dein|ihr) können|"
                r"(?:your )?(?:profile|requirements|qualifications|skills)|what you(?:'ll)? (?:bring|need|have)|"
                r"who you are|(?:what )?we(?:'re| are)? looking for|(?:minimum|basic|required) qualifications")),
    ("offer", _p(r"(?:wir bieten(?: dir| ihnen)?|was wir (?:dir |ihnen )?bieten|unser angebot|(?:deine|ihre) vorteile|"
                 r"(?:unsere )?benefits|das bieten wir(?: dir| ihnen)?|darauf (?:kannst du dich|können sie sich) freuen|"
                 r"warum (?:wir|bei uns|du zu uns)|what we offer|we offer|perks|why (?:us|join us))")),
    ("about", _p(r"(?:über uns|wer wir sind|(?:das|unser) unternehmen|unternehmensprofil|about us|who we are|"
                 r"(?:dein|ihr|unser) (?:team|arbeitsumfeld)|das team)")),
    ("apply", _p(r"(?:kontakt|(?:deine|ihre) bewerbung|bewerbung|interesse|interessiert|haben wir (?:dein|ihr) interesse geweckt|"
                 r"so bewirbst du dich|bewerbungsprozess|ansprechpartner(?:in)?|how to apply|contact|application process|"
                 r"klingt gut|neugierig geworden)")),
)
_HEADING = [(name, re.compile(rf"^\s*(?:{pattern})\b\s*[?!]?\s*(?::|$)", re.IGNORECASE)) for name, pattern in HEADINGS]
_INLINE = re.compile("|".join(rf"(?:{pattern})\b" for _, pattern in HEADINGS), re.IGNORECASE)
_BULLET = re.compile(r"^\s*(?:[-*•·▪►▸‣✓✔○●◦–—+]|\d{1,2}[.)]|[a-z][)])\s+")
_MARKUP = re.compile(r"^\s*#{1,6}\s*|\*\*|__")
NICE_CUES = re.compile(_p(
    r"\b(?:wünschenswert|von vorteil|idealerweise|ideal wäre|wäre (?:schön|toll|wünschenswert|ein plus)|"
    r"(?:ist|sind|wäre|wären) ein plus|ein plus|gerne auch|gern gesehen|willkommen|optional|pluspunkt\w*|"
    r"nice to have|preferred|preferably|is a plus|are a plus|would be a plus|a plus|bonus|desirable|ideally)\b"),
    re.IGNORECASE)
FUNCTION_WORDS = frozenset("""
der die das den dem des ein eine einen einem einer eines kein keine keinen keinem keiner keines
ich du er sie es wir ihr mich dich sich uns euch mir dir ihm ihnen ihn man jemand etwas nichts
mein meine meinen meinem meiner meines dein deine deinen deinem deiner deines sein seine seinen seinem seiner seines
ihre ihren ihrem ihrer ihres unser unsere unseren unserem unserer unseres euer eure euren eurem eurer
dieser diese dieses diesen diesem jener jene jenes welche welcher welches welchen welchem jede jeder jedes jeden jedem
alle allen aller alles beide beiden einige einigen mehrere mehreren viele vielen vieler wenige wenigen
und oder sowie aber denn sondern doch bzw beziehungsweise sowohl als auch weder noch entweder ob dass damit
in im ins an am ans auf aus bei beim mit nach seit von vom vor zu zum zur ueber unter um durch fuer gegen ohne
neben zwischen hinter waehrend wegen trotz innerhalb ausserhalb gemaess laut per pro via ab bis samt
ist sind war waren sein bist seid wird werden wurde wurden worden hat haben hast habt hatte hatten kann koennen
konnte konnten muss muessen soll sollen sollte sollten will wollen moechte moechten darf duerfen mag magst
bringst bringen bringt mitbringst mitbringen hast suchst suchen sucht bieten bietest bietet freuen freust
nicht nur auch noch schon sehr mehr weniger viel gerne gern idealerweise insbesondere bereits zudem ausserdem
dabei dazu hierbei hierfuer wenn als wie so da dort hier heute jetzt immer stets oft etwa ca rund circa ggf evtl
usw etc z b zb u a ua bspw vgl inkl sowie
gut gute guten guter gutes sicher sichere sicheren sicherer sicheres erste ersten erster erstes neue neuen neuer
neues hohe hohen hoher hohes hoch grosse grossen grosser grosses gross selbst eigene eigenen eigener eigenes
mindestens maximal wichtig wichtige wichtigen besonders besondere
m w d mwd f x
""".split())
EXTRA_TOOLS = ("microsoft dynamics 365",)


def _fold1(text: str) -> str:
    """Lower case with ä->a, ö->o, ü->u, ß->s: one character for one, so positions stay the same."""
    out = []
    for char in text:
        lower = char.lower()
        lower = lower if len(lower) == 1 else char
        out.append({"ä": "a", "ö": "o", "ü": "u", "ß": "s"}.get(lower, lower))
    return "".join(out)


def _heading(line: str, *, flat: bool = False) -> tuple[str, str] | None:
    """(section, rest of the line) when the line starts with a heading. ``flat``: the line was cut at a heading of
    an ad on one line, so the content after it belongs to that heading."""
    probe = _MARKUP.sub("", _BULLET.sub("", line)).strip()
    folded = _fold1(probe)
    for name, pattern in _HEADING:
        match = pattern.match(folded) if not flat else re.compile(rf"^\s*(?:{dict(HEADINGS)[name]})\b", re.IGNORECASE).match(folded)
        if not match:
            continue
        rest = probe[match.end():].strip(" :-–")
        if flat:
            return name, rest
        # A heading is short, or it ends with a colon and the content follows on the same line.
        if not rest and len(probe.split()) <= 9:
            return name, ""
        if folded[: match.end()].rstrip().endswith(":") or (match.end() < len(folded) and ":" in folded[: match.end() + 1]):
            return name, rest
        if len(probe.split()) <= 6 and not rest.endswith((".", "!")):
            return name, rest
    return None


STARTERS = frozenset("""
erfahrung erfahrungen kenntnisse kenntnis sehr gute guter gutes erste ersten erster abgeschlossenes abgeschlossene
abgeschlossener studium ausbildung sicherer sichere sicheres analytisches analytische analytischer strukturierte
strukturiertes strukturierter eine ein idealerweise fliessende fliessendes fliessender mindestens mehrjaehrige
mehrjaehriger mehrjaehriges fundierte fundiertes fundierter hohe hohes hoher ausgepraegte ausgepraegtes ausgepraegter
selbststaendige selbststaendiges eigenverantwortliche eigenverantwortliches freude spass interesse begeisterung
teamfaehigkeit kommunikationsstaerke kommunikationsfaehigkeit deutschkenntnisse englischkenntnisse
verhandlungssichere sorgfaeltige master bachelor hochschulabschluss aufbereitung aufbau analyse analysen erstellung
definition sicherstellung pflege betreuung mitarbeit unterstuetzung entwicklung durchfuehrung koordination planung
steuerung optimierung dokumentation konzeption begleitung weiterentwicklung praesentation evaluation
automatisierung ansprechpartner ansprechpartnerin umsetzung beratung schulung du
experience degree good strong fluent knowledge build prepare work document nice
""".split())
HEADING_MARK = "\x01"
HEADING_WORDS = {"wunschenswert", "wuenschenswert", "pluspunkte", "bonuspunkte", "benefits", "stellenbeschreibung",
                 "verantwortlichkeiten", "anforderungsprofil", "muss-anforderungen", "kann-anforderungen", "nice to have",
                 "nice-to-have", "responsibilities", "requirements", "qualifications"}
_FLAT_BULLET = re.compile(r"\s(?:[-*•·▪►▸‣✓✔○●◦]|\d{1,2}\.)\s+(?=[A-ZÄÖÜ0-9])")


def _flat_breaks(text: str) -> str:
    """Line breaks for an ad on one line: before headings written as headings (capital letter, content after them)
    and before inline bullets."""
    folded = _fold1(text)
    cuts = {0}
    headings: set[int] = set()
    for match in _INLINE.finditer(folded):
        # A pattern may begin with optional words and spaces: the heading starts at its first letter.
        start, end = match.start() + len(match.group(0)) - len(match.group(0).lstrip()), match.end()
        if start and folded[start - 1] not in " \t":
            continue
        if not text[start:start + 1].isupper() or (end < len(folded) and folded[end].isalnum()):
            continue
        colon = text[end:end + 2].strip().startswith(":")
        after = text[end:end + 4].lstrip(" :-–*•")
        if not (after[:1].isupper() or after[:1].isdigit() or colon):
            continue
        # A heading of one word is also a common noun ("eine vergleichbare Qualifikation"): only after a full stop,
        # at the start or before a colon, unless the word is a heading word only ("Wünschenswert", "Benefits").
        word = folded[start:end].strip()
        if len(word.split()) == 1 and word not in HEADING_WORDS and not colon and start \
                and not re.search(r"[.!?:)]\s*$", text[:start]):
            continue
        cuts.add(start)
        headings.add(start)
    for match in _FLAT_BULLET.finditer(text):
        cuts.add(match.start() + 1)
    bounds = sorted(cuts) + [len(text)]
    # A line cut at a heading starts with HEADING_MARK, so only those lines are read as headings with content.
    return "\n".join((HEADING_MARK if start in headings else "") + text[start:end].strip()
                     for start, end in zip(bounds, bounds[1:]) if text[start:end].strip())


def _starter_split(line: str) -> list[str]:
    """A long line of a task or requirement section without punctuation, cut where a new entry starts."""
    toks = tokens(line)
    if len(toks) < 14 or re.search(r"[.;]\s+[A-ZÄÖÜ]", line):
        return [line]
    cuts = [0]
    folded = [token.folded for token in toks]
    inside: set[int] = set()  # never cut inside a tool's name ("Power BI")
    for parts, _ in _catalogue(()):
        if len(parts) < 2:
            break
        for start in range(len(toks) - len(parts) + 1):
            if tuple(folded[start:start + len(parts)]) == parts:
                inside.update(range(start + 1, start + len(parts)))
    for index in range(3, len(toks)):
        token, previous = toks[index], toks[index - 1]
        if index in inside:
            continue
        # "... Erfahrung mit Tableau Python ist ein Plus": the subject of a nice-to-have clause starts an entry.
        following = [value.folded for value in toks[index + 1:index + 5]]
        subject = token.text[:1].isupper() and any(word in {"ist", "sind", "waere", "waeren"} for word in following[:3]) \
            and NICE_CUES.search(_fold1(line[token.start:token.start + 80]))
        if subject and previous.folded not in FUNCTION_WORDS and "-" not in line[previous.end:token.start]:
            cuts.append(token.start)
            continue
        if not token.text[:1].isupper() or token.folded not in STARTERS:
            continue
        gap = line[previous.end:token.start]
        if "-" in gap or previous.folded in FUNCTION_WORDS or index - next(
                position for position, value in enumerate(toks) if value.start >= cuts[-1]) < 3:
            continue
        cuts.append(token.start)
    if len(cuts) == 1:
        return [line]
    bounds = cuts + [len(line)]
    return [line[start:end].strip(" ,") for start, end in zip(bounds, bounds[1:]) if line[start:end].strip(" ,")]


_CATALOGUES: dict[tuple[str, ...], list[tuple[tuple[str, ...], str]]] = {}


def _catalogue(extra: Iterable[str]) -> list[tuple[tuple[str, ...], str]]:
    """Tool names as folded token tuples, longest first (cached per set of extra names)."""
    key = tuple(sorted({fold(name) for name in extra if str(name).strip()}))
    if key not in _CATALOGUES:
        _CATALOGUES[key] = _build_catalogue(key)
    return _CATALOGUES[key]


def _build_catalogue(extra: Iterable[str]) -> list[tuple[tuple[str, ...], str]]:
    names = {fold(name) for name in (*TOOLS, *EXTRA_TOOLS)} | {fold(name) for name in extra if str(name).strip()}
    seen: set[tuple[str, ...]] = set()
    entries = []
    for name in sorted(names):
        parts = tuple(token.folded for token in tokens(name))
        if parts and parts not in seen:
            seen.add(parts)
            entries.append((parts, name))
    entries.sort(key=lambda entry: (-len(entry[0]), entry[1]))
    return entries
