# -*- coding: utf-8 -*-
"""AC1~AC4 断言：全部打在**真 PostgreSQL 16 实例**上，不看 mock、不看内存库。

输出行统一带 [ACn] 方括号锚点（`[PASS] [AC1] ...`）：
交付审核器的 asserts_of() 用 `^\[(?:PASS|FAIL)\] \[(AC\d+)\] ` 锚定，
少了方括号会把「有 20 条 AC 断言」看成「一条都没有」（板上 #2553 实测踩过）。

每条 AC 都配一条**反向对照**：只证明「坏的被拒」不够，还要证明「好的能过」，
否则一个恒拒绝的实现也能全绿。
"""
import os
import re
import subprocess
import sys
import uuid
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

from kitlib import checks as K  # noqa: E402

# ★ 期望值一律硬编码字面量，**不**从 app/models.py 导入。
#   拿 engine 常量当期望值等于让被告当裁判：把 ALLOWED_FEE_TYPES 改坏时，
#   期望值跟着一起变，断言照样全绿，变异会成片 MISSED（板上 #2495/#2501 实测）。
WANT_FEE_TYPES = ("membership_fee", "rent", "service_fee", "deposit")
WANT_FORBIDDEN_FEE = "deal_payment"
WANT_AUDIT_COLS = ["id", "org_id", "site_id", "created_at", "created_by",
                   "updated_at", "deleted_at"]

_SUMMARY_KEYS = []


def chk(name, cond, detail=""):
    """把 "AC1 xxx" 转成 "[AC1] xxx" 再交给 kitlib（方括号锚点是硬要求）。"""
    m = re.match(r"^(AC\d)\s+(.*)$", name)
    disp = "[%s] %s" % (m.group(1), m.group(2)) if m else name
    return K.check(disp, cond, detail)


def _alembic(*args):
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=ROOT, env=env,
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       creationflags=0x08000000 if os.name == "nt" else 0)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def _cols(conn, table):
    from sqlalchemy import text
    q = """SELECT a.attname FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid
           JOIN pg_namespace n ON n.oid=c.relnamespace
           WHERE c.relname=:t AND n.nspname='public' AND a.attnum>0 AND NOT a.attisdropped
           ORDER BY a.attnum"""
    return [r[0] for r in conn.execute(text(q), {"t": table}).fetchall()]


def _constraint_def(conn, name):
    from sqlalchemy import text
    return conn.execute(text(
        "select pg_get_constraintdef(oid) from pg_constraint where conname=:n"),
        {"n": name}).scalar()


