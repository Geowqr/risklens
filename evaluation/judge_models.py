"""Versioned, strict output contract for the independent grader."""
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field

Score = Annotated[int, Field(strict=True, ge=0, le=4)]
WEIGHTS = dict(task=25, tools=15, facts=25, domain=20, citation=10, quality=5)


class Scores(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task: Score
    tools: Score | None = None
    facts: Score
    domain: Score
    citation: Score | None = None
    quality: Score


class Issue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    severity: Literal["low", "medium", "high"]
    quote: str
    reason: str


class Verdict(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scores: Scores
    issues: list[Issue]
    summary: str = Field(min_length=1)
