# -*- coding: utf-8 -*-
"""生成 ACCEPTANCE.md 与 docs/VERIFICATION_MATRIX.md（数字取自实跑输出）。"""
import json
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
from kitlib import pii as P  # noqa: E402

SPEC = json.load(open(os.path.join(ROOT, "spec.json"), encoding="utf-8"))
ENV = dict(os.environ, PYTHONIOENCODING="utf-8")


def W(rel, s):
    with open(os.path.join(ROOT, rel.replace("/", os.sep)), "w", encoding="utf-8", newline="\n") as f:
        f.write(s)


def run(*a):
    r = subprocess.run([sys.executable, *a], cwd=ROOT, env=ENV, capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    return r.returncode, (r.stdout or "")


def acceptance(out):
    L = ["# 验收证据（ACCEPTANCE）", "",
         "本文件由 `tools/build_docs.py` 从 `python tools/verify.py` 的真实输出生成，"
         "每条 AC 的「实际输出原文」逐字摘取，未手工改写。", "",
         "```", (out.strip().splitlines() or [""])[-1], "```", "", "## 逐条证据", ""]
    for ac in SPEC["acs"]:
        L += ["### AC%d 原文：%s" % (ac["n"], ac["text"]), "",
              "判定方式：见 `docs/VERIFICATION_MATRIX.md`；每条 AC 都配了反向对照。", "",
              "复核命令：", "", "```", ac["cmd"], "```", "", "实际输出原文：", ""]
        got = [l for l in out.splitlines() if any(l.startswith(p) for p in ac["prefixes"])]
        L += got if got else ["（未取到对应行——视为未通过）"]
        L.append("")
    return "\n".join(L)


def matrix(out):
    rows = []
    for ln in out.splitlines():
        m = re.match(r"^\[(PASS|FAIL|SKIP)\] (\[(?:AC\d|结构|交付物|证据)\]) (.+)$", ln)
        if m:
            rows.append((m.group(1), m.group(2), m.group(3)[:120]))
    import inject as INJ
    import mutate as MU
    L = ["# 验证矩阵", "",
         "由 `tools/build_docs.py` 从 `python tools/verify.py` 的实跑 stdout 生成；"
         "注入与变异条目取自代码清单。", "", "## 一、逐条 AC 的断言", ""]
    cur = None
    for st, ac, name in rows:
        if ac != cur:
            L += ["", "### %s" % ac, "", "| 状态 | 断言 |", "|---|---|"]
            cur = ac
        L.append("| %s | %s |" % (st, name.replace("|", "/")))
    L += ["", "## 二、变异（%d 处，改口径 + 重建库）" % len(MU.MUTATIONS), "",
          "| 编号 | 目标 | 改法 |", "|---|---|---|"]
    for mid, rel, old, new in MU.MUTATIONS:
        L.append("| %s | `%s` | `%s` → `%s` |" % (mid, rel, old.replace("\n", "⏎")[:40],
                                                  new.replace("\n", "⏎")[:40]))
    L += ["", "## 三、注入（%d 处，改交付物，不重建库）" % len(INJ.INJECTIONS), "",
          "| 编号 | 目标 | 注入 |", "|---|---|---|"]
    for iid, rel, old, new in INJ.INJECTIONS:
        if old == "" and new == "__DEL__":
            what = "删除文件"
        elif old == "" and new.startswith("__TRUNC__:"):
            what = "截断到 %s 字节" % new.split(":")[1]
        else:
            what = "`%s` → `%s`" % (old[:36], new[:36])
        L.append("| %s | `%s` | %s |" % (iid, rel, what))
    L += ["", "## 四、阈值与处置", "",
          "- 通过线：verify 100% PASS 且 0 SKIP；变异全抓（MISSED 0 / INVALID 0）；注入全抓；PII hits=0。",
          "- 变异改的是口径（模型/迁移/repo/seed），改完必须重建库，否则库里仍是旧结构、变异会安静通过。",
          "- 注入改的是交付物本身，不重建库。两类分工不可互换。",
          "- 全程比对交付树 sha256，差异必须为 0（防变异残留进包）。",
          "- 跨平台：Windows 与 Ubuntu 各跑一遍，日志在 `report/`。", ""]
    return "\n".join(L)


def main():
    rc, out = run("tools/verify.py")
    # ★ 不在 build_docs 里重跑 mutate / inject：各要 3~4 分钟，且它们的结果已由
    #   tools/mutate.py、tools/inject.py 各自写进 report/。这里只要清单条数（从代码读）。
    import inject as _INJ
    import mutate as _MU
    nm, ni = len(_MU.MUTATIONS), len(_INJ.INJECTIONS)
    W("ACCEPTANCE.md", acceptance(out))
    W("docs/VERIFICATION_MATRIX.md", matrix(out))
    scanned, hits = P.scan(ROOT)
    print("verify_rc=%d 断言=%d ｜ 变异 %d ｜ 注入 %d ｜ pii scanned=%d hits=%d"
          % (rc, len([l for l in out.splitlines() if l.startswith(("[PASS]", "[FAIL]"))]),
             nm, ni, scanned, len(hits)))
    return 0 if rc == 0 and not hits else 1


if __name__ == "__main__":
    sys.exit(main())
