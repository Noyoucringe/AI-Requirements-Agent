"""Measurable rules that approved requirements state, read from their own words.

A rule exists here only where a clause says it: a limit, a character set, a required field, a numeric
band, a documented message, an automatic fill, a file limit. Nothing is guessed, defaulted or borrowed
from a common convention: a requirement that gives no limit yields no limit, and the gap is reported as
something needing clarification, never tested against an invented number.

Pure functions over text. Nothing here names a screen, a field, a product or a requirement.
"""

import re
from hashlib import sha256

# What a length is counted in. Anything else after a number (years, files, percent) is not a length.
CHARACTERS = r"(?:alphabetic\s+|alphanumeric\s+|numeric\s+)?(?:characters?|chars?|letters?|digits?|symbols?|numerals?)"
NOT_LENGTH = frozenset(
    "year years month months day days week weeks item items file files mb kb gb percent record records time times "
    "attempt attempts minute minutes second seconds hour hours user users row rows page pages".split()
)
UPPER = re.compile(
    r"(?:no\s+more\s+than|not\s+more\s+than|at\s+most|up\s+to|(?:must|should|shall|may|can)\s+not\s+exceed|"
    r"(?:cannot|can't|can\s+not)\s+exceed|not\s+exceed(?:ing)?|exceed(?:s|ing)?|maximum(?:\s+length)?(?:\s+of|\s+is)?|"
    r"max\.?(?:imum)?(?:\s+length)?(?:\s+of|\s+is)?|limited\s+to|limit(?:\s+of|\s+is)?|no\s+longer\s+than|"
    r"not\s+longer\s+than|longer\s+than)\s*:?\s*(?:a\s+)?(?:of\s+)?(\d{1,6})(?:[\s-]*(\w+))?",
    re.I,
)
LOWER = re.compile(
    r"(?:at\s+least|no\s+fewer\s+than|no\s+less\s+than|not\s+less\s+than|not\s+fewer\s+than|minimum(?:\s+length)?"
    r"(?:\s+of|\s+is)?|min\.?(?:imum)?(?:\s+length)?(?:\s+of|\s+is)?|not\s+shorter\s+than|shorter\s+than)"
    r"\s*:?\s*(?:a\s+)?(?:of\s+)?(\d{1,6})(?:[\s-]*(\w+))?",
    re.I,
)
OR_MORE = re.compile(r"(\d{1,6})[\s-]*(" + CHARACTERS + r")\s+or\s+more", re.I)
OR_FEWER = re.compile(r"(\d{1,6})[\s-]*(" + CHARACTERS + r")\s+or\s+(?:fewer|less)", re.I)
EXACT = re.compile(r"(?:exactly\s+|precisely\s+)?\b(\d{1,6})[\s-]*(digit|character|char|letter|numeral)s?\b", re.I)
BETWEEN = re.compile(
    r"(?:between|from)\s+(\d{1,6})\s*(?:and|to|-|–|—)\s*(\d{1,6})(?:[\s-]*(\w+))?", re.I)
BAND = re.compile(
    r"([A-Za-z][A-Za-z' ]{1,28}?)\s*[:(]?\s*(?:aged?\s+|ages\s+)?(\d{1,3})\s*(?:-|–|—|to)\s*(\d{1,3})\)?", re.I)
LETTERS = re.compile(
    r"\b(?:alphabetic(?:al)?|alphabet|alpha\s+only)\b|\bletters?\b[^.;]{0,80}\bonly\b|\bonly\b[^.;]{0,30}\bletters?\b", re.I)
DIGITS = re.compile(
    r"\b(?:numeric|numerals?)\b|\b(?:numbers?|digits?)\b[^.;]{0,40}\bonly\b|\bonly\b[^.;]{0,30}\b(?:numbers?|digits?)\b", re.I)
ALNUM = re.compile(r"\balphanumeric\b", re.I)
EXTRAS = (("space", " ", re.compile(r"\bspaces?\b", re.I)), ("hyphen", "-", re.compile(r"\bhyphens?\b|\bdash(?:es)?\b", re.I)),
          ("apostrophe", "'", re.compile(r"\bapostrophes?\b", re.I)), ("period", ".", re.compile(r"\bperiods?\b|\bdots?\b", re.I)))
