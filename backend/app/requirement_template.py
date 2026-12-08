"""Canonical enterprise requirement template, version 1.0 (provisional).

One authoritative definition of the standardized requirement content, shared by the generation
pipeline, the review lifecycle, the stored documents and the client. It is additive: the
existing `title`, `category`, `description`, `acceptance_criteria` and `clarification_notes`
stay exactly as they were, so legacy requirements remain readable and the evaluation, search and
review code paths are untouched. A standardized requirement carries those same fields plus a
`template` document holding the sections below.

Missing information is typed, not guessed. Every single-value field is an :class:`Entry` whose
``state`` says where the value came from, so "not stated" is a first-class answer rather than an
invented one:

``stated``          a source says it, and ``value`` quotes or paraphrases that source
``inferred``        derived from the sources; plainly labelled, never presented as stated
``suggested``       proposed by the assistant, awaiting stakeholder confirmation
``tbd``             unknown; ``value`` is empty and ``note`` carries the clarification question
``not_applicable``  does not apply; ``value`` is empty and ``note`` carries the reason

This version covers the sections of the stakeholder template that were supplied on
8 December 2026. It is provisional until the complete document arrives: sections beyond the
first page have not been seen and are not claimed to be approved.
"""

import copy
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

TEMPLATE_VERSION = "1.0"

Line = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
Ref = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]
#: The flat list stored beside the template holds at most this many notes.
NOTE_LIMIT = 30
#: The template itself holds more, so server-recorded notes always have room.
NOTES_HELD = 200
#: Asked when a field is unknown and the provider offered no question of its own.
QUESTIONS = {
    "product": "Which product does this belong to?",
    "module": "Which module does this belong to?",
    "requirement_type": "What type of requirement is this?",
    "business_owner": "Who is the business owner?",
    "business_analyst": "Who is the business analyst?",
    "author": "Who authored this requirement?",
    "source_reference": "Which document or meeting does this come from?",
    "background": "What background led to this requirement?",
    "objective": "Which business objective does this serve?",
    "as_a": "Which user or role needs this?",
    "i_want_to": "What does that user need to do?",
    "so_that": "What value should this deliver?",
    "trigger": "What triggers this behaviour?",
    "owner": "Who answers these clarifications?",
}
PRIORITY_QUESTION = "Which MoSCoW priority applies?"
REASON_QUESTION = "Why does this not apply?"

STATES = ("stated", "inferred", "suggested", "tbd", "not_applicable")
#: Values that mean "no value", however a provider phrases them.
EMPTY = {"", "-", "tbd", "t.b.d.", "to be determined", "n/a", "na", "none", "unknown", "null"}
#: Words in a note that make the alignment evaluation cap the score (see evaluation.py).
CAPPING = ("conflict", "contradict", "inconsistent", "could not be verified")
#: How the server's own evidence checks read.
CHECKS = ("could not be verified", "no verified source evidence", "unrecognized source reference")


def spelled(*options, **aliases):
    """Accept a fixed choice however it is capitalized or spaced; anything else is refused."""

    def key(text):
        plain = text.strip().replace(chr(0x2019), "'").casefold()
        return plain.replace("-", "_").replace(" ", "_")

    known = {key(option): option for option in options}
    known.update({key(alias): option for alias, option in aliases.items()})

    def fix(value):
        return known.get(key(value), value) if isinstance(value, str) else value

    return BeforeValidator(fix)


