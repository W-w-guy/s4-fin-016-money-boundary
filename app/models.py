# -*- coding: utf-8 -*-
"""SQLAlchemy 2 模型：回款计划分期 / 银行流水 / 疑似代付建议 / 事件消费日志。

口径全部来自工单【本单范围】：
  · 本模块只记录客户自己的会籍费、租金、服务费与押金，不处理会员之间的任何资金；
  · fee_type 在数据库层用 CHECK 限定为四个值（接口层与服务层另外各自校验，三层互为兜底）；
  · 资源对接的成交事件不会被本模块消费（见 app/service.py::CONSUMED_EVENTS）；
  · 流水对方户名与分期所属企业不一致时，只落一条「疑似代付」建议，不自动核销。
所有业务表含统一字段 id(UUID)、org_id、site_id、created_at、created_by、updated_at、deleted_at。
金额一律以「分」存整数。
"""
import uuid
from datetime import date, datetime

from sqlalchemy import (CheckConstraint, Date, DateTime, ForeignKey, Index, Integer,
                        String, Text, text)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


# ★ 四个值逐字来自工单原文：会籍费、租金、服务费、押金
ALLOWED_FEE_TYPES = ("membership_fee", "rent", "service_fee", "deposit")
# 工单点名的、必须被三层拒绝的取值（会员之间的成交付款）
FORBIDDEN_FEE_TYPE = "deal_payment"

INSTALLMENT_STATUSES = ("pending", "paid", "voided")
RECEIPT_STATUSES = ("unmatched", "auto_matched", "suggested", "confirmed")
SUGGESTION_STATUSES = ("pending_finance_confirm", "confirmed", "rejected")


class Base(DeclarativeBase):
    pass


class AuditMixin:
    """统一字段。★ 用 mixin 而不是在类体里 **dict 展开（后者是 SyntaxError）。"""

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True,
                                           server_default=text("gen_random_uuid()"))
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False,
                                                 server_default=text("now()"))
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False,
                                                 server_default=text("now()"))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ReceivableInstallment(Base, AuditMixin):
    """回款计划的一期。fee_type 是资金边界的第一道闸：只允许客户自己的四类收入。"""

    __tablename__ = "receivable_installments"

    member_org_name: Mapped[str] = mapped_column(String(200), nullable=False)
    fee_type: Mapped[str] = mapped_column(String(32), nullable=False)
    period_no: Mapped[int] = mapped_column(Integer, nullable=False)
    amount_fen: Mapped[int] = mapped_column(Integer, nullable=False)
    due_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'pending'"))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        # ★ 数据库层闸门：即便有人绕过接口与服务层直接 INSERT，也只能是这四类
        CheckConstraint(
            "fee_type IN ('membership_fee','rent','service_fee','deposit')",
            name="ck_installment_fee_type"),
        CheckConstraint("amount_fen > 0", name="ck_installment_amount_positive"),
        CheckConstraint("status IN ('pending','paid','voided')", name="ck_installment_status"),
        Index("ix_installment_org_due", "org_id", "due_date"),
    )


class Receipt(Base, AuditMixin):
    """银行流水。payer_name 是**流水对方户名**，用来与分期所属企业核对。"""

    __tablename__ = "receipts"

    payer_name: Mapped[str] = mapped_column(String(200), nullable=False)
    amount_fen: Mapped[int] = mapped_column(Integer, nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reconcile_status: Mapped[str] = mapped_column(String(16), nullable=False,
                                                 server_default=text("'unmatched'"))
    matched_installment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("receivable_installments.id"), nullable=True)

    __table_args__ = (
        CheckConstraint("reconcile_status IN ('unmatched','auto_matched','suggested','confirmed')",
                        name="ck_receipt_status"),
        CheckConstraint("amount_fen > 0", name="ck_receipt_amount_positive"),
    )


class PaymentSuggestion(Base, AuditMixin):
    """疑似代付建议。户名与分期企业不一致时只落这里，**不动分期的核销状态**。"""

    __tablename__ = "payment_suggestions"

    receipt_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True),
                                                  ForeignKey("receipts.id"), nullable=False)
    installment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True),
                                                      ForeignKey("receivable_installments.id"),
                                                      nullable=False)
    payer_name: Mapped[str] = mapped_column(String(200), nullable=False)
    member_org_name: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False,
                                        server_default=text("'pending_finance_confirm'"))
    confirmed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    confirm_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint("status IN ('pending_finance_confirm','confirmed','rejected')",
                        name="ck_suggestion_status"),
        # ★ 财务确认必须留说明：status=confirmed 时 confirm_note 不能为空
        CheckConstraint("status <> 'confirmed' OR (confirm_note IS NOT NULL "
                        "AND length(btrim(confirm_note)) > 0)",
                        name="ck_suggestion_confirm_note"),
    )


class EventConsumptionLog(Base, AuditMixin):
    """事件消费日志：被接受的事件记 accepted，被拒的记 rejected 并写明原因。

    存在两个目的：① AC2 要能证明 deal.closed 是「明确拒绝」而不是「悄悄丢了」；
    ② 排查时能看出哪个事件触发了什么。
    """

    __tablename__ = "event_consumption_log"

    event_name: Mapped[str] = mapped_column(String(64), nullable=False)
    disposition: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint("disposition IN ('accepted','rejected')", name="ck_event_disposition"),
        Index("ix_event_name", "event_name"),
    )
