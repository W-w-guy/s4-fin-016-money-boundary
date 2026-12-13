# -*- coding: utf-8 -*-
"""服务层 —— 资金边界的**第二层**。

三件事各自独立可测：
  1) create_installment(): fee_type 白名单校验（不依赖 Pydantic，也拦得住直接调服务层的调用方）；
  2) handle_event(): 只消费本模块的事件；成交类事件（deal.closed）明确拒绝并留日志；
  3) reconcile_receipt(): 户名与分期企业一致才自动核销；不一致只落「疑似代付」建议，
     且必须由财务确认并填写说明才转正（见 confirm_suggestion）。

★ 为什么服务层还要再校验一次 fee_type：接口层的 Literal 只保护 HTTP 入口。
  定时任务、脚本、别的模块直接 import 本模块时走的是服务层，那才是真实调用路径。
  只靠接口层校验 = 自己给自己发通行证（板上 #2168「启动清空数据」是同类教训）。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (ALLOWED_FEE_TYPES, EventConsumptionLog, PaymentSuggestion,
                        ReceivableInstallment, Receipt)


class FeeTypeNotAllowed(ValueError):
    """fee_type 不在客户自有收入四类之内。"""


class SuggestionStateError(ValueError):
    """建议状态不允许该操作（重复确认 / 已驳回再确认）。"""


# ★ 本模块只消费这一个命名空间的事件；资源对接的成交事件不在其中。
CONSUMED_EVENTS = frozenset({"billing.installment_due", "billing.installment_paid"})
# 工单点名的成交事件：必须明确拒绝，不能静默丢弃
REJECTED_BY_DESIGN = frozenset({"deal.closed", "deal.won", "deal.paid", "match.deal_closed"})


def create_installment(sess: Session, *, org_id, site_id, created_by, member_org_name: str,
                       fee_type: str, period_no: int, amount_fen: int, due_date,
                       note: str | None = None) -> ReceivableInstallment:
    """创建一期回款计划。fee_type 必须是客户自有收入的四类之一。"""
    if fee_type not in ALLOWED_FEE_TYPES:
        raise FeeTypeNotAllowed(
            "fee_type=%r 不属于本模块可记录的收入类型；只允许 %s。"
            "会员之间的成交付款（含 deal_payment）不在本模块处理范围内。"
            % (fee_type, "/".join(ALLOWED_FEE_TYPES)))
    if amount_fen <= 0:
        raise ValueError("amount_fen 必须为正整数（单位：分）")
    inst = ReceivableInstallment(
        org_id=org_id, site_id=site_id, created_by=created_by,
        member_org_name=member_org_name, fee_type=fee_type, period_no=period_no,
        amount_fen=amount_fen, due_date=due_date, status="pending", note=note)
    sess.add(inst)
    sess.flush()
    return inst


def handle_event(sess: Session, *, org_id, site_id, created_by, event_name: str,
                 payload: dict | None = None) -> tuple[str, str]:
    """处理一条外部事件，返回 (disposition, reason)。

    只有 CONSUMED_EVENTS 里的事件会真正生成回款计划；成交类事件记 rejected 并且
    **一行分期都不创建**。这条边界是硬性的：本模块只记录客户自己的收入。
    """
    if event_name in CONSUMED_EVENTS:
        sess.add(EventConsumptionLog(org_id=org_id, site_id=site_id, created_by=created_by,
                                     event_name=event_name, disposition="accepted",
                                     reason="in CONSUMED_EVENTS",
                                     payload_json=json.dumps(payload, ensure_ascii=False)))
        sess.flush()
        return "accepted", "in CONSUMED_EVENTS"

    reason = ("成交类事件不属于本模块消费范围（会员之间的资金不由本模块处理）"
              if event_name in REJECTED_BY_DESIGN
              else "未知事件类型，未在本模块的消费白名单内")
    sess.add(EventConsumptionLog(org_id=org_id, site_id=site_id, created_by=created_by,
                                 event_name=event_name, disposition="rejected", reason=reason,
                                 payload_json=json.dumps(payload, ensure_ascii=False)))
    sess.flush()
    return "rejected", reason


def _norm_name(s: str) -> str:
    """户名比对前做最小归一：去空白、去全角半角差异、去常见标点。不做模糊匹配。"""
    out = []
    for ch in (s or ""):
        if ch.isspace():
            continue
        if ch in "（）()·.．,，、-_—":
            continue
        if "Ａ" <= ch <= "Ｚ":
            ch = chr(ord(ch) - 0xFEE0)
        elif "ａ" <= ch <= "ｚ":
            ch = chr(ord(ch) - 0xFEE0)
        out.append(ch)
    return "".join(out).lower()


def reconcile_receipt(sess: Session, *, org_id, site_id, created_by, receipt: Receipt,
                      installment: ReceivableInstallment) -> dict:
    """把一条流水与一期计划核对。

    · 户名一致 → 自动核销：流水置 auto_matched，分期置 paid；
    · 户名不一致 → 只落一条「疑似代付」建议（pending_finance_confirm），
      **流水与分期都不改状态**，必须由财务确认后才动（见 confirm_suggestion）。
    返回 {"result": "auto_matched"|"suggested", ...} 便于断言。
    """
    same = _norm_name(receipt.payer_name) == _norm_name(installment.member_org_name)
    if same:
        receipt.reconcile_status = "auto_matched"
        receipt.matched_installment_id = installment.id
        installment.status = "paid"
        installment.paid_at = datetime.now(timezone.utc)
        sess.flush()
        return {"result": "auto_matched", "receipt_id": str(receipt.id),
                "installment_id": str(installment.id),
                "payer_name": receipt.payer_name,
                "member_org_name": installment.member_org_name}

    sug = PaymentSuggestion(org_id=org_id, site_id=site_id, created_by=created_by,
                            receipt_id=receipt.id, installment_id=installment.id,
                            payer_name=receipt.payer_name,
                            member_org_name=installment.member_org_name,
                            status="pending_finance_confirm")
    sess.add(sug)
    receipt.reconcile_status = "suggested"
    sess.flush()
    return {"result": "suggested", "suggestion_id": str(sug.id),
            "receipt_id": str(receipt.id), "installment_id": str(installment.id),
            "payer_name": receipt.payer_name, "member_org_name": installment.member_org_name,
            "installment_status": installment.status}


def confirm_suggestion(sess: Session, *, suggestion_id, confirmed_by, note: str,
                       accept: bool = True) -> PaymentSuggestion:
    """财务确认（或驳回）一条疑似代付建议。必须填写说明。"""
    sug = sess.get(PaymentSuggestion, suggestion_id)
    if sug is None:
        raise LookupError("建议不存在：%s" % suggestion_id)
    if sug.status != "pending_finance_confirm":
        raise SuggestionStateError("建议当前状态 %r，不允许重复处理" % sug.status)
    if not (note or "").strip():
        raise ValueError("财务确认必须填写说明（confirm_note）")
    if accept:
        sug.status = "confirmed"
        sug.confirmed_by = confirmed_by
        sug.confirm_note = note.strip()
        inst = sess.get(ReceivableInstallment, sug.installment_id)
        rc = sess.get(Receipt, sug.receipt_id)
        if inst is not None:
            inst.status = "paid"
            inst.paid_at = datetime.now(timezone.utc)
        if rc is not None:
            rc.reconcile_status = "confirmed"
            rc.matched_installment_id = sug.installment_id
    else:
        sug.status = "rejected"
        sug.confirmed_by = confirmed_by
        sug.confirm_note = note.strip()
        rc = sess.get(Receipt, sug.receipt_id)
        if rc is not None:
            rc.reconcile_status = "unmatched"
            rc.matched_installment_id = None
    sess.flush()
    return sug


def pending_suggestions(sess: Session, org_id):
    q = select(PaymentSuggestion).where(PaymentSuggestion.org_id == org_id,
                                        PaymentSuggestion.status == "pending_finance_confirm",
                                        PaymentSuggestion.deleted_at.is_(None))
    return list(sess.execute(q).scalars())