State = Annotated[
    Literal["stated", "inferred", "suggested", "tbd", "not_applicable"],
    spelled(*STATES, **{"n/a": "not_applicable", "source_stated": "stated"}),
]
#: Provenance of an acceptance criterion, in the stakeholder template's own words.
Provenance = Annotated[
    Literal["source_stated", "inferred", "suggested"],
    spelled("source_stated", "inferred", "suggested", stated="source_stated"),
]
Priority = Annotated[
    Literal["Must Have", "Should Have", "Could Have", "Won't Have", "TBD"],
    spelled("Must Have", "Should Have", "Could Have", "Won't Have", "TBD"),
]
#: A step reference, which a provider may well write as a bare number.
NextStep = Annotated[
    Text, BeforeValidator(lambda v: str(v) if type(v) is int else v)
]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    @model_validator(mode="before")
    @classmethod
    def tidy(cls, data):
        """A null means "not supplied", and blank lines left by line editing are not content.

        Both are settled before the limits apply, so neither can reject a whole response. A
        required section sent as null is still refused.
        """
        if not isinstance(data, dict):
            return data
        tidied = {}
        for name, value in data.items():
            field = cls.model_fields.get(name)
            if value is None and field is not None and not field.is_required():
                continue
            if isinstance(value, list) and all(isinstance(v, str) for v in value):
                value = [v for v in value if v.strip()]
            tidied[name] = value
        return tidied


class Entry(Strict):
    """One template field together with where its value came from."""

    value: Text = ""
    state: State = "tbd"
    #: The clarification question for a TBD, or the reason for an N/A.
    note: Text = ""

    @model_validator(mode="after")
    def consistent(self):
        """A value and its state must agree, so no field can claim more than it has.

        A provider that writes "TBD" into the value rather than using the state is corrected
        here instead of being rejected: the information content is the same, and refusing the
        whole response would lose every other requirement in it.
        """
        if self.value.strip().casefold() in EMPTY:
            object.__setattr__(self, "value", "")
            if self.state not in ("tbd", "not_applicable"):
                object.__setattr__(self, "state", "tbd")
        elif self.state in ("tbd", "not_applicable"):
            # A stated value with a missing-information state is kept, labelled as inferred,
            # because the text exists and discarding it would lose source material.
            object.__setattr__(self, "state", "inferred")
        return self

    @property
    def known(self):
        return bool(self.value)


def tbd(note=""):
    return Entry(value="", state="tbd", note=note)


class Metadata(Strict):
    """Identification and metadata. System-controlled fields are deliberately absent.

    The requirement identifier, timestamps, lifecycle status, version and project, feature and
    release associations stay on the stored record where the server owns them; repeating them
    here would invite a second, conflicting identity.
    """

    product: Entry = Field(default_factory=tbd)
    module: Entry = Field(default_factory=tbd)
    requirement_type: Entry = Field(default_factory=tbd)
    priority: Priority = "TBD"
    priority_note: Text = ""
    business_owner: Entry = Field(default_factory=tbd)
    business_analyst: Entry = Field(default_factory=tbd)
    author: Entry = Field(default_factory=tbd)
    source_reference: Entry = Field(default_factory=tbd)
    dependencies: list[Line] = Field(default_factory=list, max_length=20)


class BusinessContext(Strict):
    background: Entry = Field(default_factory=tbd)
    objective: Entry = Field(default_factory=tbd)
    in_scope: list[Line] = Field(default_factory=list, max_length=20)
    out_of_scope: list[Line] = Field(default_factory=list, max_length=20)
    personas: list[Line] = Field(default_factory=list, max_length=20)
    assumptions: list[Line] = Field(default_factory=list, max_length=20)
    constraints: list[Line] = Field(default_factory=list, max_length=20)


class UserStory(Strict):
    """The three structured story fields, plus the behaviour that frames them."""

    as_a: Entry = Field(default_factory=tbd)
    i_want_to: Entry = Field(default_factory=tbd)
    so_that: Entry = Field(default_factory=tbd)
    trigger: Entry = Field(default_factory=tbd)
    preconditions: list[Line] = Field(default_factory=list, max_length=20)
    postconditions: list[Line] = Field(default_factory=list, max_length=20)

    def sentence(self):
        """The standard rendering, or an empty string when nothing is known."""
        if not (self.as_a.known or self.i_want_to.known or self.so_that.known):
            return ""
        part = lambda entry: entry.value or "TBD"  # noqa: E731
        return (
            f"As a {part(self.as_a)}, I want to {part(self.i_want_to)}, "
            f"so that {part(self.so_that)}."
        )