REQUIRED = re.compile(
    r"\b(?:(?:is|are)\s+(?:required|mandatory)|(?:required|mandatory)\s+(?:field|input|value)s?|mandatory|"
    r"must\s+(?:be\s+)?(?:provided|entered|filled(?:\s+in)?|supplied|completed|present)|"
    r"(?:cannot|can't|can\s+not|must\s+not|may\s+not|should\s+not)\s+(?:be\s+)?(?:left\s+)?(?:empty|blank)|"
    r"not\s+be\s+left\s+(?:empty|blank))\b",
    re.I,
)
OPTIONAL = re.compile(r"\b(?:is|are)\s+optional\b|\bcan\s+be\s+left\s+(?:empty|blank)\b|\boptional\s+field\b", re.I)
REQUIRES = re.compile(
    r"\b(?:requires?|needs?|must\s+(?:enter|provide|complete|fill(?:\s+in)?))\s+(.{3,160}?)"
    r"(?:\s+(?:before|to\s+(?:continue|proceed|advance|go\s+on|move\s+on))|[.;]|$)", re.I)
# A date that must not lie on one side of today: "dates in the past are refused", "a future date is not allowed".
DATE_SIDE = re.compile(
    r"\b(?:(?:in\s+the|a)\s+(past|future)|(?:before|earlier\s+than|prior\s+to)\s+today|(?:after|later\s+than)\s+today|"
    r"(past|future)\s+dates?)\b", re.I)
DATE_REFUSED = re.compile(r"\b(?:refus\w*|reject\w*|not\s+(?:be\s+)?(?:allowed|accepted|permitted|selectable|chosen)|"
                          r"cannot\s+be\s+(?:chosen|selected|booked|entered)|invalid|disabled|blocked|prevent\w*)\b", re.I)
EMAIL = re.compile(r"\bvalid\s+e-?mail(?:\s+address)?(?:\s+format)?\b|\be-?mail\s+(?:format|address)\s+(?:is|must be)\s+valid\b", re.I)
DEPENDS = (
    re.compile(r"(?:a\s+|the\s+)?(?:valid\s+)?(?P<source>[a-z][a-z ]{1,24}?)\s+(?:auto[- ]?(?:populates?|fills?|completes?)|"
               r"populates?|fills?(?:\s+in)?)\s+(?:the\s+)?(?P<targets>[a-z][a-z ,&/]{1,60}?)(?=[.;,]|\s+(?:with|from|using|based|and\s+(?:the|a)\b)|$)",
               re.I),
    re.compile(r"(?P<targets>[a-z][a-z ,&/]{1,60}?)\s+(?:is|are)\s+(?:auto[- ]?(?:populated|filled|completed)|populated)\s+"
               r"(?:from|by|using|based\s+on)\s+(?:the\s+)?(?:valid\s+)?(?P<source>[a-z][a-z ]{1,24}?)(?=[.;,]|$)", re.I),
)
FILE_TYPES = ("pdf", "jpg", "jpeg", "png", "gif", "webp", "heic", "tiff", "bmp", "svg", "doc", "docx", "xls", "xlsx",
              "ppt", "pptx", "csv", "txt", "rtf", "zip", "mp3", "mp4", "mov", "json", "xml")
FILE_TYPE = re.compile(r"\b(" + "|".join(FILE_TYPES) + r")\b", re.I)
FILE_SIZE = re.compile(r"(\d{1,5}(?:\.\d+)?)\s*(kb|mb|gb)\b", re.I)
QUOTED = re.compile(r"\"([^\"]{3,160})\"|“([^“”]{3,160})”")
SPLIT = re.compile(r"\s*;\s*|(?<=[.!?])\s+(?=[A-Z])|\n+|,\s+(?:and|but|while|whereas)\s+(?=[A-Za-z]+\s+[a-z]+\s+(?:must|should|is|are|can))")
# A comma that opens a new statement about another field: ", Age is between ...". A comma inside a list of
# values ("letters, spaces and hyphens") or inside a quoted message is not one.
SUBJECT = re.compile(r",\s+(?=[A-Z][A-Za-z' -]{1,30}?\s+(?:is|are|must|should|cannot|can|may|has|have)\b)")
NORMALIZE = ((re.compile(r"\be[- ]mail\b", re.I), "email"), (re.compile(r"[–—]"), "-"),
             (re.compile(r"\bpost(?:al)?[- ]?code\b", re.I), "zip code"))


def normalize(text):
    for pattern, replacement in NORMALIZE:
        text = pattern.sub(replacement, text)
    return " ".join(text.split())


def digest(text):
    return sha256(" ".join(text.split()).casefold().encode()).hexdigest()[:16]


def text_of(value):
    """A template entry is a string or an object holding its value."""
    if isinstance(value, dict):
        return str(value.get("value") or "")
    return str(value or "")


