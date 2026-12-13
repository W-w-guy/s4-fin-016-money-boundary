# -*- coding: utf-8 -*-
"""变异：改**口径代码**，断言 verify 必须变红。

★ 本单变异都改 app/models.py、迁移脚本、repo 或 seed（口径层）。改完**必须重建库**
  （DROP SCHEMA + upgrade），否则库里还是旧表结构，变异会安静通过 —— _run() 里做了重建。
★ 多行锚点一律用 chr(10).join([...]) 拼，绝不在单引号里放真实换行（那会直接语法错）。
"""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile

NL = chr(10)


# ★ 必须排除本地 PG 数据目录：它有几万个文件，复制 11 份会让变异测试跑不完，
#   而且 postgres 正在写的文件可能被锁（实测 copytree 报 pg_internal.init 不存在）。
IGNORE = shutil.ignore_patterns("__pycache__", "*.zip", "report", "reports", "dist",
                                ".pytest_cache", ".git", "_pgdata*", "_pgsock*",
                                "_forbidden_terms.txt")


def J(*lines):
    return NL.join(lines)


MUTATIONS = [
    # ---- 数据库层：CHECK 约束（改迁移才影响真库；改 models.py 只影响 ORM 声明）----
    ("M01", "alembic/versions/0001_receivable_tables.py",
     J('        sa.CheckConstraint("fee_type IN (%s)" % FEE_TYPES_SQL,',
       '                           name="ck_installment_fee_type"),'),
     J('        # 变异：迁移里去掉 fee_type CHECK'),),

    ("M02", "alembic/versions/0001_receivable_tables.py",
     J("FEE_TYPES_SQL = \"'membership_fee','rent','service_fee','deposit'\""),
     J("FEE_TYPES_SQL = \"'membership_fee','rent','service_fee'\"  # 变异：少一个合法值"),),

    ("M03", "alembic/versions/0001_receivable_tables.py",
     J('    op.drop_index("ix_installment_org_due", table_name="receivable_installments")',
       '    op.drop_table("event_consumption_log")',
       '    op.drop_table("receivable_installments")'),
     J('    pass  # 变异：downgrade 变空操作'),),

    # ---- ORM 声明层（与迁移漂移）----
    # ★ M04 第一版写成「删掉 site_id 那一行」——那会让 create_installment 直接
    #   TypeError 崩掉，报出来是「断言器异常」而不是干净的 FAIL，说不清哪条规则失效。
    #   改成「列名改一字」：代码仍能跑，但 ORM 列与迁移列漂移，由审查字段的断言抓到。
    ("M04", "app/models.py",
     J('    site_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)'),
     J('    site_id_: Mapped[uuid.UUID] = mapped_column("site_id_", UUID(as_uuid=True),'
       ' nullable=False)'),),

    # ★ M05 第一版把整条 CheckConstraint 删掉，留下未闭合的括号 → 语法错误。
    #   那测的是「语法坏了」，不是「口径漂移」。改成只从 ORM 的 CHECK 里去掉一个合法值。
    ("M05", "app/models.py",
     J("            \"fee_type IN ('membership_fee','rent','service_fee','deposit')\",",
       '            name="ck_installment_fee_type"),'),
     J("            \"fee_type IN ('membership_fee','rent','service_fee')\",",
       '            name="ck_installment_fee_type"),'),),

    # ---- 服务层：三层里的第二层 ----
    ("M06", "app/service.py",
     J('    if fee_type not in ALLOWED_FEE_TYPES:'),
     J('    if False:  # 变异：服务层不再校验 fee_type'),),

    ("M07", "app/service.py",
     J('CONSUMED_EVENTS = frozenset({"billing.installment_due", "billing.installment_paid"})'),
     J('CONSUMED_EVENTS = frozenset({"billing.installment_due", "billing.installment_paid",',
       '                            "deal.closed"})  # 变异：把成交事件纳入消费'),),

    ("M08", "app/service.py",
     J('    same = _norm_name(receipt.payer_name) == _norm_name(installment.member_org_name)'),
     J('    same = True  # 变异：一律当作户名一致，直接自动核销'),),

    ("M09", "app/service.py",
     J('    if not (note or "").strip():',
       '        raise ValueError("财务确认必须填写说明（confirm_note）")'),
     J('    # 变异：不再要求财务填写说明'),),

    # ---- 接口层：三层里的第一层 ----
    ("M10", "app/schemas.py",
     J('FeeType = Literal["membership_fee", "rent", "service_fee", "deposit"]'),
     J('FeeType = str  # 变异：接口层不再限定枚举'),),

    # ---- 检查器失明（正向断言抓不到，只有反向断言能抓）----
    ("M11", "tools/ci_scan.py",
     J('FORBIDDEN = ('),
     J('FORBIDDEN = ()  # 变异：清单清空，检查器失明',
       'FORBIDDEN_OLD = ('),),
]


