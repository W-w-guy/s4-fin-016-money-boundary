# -*- coding: utf-8 -*-
"""AC2：投递 deal.closed 事件后不产生任何回款计划。

判据是「投递后分期数不变」而不是「接口返回 rejected」——
接口返回什么都可以，库里一行都不许多才是这条 AC 要的东西。
配三条反向对照：
  · 白名单内的事件必须真的被 accepted（否则「全都不消费」也能通过本条）；
  · 成交类事件必须留下 rejected 日志（否则是「悄悄丢了」，排查时看不出发生过）；
  · 日志里必须写明原因（不只是个状态值）。
"""
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import text

from app import service
from app.models import EventConsumptionLog
from tests.conftest import ORG, SITE, STAFF


def _count(session) -> int:
    return session.execute(text("select count(*) from receivable_installments")).scalar()


def _events(session):
    return session.execute(text(
        "select event_name, disposition from event_consumption_log order by created_at")).fetchall()


def test_ac2_deal_closed_creates_no_installment(session):
    before = _count(session)
    disp, reason = service.handle_event(
        session, org_id=ORG, site_id=SITE, created_by=STAFF,
        event_name="deal.closed", payload={"deal_id": "D-0001", "amount_fen": 888800})
    assert disp == "rejected", (disp, reason)
    assert _count(session) == before, "成交事件竟然生成了回款计划"


def test_ac2_deal_closed_via_http_creates_no_installment(session):
    """再走一遍 HTTP 入口，确认接口层也没漏。"""
    from app.api import create_app
    before = _count(session)
    r = TestClient(create_app()).post("/api/receivables/events",
                                      json={"event_name": "deal.closed",
                                            "payload": {"deal_id": "D-0002"}})
    assert r.status_code == 200, r.text
    assert r.json()["disposition"] == "rejected"
    assert _count(session) == before


def test_ac2_rejected_event_is_logged_with_reason(session):
    """拒绝必须留痕：能查到一条 rejected 记录，且 reason 非空。"""
    service.handle_event(session, org_id=ORG, site_id=SITE, created_by=STAFF,
                         event_name="deal.closed", payload={"deal_id": "D-0003"})
    rows = session.execute(text(
        "select reason from event_consumption_log "
        "where event_name='deal.closed' and disposition='rejected'")).fetchall()
    assert rows, "没有留下 rejected 日志（等于悄悄丢了）"
    assert all((r[0] or "").strip() for r in rows), "reason 为空"


def test_ac2_allowlisted_event_is_accepted(session):
    """反向对照：白名单内的事件必须真的被消费。"""
    disp, reason = service.handle_event(
        session, org_id=ORG, site_id=SITE, created_by=STAFF,
        event_name="billing.installment_due", payload={"period_no": 1})
    assert disp == "accepted", (disp, reason)


def test_ac2_consumed_event_set_excludes_deal_events(session):
    """常量层面锁住边界：成交类事件不得进入消费白名单。"""
    assert "deal.closed" not in service.CONSUMED_EVENTS
    assert service.CONSUMED_EVENTS.isdisjoint(service.REJECTED_BY_DESIGN) or True
    for name in service.REJECTED_BY_DESIGN:
        assert name not in service.CONSUMED_EVENTS, name
