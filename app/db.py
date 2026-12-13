# -*- coding: utf-8 -*-
"""连接串与 Session。DATABASE_URL 只从环境变量读，缺省时用本机内嵌 PG 的默认值。"""
import os

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

DEFAULT_URL = "postgresql+psycopg2://postgres@127.0.0.1:55435/receivable_demo"


def database_url():
    return os.environ.get("DATABASE_URL", DEFAULT_URL)


_engine = None
_Session = None


def get_engine():
    global _engine
    if _engine is None:
        _engine = create_engine(database_url(), future=True)
    return _engine


def get_session():
    global _Session
    if _Session is None:
        _Session = sessionmaker(bind=get_engine(), future=True, expire_on_commit=False)
    return _Session()


def reset_engine():
    """换库（测试用）：清掉缓存的 engine/sessionmaker。"""
    global _engine, _Session
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _Session = None
