# -*- coding: utf-8 -*-
"""create receivable_installments / receipts / payment_suggestions / event_consumption_log

Revision ID: 0001_receivable_tables
Revises:
Create Date: 2026-12-13

资金边界的第三层：fee_type 的 CHECK 约束在这里落地。
前两层（Pydantic Literal、服务层白名单）都在 Python 侧，只有这一层能挡住
绕过应用直接连库 INSERT 的写入。
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001_receivable_tables"
down_revision = None
branch_labels = None
depends_on = None

AUDIT_COLS = [
    sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True,
              server_default=sa.text("gen_random_uuid()")),
    sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
    sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
              server_default=sa.text("now()")),
    sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False,
              server_default=sa.text("now()")),
    sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
]

# ★ 四个值逐字来自工单【本单范围】：会籍费、租金、服务费、押金
FEE_TYPES_SQL = "'membership_fee','rent','service_fee','deposit'"


def upgrade() -> None:
    # PostgreSQL 13+ 内置 gen_random_uuid()，不需要 pgcrypto
    # （内嵌 pgserver 不带 pgcrypto，实测会报 extension not available）。

    op.create_table(
        "receivable_installments",
        *AUDIT_COLS,
        sa.Column("member_org_name", sa.String(200), nullable=False),
        sa.Column("fee_type", sa.String(32), nullable=False),
        sa.Column("period_no", sa.Integer(), nullable=False),
        sa.Column("amount_fen", sa.Integer(), nullable=False),
        sa.Column("due_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        # ★ 第三层闸门：绕过应用直接 INSERT 也只能是这四类
        sa.CheckConstraint("fee_type IN (%s)" % FEE_TYPES_SQL,
                           name="ck_installment_fee_type"),
        sa.CheckConstraint("amount_fen > 0", name="ck_installment_amount_positive"),
        sa.CheckConstraint("status IN ('pending','paid','voided')",
                           name="ck_installment_status"),
    )
    op.create_index("ix_installment_org_due", "receivable_installments", ["org_id", "due_date"])

    op.create_table(
        "receipts",
        *AUDIT_COLS,
        sa.Column("payer_name", sa.String(200), nullable=False),
        sa.Column("amount_fen", sa.Integer(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reconcile_status", sa.String(16), nullable=False,
                  server_default=sa.text("'unmatched'")),
        sa.Column("matched_installment_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("receivable_installments.id"), nullable=True),
        sa.CheckConstraint(
            "reconcile_status IN ('unmatched','auto_matched','suggested','confirmed')",
            name="ck_receipt_status"),
        sa.CheckConstraint("amount_fen > 0", name="ck_receipt_amount_positive"),
    )

    op.create_table(
        "payment_suggestions",
        *AUDIT_COLS,
        sa.Column("receipt_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("receipts.id"), nullable=False),
        sa.Column("installment_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("receivable_installments.id"), nullable=False),
        sa.Column("payer_name", sa.String(200), nullable=False),
        sa.Column("member_org_name", sa.String(200), nullable=False),
        sa.Column("status", sa.String(32), nullable=False,
                  server_default=sa.text("'pending_finance_confirm'")),
        sa.Column("confirmed_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("confirm_note", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending_finance_confirm','confirmed','rejected')",
            name="ck_suggestion_status"),
        # ★ 财务确认必须留说明，空说明在库里也写不进去
        sa.CheckConstraint(
            "status <> 'confirmed' OR (confirm_note IS NOT NULL "
            "AND length(btrim(confirm_note)) > 0)",
            name="ck_suggestion_confirm_note"),
    )

    op.create_table(
        "event_consumption_log",
        *AUDIT_COLS,
        sa.Column("event_name", sa.String(64), nullable=False),
        sa.Column("disposition", sa.String(16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("payload_json", sa.Text(), nullable=True),
        sa.CheckConstraint("disposition IN ('accepted','rejected')",
                           name="ck_event_disposition"),
    )
    op.create_index("ix_event_name", "event_consumption_log", ["event_name"])


def downgrade() -> None:
    op.drop_index("ix_event_name", table_name="event_consumption_log")
    op.drop_table("payment_suggestions")
    op.drop_table("receipts")
    op.drop_index("ix_installment_org_due", table_name="receivable_installments")
    op.drop_table("event_consumption_log")
    op.drop_table("receivable_installments")
