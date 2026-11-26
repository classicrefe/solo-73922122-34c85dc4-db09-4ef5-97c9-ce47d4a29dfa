"""请求/响应模型（带 Swagger 示例，方便从 /docs 直接演示）。"""
from __future__ import annotations

from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, Field, WithJsonSchema

from .decimal_math import to_decimal

# API 线上格式仍是 JSON number；Decimal 只用于服务端精确核算与文本持久化。
DecimalNumber = Annotated[
    Decimal,
    BeforeValidator(to_decimal),
    WithJsonSchema({"type": "number"}),
]


class ExhibitIn(BaseModel):
    code: str = Field(min_length=1, max_length=64, examples=["scroll-a"])
    name: str = Field(min_length=1, max_length=200, examples=["山水画卷 A"])
    daily_quota: DecimalNumber = Field(
        ge=Decimal("0"),
        examples=[100.0],
        description="当天光照额度（如 lux·h）；按录入十进制值精确核算",
    )


class SessionIn(BaseModel):
    code: str = Field(min_length=1, max_length=64, examples=["S1"])
    seq: int = Field(ge=1, le=18, examples=[1], description="场次顺序 1-18")
    mandatory: bool = Field(default=False, examples=[True], description="是否必开灯")
    estimates: dict[str, DecimalNumber] = Field(
        default_factory=dict,
        examples=[{"scroll-a": 20.0, "album-b": 10.0}],
        description="全程亮灯对每件展品的预计用量，键为展品编码",
    )


class LightingRecordIn(BaseModel):
    session_code: str = Field(min_length=1, examples=["S1"])
    amounts: dict[str, DecimalNumber] | None = Field(
        default=None,
        examples=[{"scroll-a": 25.0, "album-b": 8.0}],
        description="实测读数；缺省表示按该场预计用量记账",
    )
    note: str | None = Field(default=None, examples=["补录：开馆前实测"])


class SessionOut(BaseModel):
    code: str
    seq: int
    mandatory: bool
    estimates: dict[str, DecimalNumber]
    status: str  # completed / pending
    in_plan: str | None  # mandatory / optional / None


class ExhibitStatus(BaseModel):
    code: str
    name: str
    daily_quota: DecimalNumber
    used: DecimalNumber
    committed_mandatory: DecimalNumber
    remaining: DecimalNumber
    over_quota: bool


class PlanItem(BaseModel):
    session_code: str
    seq: int
    kind: str  # mandatory / optional


class PlanOut(BaseModel):
    id: int
    day: str
    status: str
    reason: str | None
    items: list[PlanItem]


class PlanResult(BaseModel):
    plan_status: str  # active / withdrawn
    plan: PlanOut | None
    over_quota_exhibits: list[ExhibitStatus]