def clauses(requirement):
    """(ref, text) for every place an approved requirement states behaviour: criteria, functional behaviours,
    workflow steps, business constraints, the older plain criteria and the description."""
    template = requirement.get("template") or {}
    found = []
    for criterion in template.get("criteria") or []:
        parts = [(label, criterion.get(key)) for label, key in (("Given", "given"), ("when", "when"), ("then", "then"))]
        body = ", ".join(f"{label} {text}" for label, text in parts if text)
        sentence = f"{criterion.get('title', '')}: {body}" if criterion.get("title") and body else body or criterion.get("title", "")
        found.append((criterion.get("ref", ""), sentence))
    found += [(row.get("ref", "functional"), row.get("behaviour", "")) for row in template.get("functional") or []]
    found += [(f"workflow-{row.get('step', n)}", f"{row.get('actor_action', '')}. {row.get('system_response', '')}")
              for n, row in enumerate(template.get("workflow") or [], 1)]
    found.append(("constraints", text_of((template.get("business") or {}).get("constraints"))))
    if not template.get("criteria"):
        found += [(str(n), row.get("description", "")) for n, row in enumerate(requirement.get("acceptance_criteria") or [], 1)]
    found.append(("description", requirement.get("description", "")))
    return [(ref, text) for ref, text in found if str(text).strip()]


REFUSING = re.compile(
    r"\b(?:required|invalid|must|cannot|can't|not|no|error|refus\w*|reject\w*|denied|already|unavailable|too|between|"
    r"at\s+least|at\s+most|only|closed|fail\w*|unable|forbidden|exceed\w*|mandatory|enter|choose|select|valid|"
    r"missing|empty|blank|past|expired)\b", re.I)


def message_of(clause):
    """The quoted text a clause says is shown when a value is refused, if any. A quoted confirmation, such as
    \"Saved\", is what an accepted value shows, so it is never what a refused one is expected to show."""
    quoted = [" ".join((a or b).split()) for a, b in QUOTED.findall(clause)]
    return next((q for q in quoted if REFUSING.search(q)), "")


CHAR_UNITS = {"character": "character", "char": "character", "letter": "letter", "digit": "digit",
              "symbol": "character", "numeral": "digit"}
ABOUT_LENGTH = re.compile(r"\b(?:characters?|chars?|letters?|digits?|length|long|alphabetic|alphanumeric|numeric|text|symbols?)\b", re.I)
EXAMPLE = re.compile(r"(?:must|should|shall|needs?\s+to|has|have|is|are|be|consists?\s+of|contains?|exactly|precisely|of|an?)\s*$", re.I)


def unit_of(word):
    """The kind of length a word after a number names, "" if none, None if the number is not a length."""
    word = (word or "").lower()
    singular = word[:-1] if word.endswith("s") else word
    if singular in CHAR_UNITS:
        return CHAR_UNITS[singular]
    return None if word in NOT_LENGTH else ""


def length_rules(clause):
    """Limits stated in characters, digits or letters. A number followed by anything else is not a length,
    and a bare number counts only in a clause that is about the length of text."""
    found, taken = [], []
    for pattern, kind in ((UPPER, "max_length"), (LOWER, "min_length")):
        for m in pattern.finditer(clause):
            unit = unit_of(m.group(2))
            if unit is None or (unit == "" and not ABOUT_LENGTH.search(clause)):
                continue
            found.append((kind, int(m.group(1)), unit or "character"))
            taken.append(m.span())
    for pattern, kind in ((OR_MORE, "min_length"), (OR_FEWER, "max_length")):
        for m in pattern.finditer(clause):
            found.append((kind, int(m.group(1)), unit_of(m.group(2)) or "character"))
            taken.append(m.span())
    for m in EXACT.finditer(clause):
        # "enters 19 characters" is an example, not a rule: a rule is said with "must be", "has", "of" ...
        if not any(a <= m.start() < b for a, b in taken) and EXAMPLE.search(clause[max(0, m.start() - 24):m.start()]):
            found.append(("exact_length", int(m.group(1)), unit_of(m.group(2)) or "character"))
    for m in BETWEEN.finditer(clause):
        unit = unit_of(m.group(3))
        if unit and not any(a <= m.start() < b for a, b in taken):
            found += [("min_length", int(m.group(1)), unit), ("max_length", int(m.group(2)), unit)]
    return found


def charset(clause):
    """The characters a field accepts, when the clause names them: letters, digits or both."""
    kind = "alphanumeric" if ALNUM.search(clause) else "letters" if LETTERS.search(clause) else "digits" if DIGITS.search(clause) else ""
    if not kind:
        return None
    return {"set": kind, "extra": [char for _, char, pattern in EXTRAS if pattern.search(clause)] if kind == "letters" else []}


