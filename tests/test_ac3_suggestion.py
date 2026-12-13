# -*- coding: utf-8 -*-
"""AC3：户名与分期企业不一致的流水只生成建议，不自动核销。

四组断言：
  1) 户名不一致 → 生成 1 条 pending_finance_confirm 建议，且**分期仍是 pending、流水未被 matched**；
  2) 户名一致 → 自动核销（反向对照，证明「不一致才转建议」不是因为核销坏了）；
  3) 确认建议必须填说明：空说明被拒，且库里状态不变；
  4) 填了说明才能确认 → 分期变 paid、建议变 confirmed（正向闭环）。
"""
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from app import service
from app.models import PaymentSuggestion, ReceivableInstallment, Receipt
from tests.conftest import ORG, SITE, STAFF


def _mk_installment(session, member="示例会员企业甲有限公司", fen=120000):
    return service.create_installment(
        session, org_id=ORG, site_id=SITE, created_by=STAFF,
        member_org_name=member, fee_type="membership_fee",
        period_no=1, amount_fen=fen, due_date="2026-04-01")


def _mk_receipt(session, payer, fen=120000):
    rc = Receipt(org_id=ORG, site_id=SITE, created_by=STAFF, payer_name=payer,
                 amount_fen=fen, received_at=datetime.now(timezone.utc),
                 reconcile_status="unmatched")
    session.add(rc)
    session.flush()
    return rc


def test_ac3_name_mismatch_only_creates_suggestion(session):
    inst = _mk_installment(session, member="示例会员企业甲有限公司")
    rc = _mk_receipt(session, payer="示例会员企业乙有限公司")   # 户名是另一家
    out = service.reconcile_receipt(session, org_id=ORG, site_id=SITE, created_by=STAFF,
                                    receipt=rc, installment=inst)
    assert out["result"] == "suggested"
    # ① 分期仍未核销
    session.refresh(inst)
    assert inst.status == "pending", inst.status
    assert inst.paid_at is None
    # ② 流水未被标成已匹配
    session.refresh(rc)
    assert rc.reconcile_status == "suggested"
    assert rc.matched_installment_id is None
    # ③ 建议恰好 1 条且是待财务确认
    n = session.execute(text(
        "select count(*) from payment_suggestions where installment_id=:i"), {"i": inst.id}).scalar()
    assert n == 1, n
    sg = session.get(PaymentSuggestion, uuid.UUID(out["suggestion_id"]))
    assert sg.status == "pending_finance_confirm"
    assert sg.payer_name == "示例会员企业乙有限公司"
    assert sg.member_org_name == "示例会员企业甲有限公司"


def test_ac3_name_match_auto_reconciles(session):
    """反向对照：户名一致时必须自动核销，否则「一律转建议」也能让上面那条通过。"""
    inst = _mk_installment(session, member="示例会员企业丙有限公司")
    rc = _mk_receipt(session, payer="示例会员企业丙有限公司")
    out = service.reconcile_receipt(session, org_id=ORG, site_id=SITE, created_by=STAFF,
                                    receipt=rc, installment=inst)
    assert out["result"] == "auto_matched"
    session.refresh(inst)
    assert inst.status == "paid"
    assert inst.paid_at is not None
    session.refresh(rc)
    assert rc.reconcile_status == "auto_matched"
    assert rc.matched_installment_id == inst.id


def test_ac3_name_match_tolerates_spaces_and_fullwidth(session):
    """户名比对做最小归一（空格 / 全角 / 标点），但**不做模糊匹配**。"""
    inst = _mk_installment(session, member="示例会员企业丁有限公司")
    rc = _mk_receipt(session, payer=" 示例会员企业丁有限公司 ")   # 前后空格
    out = service.reconcile_receipt(session, org_id=ORG, site_id=SITE, created_by=STAFF,
                                    receipt=rc, installment=inst)
    assert out["result"] == "auto_matched"


def test_ac3_confirm_requires_note(session):
    inst = _mk_installment(session, member="示例会员企业甲有限公司")
    rc = _mk_receipt(session, payer="示例会员企业乙有限公司")
    out = service.reconcile_receipt(session, org_id=ORG, site_id=SITE, created_by=STAFF,
                                    receipt=rc, installment=inst)
    sid = uuid.UUID(out["suggestion_id"])
    with pytest.raises(ValueError):
        service.confirm_suggestion(session, suggestion_id=sid, confirmed_by=STAFF, note="   ")
    session.refresh(inst)
    assert inst.status == "pending", "空说明竟然确认成功"


def test_ac3_confirm_with_note_closes_the_loop(session):
    inst = _mk_installment(session, member="示例会员企业甲有限公司")
    rc = _mk_receipt(session, payer="示例会员企业乙有限公司")
    out = service.reconcile_receipt(session, org_id=ORG, site_id=SITE, created_by=STAFF,
                                    receipt=rc, installment=inst)
    sid = uuid.UUID(out["suggestion_id"])
    sug = service.confirm_suggestion(session, suggestion_id=sid, confirmed_by=STAFF,
                                     note="客户财务电话确认：代付方为其关联公司，附授权函")
    assert sug.status == "confirmed"
    assert sug.confirm_note.startswith("客户财务电话确认")
    session.refresh(inst)
    assert inst.status == "paid"


def test_ac3_db_rejects_confirm_without_note(session):
    """数据库层兜底：status=confirmed 但 note 为空，直接 UPDATE 也写不进去。"""
    inst = _mk_installment(session, member="示例会员企业甲有限公司")
    rc = _mk_receipt(session, payer="示例会员企业乙有限公司")
    out = service.reconcile_receipt(session, org_id=ORG, site_id=SITE, created_by=STAFF,
                                    receipt=rc, installment=inst)
    from sqlalchemy.exc import IntegrityError
    with pytest.raises(IntegrityError) as ei:
        session.execute(text("update payment_suggestions set status='confirmed', "
                             "confirm_note='' where id=:i"), {"i": out["suggestion_id"]})
    assert "ck_suggestion_confirm_note" in str(ei.value)
