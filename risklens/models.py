"""Typed contracts; no raw data or secrets in model state."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")
class ColumnDecision(Strict):
    source: str
    target: str
    scale: Literal[1, 10000] = 1
    missing: Literal["keep", "unknown", "exclude", "fill"] = "keep"
    fill_value: str = ""
    special_missing: bool = False
    kind: Literal["auto", "numeric", "category", "date", "identifier", "text"] = "auto"
class CellEdit(Strict):
    source: str
    row: int = Field(ge=2, le=100001)
    old_value: str = Field(max_length=500)
    value: str = Field(max_length=500)
    reason: str = Field(default="用户要求修正", max_length=250)
class Transform(Strict):
    op: Literal["year","month","day","copy","constant","drop","add","subtract","multiply","divide"]
    sources: list[str] = Field(default_factory=list, max_length=2)
    name: str = Field(default="", max_length=80)
    value: str = Field(default="", max_length=200)


class CorrectionPlan(Strict):
    transforms: list[Transform] = Field(default_factory=list, max_length=100)
    columns: list[ColumnDecision] = Field(max_length=100)
    flexible: bool = False
    cell_edits: list[CellEdit] = Field(default_factory=list, max_length=100)
    snapshot: str = Field(default="", max_length=30)
    currency: str = Field(default="CNY", max_length=12)
    cohort_confirmed: bool = False
    note: str = Field(default="", max_length=500)
    @model_validator(mode="after")
    def require_columns(self):
        if not self.columns and not self.flexible:
            raise ValueError("至少确认一个字段")
        return self
class MappingHint(Strict):
    source: str
    target: str
    reason: str = Field(max_length=250)
class MappingResponse(Strict):
    suggestions: list[MappingHint] = Field(max_length=100)
class MetricRequest(Strict):
    metric: str = Field(max_length=70)
    group_by: str = Field(default="month", max_length=40)
    months: list[str] | None = Field(default=None, max_length=36)
    channel: str | None = Field(default=None, max_length=80)
    region: str | None = Field(default=None, max_length=80)
    chart_type: Literal["kpi","line","bar","heatmap","table"] = "bar"
class Card(Strict):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,40}$")
    metric: str
    group_by: str = "month"
    chart_type: Literal["kpi","line","bar","heatmap","table"] = "bar"
    span: Literal[6,12] = 12
    explanation: str = Field(default="", max_length=500)
class DashboardPlan(Strict):
    title: str = Field(default="本次风险分析", max_length=80)
    cards: list[Card] = Field(min_length=1, max_length=8)
    description: str = Field(default="", max_length=1000)
class ReviewReceipt(Strict):
    artifact_id: str
    content_hash: str
    owner: str
    approved_at: str
