from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
Body = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Category = Literal["Functional", "Non-functional", "Constraint", "Business", "Interface", "Data"]
Status = Literal["pending", "approved", "rejected"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Criterion(Strict):
    description: Body
    origin: Literal["explicit", "suggested"]


class Content(Strict):
    title: Short
    category: Category
    description: Body
    acceptance_criteria: list[Criterion] = Field(max_length=30)
    clarification_notes: list[Body] = Field(max_length=30)


class Citation(Strict):
    segment_id: Short
    quote: Body


class Candidate(Content):
    evidence: list[Citation] = Field(max_length=32)


class SessionSummary(Strict):
    session_title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=96)]
    summary: Body


class Extraction(SessionSummary):
    requirements: list[Candidate] = Field(max_length=100)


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


class Revision(Guard):
    content: Content


class Instruction(Guard):
    instructions: Body


class Preferences(Strict):
    model: Short
    beam_size: int = Field(ge=1, le=10)
    vad_filter: bool


class Problem(Exception):
    def __init__(self, message, code=400):
        self.message = message
        self.code = code
        super().__init__(message)
