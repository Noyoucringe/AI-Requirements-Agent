from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .requirement_template import Proposed, Template
from .template_sections import Sections

Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
Body = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Status = Literal["pending", "approved", "rejected"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Criterion(Strict):
    description: Body
    origin: Literal["explicit", "suggested"]


class Content(Strict):
    title: Short
    description: Body
    acceptance_criteria: list[Criterion] = Field(max_length=30)
    clarification_notes: list[Body] = Field(max_length=30)
    # Canonical template sections. Absent on requirements created before the standardized
    # template existed; those stay readable and are shown as unrecorded rather than invented.
    template: Template | None = None
    # Template 2.0 sections, authored by people. Absent means a version 1.0 requirement. They are
    # added only by the explicit upgrade, never by editing and never by a model.
    sections: Sections | None = None


class Rewrite(Content):
    """A rewrite proposal. A template, when given, must carry every section."""

    template: Proposed | None = None
    # A provider never writes the people-authored sections; the stored ones are carried over.
    sections: None = None


class Citation(Strict):
    segment_id: Short
    quote: Body


class Candidate(Strict):
    """What the extractor returns for one requirement: the template plus its citations.

    The flat title, description and note fields the rest of the pipeline stores are
    derived from this on the server, so a provider has one structure to fill, not two.
    """

    title: Short
    description: Body
    template: Proposed
    evidence: list[Citation] = Field(max_length=32)


class SessionSummary(Strict):
    session_title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=96)]
    summary: Body


class Extraction(SessionSummary):
    requirements: list[Candidate] = Field(max_length=100)


class Components(Strict):
    """Evaluator-supplied rubric components. The server computes the total."""

    source_grounding: int = Field(ge=0, le=40)
    semantic_faithfulness: int = Field(ge=0, le=30)
    specificity: int = Field(ge=0, le=20)
    assumption_independence: int = Field(ge=0, le=10)


class Assessment(Strict):
    index: int = Field(ge=0)
    components: Components
    alignment_reason: Body
    assumptions: list[Body] = Field(default_factory=list, max_length=20)
    unsupported_claims: list[Body] = Field(default_factory=list, max_length=20)
    clarification_questions: list[Body] = Field(default_factory=list, max_length=20)


class Assessments(Strict):
    assessments: list[Assessment] = Field(max_length=100)


class Groups(Strict):
    groups: list[list[int]]
    clarification_notes: dict[str, Body]


class Summary(Strict):
    summary: Body


class Guard(Strict):
    sequence: int = Field(ge=1)
    version: int = Field(ge=1)
    expected_status: Status


class Decision(Guard):
    status: Literal["approved", "rejected"]
    # Why the requirement was rejected. Required for a rejection and meaningless for an approval.
    reason: Body | None = None

    @model_validator(mode="after")
    def reason_matches_status(self):
        if self.status == "rejected" and not self.reason:
            raise ValueError("A reason is required to reject a requirement.")
        if self.status == "approved" and self.reason is not None:
            raise ValueError("A reason applies only to a rejection.")
        return self


class Revision(Guard):
    content: Content


class Instruction(Guard):
    instructions: Body


class Preferences(Strict):
    model: Short
    beam_size: int = Field(ge=1, le=10)
    vad_filter: bool
    # Optional so preference documents and clients written before multi-provider support
    # continue to work unchanged.
    provider: Short | None = None


class ProviderTest(Strict):
    provider: Short | None = None
    model: Short | None = None


class Problem(Exception):
    def __init__(self, message, code=400, category=None):
        self.message = message
        self.code = code
        self.category = category
        super().__init__(message)
