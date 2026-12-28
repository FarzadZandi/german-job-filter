"""The person's search profile (my_search.yaml) and everything built from it.

One file holds what a person decides: where they look, which kinds of jobs, how good their German is, and their CV
families. A CV family is one direction someone applies in with its own CV, for example "Data analysis" and
"Marketing". From that this module builds the scoring dictionary and the Jobsuche search addresses.
"""
from __future__ import annotations

import copy
import json
import re
from dataclasses import asdict, dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Any, Iterable, Mapping
from urllib.parse import quote, urlsplit

import yaml

from .adapters.careerpage import career_source, is_job_board
from .scoring import MAX_FAMILIES, leadership_compound, normalize

PROFILE_NAME = "my_search.yaml"
SEARCH = "https://www.arbeitsagentur.de/jobsuche/suche"
RADII = (0, 10, 15, 20, 25, 50, 100, 200)  # the radii the Jobsuche offers
GERMAN_LEVELS = ("A1", "A2", "B1", "B2", "C1", "C2", "native")
LEVELS = ("entry", "professional", "senior", "lead")
UNCERTAIN = ("review", "drop")
MAX_PLACES = 5
MAX_TITLES = 12
MAX_PAGES = 30


@dataclass(frozen=True)
class JobFormat:
    """How one kind of job shows up in ads and in the Jobsuche.

    Each search is (angebotsart, arbeitszeit, extra search word). Angebotsart 1 is work, 4 is Ausbildung and 34 is
    "Praktikum/Trainee/Werkstudent". Some employers post these jobs as ordinary work, so that is searched as well.
    """
    searches: tuple[tuple[str, str, str], ...]
    structured: tuple[str, ...] = ()
    title: tuple[str, ...] = ()
    body: tuple[str, ...] = ()
    pattern: str = ""
    refused: tuple[str, ...] = ()  # title words that drop an ad when the person does not want this kind


FORMATS: dict[str, JobFormat] = {
    "vollzeit": JobFormat((("1", "vz", ""),), structured=("vollzeit", "full time", "full-time")),
    "teilzeit": JobFormat((("1", "tz", ""),), structured=("teilzeit", "part time", "part-time")),
    "werkstudent": JobFormat(
        (("34", "", ""), ("1", "tz", "Werkstudent")), ("werkstudent", "working student"),
        ("werkstudent", "werkstudierende", "working student", "working-student", "student employee"),
        ("als werkstudent", "werkstudententaetigkeit", "werkstudentenstelle", "working student position"),
        r"werkstudent(?:in)?|werkstudierende[rs]?|working[- ]student|student employee",
        ("werkstudent", "werkstudierende", "working student", "working-student", "student employee")),
    "praktikum": JobFormat(
        (("34", "", ""),), ("praktikum", "internship"),
        ("praktikum", "praktikant", "praktikumsstelle", "praktikumsplatz", "internship"),
        ("im rahmen eines praktikums", "praktikumsstelle", "praktikumsplatz", "internship position"),
        r"praktikant(?:in)?|praktikum|internship|intern", ("praktikum", "praktikant", "internship")),
    "trainee": JobFormat(
        (("34", "", ""), ("1", "", "Trainee")), ("trainee", "graduate program", "graduate programme"),
        ("trainee", "graduate program", "graduate programme", "graduate scheme", "berufseinsteiger", "volontariat",
         "volontaer"),
        ("trainee program", "traineeprogramm", "graduate program", "graduate scheme"),
        r"trainee|graduate (?:program|programme|scheme)|berufseinsteiger|volontariat|volontaer(?:in)?",
        ("trainee", "volontariat", "volontaer")),
    "hilfskraft": JobFormat(
        (("34", "", ""), ("1", "tz", "Hilfskraft")), (),
        ("studentische hilfskraft", "wissenschaftliche hilfskraft", "studentische hilfskraefte", "stud. hilfskraft",
         "wiss. hilfskraft", "student assistant", "student research assistant", "hiwi"), (),
        r"(?:studentische[nr]?|wissenschaftliche[nr]?|stud\.|wiss\.) ?hilfskr(?:aft|aefte|aeften)|"
        r"student (?:research )?assistant|hiwi",
        ("studentische hilfskraft", "wissenschaftliche hilfskraft", "student assistant", "hiwi")),
    "ausbildung": JobFormat(
        (("4", "", ""),), ("ausbildung", "duales studium"),
        ("ausbildung", "auszubildende", "azubi", "duales studium", "dualer student", "duale studentin"), (),
        r"ausbildung|auszubildende[rn]?|azubi|duales studium",
        ("ausbildung zu", "ausbildung als", "ausbildungsplatz", "auszubildende", "azubi", "duales studium",
         "dualer student", "duale studentin")),
    "abschlussarbeit": JobFormat(
        (("34", "", ""),), (), ("bachelorarbeit", "masterarbeit", "abschlussarbeit", "thesis"), (),
        r"bachelorarbeit|masterarbeit|abschlussarbeit|thesis"),
}
NEVER = ("minijob", "aushilfe", "freiberuflich")