class FunctionalRequirement(Strict):
    """One atomic system behaviour, identifiable inside its parent requirement.

    `ref` is stable within the parent only. Independently generated requirements stay separate
    records; they are never duplicated into another requirement's functional list.
    """

    ref: Ref
    behaviour: Text
    priority: Priority = "TBD"
    notes: Text = ""
    sources: list[Ref] = Field(default_factory=list, max_length=16)


class WorkflowStep(Strict):
    step: int = Field(ge=1, le=200)
    actor_action: Text
    system_response: Text = ""
    next_step: NextStep = ""


class AcceptanceCriterion(Strict):
    """A Given-When-Then criterion, following the supplied login quality benchmark."""

    ref: Ref
    title: Line = ""
    given: Text = ""
    when: Text = ""
    then: Text = ""
    sources: list[Ref] = Field(default_factory=list, max_length=16)
    provenance: Provenance = "suggested"
    clarification: Text = ""

    def sentence(self):
        parts = [
            f"Given {self.given}" if self.given else "",
            f"when {self.when}" if self.when else "",
            f"then {self.then}" if self.then else "",
        ]
        body = ", ".join(p for p in parts if p)
        return (f"{self.title}: {body}" if self.title and body else body or self.title).strip()


class Clarifications(Strict):
    #: Notes that keep their own prefix: assumptions, conflicts and the server's evidence checks.
    notes: list[Note] = Field(default_factory=list, max_length=NOTES_HELD)
    missing_information: list[Text] = Field(default_factory=list, max_length=20)
    ambiguities: list[Text] = Field(default_factory=list, max_length=20)
    unsupported_claims: list[Text] = Field(default_factory=list, max_length=20)
    questions: list[Text] = Field(default_factory=list, max_length=20)
    assumption_status: Literal["unvalidated", "validated", "rejected"] = "unvalidated"
    owner: Entry = Field(default_factory=tbd)


class Template(Strict):
    """The standardized requirement content. `template_version` is set by the server."""

    template_version: str = TEMPLATE_VERSION
    metadata: Metadata = Field(default_factory=Metadata)
    business: BusinessContext = Field(default_factory=BusinessContext)
    story: UserStory = Field(default_factory=UserStory)
    functional: list[FunctionalRequirement] = Field(default_factory=list, max_length=30)
    workflow: list[WorkflowStep] = Field(default_factory=list, max_length=40)
    criteria: list[AcceptanceCriterion] = Field(default_factory=list, max_length=30)
    clarifications: Clarifications = Field(default_factory=Clarifications)

    @model_validator(mode="after")
    def stamped(self):
        """The version is the server's, and references stay unique within the requirement."""
        object.__setattr__(self, "template_version", TEMPLATE_VERSION)
        for rows in (self.functional, self.criteria):
            seen = set()
            for row in rows:
                ref, n = row.ref, 1
                while ref in seen:
                    n += 1
                    ref = f"{row.ref[:60]}-{n}"
                object.__setattr__(row, "ref", ref)
                seen.add(ref)
        self._ask()
        return self

    def _ask(self):
        """Every unknown carries a question, whichever provider wrote the template."""
        for section in (self.metadata, self.business, self.story, self.clarifications):
            for name, entry in section:
                if not isinstance(entry, Entry):
                    continue
                standard = QUESTIONS[name]
                if entry.known:
                    if entry.note in (standard, REASON_QUESTION):
                        object.__setattr__(entry, "note", "")
                    continue
                # A question left over from the other missing state is replaced too, so a
                # field marked N/A never shows the TBD question as its reason.
                default, stale = (standard, REASON_QUESTION)
                if entry.state == "not_applicable":
                    default, stale = stale, default
                if entry.note in ("", stale):
                    object.__setattr__(entry, "note", default)
        metadata = self.metadata
        if metadata.priority == "TBD" and not metadata.priority_note:
            object.__setattr__(metadata, "priority_note", PRIORITY_QUESTION)
        elif metadata.priority != "TBD" and metadata.priority_note == PRIORITY_QUESTION:
            object.__setattr__(metadata, "priority_note", "")