def bands(clause):
    """Labelled numeric bands, such as ages mapped to a category. Two or more are needed to be a table, and
    only edges the text states are used."""
    rows = []
    for m in BAND.finditer(clause):
        label = re.sub(r"^(?:and|or|the|are|is|:|,)\s+", "", m.group(1).strip(), flags=re.I).strip(" :,")
        label = re.sub(r"^(?:and|or)\s+", "", label, flags=re.I)
        low, high = int(m.group(2)), int(m.group(3))
        if label and low <= high and len(label.split()) <= 3 and not re.search(r"\b(?:between|from|aged?|to|years?)\b", label, re.I):
            rows.append({"label": label, "low": low, "high": high})
    return rows if len(rows) >= 2 else []


def dependency(clause):
    """An automatic fill: a value entered in one field fills others."""
    for pattern in DEPENDS:
        m = pattern.search(clause)
        if m:
            targets = [t.strip() for t in re.split(r",|&|/|\band\b", m.group("targets")) if t.strip()]
            source = re.sub(r"^(?:valid|a|the)\s+", "", m.group("source").strip(), flags=re.I)
            if targets and source and len(targets) <= 4:
                return {"source": source, "targets": targets}
    return None


def upload(clause):
    """File types and size a clause allows, only when it speaks of files."""
    if not re.search(r"\b(?:file|files|upload|attach(?:ment)?s?|document|documents|image|images|photo|photos)\b", clause, re.I):
        return None
    types = sorted({m.lower() for m in FILE_TYPE.findall(clause)})
    size = FILE_SIZE.search(clause)
    if not (types or size):
        return None
    limit = int(float(size.group(1)) * {"kb": 1024, "mb": 1024 ** 2, "gb": 1024 ** 3}[size.group(2).lower()]) if size else 0
    return {"types": types, "max_bytes": limit}


def date_side(clause):
    """"past" or "future" when a clause says that dates on that side of today are refused, else None."""
    if not DATE_REFUSED.search(clause) or not re.search(r"\bdates?\b|\bday\b", clause, re.I):
        return None
    match = DATE_SIDE.search(clause)
    if not match:
        return None
    word = (match.group(1) or match.group(2) or "").lower()
    text = match.group(0).lower()
    if word in ("past", "future"):
        return word
    return "past" if re.match(r"before|earlier|prior", text) else "future"


def rules(clause):
    """[(kind, params)] stated by one clause."""
    found = []
    for kind, number, unit in length_rules(clause):
        found.append((kind, {"value": number, "unit": unit}))
    if (chars := charset(clause)) is not None:
        found.append(("charset", chars))
    if OPTIONAL.search(clause):
        found.append(("optional", {}))
    elif REQUIRED.search(clause):
        found.append(("required", {}))
    if EMAIL.search(clause):
        found.append(("format", {"type": "email"}))
    if (side := date_side(clause)) is not None:
        found.append(("date_limit", {"refused": side}))
    table = bands(clause)
    if table:
        found.append(("bands", {"bands": table, "basis": "birth" if re.search(r"\b(?:birth|dob)\b", clause, re.I) else "age"}))
    else:
        for m in BETWEEN.finditer(clause):
            unit = (m.group(3) or "").lower()
            if unit_of(unit) in (None, ""):  # a length is read above
                found.append(("range", {"low": int(m.group(1)), "high": int(m.group(2)), "unit": unit}))
    if (link := dependency(clause)) is not None:
        found.append(("dependency", link))
    if (files := upload(clause)) is not None:
        found.append(("upload", files))
    return found


def statements(sentence):
    """One sentence as the statements it makes, each about its own field: a rule belongs to the words around it,
    not to every field the sentence happens to name."""
    if not sentence:
        return []
    quoted = []

    def keep(match):
        quoted.append(match.group(0))
        return f"\x00{len(quoted) - 1}\x00"

    masked = QUOTED.sub(keep, sentence)
    return [re.sub(r"\x00(\d+)\x00", lambda m: quoted[int(m.group(1))], piece).strip()
            for piece in SUBJECT.split(masked) if piece.strip()]


def extract(requirement):
    """Every rule an approved requirement states, with the revision and criterion that state it. A clause
    that states no rule yields nothing."""
    out = []
    for ref, text in clauses(requirement):
        for whole in SPLIT.split(normalize(text)):
            for sentence in statements(whole.strip()):
                stated = rules(sentence)
                message = message_of(sentence)
                for kind, params in stated:
                    out.append({
                        "kind": kind, "params": params, "message": message, "clause": sentence[:300],
                        "source": {"requirement_id": requirement["requirement_id"], "version": requirement.get("version", 1),
                                   "ref": ref, "hash": digest(sentence)},
                    })
    return out


def required_fields(clause):
    """Fields a clause says a step needs: the phrase after "requires", split into names."""
    m = REQUIRES.search(clause)
    if not m:
        return []
    return [part.strip() for part in re.split(r",|\band\b|&", m.group(1)) if part.strip()]
