# -*- coding: utf-8 -*-
"""AC4：代码中出现被禁标识时 CI 检查失败。

两条互相独立的证据：
  1) 对**本交付树真扫一遍**，必须 0 命中（这是交付件本身合规的证据）；
  2) 对**临时目录里造一个违规文件**再扫，必须 rc=1（这是检查器真有判别力的证据）。
只做第 1 条等于自欺：正则写错、清单为空、扫描路径漏掉，都会让第 1 条恒绿。

★ 违规样例用字符串拼接构造，不在源码里留明文——否则本文件自己会被扫到。
"""
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCAN = os.path.join(ROOT, "tools", "ci_scan.py")


def _run_scan(root):
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, SCAN, "--root", root], capture_output=True,
                       text=True, encoding="utf-8", errors="replace",
                       creationflags=0x08000000 if os.name == "nt" else 0)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def test_ac4_delivery_tree_is_clean():
    rc, out = _run_scan(ROOT)
    assert rc == 0, out[:800]
    assert "CI_SCAN PASS" in out


def test_ac4_scanner_catches_forbidden_token():
    """造一个含被禁标识的文件，扫描必须 rc=1 并点出文件名与行号。"""
    tok = "transfer_to_" + "member"
    with tempfile.TemporaryDirectory() as tmp:
        p = os.path.join(tmp, "bad_module.py")
        with open(p, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("def %s(src_id, dst_id):\n    return None\n" % tok)
        rc, out = _run_scan(tmp)
        assert rc == 1, out[:600]
        assert "CI_SCAN FAIL" in out
        assert "bad_module.py:1" in out


def test_ac4_scanner_does_not_leak_plaintext_to_log():
    """命中时日志必须打码：复制日志不会二次传播被禁词。"""
    tok = "pay" + "out"
    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, "x.py"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write("%s_amount = 1\n" % tok)
        rc, out = _run_scan(tmp)
        assert rc == 1
        assert tok not in out, "日志里出现了明文被禁词"


def test_ac4_scanner_checks_sql_and_ts_too():
    """不能只扫 .py：字段名也会出现在迁移 SQL 与前端类型定义里。"""
    for fname, body in (("x.sql", "ALTER TABLE t ADD COLUMN %s_ref text;\n"),
                        ("x.ts", "export interface P { %sId: string }\n")):
        tok = "esc" + "row"
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, fname), "w", encoding="utf-8", newline="\n") as fh:
                fh.write(body % tok)
            rc, out = _run_scan(tmp)
            assert rc == 1, (fname, out[:300])


def test_ac4_clean_sample_passes():
    """反向对照：干净文件必须 0 命中，否则「一律 rc=1」也能通过上面几条。"""
    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, "ok.py"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write("def create_installment(fee_type):\n    return fee_type\n")
        rc, out = _run_scan(tmp)
        assert rc == 0, out[:300]