class Proposed(Template):
    """What an extractor must return: every section present, so a partial answer is refused.

    Fields inside a section may be omitted, which records them as unknown.
    """

    metadata: Metadata
    business: BusinessContext
    story: UserStory
    functional: list[FunctionalRequirement] = Field(max_length=30)
    workflow: list[WorkflowStep] = Field(max_length=40)
    criteria: list[AcceptanceCriterion] = Field(max_length=30)
    clarifications: Clarifications


def capping(note):
    return any(term in note.casefold() for term in CAPPING)


def precedence(note):
    """Evidence checks first, then whatever caps the score, then everything else."""
    if any(term in note.casefold() for term in CHECKS):
        return 0
    return 1 if capping(note) else 2


def criteria_lines(template):
    """The structured criteria rendered as the flat lines the existing pipeline stores.

    Keeping the flat `acceptance_criteria` in step means evaluation, search, the approved
    export and every legacy reader keep working against standardized requirements unchanged.
    """
    lines = []
    for criterion in template.criteria:
        text = criterion.sentence()
        if not text:
            continue
        lines.append(
            {
                "description": text[:4000],
                "origin": "explicit" if criterion.provenance == "source_stated" else "suggested",
            }
        )
    return lines


def clarification_lines(template):
    """The structured clarifications rendered with the existing note prefixes.

    The verbatim notes come first, so an unverified quotation or a conflict is never the part
    that falls outside the flat list's limit.
    """
    groups = (
        # The flat list is short, so the notes a reviewer must not miss come first.
        ("", sorted(template.clarifications.notes, key=precedence)),
        ("Missing: ", template.clarifications.missing_information),
        ("Ambiguous: ", template.clarifications.ambiguities),
        ("Unsupported: ", template.clarifications.unsupported_claims),
        ("Question: ", template.clarifications.questions),
    )
    lines = []
    for prefix, items in groups:
        for item in items:
            line = (prefix + item.strip())[:4000]
            if item.strip() and line not in lines:
                lines.append(line)
    if len(lines) > NOTE_LIMIT:
        hidden = len(lines) - NOTE_LIMIT + 1
        lines[NOTE_LIMIT - 1 :] = [f"{hidden} more notes are listed in the requirement template."]
    return lines


def unresolved(template):
    """Every field the template reports as unknown, for the review interface and tests."""
    found = []
    for section, holder in (("metadata", template.metadata), ("business", template.business),
                            ("story", template.story), ("clarifications", template.clarifications)):
        for name, value in holder:
            if isinstance(value, Entry) and value.state == "tbd":
                found.append(f"{section}.{name}")
    if template.metadata.priority == "TBD":
        found.append("metadata.priority")
    return found


def harmonize(content):
    """Keep a content document's flat fields in step with its template, if it has one.

    Reviewer edits and provider rewrites author the template; the flat `acceptance_criteria`
    and `clarification_notes` are derived from it so the two can never drift apart. A legacy
    document with no template keeps whatever it already holds.
    """
    template = content.get("template")
    if template is None:
        return content
    model = template if isinstance(template, Template) else Template.model_validate(template)
    content["template"] = model.model_dump()
    content["acceptance_criteria"] = criteria_lines(model)
    content["clarification_notes"] = clarification_lines(model)
    return content


def add_note(content, note):
    """Record a note on stored content so that deriving from the template cannot lose it."""
    template = content.get("template")
    if template is None:
        content["clarification_notes"].append(note)
        return content
    notes = template["clarifications"]["notes"]
    if note not in notes:
        # Ahead of the provider's notes, so no list limit can push an evidence check out.
        notes.insert(0, note)
        del notes[NOTES_HELD:]
    return harmonize(content)


def keep_sources(content, allowed):
    """Keep only source references the server knows. Returns whether any were removed."""
    template = content.get("template")
    removed = False
    for row in (template["functional"] + template["criteria"]) if template else []:
        known = [ref for ref in row["sources"] if ref in allowed]
        if len(known) != len(row["sources"]):
            removed = True
            # Nothing verifiable is left behind the claim that a source states it.
            if not known and row.get("provenance") == "source_stated":
                row["provenance"] = "inferred"
        row["sources"] = known
    return removed