# Common other names for a job title in German ads: searched and matched together with the person's own title.
VARIANTS: dict[str, tuple[str, ...]] = {
    "vertriebsinnendienst": ("Innendienst Vertrieb", "Inside Sales"),
    "kundenservice": ("Customer Service", "Kundenbetreuung"),
    "customer service": ("Kundenservice",),
    "kundenbetreuung": ("Kundenbetreuer", "Kundenservice"),
    "sales support": ("Vertriebsassistenz",),
    "vertriebsassistenz": ("Sales Support",),
    "account manager": ("Account Management",),
    "auftragsbearbeitung": ("Auftragsabwicklung",),
    "auftragsabwicklung": ("Auftragsbearbeitung",),
    "data analyst": ("Datenanalyst",),
    "datenanalyst": ("Data Analyst",),
    "business analyst": ("Business-Analyst",),
    "online marketing": ("Online-Marketing",),
    "online-marketing": ("Online Marketing",),
    "e-commerce": ("Ecommerce",),
    "softwareentwickler": ("Software Developer", "Software Engineer"),
    "software engineer": ("Softwareentwickler",),
    "projektmanager": ("Project Manager",),
    "project manager": ("Projektmanager",),
    "pflegefachkraft": ("Pflegefachfrau", "Pflegefachmann", "Krankenpfleger"),
    "krankenpfleger": ("Pflegefachkraft",),
}
_GENDER = re.compile(r"\s*\((?:m|w|d|f|x|div|gn|all)(?:\s*[/|,*]\s*(?:m|w|d|f|x|div|gn|i))*\)|\s+m/w/d\b|"
                     r"(?:\*|:|/-?|_|\()(?:in|innen)\)?(?![a-zäöüß])", re.IGNORECASE)
_FEMALE = re.compile(r"(er|or|ist|ent|ant|eut|eur|aer|log|at)in\b")


# Words of a job title that say nothing about the field.
_ANY_FIELD = frozenset("""manager managerin mitarbeiter mitarbeiterin sachbearbeiter specialist spezialist referent assistent
assistant assistenz analyst consultant berater koordinator coordinator junior senior leiter leitung lead head teamleiter
fachkraft experte expert officer associate trainee werkstudent praktikant praktikum und and fuer for der die das im in of
bereich team""".split())


class ProfileError(ValueError):
    """Something in the profile the person has to fix, in plain words."""


@dataclass
class Family:
    name: str
    titles: list[str] = field(default_factory=list)
    key_terms: list[str] = field(default_factory=list)
    supporting_terms: list[str] = field(default_factory=list)


@dataclass
class Place:
    town: str
    radius_km: int = 25


