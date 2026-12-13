# -*- coding: utf-8 -*-
"""AC1：以 fee_type=deal_payment 创建分期，在接口、服务、数据库三层均被拒。

三条测试**分别只走一层**，互不依赖：
  test_ac1_api_layer_rejects_*   只打 HTTP，断言 422，且断言库里一行都没多；
  test_ac1_service_layer_rejects 绕过 Pydantic，直接调服务层，断言抛 FeeTypeNotAllowed；
  test_ac1_db_layer_rejects      绕过 Python 校验，直接 INSERT，断言 IntegraceError。

★ 为什么必须分三层各写一条：只测接口层的话，服务层被删掉也全绿；
  只测服务层的话，数据库 CHECK 被删掉也全绿（AC1 原文要求「三层均被拒」）。
"""
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app import service
from app.models import ALLOWED_FEE_TYPES, FORBIDDEN_FEE_TYPE, ReceivableInstallment
from tests.conftest import ORG, SITE, STAFF

NS = uuid.UUID("00000000-0000-0000-0000-000000002882")


def _count(session) -> int:
    return session.execute(text("select count(*) from receivable_installments")).scalar()


# ---------------- 第 1 层：接口层（Pydantic Literal → 422） ----------------
def test_ac1_api_layer_rejects_forbidden_fee_type(session):
    from app.api import create_app
    before = _count(session)
    client = TestClient(create_app())
    r = client.post("/api/receivables/installments", json={
        "member_org_name": "示例会员企业甲有限公司",
        "fee_type": FORBIDDEN_FEE_TYPE,
        "period_no": 1,
        "amount_fen": 100000,
        "due_date": "2026-04-01",
    })
    assert r.status_code == 422, r.text
    # 断言库里真的没多一行（不是「接口返回错但数据已落」）
    assert _count(session) == before


def test_ac1_api_layer_accepts_all_four_allowed_types(session):
    """反向对照：四个合法值必须都能过。否则「全拒」也能通过上面那条。"""
    from app.api import create_app
    client = TestClient(create_app())
    for i, ft in enumerate(ALLOWED_FEE_TYPES, start=1):
        r = client.post("/api/receivables/installments", json={
            "member_org_name": "示例会员企业乙有限公司",
            "fee_type": ft, "period_no": i, "amount_fen": 50000 + i,
            "due_date": "2026-05-0%d" % i,
        })
        assert r.status_code == 201, (ft, r.text)
        assert r.json()["fee_type"] == ft


# ---------------- 第 2 层：服务层（绕过 Pydantic） ----------------
def test_ac1_service_layer_rejects_forbidden_fee_type(session):
    before = _count(session)
    with pytest.raises(service.FeeTypeNotAllowed) as ei:
        service.create_installment(session, org_id=ORG, site_id=SITE, created_by=STAFF,
                                   member_org_name="示例会员企业甲有限公司",
                                   fee_type=FORBIDDEN_FEE_TYPE, period_no=1,
                                   amount_fen=100000, due_date="2026-04-01")
    assert FORBIDDEN_FEE_TYPE in str(ei.value) or "不属于本模块" in str(ei.value)
    assert _count(session) == before


def test_ac1_service_layer_accepts_allowed_types(session):
    for i, ft in enumerate(ALLOWED_FEE_TYPES, start=1):
        inst = service.create_installment (
            session, org_id=ORG, site_id=SITE, created_by=STAFF,
            member_org_name="示例会员企业丙有限公司", fee_type=ft, period_no=i,
            amount_fen=10000 + i, due_date="2026-06-0%d" % i)
        assert inst.fee_type == ft


# ---------------- 第 3 层：数据库 CHECK（绕过全部 Python 校验） ----------------
def test_ac1_db_layer_rejects_forbidden_fee_type(session):
    """直接用 SQL INSERT，不经过任何 Python 校验函数。"""
    with pytest.raises(IntegrityError) as ei:
        session.execute(text(
            "INSERT INTO receivable_installments "
            "(org_id, site_id, created_by, member_org_name, fee_type, period_no, "
            " amount_fen, due_date, status) "
            "VALUES (:o, :s, :c, '示例会员企业甲有限公司', :ft, 9, 100000, '2026-04-01', 'pending')"),
            {"o": ORG, "s": SITE, "c": STAFF, "ft": FORBIDDEN_FEE_TYPE})
        session.flush()
    msg = str(ei.value)
    assert "ck_installment_fee_type" in msg, msg[:300]


def test_ac1_db_layer_check_constraint_exists_in_catalog(session):
    """不看 ORM 声明、不看迁移文件，直接问库：这个 CHECK 真的存在，且四个值逐字正确。"""
    row = session.execute(text(
        "select pg_get_constraintdef(oid) from pg_constraint "
        "where conname='ck_installment_fee_type'")).scalar()
    assert row, "库里找不到 ck_installment_fee_type"
    for v in ALLOWED_FEE_TYPES:
        assert v in row, (v, row)
    assert FORBIDDEN_FEE_TYPE not in row
