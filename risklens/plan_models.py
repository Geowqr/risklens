"""Typed request and immutable, server-generated steps."""
from dataclasses import dataclass
from typing import Literal
from pydantic import Field
from .risk_tools import Comparison


class PlanRequest(Comparison):
    dimensions: list[Literal["channel","product","region","vehicle_type","age_band"]] = Field(
        default_factory=list, max_length=5)
    anomaly: bool = False
    window: int = Field(default=6, ge=4, le=36)
    method: Literal["iqr","zscore"] = "iqr"
    trend_months: int = Field(default=2, ge=2, le=6)


@dataclass(frozen=True)
class Step:
    title: str
    tool: str
    args: dict
