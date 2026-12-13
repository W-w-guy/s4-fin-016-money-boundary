# -*- coding: utf-8 -*-
"""FastAPI 路由 —— 三层校验的入口层。

路由只做「解析 → 调服务层 → 返回」，不在这里写业务判断：
fee_type 的合法性由 Pydantic 的 Literal 拦住（422），服务层再兜一次，
数据库 CHECK 是最后一层。三层各自独立，任一层被绕开其余两层仍然拦得住。
"""
from __future__ import annotations

import uuid

from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy.orm import Session

from app.db import get_session
from app.models import Receipt
from app.schemas import EventIn, InstallmentCreate, ReceiptCreate, SuggestionConfirm
from app import service


def _ids(org_id: str | None = None, site_id: str | None = None,
         created_by: str | None = None):
    """演示用的主体三元组；生产由鉴权中间件注入。"""
    ns = uuid.UUID("00000000-0000-0000-0000-000000002882")
    return {
        "org_id": uuid.UUID(org_id) if org_id else ns,
        "site_id": uuid.UUID(site_id) if site_id else ns,
        "created_by": uuid.UUID(created_by) if created_by else ns,
    }


def create_app() -> FastAPI:
    app = FastAPI(title="会员空间平台 · 回款与开票（资金边界护栏）", version="1.0.0")

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.post("/api/receivables/installments", status_code=201)
    def create_installment(body: InstallmentCreate, sess: Session = Depends(get_session)):
        ids = _ids()
        inst = service.create_installment(
            sess, **ids, member_org_name=body.member_org_name, fee_type=body.fee_type,
            period_no=body.period_no, amount_fen=body.amount_fen, due_date=body.due_date,
            note=body.note)
        sess.commit()
        return {"id": str(inst.id), "fee_type": inst.fee_type, "amount_fen": inst.amount_fen}

    @app.post("/api/receivables/events")
    def push_event(body: EventIn, sess: Session = Depends(get_session)):
        ids = _ids()
        disp, reason = service.handle_event(sess, **ids, event_name=body.event_name,
                                            payload=body.payload)
        sess.commit()
        return {"disposition": disp, "reason": reason}

    @app.post("/api/receivables/receipts/{receipt_id}/reconcile")
    def reconcile(receipt_id: str, installment_id: str, sess: Session = Depends(get_session)):
        ids = _ids()
        rc = sess.get(Receipt, uuid.UUID(receipt_id))
        if rc is None:
            raise HTTPException(status_code=404, detail="流水不存在")
        inst = sess.get(service.ReceivableInstallment, uuid.UUID(installment_id))
        if inst is None:
            raise HTTPException(status_code=404, detail="分期不存在")
        out = service.reconcile_receipt(sess, **ids, receipt=rc, installment=inst)
        sess.commit()
        return out

    @app.post("/api/receivables/suggestions/{suggestion_id}/confirm")
    def confirm(suggestion_id: str, body: SuggestionConfirm,
                sess: Session = Depends(get_session)):
        ids = _ids()
        try:
            sug = service.confirm_suggestion(sess, suggestion_id=uuid.UUID(suggestion_id),
                                             confirmed_by=ids["created_by"], note=body.note)
        except LookupError as e:
            raise HTTPException(status_code=404, detail=str(e))
        except service.SuggestionStateError as e:
            raise HTTPException(status_code=409, detail=str(e))
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        sess.commit()
        return {"id": str(sug.id), "status": sug.status}

    return app


app = create_app()
