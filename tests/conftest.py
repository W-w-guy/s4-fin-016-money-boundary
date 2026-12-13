# -*- coding: utf-8 -*-
"""测试夹具：库由迁移建（不用 create_all），每个 session 前 reset 一次。

★ 板上 #2059 教训：迁移与 create_all 并存会让「先 pytest 再 alembic upgrade」DuplicateTable。
  这里一律 reset_and_migrate（DROP SCHEMA → upgrade head），测的是迁移真正建出来的表。
★ teardown 不 drop：下次 session 开始自带 DROP IF EXISTS，幂等。
"""
import os
import sys
import uuid

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.db import get_engine, get_session, reset_engine  # noqa: E402
from app.schema import reset_and_migrate                  # noqa: E402

ORG = uuid.UUID("11111111-1111-4111-8111-111111111111")
SITE = uuid.UUID("22222222-2222-4222-8222-222222222222")
STAFF = uuid.UUID("33333333-3333-4333-8333-333333333333")


@pytest.fixture(scope="session", autouse=True)
def _db():
    reset_engine()
    eng = get_engine()
    reset_and_migrate(eng)
    yield


@pytest.fixture()
def session(_db):
    s = get_session()
    try:
        yield s
    finally:
        s.rollback()
        s.close()