def cited(template):
    """Every source reference a stored template already holds."""
    if not isinstance(template, dict):
        return set()
    return {
        ref
        for section in ("functional", "criteria")
        for row in (template[section] if isinstance(template.get(section), list) else [])
        if isinstance(row, dict) and isinstance(row.get("sources"), list)
        for ref in row["sources"]
        if isinstance(ref, str)
    }


#: Single-valued facts where two different answers are a real disagreement.
DISPUTABLE = ("product", "module", "business_owner")
#: Fields where several answers simply add up.
CUMULATIVE = ("source_reference", "author", "business_analyst", "owner")


def merge(target, other):
    """Fold a duplicate's template into the one that is kept, without choosing between facts.

    Lists are united and an unknown field takes the duplicate's value. Where both are known and
    differ, a disputable fact (product, module, owner, priority) is recorded as a conflict,
    cumulative fields are joined, and other wording is kept as a remark that does not by itself
    lower the alignment score.
    """
    conflicts, remarks, overflow = [], [], []
    strength = {"suggested": 0, "inferred": 1, "source_stated": 2, "stated": 2}

    def remark(text, fallback):
        # Quoted wording must not read as a source conflict to the score caps.
        remarks.append(fallback if capping(text) else text[:4000])

    def fold(kept, again):
        """The same behaviour or criterion twice: keep both citations and the firmer claim."""
        kept["sources"] = list(dict.fromkeys(kept["sources"] + again["sources"]))[:16]
        if "provenance" in kept and strength[again["provenance"]] > strength[kept["provenance"]]:
            kept["provenance"] = again["provenance"]
        if "priority" in kept:
            if kept["priority"] == "TBD":
                kept["priority"] = again["priority"]
            elif again["priority"] not in ("TBD", kept["priority"]):
                conflicts.append(
                    f"Conflict: sources give different priorities for {kept['ref']}: "
                    f"{kept['priority']} / {again['priority']}"
                )
        for name in ("notes", "clarification"):
            if name not in kept or not again[name]:
                continue
            if not kept[name]:
                kept[name] = again[name]
            elif again[name].casefold() != kept[name].casefold():
                remark(
                    f"Also noted for {kept['ref']}: {again[name]}",
                    f"A merged duplicate noted more about {kept['ref']}; check the evidence.",
                )

    def unite(section, name, key, limit, same=None):
        rows, extra = section[0][name], section[1][name]
        seen = {key(row): row for row in rows}
        for row in extra:
            if key(row) in seen:
                if same:
                    same(seen[key(row)], row)
                continue
            if len(rows) >= limit:
                overflow.append(name.replace("_", " "))
                break
            rows.append(row)
            seen[key(row)] = row

    def reconcile(section):
        kept, extra = section
        for name, value in kept.items():
            if not (isinstance(value, dict) and "state" in value):
                continue
            theirs = extra[name]
            if not value["value"] and theirs["value"]:
                kept[name] = theirs
            elif not value["value"] and value["state"] == "tbd":
                specific = theirs["note"] not in ("", QUESTIONS[name])
                if theirs["state"] == "not_applicable" or (
                    specific and value["note"] == QUESTIONS[name]
                ):
                    kept[name] = theirs
            elif theirs["value"] and theirs["value"].casefold() != value["value"].casefold():
                label = name.replace("_", " ")
                if name in DISPUTABLE:
                    conflicts.append(
                        f"Conflict: sources give different values for {label}: "
                        f"{value['value']} / {theirs['value']}"
                    )
                elif name in CUMULATIVE:
                    parts = value["value"].casefold().split("; ")
                    if theirs["value"].casefold() not in parts:
                        value["value"] = f"{value['value']}; {theirs['value']}"[:2000]
                        # The joined value claims no more than its weaker half.
                        if strength[theirs["state"]] < strength[value["state"]]:
                            value["state"] = theirs["state"]
                else:
                    remark(
                        f"Alternative wording for {label}: {theirs['value']}",
                        f"A merged duplicate worded the {label} differently; check the evidence.",
                    )

    pair = {name: (target[name], other[name]) for name in
            ("metadata", "business", "story", "clarifications")}
    for section in pair.values():
        reconcile(section)
    metadata = pair["metadata"]
    kept, extra = metadata
    if kept["priority"] == "TBD":
        if extra["priority"] != "TBD":
            kept["priority"], kept["priority_note"] = extra["priority"], extra["priority_note"]
        elif kept["priority_note"] in ("", PRIORITY_QUESTION) and extra["priority_note"]:
            kept["priority_note"] = extra["priority_note"]
    elif extra["priority"] not in ("TBD", kept["priority"]):
        conflicts.append(
            f"Conflict: sources give different priorities: "
            f"{kept['priority']} / {extra['priority']}"
        )
    text = str.casefold
    unite(metadata, "dependencies", text, 20)
    for name in ("in_scope", "out_of_scope", "personas", "assumptions", "constraints"):
        unite(pair["business"], name, text, 20)
    for name in ("preconditions", "postconditions"):
        unite(pair["story"], name, text, 20)
    for name in ("missing_information", "ambiguities", "unsupported_claims", "questions"):
        unite(pair["clarifications"], name, text, 20)
    unite(pair["clarifications"], "notes", text, NOTES_HELD - 20)
    whole = (target, other)
    unite(whole, "functional", lambda f: f["behaviour"].casefold(), 30, fold)
    unite(whole, "criteria", lambda c: (c["given"], c["when"], c["then"], c["title"]), 30, fold)

    def steps(rows):
        return [(r["actor_action"].casefold(), r["system_response"].casefold()) for r in rows]

    if not target["workflow"]:
        target["workflow"] = other["workflow"]
    elif other["workflow"] and steps(other["workflow"]) != steps(target["workflow"]):
        described = "; ".join(
            f"{r['step']}. {r['actor_action']} -> {r['system_response'] or 'TBD'}"
            for r in other["workflow"]
        )
        remark(
            f"Another workflow was described: {described}",
            "A merged duplicate described a different workflow; check the evidence.",
        )

    # Conflicts lead and remarks trail; neither may push the list past what it can hold.
    notes = target["clarifications"]["notes"]
    conflicts = [n for n in dict.fromkeys(c[:4000] for c in conflicts) if n not in notes]
    remarks = [n for n in dict.fromkeys(remarks) if n not in notes]
    spare = max(NOTES_HELD - len(notes) - 1, 0)
    if len(conflicts) + len(remarks) > spare:
        overflow.append("clarification notes")
    conflicts = conflicts[:spare]
    remarks = remarks[: spare - len(conflicts)]
    notes[:0] = conflicts
    notes.extend(remarks)
    if overflow:
        notice = (
            "A merged duplicate held more entries than the template allows for: "
            + ", ".join(sorted(set(overflow)))
            + "."
        )
        if notice not in notes:
            while len(notes) >= NOTES_HELD:
                ordinary = (i for i in reversed(range(len(notes))) if precedence(notes[i]) == 2)
                notes.pop(next(ordinary, len(notes) - 1))
            notes.append(notice)
    return Template.model_validate(target).model_dump()


def restore(stored, proposed):
    """A rewrite's proposal, with everything it left out taken from the stored template.

    An omitted field is not a request to erase it; an explicitly empty one is.
    """
    result = proposed.model_dump()
    for name in ("metadata", "business", "story", "clarifications"):
        section = getattr(proposed, name)
        for field in type(section).model_fields:
            if field not in section.model_fields_set and field in stored[name]:
                result[name][field] = copy.deepcopy(stored[name][field])
    for name in ("functional", "criteria"):
        before = {row["ref"]: row for row in stored[name]}
        for row, answer in zip(getattr(proposed, name), result[name], strict=True):
            old = before.get(row.ref, {})
            for field in type(row).model_fields:
                if field not in row.model_fields_set and field in old:
                    answer[field] = copy.deepcopy(old[field])
    # Whether an assumption holds is a reviewer's judgement, never the model's.
    result["clarifications"]["assumption_status"] = stored["clarifications"]["assumption_status"]
    return result
