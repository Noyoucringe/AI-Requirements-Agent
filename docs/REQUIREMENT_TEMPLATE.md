# Enterprise requirement template

Template version **1.0 — provisional**. The authoritative definition is
`backend/app/requirement_template.py`; `docs/REQUIREMENT_TEMPLATE_SCHEMA.json` is generated from
it. This document describes the sections, the missing-information rules and how the template
relates to the stored record.

> **Provisional status.** The stakeholder template supplied on 8 December 2026 shows the visible
> first-page sections only. Version 1.0 covers those sections. Sections of the complete document
> that were not provided are not represented here and no stakeholder approval of them is claimed.
> The version will be raised when the complete document arrives.

## Where the template lives

One authoritative collection, `requirements`, holds both legacy and standardized records. A
standardized requirement carries the existing fields (`title`, `category`, `description`,
`acceptance_criteria`, `clarification_notes`, `sources`, `evaluation`, …) plus a `template`
subdocument. A legacy requirement carries `template: null` and is displayed as unrecorded; its
original approved content is never rewritten to fabricate the newer sections. No collection is
created per template section.

The flat `acceptance_criteria` and `clarification_notes` are **derived** from the template by the
server (`criteria_lines`, `clarification_lines`, `harmonize`), so evaluation, search, export and
every existing reader keep working and the two representations cannot drift apart.

Server-controlled values stay on the record and are deliberately absent from the template:
requirement ID, timestamps, lifecycle status, content version, review sequence, project, feature
and release associations, ownership and evaluation metadata. The template does not introduce a
second identifier system.

## Missing information

Every single-value field is an `Entry`: `{value, state, note}`.

| `state` | Meaning | `value` | `note` |
| --- | --- | --- | --- |
| `stated` | A source states it | the value | optional |
| `inferred` | Derived from the sources, labelled as such | the value | optional |
| `suggested` | Proposed by the assistant, awaiting confirmation | the value | optional |
| `tbd` | Unknown | empty | the clarification question to ask |
| `not_applicable` | Does not apply | empty | the reason |

Placeholder strings are not written into values: "TBD", "N/A", "unknown" and similar are
normalized to the `tbd` state with an empty value. A value that arrives with a
missing-information state keeps its text and is relabelled `inferred`, because discarding source
material would lose more than it protects. In the editor, choosing TBD or N/A clears the value,
and typing an answer into a TBD or N/A field marks it `inferred` until the reviewer says otherwise.

Every unknown carries a question whichever provider wrote it. A `tbd` field with no question of its
own gets a standard one ("Who is the business owner?"), an N/A with no reason asks for it, and a
`TBD` priority asks which MoSCoW priority applies. The standard question is cleared once the field
is answered.

The prompts forbid inventing business owners, business analysts, authors, dependencies, MoSCoW
priorities, security policies, numerical limits or regulatory constraints, and ask for `priority`
to stay `TBD` unless a source states one. The server fills no such value itself. It verifies only
quotations and source references. Whether the rest of the template agrees with the sources is judged
by the alignment evaluator ([Quality assessment](QUALITY_ASSESSMENT.md)), which can miss an
unsupported fact, so the reviewer still has to check.

## Sections

### A. Identification and metadata — `metadata`
`product`, `module`, `requirement_type`, `priority` (`Must Have` · `Should Have` · `Could Have` ·
`Won't Have` · `TBD`) with `priority_note`, `business_owner`, `business_analyst`, `author`,
`source_reference`, `dependencies` (list, ≤ 20).

### B. Business context — `business`
`background`, `objective`, and the lists `in_scope`, `out_of_scope`, `personas`, `assumptions`,
`constraints` (≤ 20 each).

### C. User story — `story`
`as_a`, `i_want_to`, `so_that` as three separate fields, plus `trigger`, `preconditions` and
`postconditions`. The standard sentence is rendered from the three fields rather than stored.

### D. Functional requirements and workflow — `functional`, `workflow`
`functional` holds atomic behaviours: `ref` (stable **within this requirement**), `behaviour`,
`priority`, `notes`, `sources`. Independently generated requirements stay separate records; one
requirement's behaviours are never copied into another's list.

`workflow` holds numbered steps: `step` (from 1), `actor_action`, `system_response`, `next_step`.

### E. Acceptance criteria — `criteria`
Given–When–Then: `ref`, `title`, `given`, `when`, `then`, `sources`, `provenance`
(`source_stated` · `inferred` · `suggested`) and `clarification`. Applicable positive, negative,
validation, boundary and exception scenarios are covered where the sources support them; mandatory
business rules the sources do not state (lockout thresholds, timeouts, password policies) are
recorded as missing information instead of being invented.