def _sh(root):
    out = {}
    for dp, dns, fns in os.walk(root):
        # ★ 必须排除 _pgdata：本地 PG 在跑的时候这些文件一直在变，
        #   不排除就会把「PG 正常写盘」误报成「交付树被变异污染」（实测差异 1187 个）。
        dns[:] = [x for x in dns if x not in ("__pycache__", "report", "reports",
                                              ".pytest_cache", ".git", "dist")
                  and not x.startswith("_pg")]
        for fn in fns:
            # 下划线开头的是本地临时件/运行日志（_pg.log 等），不是交付件；
            # __init__.py / __main__.py 是交付件，必须留在快照里。
            if fn.startswith("_") and fn not in ("__init__.py", "__main__.py"):
                continue
            p = os.path.join(dp, fn)
            out[os.path.relpath(p, root).replace(os.sep, "/")] = \
                hashlib.sha256(open(p, "rb").read()).hexdigest()
    return out


def _run(root):
    """重建库（DROP SCHEMA + upgrade）再跑 verify。"""
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    subprocess.run([sys.executable, "-c",
                    "import sys;sys.path.insert(0,'.');"
                    "from app.db import get_engine,reset_engine;"
                    "from app.schema import reset_and_migrate;"
                    "reset_engine();reset_and_migrate(get_engine())"],
                   cwd=root, env=env, capture_output=True, text=True,
                   encoding="utf-8", errors="replace")
    r = subprocess.run([sys.executable, os.path.join("tools", "verify.py")], cwd=root, env=env,
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=600)
    lines = (r.stdout or "").strip().splitlines()
    return r.returncode, [l for l in lines if l.startswith("[FAIL]")], (lines[-1] if lines else "")


def main():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    before = _sh(root)
    tmp = tempfile.mkdtemp(prefix="mut_")
    base = os.path.join(tmp, "base")
    shutil.copytree(root, base, ignore=IGNORE)
    rc, fails, tail = _run(base)
    print("[%s] 原件必须全绿：%s" % ("OK" if rc == 0 else "FAIL", tail))
    if rc != 0:
        print("  失败示例 %s" % fails[:2])
        return 1
    caught = missed = invalid = 0
    for mid, rel, old, new in MUTATIONS:
        d = tempfile.mkdtemp(prefix="m1_")
        cand = os.path.join(d, "c")
        shutil.copytree(root, cand, ignore=IGNORE)
        fp = os.path.join(cand, rel.replace("/", os.sep))
        src = open(fp, encoding="utf-8").read() if os.path.exists(fp) else ""
        if old not in src:
            print("[INVALID] %s 锚点没命中：%s" % (mid, rel))
            invalid += 1
            continue
        open(fp, "w", encoding="utf-8", newline=NL).write(src.replace(old, new, 1))
        if open(fp, encoding="utf-8").read() == src:
            print("[INVALID] %s 写入未改变内容" % mid)
            invalid += 1
            continue
        rc2, fails2, tail2 = _run(cand)
        if rc2 != 0 and fails2:
            print("[CAUGHT] %s -> 测试正确地变红了：%s" % (mid, fails2[0][:110]))
            caught += 1
        elif rc2 != 0:
            print("[WEAK] %s 非零退出但无用例级 FAIL：%s" % (mid, tail2))
            missed += 1
        else:
            print("[MISSED] %s 改坏后仍全绿：%s" % (mid, tail2))
            missed += 1
    after = _sh(root)
    diff = [k for k in set(before) | set(after) if before.get(k) != after.get(k)]
    print("[%s] 交付树只读校验 差异=%d %s" % ("OK" if not diff else "FAIL", len(diff), diff[:5]))
    print("MUTATION SUMMARY  CAUGHT %d / MISSED %d / INVALID %d（共 %d 条）"
          % (caught, missed, invalid, len(MUTATIONS)))
    return 0 if (missed == 0 and invalid == 0 and not diff) else 1


if __name__ == "__main__":
    sys.exit(main())
