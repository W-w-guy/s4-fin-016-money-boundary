# -*- coding: utf-8 -*-
"""seed：把「能走通一遍」的最小数据集灌进库，方便买家手动核对。

全部虚构：会员企业名一律以「示例」开头，流水户名故意造一个与分期企业不一致的，
用来演示「疑似代付」路径。金额一律以「分」为整数。

用法：python seed.py            （先 DROP SCHEMA + upgrade head，再灌）
"""
import os
import sys
import uuid
from datetime import date, datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from app import service                      # noqa: E402
from app.db import get_engine, get_session, reset_engine   # noqa: E402
from app.models import Receipt               # noqa: E402
from app.schema import reset_and_migrate     # noqa: E402

ORG = uuid.UUID("11111111-1111-4111-8111-111111111111")
SITE = uuid.UUID("22222222-2222-4222-8222-222222222222")
STAFF = uuid.UUID("33333333-3333-4333-8333-333333333333")


def main():
    reset_engine()
    eng = get_engine()
    reset_and_migrate(eng)
    sess = get_session()
    try:
        mk = lambda **kw: service.create_installment(
            sess, org_id=ORG, site_id=SITE, created_by=STAFF, **kw)

        # 四类客户自有收入各一期
        a = mk(member_org_name="示例会员企业甲公司", fee_type="membership_fee",
               period_no=1, amount_fen=120000, due_date=date(2026, 4, 1))
        mk(member_org_name="示例会员企业甲公司", fee_type="rent",
           period_no=1, amount_fen=300000, due_date=date(2026, 4, 5))
        mk(member_org_name="示例会员企业乙公司", fee_type="service_fee",
           period_no=1, amount_fen=50000, due_date=date(2026, 4, 10))
        mk(member_org_name="示例会员企业丙公司", fee_type="deposit",
           period_no=1, amount_fen=200000, due_date=date(2026, 4, 15))

        # 户名一致 → 自动核销
        r1 = Receipt(org_id=ORG, site_id=SITE, created_by=STAFF,
                     payer_name="示例会员企业甲公司", amount_fen=120000,
                     received_at=datetime.now(timezone.utc), reconcile_status="unmatched")
        sess.add(r1)
        sess.flush()
        service.reconcile_receipt(sess, org_id=ORG, site_id=SITE, created_by=STAFF,
                                  receipt=r1, installment=a)

        # 户名不一致 → 只落「疑似代付」建议，等财务确认
        b = mk(member_org_name="示例会员企业乙公司", fee_type="membership_fee",
               period_no=2, amount_fen=88000, due_date=date(2026, 5, 1))
        r2 = Receipt(org_id=ORG, site_id=SITE, created_by=STAFF,
                     payer_name="示例会员企业丁公司", amount_fen=88000,
                     received_at=datetime.now(timezone.utc), reconcile_status="unmatched")
        sess.add(r2)
        sess.flush()
        service.reconcile_receipt(sess, org_id=ORG, site_id=SITE, created_by=STAFF,
                                  receipt=r2, installment=b)

        # 投一条成交事件：必须被拒，且不产生回款计划
        service.handle_event(sess, org_id=ORG, site_id=SITE, created_by=STAFF,
                             event_name="deal.closed", payload={"deal_id": "D-DEMO-001"})

        sess.commit()
    finally:
        sess.close()

    from sqlalchemy import text
    with eng.connect() as c:
        n_inst = c.execute(text("select count(*) from receivable_installments")).scalar()
        n_sug = c.execute(text("select count(*) from payment_suggestions")).scalar()
        n_evt = c.execute(text("select count(*) from event_consumption_log "
                               "where disposition='rejected'")).scalar()
    print("seed OK：分期 %d 期 ｜ 待财务确认建议 %d 条 ｜ 被拒事件 %d 条" % (n_inst, n_sug, n_evt))
    return 0


if __name__ == "__main__":
    sys.exit(main())