@dataclass
class Profile:
    contact_email: str = ""
    places: list[Place] = field(default_factory=list)
    remote: bool = False
    formats: list[str] = field(default_factory=lambda: ["vollzeit"])
    german_level: str = "native"
    level: str = "professional"
    hide_temp_agencies: bool = False
    uncertain: str = "review"
    no_travel: bool = False
    exclude_titles: list[str] = field(default_factory=list)
    skip_employers: list[str] = field(default_factory=list)
    career_pages: list[str] = field(default_factory=list)
    employer_portals: bool = False
    tasks: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    families: list[Family] = field(default_factory=list)

    # ------------------------------------------------------------------------------------------ reading and saving
    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "Profile":
        if not isinstance(raw, Mapping):
            raise ProfileError("The search profile must be a list of settings, not a single value.")
        unknown = set(raw) - set(cls.__dataclass_fields__)
        if unknown:
            raise ProfileError(f"Unknown settings in the search profile: {', '.join(sorted(map(str, unknown)))}")
        data = dict(raw)
        data["places"] = [Place(_text(item.get("town")), _whole(item.get("radius_km", 25), "radius_km"))
                          for item in _maps(raw.get("places"), "places")]
        data["families"] = [Family(_text(item.get("name")), _list(item.get("titles")), _list(item.get("key_terms")),
                                   _list(item.get("supporting_terms")))
                            for item in _maps(raw.get("families"), "families")]
        for key in ("exclude_titles", "skip_employers", "tasks", "tools"):
            data[key] = _list(raw.get(key))
        pages = raw.get("career_pages")
        data["career_pages"] = _list(pages.split() if isinstance(pages, str) else pages)
        data["formats"] = [item.lower() for item in _list(raw.get("formats", ["vollzeit"]))]
        for key, default in (("contact_email", ""), ("german_level", "native"), ("level", "professional"),
                             ("uncertain", "review")):
            data[key] = _text(raw.get(key)) or default
        for key in ("remote", "hide_temp_agencies", "no_travel", "employer_portals"):
            data[key] = _yes(raw.get(key, False), key)
        german = data["german_level"]
        data["german_level"] = german.upper() if german.lower() != "native" else "native"
        profile = cls(**data)
        profile.validate()
        return profile

    @classmethod
    def load(cls, path: str | Path) -> "Profile":
        try:
            raw = yaml.safe_load(Path(path).read_text(encoding="utf-8-sig"))
        except yaml.YAMLError as error:
            raise ProfileError(f"{Path(path).name} is not valid YAML: {error}") from error
        return cls.from_dict(raw or {})

    @classmethod
    def from_answer(cls, text: str) -> "Profile":
        """The profile in an assistant's answer: its YAML block, with or without the text around it."""
        blocks = re.findall(r"```(?:ya?ml)?[ \t]*\r?\n(.*?)```", text, flags=re.S | re.I)
        source = next((block for block in reversed(blocks) if "families:" in block), "")
        if not source:
            start = re.search(r"(?m)^(?:places|contact_email|remote|formats|families):", text)
            source = text[start.start():] if start else ""
        if "families:" not in source:
            raise ProfileError('No CV families found in this text. Copy the whole block that starts with "places:".')
        try:
            raw = yaml.safe_load(source.replace("\u00a0", " "))
        except yaml.YAMLError as error:
            raise ProfileError("This text is incomplete or was changed while copying. Copy the whole block again.") from error
        return cls.from_dict(raw)

    @classmethod
    def from_cv(cls, found: Mapping[str, list[str]], wishes: Iterable[str] = ()) -> "Profile":
        """One family for one CV: the wished job names and the titles, skills and tools found in the CV."""
        titles = _unique_text([*_job_names(wishes), *found.get("titles", [])])[:8]
        if not titles:
            raise ProfileError("No job title was recognised in this CV. Write the job names you want above, then try again.")
        profile = cls(places=[], tools=list(found.get("tools", [])),
                      families=[Family(titles[0], titles, list(found.get("terms", []))[:20])])
        profile.validate()
        return profile

    def add_job_names(self, names: Iterable[str], family: str = "") -> dict[str, str]:
        """Put new job names into a family: the named one, the only one, or the one that fits best.

        Returns the family of each new name, "" where none fits. A name the profile already has is left out.
        """
        placed: dict[str, str] = {}
        known = {clean_title(title) for item in self.families for title in item.titles}
        for name in _job_names(names):
            if clean_title(name) in known:
                continue
            known.add(clean_title(name))
            if family:
                target = next((item for item in self.families if item.name.casefold() == family.casefold()), None)
                if target is None:
                    target = Family(family)
                    self.families.append(target)
            else:
                target = self.families[0] if len(self.families) == 1 else self._closest(name)
            if target:
                target.titles.append(name)
            placed[name] = target.name if target else ""
        self.validate()
        return placed

    def _closest(self, name: str) -> Family | None:
        """The family that shares the most telling words with a job name, or None when none or several do."""
        words = [word for word in clean_title(name).split() if len(word) >= 3 and word not in _ANY_FIELD]
        scores = []
        for family in self.families:
            score = 0
            for weight, terms in ((3, [family.name, *family.titles]), (2, family.key_terms), (1, family.supporting_terms)):
                own = " ".join(clean_title(term) for term in terms).split()
                score += weight * sum(any(_same_field(word, other) for other in own) for word in words)
            scores.append(score)
        best = max(scores, default=0)
        return self.families[scores.index(best)] if best and scores.count(best) == 1 else None

    def save(self, path: str | Path) -> None:
        self.validate()
        target = Path(path)
        temporary = target.with_name(f".{target.name}.tmp")
        temporary.write_text("# Your job search. Edit it here, or run: jobfilter setup\n"
                             + yaml.safe_dump(asdict(self), allow_unicode=True, sort_keys=False, width=110),
                             encoding="utf-8")
        temporary.replace(target)

    def validate(self) -> None:
        if not self.families:
            raise ProfileError("Add at least one CV family.")
        if len(self.families) > MAX_FAMILIES:
            raise ProfileError(f"At most {MAX_FAMILIES} CV families are possible.")
        names = set()
        for index, family in enumerate(self.families, 1):
            if not family.name:
                raise ProfileError(f"CV family {index} needs a name.")
            if family.name.casefold() in names:
                raise ProfileError(f'Two CV families are called "{family.name}".')
            names.add(family.name.casefold())
            if not [title for title in family.titles if clean_title(title)]:
                raise ProfileError(f'The CV family "{family.name}" needs at least one job title.')
            if len(family.titles) > MAX_TITLES:
                raise ProfileError(f'"{family.name}" has more than {MAX_TITLES} job titles. Split it or keep the best ones.')
        if not self.formats:
            raise ProfileError("Choose at least one kind of job.")
        wrong = [item for item in self.formats if item not in FORMATS]
        if wrong:
            raise ProfileError(f"Unknown kind of job: {', '.join(wrong)}. Possible: {', '.join(FORMATS)}")
        if self.german_level not in GERMAN_LEVELS:
            raise ProfileError(f"german_level must be one of {', '.join(GERMAN_LEVELS)}")
        if self.level not in LEVELS:
            raise ProfileError(f"level must be one of {', '.join(LEVELS)}")
        if self.uncertain not in UNCERTAIN:
            raise ProfileError("uncertain must be review or drop")
        if len(self.career_pages) > MAX_PAGES:
            raise ProfileError(f"At most {MAX_PAGES} career pages are possible.")
        for page in self.career_pages:
            if urlsplit(page).scheme not in {"http", "https"} or not urlsplit(page).hostname:
                raise ProfileError(f"A career page needs its full address, starting with https://. This is not one: {page[:80]}")
            if is_job_board(page):
                raise ProfileError(f"{urlsplit(page).hostname} does not allow programs to read its lists. Add single jobs from it "
                                   "as links instead.")
        if len(self.places) > MAX_PLACES:
            raise ProfileError(f"At most {MAX_PLACES} places are possible.")
        for place in self.places:
            if not place.town:
                raise ProfileError("A place needs the name of a town.")
            if place.radius_km not in RADII:
                raise ProfileError(f"The distance must be one of {', '.join(map(str, RADII))} km.")

    # ----------------------------------------------------------------------------------------------- what it gives
    def codes(self) -> list[tuple[str, Family]]:
        return [(f"B{index:02d}", family) for index, family in enumerate(self.families, 1)]

    @property
    def home(self) -> str:
        return self.places[0].town if self.places else ""

    def dictionary(self) -> dict[str, Any]:
        """The scoring dictionary for this person: the neutral German base plus their own terms."""
        data = copy.deepcopy(_base())
        titles: list[str] = []
        for code, family in self.codes():
            own = _unique(term for title in family.titles for term in title_terms(title))
            titles += own
            data["cv_families"][f"{code}_{_slug(family.name)}"] = {
                "label": f"{code} {family.name}", "weight": 6,
                "strong_terms": _unique([*own, *map(normalize, family.key_terms)]),
                "weak_terms": _unique(map(normalize, family.supporting_terms)),
            }
        titles = _unique(titles)
        data["priority_title_evidence"]["terms"] = titles
        # A title the person looks for is enough for PRIORITY (family 6 + title 6 = 12).
        data["title_boost"] = {"weight": 6, "terms": titles}
        data["analysis_task"]["terms"] = _unique(map(normalize, self.tasks))
        data["tools_strong"]["terms"] = _unique(map(normalize, self.tools))
        data["relevance_gate"]["uncertain"] = self.uncertain
        data["personal"] = {"skip_employers": list(self.skip_employers), "no_agencies": self.hide_temp_agencies,
                            "no_travel": self.no_travel}
        self._formats(data)
        self._language(data)
        self._titles(data, titles)
        return data

    def _formats(self, data: dict[str, Any]) -> None:
        wanted = [FORMATS[item] for item in self.formats]
        gate = data["employment_gate"]
        gate["structured_types_allowed"] = _unique(term for item in wanted for term in item.structured)
        if {"vollzeit", "teilzeit"} & set(self.formats):
            gate["structured_types_allowed"].append("befristete beschaeftigung")
        gate["required_title_terms"] = _unique(term for item in wanted for term in item.title)
        gate["required_body_strong_terms"] = _unique(term for item in wanted for term in item.body)
        gate["structured_types_not_target"] = _unique(
            [*(term for name, item in FORMATS.items() if name not in self.formats for term in item.refused), *NEVER])
        gate["format_flag_terms"] = _unique(term for item in FORMATS.values() for term in item.structured)
        patterns = [item.pattern for item in wanted if item.pattern]
        data["regex"]["employment_title"] = rf"\b(?:{'|'.join(patterns)})\b" if patterns else ""
        if "abschlussarbeit" in self.formats:
            data["kill_conditional"]["thesis_trainee_title"] = []

    def _language(self, data: dict[str, Any]) -> None:
        if self.german_level in {"C1", "C2", "native"}:  # German requirements are no obstacle
            data["hard_exclusion"]["language_de_high"]["terms"] = []
            data["regex"].pop("penalty_language_de_high", None)
            data["penalty"] = {}
            data["bonus"].pop("english_environment", None)
            data["bonus"]["english_environment"] = {"value": 0, "flag": "ENGLISH-FRIENDLY", "terms": []}
        elif self.german_level == "B2":
            data["penalty"].pop("language_de_medium", None)

    def _titles(self, data: dict[str, Any], titles: list[str]) -> None:
        hard = data["hard_exclusion"]
        hard["excluded_title_roles"]["terms"] = _unique(
            term for title in self.exclude_titles for term in title_terms(title, variants=False))
        senior = hard["senior_title_roles"]
        if self.level == "lead":
            senior["terms"], senior["patterns"] = [], []
        elif self.level == "senior":
            senior["terms"] = [term for term in senior["terms"] if term not in {"senior", "principal"}]
        # A title the person looks for is never "too senior" ("Projektleiter", "Pflegedienstleitung").
        for title in titles:
            if leadership_compound(title) or any(term.strip() in title for term in senior["terms"]):
                senior.setdefault("exception_patterns", []).append(re.escape(title))
        academic = hard["academic_title_roles"]
        academic["terms"] = [term for term in academic["terms"]
                             if not any(term in title or title in term for title in titles)]

    def career_sources(self) -> list[str]:
        """The employers' own career pages, as sources for the search."""
        towns = tuple(place.town for place in self.places)
        own = [career_source(page, towns) for page in self.career_pages]
        if self.employer_portals:
            from .employers import employer_sources
            own += employer_sources(tuple((place.town, place.radius_km) for place in self.places))
        return _unique(own)

    def searches(self) -> list[tuple[str, str]]:
        """(family code, public Jobsuche address) for every title, place and kind of job."""
        kinds: dict[tuple[str, str], list[str]] = {}
        for name in self.formats:
            for offer, time, word in FORMATS[name].searches:
                hours = kinds.setdefault((offer, word), [])
                if time and time not in hours:
                    hours.append(time)
        found: list[tuple[str, str]] = []
        seen: set[str] = set()
        for code, family in self.codes():
            names = _unique_text(name for title in family.titles for name in (search_title(title), *variants_of(title)))
            for name in names:
                for (offer, word), hours in kinds.items():
                    what = name if not word or normalize(word) in normalize(name) else f"{word} {name}"
                    base = [f"angebotsart={offer}", f"was={quote(what)}"]
                    if self.hide_temp_agencies:
                        base.append("zeitarbeit=true")  # the site's switch "ohne Zeitarbeit"
                    where = [[f"wo={quote(place.town)}", f"umkreis={place.radius_km}"] for place in self.places]
                    if not where and not self.remote:
                        where = [[]]
                    time = ["arbeitszeit=" + ";".join(sorted(hours, key=["vz", "tz"].index))] if hours else []
                    queries = [[*base, *place, *time] for place in where]
                    if self.remote:
                        queries.append([*base, *time, "homeoffice=prozentual_0"])
                    for query in queries:
                        url = f"{SEARCH}?{'&'.join(query)}"
                        if url not in seen:
                            seen.add(url)
                            found.append((code, url))
        return found