`sources` on behaviours and criteria name analyzed segments. A reference the server does not
recognize is removed and noted, and a `source_stated` criterion left with none becomes `inferred`.
A revision may cite only the requirement's own evidence.

A criterion renders into the flat list with `origin: explicit` only when its provenance is
`source_stated`; everything else is `suggested`.

### F. Clarifications and traceability — `clarifications`
`notes`, `missing_information`, `ambiguities`, `unsupported_claims`, `questions`,
`assumption_status` (`unvalidated` · `validated` · `rejected`) and `owner`. `notes` keep their own
prefix (`Assumption: `, `Conflict: `) and hold the server's evidence checks; they render verbatim
and ahead of the other lists, with the evidence checks and conflicts first. The other lists render
with `Missing: `, `Ambiguous: `, `Unsupported: ` and `Question: `.
The flat list holds at most 30 notes; when there are more, its last line says how many remain in
the template. Source evidence, the
alignment evaluation and the quality assessment live on the record, each assessment tied to one
content version.

## Generation and review

- One canonical schema is sent to every provider. Strict Pydantic validation applies to Groq,
  Gemini, any OpenAI-compatible endpoint and the local provider, and the `json_schema`,
  `json_object` and prompt-only structured-output modes are all preserved.
- An extraction response must contain every template section. Fields inside a section may be
  omitted, which records them as unknown. An invalid or partial response is retried, naming the
  places that failed, and then fails the analysis with an error; nothing is stored from it.
- Harmless variations are accepted rather than failing the whole response: `null` for an optional
  field, a differently capitalized or spaced fixed choice ("Must have", "TBD", "Source-stated"),
  a numeric `next_step` and blank list lines.
- Missing business facts are never fabricated to pass validation; unverifiable quotations become
  clarification notes. `assumption_status` is set only by a reviewer.
- Pending requirements are editable section by section. A confirmed rewrite increments the content
  version, returns the record to pending review and clears the alignment and quality scores until
  the requirement is reevaluated. Source evidence and server-controlled metadata are preserved.
- Consolidating duplicates unites their templates:
  - a different product, module, business owner or priority keeps the first value and records a
    `Conflict: ` note, which caps the alignment score;
  - differing source references, authors, analysts and clarification owners are joined, labelled
    with the weaker of the two states;
  - differently worded background, objective, story and similar text, and a different workflow,
    are kept as remarks that do not by themselves cap the score;
  - a criterion or behaviour stated twice keeps both citations, the firmer provenance and the
    other copy's priority, notes or question.
- A standardized requirement cannot be saved without its template, and a rewrite proposal that
  omits the template or a section of it is reported as an error. A field the rewrite leaves out of
  a section, or out of a behaviour or criterion with the same `ref`, keeps its stored value; an
  explicitly empty one is a proposed removal. Rewriting a legacy requirement never creates a
  template.
- Approved requirements are frozen.
- Every revision snapshot carries the template it was written against, including its
  `template_version`.

## Request size and cost

The template makes extraction requests and responses considerably larger. Measured on the
extraction request, in characters:

| | Before | With the template |
| --- | --- | --- |
| Prompt and schema overhead | 3,722 | 8,923 |
| Source text per request at `CHUNK_CHARACTERS=10000` | 6,278 | 2,000 |
| Source text per request at `CHUNK_CHARACTERS=16000` | 12,278 | 7,077 |

The schema is sent to providers without titles, descriptions or defaults to limit this. Large
inputs still need more requests than before, and each requirement uses several times the output
tokens, so `LLM_TOKEN_BUDGET` matters: a truncated response is split and retried, up to
`LLM_SPLIT_DEPTH`. These figures are measured; behaviour with a live provider has not been.

## Interface

The review detail shows twelve numbered collapsible sections: identification, business context,
user story, pre/postconditions, functional requirements, workflow, acceptance criteria,
dependencies and constraints, clarifications, source evidence, alignment assessment and revision
history. Each single-value field shows its state — source stated, inferred, suggested, TBD or N/A —
and a TBD shows its clarification question. Acceptance criteria show their provenance. Lists,
priorities, behaviours and workflow steps carry no state of their own; open points about them
belong in the clarifications. The revision history and the rewrite comparison show the template
sections of the version they present. A legacy requirement shows the standardized sections as
unrecorded.
