# -*- coding: utf-8 -*-
"""建表权归迁移：reset_and_migrate() 先 DROP SCHEMA 再 alembic upgrade head。

★ 与 Base.metadata.create_all 二选一（板上 #2059：两者并存会让买家先 pytest 再
   alembic upgrade 时 DuplicateTable）。本包一律走迁移建表，测试也走迁移，
   这样测的是迁移真正建出来的表，schema 漂移不会被放过。
"""
import os
import sys

from alembic import command
from alembic.config import Config
from sqlalchemy import text

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def alembic_config():
    cfg = Config(os.path.join(ROOT, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(ROOT, "alembic"))
    return cfg


def reset_and_migrate(engine):
    """DROP SCHEMA → upgrade head。

    ★ 必须给 DROP SCHEMA 设 lock_timeout：如果还有别的连接持有表锁（典型场景是
      verify 跑完断言后连接被池持有、随后又起 pytest 子进程去 reset），DROP SCHEMA
      会**永久等待**，表现为「测试卡住不动」而不是报错。父子进程互等就是死锁。
      设 5 秒超时后它会干净地报 lock timeout，读起来是「还有连接没释放」，
      而不是一个没法排查的挂死。
    """
    with engine.begin() as conn:
        conn.execute(text("SET LOCAL lock_timeout = '5s'"))
        conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    command.upgrade(alembic_config(), "head")