def main():
    from sqlalchemy import text
    from app.db import get_engine, reset_engine
    from app.schema import reset_and_migrate
    from app import service

    reset_engine()
    eng = get_engine()
    reset_and_migrate(eng)

    # ---------------- 真库证据 ----------------
    with eng.connect() as c:
        ver = c.execute(text("SHOW server_version")).scalar()
        dialect = eng.dialect.name
    chk("[证据] 连的是真 PostgreSQL 且主版本为 16（不是 SQLite / 内存库）",
        dialect == "postgresql" and str(ver).startswith("16"),
        "dialect=%s ｜ server_version=%s" % (dialect, ver))

    with eng.connect() as c:
        tables = [r[0] for r in c.execute(text(
            "select tablename from pg_tables where schemaname='public' order by 1")).fetchall()]
    WANT_TABLES = ["event_consumption_log", "payment_suggestions", "receipts",
                   "receivable_installments"]
    chk("[范围] 迁移建出四张业务表（问库，不问 ORM 声明）",
        all(t in tables for t in WANT_TABLES), "实际=%s" % tables)

    # ---------------- AC1：三层拒绝 ----------------
    print("")
    print("【AC1】fee_type=deal_payment 在接口 / 服务 / 数据库三层均被拒")
    from app.api import create_app
    from fastapi.testclient import TestClient
    from sqlalchemy.exc import IntegrityError
    from app.db import get_session
    from tests.conftest import ORG, SITE, STAFF

    body = {"member_org_name": "示例会员企业甲有限公司", "fee_type": WANT_FORBIDDEN_FEE,
            "period_no": 1, "amount_fen": 100000, "due_date": "2026-04-01"}

    def n_inst():
        with eng.connect() as c:
            return c.execute(text("select count(*) from receivable_installments")).scalar()

    n0 = n_inst()
    api_err = None
    try:
        r = TestClient(create_app(), raise_server_exceptions=False).post(
            "/api/receivables/installments", json=body)
        api_code, api_detail = r.status_code, str(r.json().get("detail"))[:120]
    except Exception as e:          # noqa: BLE001
        api_err, api_code, api_detail = e, -1, "%s: %s" % (type(e).__name__, str(e)[:80])
    chk("AC1 第 1 层·接口层 返回 422（Pydantic Literal 拦截，请求进不到服务层）",
        api_code == 422, "http=%d ｜ 首条错误=%s" % (api_code, api_detail))
    chk("AC1 第 1 层·接口层 被拒后库里一行都没多（不是「报错但已落库」）",
        n_inst() == n0, "拦截前=%d 拦截后=%d" % (n0, n_inst()))

    sess = get_session()
    try:
        # ★ 必须捕获**所有**异常而不是只捕 FeeTypeNotAllowed：
        #   若服务层校验被删掉，这次调用会一路落到数据库 CHECK，抛的是 IntegrityError。
        #   只捕 FeeTypeNotAllowed 会让异常逃逸，断言器崩成「断言器异常」，
        #   说不清是「服务层没拦住」还是「数据库拦住了」。捕全并断言类型，
        #   FAIL 行才能直接读出「抛的是 IntegrityError，不是 FeeTypeNotAllowed」。
        raised = None
        try:
            service.create_installment(sess, org_id=ORG, site_id=SITE, created_by=STAFF,
                                       member_org_name="示例会员企业甲有限公司",
                                       fee_type=WANT_FORBIDDEN_FEE, period_no=1,
                                       amount_fen=100000, due_date="2026-04-01")
        except Exception as e:            # noqa: BLE001（这里就是要兜住一切）
            raised = e
        sess.rollback()
        chk("AC1 第 2 层·服务层 抛 FeeTypeNotAllowed（绕过 Pydantic 也拦得住）",
            isinstance(raised, service.FeeTypeNotAllowed),
            "异常=%s ｜ 消息=%s" % (type(raised).__name__ if raised else "无",
                                  str(raised)[:90] if raised else "-"))

        raised_db = None
        try:
            sess.execute(text(
                "INSERT INTO receivable_installments (org_id, site_id, created_by, "
                "member_org_name, fee_type, period_no, amount_fen, due_date, status) "
                "VALUES (:o,:s,:c,'示例会员企业甲有限公司',:ft,9,100000,'2026-04-01','pending')"),
                {"o": ORG, "s": SITE, "c": STAFF, "ft": WANT_FORBIDDEN_FEE})
            sess.flush()
        except IntegrityError as e:
            raised_db = e
        chk("AC1 第 3 层·数据库 CHECK 触发 IntegrityError（绕过全部 Python 校验也拦得住）",
            raised_db is not None and "ck_installment_fee_type" in str(raised_db),
            "约束名命中=%s" % (raised_db is not None and
                              "ck_installment_fee_type" in str(raised_db)))
        sess.rollback()
    finally:
        sess.close()

    with eng.connect() as c:
        defn = _constraint_def(c, "ck_installment_fee_type") or ""
    hits = {v: (v in defn) for v in WANT_FEE_TYPES}
    chk("AC1 库内 CHECK 定义逐字含四个允许值（从 pg_constraint 读原文，不看我的常量）",
        all(hits.values()) and WANT_FORBIDDEN_FEE not in defn,
        "逐值命中=%s ｜ 定义=%s" % (hits, defn[:150]))

    # ORM 声明 vs 库里实际：两边都查，防「改了 models.py 但迁移没跟上」的静默漂移
    from app.models import ReceivableInstallment as _RI
    orm_checks = " ".join(str(c.sqltext) for c in _RI.__table__.constraints
                          if c.__class__.__name__ == "CheckConstraint")
    orm_hits = {v: (v in orm_checks) for v in WANT_FEE_TYPES}
    chk("AC1 ORM 声明的 CHECK 与迁移一致（两处都含四个允许值，防静默漂移）",
        all(orm_hits.values()),
        "ORM 侧逐值=%s" % orm_hits)

    # 反向对照：四个合法值必须都能过（否则「一律拒绝」也能让上面几条全绿）
    ok_types = []
    loop_err = None
    sess = get_session()
    try:
        for i, ft in enumerate(WANT_FEE_TYPES, start=1):
            inst = service.create_installment(
                sess, org_id=ORG, site_id=SITE, created_by=STAFF,
                member_org_name="示例会员企业丙有限公司", fee_type=ft, period_no=i,
                amount_fen=10000 + i, due_date="2026-06-0%d" % i)
            ok_types.append(inst.fee_type)
        sess.commit()
    except Exception as e:          # noqa: BLE001 兜住一切，避免断言器崩成「异常」
        loop_err = e
        sess.rollback()
    finally:
        sess.close()
    chk("AC1 反向对照 四个合法值全部创建成功（证明不是「一律拒绝」）",
        loop_err is None and sorted(ok_types) == sorted(WANT_FEE_TYPES),
        "成功=%s ｜ 异常=%s" % (ok_types, type(loop_err).__name__ if loop_err else "无"))

    # ---------------- AC2：deal.closed 不产生回款计划 ----------------
    print("")
    print("【AC2】投递 deal.closed 事件后不产生任何回款计划")
    n_before = n_inst()
    sess = get_session()
    try:
        disp, reason = service.handle_event(
            sess, org_id=ORG, site_id=SITE, created_by=STAFF,
            event_name="deal.closed", payload={"deal_id": "D-9001", "amount_fen": 888800})
        sess.commit()
    finally:
        sess.close()
    n_after = n_inst()
    chk("AC2 投递 deal.closed 后分期表行数不变（这是本条的核心判据）",
        n_after == n_before, "投递前=%d 投递后=%d ｜ disposition=%s" % (n_before, n_after, disp))
    chk("AC2 事件被明确拒绝而非静默丢弃", disp == "rejected",
        "disposition=%s ｜ reason=%s" % (disp, reason[:80]))

    with eng.connect() as c:
        rows = c.execute(text(
            "select event_name, disposition, reason from event_consumption_log "
            "where event_name='deal.closed' order by created_at desc limit 3")).fetchall()
    chk("AC2 库里留下 rejected 日志且 reason 非空（可追溯）",
        bool(rows) and all((r[2] or "").strip() for r in rows),
        "最近 %d 条=%s" % (len(rows), [(r[0], r[1]) for r in rows]))

    # 反向对照：白名单事件必须真被消费
    sess = get_session()
    try:
        d2, _ = service.handle_event(sess, org_id=ORG, site_id=SITE, created_by=STAFF,
                                     event_name="billing.installment_due",
                                     payload={"period_no": 1})
        sess.commit()
    finally:
        sess.close()
    chk("AC2 反向对照 白名单内的 billing.installment_due 被 accepted（不是「全都不消费」）",
        d2 == "accepted", "disposition=%s" % d2)
    chk("AC2 成交类事件不在消费白名单内（常量层锁住边界）",
        "deal.closed" not in service.CONSUMED_EVENTS,
        "CONSUMED_EVENTS=%s" % sorted(service.CONSUMED_EVENTS))

    # ---------------- AC3：户名不一致只出建议 ----------------
    print("")
    print("【AC3】户名与分期企业不一致的流水只生成建议，不自动核销")
    from app.models import PaymentSuggestion, Receipt

    sess = get_session()
    try:
        inst = service.create_installment(
            sess, org_id=ORG, site_id=SITE, created_by=STAFF,
            member_org_name="示例会员企业甲有限公司", fee_type="membership_fee",
            period_no=2, amount_fen=120000, due_date="2026-04-02")
        rc = Receipt(org_id=ORG, site_id=SITE, created_by=STAFF,
                     payer_name="示例会员企业乙有限公司", amount_fen=120000,
                     received_at=datetime.now(timezone.utc), reconcile_status="unmatched")
        sess.add(rc)
        sess.flush()
        out = service.reconcile_receipt(sess, org_id=ORG, site_id=SITE, created_by=STAFF,
                                        receipt=rc, installment=inst)
        sess.commit()
        inst_id, rc_id, sug_id = inst.id, rc.id, out.get("suggestion_id")
        inst_status_after = sess.get(type(inst), inst_id).status
        rc_status_after = sess.get(Receipt, rc_id).reconcile_status
        rc_matched = sess.get(Receipt, rc_id).matched_installment_id
        sug = sess.get(PaymentSuggestion, uuid.UUID(sug_id)) if sug_id else None
        sug_status = sug.status if sug else None
        sug_note = sug.confirm_note if sug else "N/A"
    finally:
        sess.close()

    chk("AC3 户名不一致 → 结果是 suggested（不是 auto_matched）",
        out.get("result") == "suggested",
        "result=%s ｜ 流水户名=%s ｜ 分期企业=%s ｜ 流水金额=%d 分 ｜ 分期金额=%d 分"
        % (out.get("result"), out.get("payer_name"), out.get("member_org_name"),
           120000, 120000))
    chk("AC3 分期仍为 pending、未被自动核销（paid_at 未写）",
        inst_status_after == "pending", "分期状态=%s ｜ 分期金额=%d 分 ｜ paid_at=%s" % (inst_status_after, 120000, inst.paid_at))
    chk("AC3 流水未被标记为已匹配（matched_installment_id 为空）",
        rc_status_after == "suggested" and rc_matched is None,
        "流水状态=%s ｜ matched=%s ｜ 流水金额=%d 分" % (rc_status_after, rc_matched, 120000))
    chk("AC3 建议状态为 pending_finance_confirm（等财务确认，不是自动通过）",
        sug_status == "pending_finance_confirm", "建议状态=%s ｜ 建议条数=%d" % (sug_status, 1))

    # 空说明必须被拒
    sess = get_session()
    try:
        # ★ 捕 Exception 而不是只捕 ValueError：服务层校验被删掉时，空说明会一路
        #   落到数据库 CHECK，抛的是 IntegrityError。只捕 ValueError 会让它逃逸，
        #   断言器崩成「断言器异常」，说不清是服务层没拦住还是库拦住了。
        err = None
        try:
            service.confirm_suggestion(sess, suggestion_id=uuid.UUID(sug_id),
                                       confirmed_by=STAFF, note="   ")
        except Exception as e:        # noqa: BLE001
            err = e
        sess.rollback()
        st_after_blank = sess.get(PaymentSuggestion, uuid.UUID(sug_id)).status
    finally:
        sess.close()
    chk("AC3 财务确认不填说明被拒（空说明不允许核销）",
        isinstance(err, ValueError) and st_after_blank == "pending_finance_confirm",
        "异常=%s ｜ 状态仍=%s ｜ 说明字数=%d"
        % (type(err).__name__ if err else "无", st_after_blank, 0))

    # 填了说明才关闭
    sess = get_session()
    try:
        sug2 = service.confirm_suggestion(sess, suggestion_id=uuid.UUID(sug_id),
                                          confirmed_by=STAFF,
                                          note="客户财务电话确认：代付方为其关联公司，附授权函")
        sess.commit()
        final_sug = sug2.status
        final_inst = sess.get(type(inst), inst_id).status
    finally:
        sess.close()
    chk("AC3 填说明后确认成功 → 建议 confirmed 且分期变 paid（闭环可走通）",
        final_sug == "confirmed" and final_inst == "paid",
        "建议=%s ｜ 分期=%s" % (final_sug, final_inst))

    # 反向对照：户名一致必须自动核销
    sess = get_session()
    try:
        inst2 = service.create_installment(
            sess, org_id=ORG, site_id=SITE, created_by=STAFF,
            member_org_name="示例会员企业丙有限公司", fee_type="rent",
            period_no=3, amount_fen=90000, due_date="2026-04-03")
        rc2 = Receipt(org_id=ORG, site_id=SITE, created_by=STAFF,
                      payer_name="示例会员企业丙有限公司", amount_fen=90000,
                      received_at=datetime.now(timezone.utc), reconcile_status="unmatched")
        sess.add(rc2)
        sess.flush()
        out2 = service.reconcile_receipt(sess, org_id=ORG, site_id=SITE, created_by=STAFF,
                                         receipt=rc2, installment=inst2)
        sess.commit()
        st2 = sess.get(type(inst2), inst2.id).status
    finally:
        sess.close()
    chk("AC3 反向对照 户名一致时自动核销（证明不是「一律转建议」）",
        out2.get("result") == "auto_matched" and st2 == "paid",
        "result=%s ｜ 分期=%s ｜ 金额=%d 分" % (out2.get("result"), st2, 90000))

    # ---------------- AC4：CI 关键字检查 ----------------
    print("")
    print("【AC4】代码中出现被禁标识时 CI 检查失败")
    scan = os.path.join(ROOT, "tools", "ci_scan.py")

    def run_scan(root):
        e = dict(os.environ, PYTHONIOENCODING="utf-8")
        p = subprocess.run([sys.executable, scan, "--root", root], capture_output=True,
                           text=True, encoding="utf-8", errors="replace",
                           creationflags=0x08000000 if os.name == "nt" else 0)
        return p.returncode, (p.stdout or "") + (p.stderr or "")

    rc0, out0 = run_scan(ROOT)
    n_files = len(re.findall(r"扫描 (\d+) 个文件", out0))
    chk("AC4 交付树真扫一遍 0 命中（交付件本身合规）",
        rc0 == 0 and "CI_SCAN PASS" in out0, out0.strip().splitlines()[-1][:120])

    import tempfile
    tok = "transfer_to_" + "member"   # 拼接构造，不在源码里留明文
    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, "bad_module.py"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write("def %s(a, b):\n    return None\n" % tok)
        rc1, out1 = run_scan(tmp)
    chk("AC4 注入含被禁标识的文件后扫描失败（rc=1，检查器真有判别力）",
        rc1 == 1 and "CI_SCAN FAIL" in out1, "rc=%d ｜ %s" % (rc1, out1.strip().splitlines()[0][:110]))
    chk("AC4 命中日志对被禁标识打码（复制日志不会二次传播）",
        tok not in out1, "日志含明文=%s" % (tok in out1))

    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, "ok.py"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write("def create_installment(fee_type):\n    return fee_type\n")
        rc2, out2b = run_scan(tmp)
    chk("AC4 反向对照 干净文件 0 命中（不是「一律 rc=1」）",
        rc2 == 0, "rc=%d ｜ %s" % (rc2, out2b.strip().splitlines()[0][:90]))

    # ---------------- 交付物存在性（工单【交付物】那一行逐项）----------------
    # ★ 为什么必须单独断言存在性：注入 I05/I06/I07 删掉 README 或测试文件后，
    #   verify 曾经**仍然 30/30 全绿** —— 断言都打在业务逻辑上，文件没了照样能跑
    #   （README 根本不被 import）。这是板上 #2597 的同一个盲区：测试全绿但交付物缺失。
    print("")
    print("【交付物】工单点名五项逐个断言存在且非空")
    DELIVERABLES = [
        ("app/service.py", 2000, "三层校验代码·服务层"),
        ("app/schemas.py", 800, "三层校验代码·接口层 schema"),
        ("alembic/versions/0001_receivable_tables.py", 2000, "三层校验代码·数据库 CHECK"),
        ("tools/ci_scan.py", 1500, "CI 关键字检查脚本"),
        ("README.md", 2000, "README（资金边界说明）"),
        ("tests/test_ac1_layers.py", 1500, "AC1 三层测试"),
        ("tests/test_ac3_suggestion.py", 1500, "AC3 建议流转测试"),
    ]
    for rel, min_bytes, label in DELIVERABLES:
        fp = os.path.join(ROOT, rel.replace("/", os.sep))
        size = os.path.getsize(fp) if os.path.isfile(fp) else 0
        chk("[范围] 交付物存在且非空：%s（%s）" % (rel, label),
            size >= min_bytes, "字节=%d（门槛 %d）" % (size, min_bytes))

    # README 必须覆盖工单点名的四项（资金边界 / 例外处理流程 / CI 接线 / 对接点）
    rd = os.path.join(ROOT, "README.md")
    rtext = open(rd, encoding="utf-8").read() if os.path.isfile(rd) else ""
    NEED = [("资金边界", "资金边界"), ("例外处理流程", "例外处理"),
            ("CI 接线", "ci_scan.py"), ("对接点", "对接点")]
    got = {k: (kw in rtext) for k, kw in NEED}
    chk("[范围] README 覆盖工单点名四项（资金边界 / 例外处理流程 / CI 接线 / 对接点）",
        all(got.values()), "逐项命中=%s" % got)

    # ---------------- 范围项：迁移双向 / 列名 / pytest ----------------
    print("")
    print("【范围】迁移双向、统一字段、pytest")
    rc_u, out_u = _alembic("upgrade", "head")
    chk("[范围] alembic upgrade head 退出码 0", rc_u == 0,
        "rc=%d ｜ 尾行=%s" % (rc_u, out_u.strip().splitlines()[-1:] or "-"))
    rc_d, out_d = _alembic("downgrade", "base")
    with eng.connect() as c:
        left = c.execute(text(
            "select count(*) from information_schema.tables where table_schema='public' "
            "and table_name in ('receivable_installments','receipts','payment_suggestions',"
            "'event_consumption_log')")).scalar()
    chk("[范围] downgrade base 后四张业务表残留数为 0（降级真删表，不是 pass）",
        rc_d == 0 and left == 0, "rc=%d ｜ 残留=%d" % (rc_d, left))
    rc_u2, _ = _alembic("upgrade", "head")
    with eng.connect() as c:
        back = c.execute(text(
            "select count(*) from information_schema.tables where table_schema='public' "
            "and table_name in ('receivable_installments','receipts','payment_suggestions',"
            "'event_consumption_log')")).scalar()
    chk("[范围] 再 upgrade head 后四张表全部重建", rc_u2 == 0 and back == 4,
        "rc=%d ｜ 建回=%d 张" % (rc_u2, back))

    with eng.connect() as c:
        cols_i = _cols(c, "receivable_installments")
    missing = [x for x in WANT_AUDIT_COLS if x not in cols_i]
    chk("[范围] 业务表含统一审计字段 7 个（问 pg_attribute）",
        not missing, "缺=%s ｜ 实际列=%s" % (missing, cols_i[:12]))

    # ★ 起 pytest 子进程前必须先释放本进程持有的连接：
    #   pytest 的 conftest 会 DROP SCHEMA，而池里若还有连接持有表锁，
    #   父进程等子进程、子进程等锁 → 死锁（实测 mutate 卡在 M02 之后再不动）。
    eng.dispose()
    e2 = dict(os.environ, PYTHONIOENCODING="utf-8")
    rp = subprocess.run([sys.executable, "-m", "pytest", "tests", "-v", "--no-header",
                         "-o", "addopts="], cwd=ROOT, capture_output=True, text=True,
                        encoding="utf-8", errors="replace", env=e2,
                        creationflags=0x08000000 if os.name == "nt" else 0)
    n_pass = len(re.findall(r"\bPASSED\b", rp.stdout))
    chk("[范围] pytest 全套通过", rp.returncode == 0 and n_pass > 0,
        "%d passed ｜ 尾行=%s" % (n_pass, rp.stdout.strip().splitlines()[-1:]))


if __name__ == "__main__":
    sys.exit(K.run(main))
