# -*- coding: utf-8 -*-
"""注入：往**交付物**注入缺陷（删文件 / 截断 / 删掉 downgrade 里的 drop），
断言 verify 必须变红。注入改的是交付物本身，不重建库、不改模型。"""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile

# ★ 必须排除本地 PG 数据目录：它有几万个文件，复制 13 份会让注入测试跑不完，
#   而且 postgres 正在用的文件可能被锁。板上「交付树里残留本地数据库实例目录」同类。
IGNORE = shutil.ignore_patterns("__pycache__", "*.zip", "report", "reports", ".pytest_cache",
                                ".git", "_pgdata*", "_pgsock*", "dist")

INJECTIONS = [
    # ---- 交付物缺失类：工单点名的四个交付物逐个删，verify 必须红 ----
    ("I01", "app/service.py", "", "__DEL__"),
    ("I02", "alembic/versions/0001_receivable_tables.py", "", "__DEL__"),
    ("I03", "app/schemas.py", "", "__DEL__"),
    ("I04", "tools/ci_scan.py", "", "__DEL__"),
    ("I05", "README.md", "", "__DEL__"),
    ("I06", "README.md", "", "__TRUNC__:300"),
    ("I07", "tests/test_ac1_layers.py", "", "__DEL__"),

    # ---- 迁移层：降级与约束 ----
    ("I08", "alembic/versions/0001_receivable_tables.py",
     '    op.drop_index("ix_installment_org_due", table_name="receivable_installments")\n'
     '    op.drop_table("event_consumption_log")\n'
     '    op.drop_table("receivable_installments")',
     '    pass  # 变异：downgrade 变空操作'),

    # ---- 检查器失明类（正向断言抓不到，只有反向断言能抓）----
    ("I09", "tools/ci_scan.py",
     'FORBIDDEN = (',
     'FORBIDDEN = ()  # 变异：清单清空，检查器失明\nFORBIDDEN_OLD = ('),
    # ★ I10 锚点改过一次：ci_scan.py 改成外置词表后，循环变量从 FORBIDDEN 变成
    #   `forbidden`，旧锚点报 INVALID（＝这条防线其实没被验证过）。锚点必须跟着代码走。
    ("I10", "tools/ci_scan.py",
     '        for tok in forbidden:',
     '        for tok in []:  # 变异：命中判定恒不进入'),

    # ---- 业务口径类：三层各自被弄坏 ----
    ("I11", "app/service.py",
     '    if fee_type not in ALLOWED_FEE_TYPES:',
     '    if False:  # 变异：服务层不再校验 fee_type'),
    ("I12", "app/service.py",
     '    same = _norm_name(receipt.payer_name) == _norm_name(installment.member_org_name)',
     '    same = True  # 变异：一律当作户名一致，自动核销'),
    ("I13", "app/service.py",
     'CONSUMED_EVENTS = frozenset({"billing.installment_due", "billing.installment_paid"})',
     'CONSUMED_EVENTS = frozenset({"billing.installment_due", "billing.installment_paid",\n'
     '                            "deal.closed"})  # 变异：把成交事件也纳入消费'),
]


def _sh(root):
    out = {}
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in ("__pycache__", "report", "reports",
                                              ".pytest_cache", ".git", "dist")
                  and not d.startswith("_pg")]
        for fn in fns:
            # 下划线开头的是本地临时件/运行日志（_pg.log 等），不是交付件
            if fn.startswith("_") and fn not in ("__init__.py", "__main__.py"):
                continue
            p = os.path.join(dp, fn)
            out[os.path.relpath(p, root).replace(os.sep, "/")] = \
                hashlib.sha256(open(p, "rb").read()).hexdigest()
    return out


def _run(root):
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, os.path.join("tools", "verify.py")], cwd=root, env=env,
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=600)
    lines = (r.stdout or "").strip().splitlines()
    return r.returncode, [l for l in lines if l.startswith("[FAIL]")], (lines[-1] if lines else "")


def main():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    before = _sh(root)
    tmp = tempfile.mkdtemp(prefix="inj_")
    base = os.path.join(tmp, "base")
    shutil.copytree(root, base, ignore=IGNORE)
    rc, fails, tail = _run(base)
    print("[%s] 原件必须全绿：%s" % ("OK" if rc == 0 else "FAIL", tail))
    if rc != 0:
        print("  失败示例 %s" % fails[:2])
        return 1
    caught = missed = invalid = 0
    for iid, rel, old, new in INJECTIONS:
        d = tempfile.mkdtemp(prefix="i1_")
        cand = os.path.join(d, "c")
        shutil.copytree(root, cand, ignore=IGNORE)
        fp = os.path.join(cand, rel.replace("/", os.sep))
        changed = False
        if old == "" and new == "__DEL__":
            if os.path.exists(fp):
                os.remove(fp)
                changed = True
        elif old == "" and new.startswith("__TRUNC__:"):
            n = int(new.split(":")[1])
            if os.path.exists(fp):
                raw = open(fp, "rb").read()[:n]
                open(fp, "wb").write(raw)
                changed = len(raw) == n
        elif os.path.exists(fp):
            src = open(fp, encoding="utf-8").read()
            if old in src:
                open(fp, "w", encoding="utf-8", newline=chr(10)).write(src.replace(old, new, 1))
                changed = open(fp, encoding="utf-8").read() != src
        if not changed:
            print("[INVALID] %s 注入没生效：%s" % (iid, rel))
            invalid += 1
            continue
        rc2, fails2, tail2 = _run(cand)
        if rc2 != 0 and fails2:
            print("[CAUGHT] %s %s -> 测试正确地变红了：%s" % (iid, rel, fails2[0][:100]))
            caught += 1
        elif rc2 != 0:
            print("[WEAK] %s 非零退出但无用例级 FAIL：%s" % (iid, tail2))
            missed += 1
        else:
            print("[MISSED] %s 注入后仍全绿：%s" % (iid, tail2))
            missed += 1
    after = _sh(root)
    diff = [k for k in set(before) | set(after) if before.get(k) != after.get(k)]
    print("[%s] 交付树只读校验 差异=%d %s" % ("OK" if not diff else "FAIL", len(diff), diff[:5]))
    print("INJECT SUMMARY  抓到 %d/%d，未抓 %d，失效 %d" % (caught, len(INJECTIONS), missed, invalid))
    return 0 if (missed == 0 and invalid == 0 and not diff) else 1


if __name__ == "__main__":
    sys.exit(main())