# ---------------------------------------------------------------------------------------------------- helpers

def _base() -> dict[str, Any]:
    return json.loads(files("jobfilter").joinpath("data/base_dictionary.json").read_text(encoding="utf-8"))


def _text(value: object) -> str:
    return " ".join(str(value if value is not None else "").split())


def _list(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = re.split(r"[\n,;]", value)
    if not isinstance(value, (list, tuple)):
        raise ProfileError(f"Expected a list, found: {value!r}")
    return _unique_text(_text(item) for item in value)


def _maps(value: object, name: str) -> list[Mapping[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, Mapping) for item in value):
        raise ProfileError(f'"{name}" must be a list of entries.')
    return value


def _whole(value: object, name: str) -> int:
    try:
        return int(str(value))
    except ValueError as error:
        raise ProfileError(f"{name} must be a whole number.") from error


def _yes(value: object, name: str) -> bool:
    if isinstance(value, bool):
        return value
    raise ProfileError(f"{name} must be true or false.")


def _unique(values: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(value for value in values if value))


def _unique_text(values: Iterable[str]) -> list[str]:
    found: dict[str, str] = {}
    for value in values:
        if value:
            found.setdefault(value.casefold(), value)
    return list(found.values())


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", normalize(name)).strip("_") or "family"


def _job_names(names: Iterable[str]) -> list[str]:
    return _unique_text(search_title(_text(name)) for name in names)


def _same_field(word: str, other: str) -> bool:
    """The same word, or one inside the other as German compounds do ("datenanalyst", "daten")."""
    short, long = sorted((word, other), key=len)
    return short == long or (len(short) >= 5 and short not in _ANY_FIELD and (long.startswith(short) or long.endswith(short)))


def search_title(title: str) -> str:
    """The title as a search word: without (m/w/d) and without the :in, *in and /in endings."""
    return " ".join(_GENDER.sub("", title).split()).strip(" /-,")


def clean_title(title: str) -> str:
    """The title as the scoring compares it. "Erzieherin" also finds "Erzieher"."""
    return _FEMALE.sub(r"\1", normalize(search_title(title)))


def variants_of(title: str) -> list[str]:
    folded = clean_title(title)
    return [name for key, names in VARIANTS.items() if folded == key or folded.endswith(f" {key}") for name in names]


def title_terms(title: str, *, variants: bool = True) -> list[str]:
    base = clean_title(title)
    if not base:
        return []
    terms = [base]
    for one, other in (("kauffrau", "kaufmann"), ("kaufmann", "kauffrau"), ("fachfrau", "fachmann"), ("fachmann", "fachfrau")):
        if one in base:
            terms.append(base.replace(one, other))
    if variants:
        terms += [clean_title(name) for name in variants_of(title)]
    return _unique(terms)
