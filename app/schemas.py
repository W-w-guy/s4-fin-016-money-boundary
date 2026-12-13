# -*- coding: utf-8 -*-
"""Pydantic v2 schema —— 资金边界的**第一层**（接口层）。

fee_type 用 Literal 而不是 str + 事后判断：这样非法取值在请求解析阶段就被 FastAPI
拦成 422，请求体根本进不到服务层。三层（接口 Literal / 服务层白名单 / 数据库 CHECK）
互为兜底，任一层都能单独挡住 deal_payment。
"""
from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

# ★ 四个值逐字来自工单【本单范围】
FeeType = Literal["membership_fee", "rent", "service_fee", "deposit"]


class InstallmentCreate(BaseModel):
    """创建一期回款计划。"""

    model_config = ConfigDict(extra="forbid")

    member_org_name: Annotated[str, Field(min_length=1, max_length=200)]
    fee_type: FeeType
    period_no: Annotated[int, Field(ge=1, le=120)]
    amount_fen: Annotated[int, Field(gt=0, description="金额以「分」为单位的整数")]
    due_date: date
    note: str | None = None


class ReceiptCreate(BaseModel):
    """登记一条银行流水。payer_name 是流水上的对方户名。"""

    model_config = ConfigDict(extra="forbid")

    payer_name: Annotated[str, Field(min_length=1, max_length=200)]
    amount_fen: Annotated[int, Field(gt=0)]
    received_at: str
    installment_id: UUID | None = None


class SuggestionConfirm(BaseModel):
    """财务确认疑似代付。note 必填——不填说明等于没确认。"""

    model_config = ConfigDict(extra="forbid")

    note: Annotated[str, Field(min_length=1, max_length=1000)]

    @field_validator("note")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("确认说明不能是空白")
        return v.strip()


class EventIn(BaseModel):
    """外部投递的事件。名称不做限制——由服务层判定是否属于本模块消费范围。"""

    model_config = ConfigDict(extra="forbid")

    event_name: Annotated[str, Field(min_length=1, max_length=64)]
    payload: dict | None = None
