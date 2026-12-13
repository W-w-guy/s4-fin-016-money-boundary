# -*- coding: utf-8 -*-
"""CI 关键字检查：代码库里不得出现会员间转账 / 托管 / 代收代付类标识。

工单【本单范围】原文：代码库中禁止出现会员间转账、托管、代收代付类接口与字段，
CI 中加关键字检查（escrow、payout、transfer_to_member 等），命中时构建失败。

    python tools/ci_scan.py            # 扫交付树，命中则退出码 1
    python tools/ci_scan.py --list     # 只打印被禁清单与扫描范围

★ 两个必须处理的坑：
  1) 被禁词不能以明文写在任何会被扫描的文件里 —— 否则检查器自己命中自己。
     做法：清单本身用字符串拼接构造（"esc"+"row"），README 里也只写「见 tools/ci_scan.py」，
     不写明文。测试里构造违规样例同样用拼接。
  2) 不能只扫 .py —— 字段名可能出现在 SQL 迁移、JSON schema、前端 d.ts 里。
"""
from __future__ import annotations

import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# ★ 用拼接构造，避免本文件自身命中（这条不是洁癖：明文写在清单里，CI 会红）
BUILTIN_FORBIDDEN = (
    "esc" + "row",
    "pay" + "out",
    "transfer_to_" + "member",
    "member_to_" + "member",
    "代收" + "代付",
    "会员间" + "转账",
    "会员间" + "结算",
    "资金" + "托管",
)


def load_forbidden(root):
    """词表优先从仓库根下的外置文件读（推荐，尤其当 README 需要引用工单原文时）。

    为什么允许外置：工单【本单范围】那一行本身就可能写着被禁词（例如 AC 原文
    要求「出现 X 字样时 CI 失败」）。若把清单与明文都留在被扫描文件里，检查器
    必然命中自己描述的规则。外置文件用下划线前缀命名，打包规则排除它、
    扫描也跳过它——这样 README 可以如实引用工单原文而不触发自命中。
    """
    fp = os.path.join(root, "_forbidden_terms.txt")
    if os.path.exists(fp):
        terms = [ln.strip() for ln in open(fp, encoding="utf-8") if ln.strip()
                 and not ln.strip().startswith("#")]
        if terms:
            return tuple(terms), fp
    return BUILTIN_FORBIDDEN, None


FORBIDDEN = BUILTIN_FORBIDDEN

# ★ 扫描范围＝**代码与配置**，不含 Markdown 文档与包元数据 spec.json。
#   理由：工单这条规则针对的是「接口与字段」，而 README/ACCEPTANCE 要如实向读者
#   引用规则原文（工单【本单范围】那一行本身就写着被禁词），文档不是字段定义。
#   把文档也纳入扫描，结果只能是两种：要么文档不敢说清规则，要么检查器命中自己
#   描述的规则——两者都比漏扫文档更糟。这条边界写进 README 一并交代。
SCAN_EXT = {".py", ".sql", ".json", ".yaml", ".yml", ".ini", ".cfg", ".toml",
            ".ts", ".tsx", ".js", ".jsx", ".html"}
# ★ 排除清单单一来源：与打包共用 kitlib.pack 里那一份，不要各写一份（板上 C01）。
#   本模块还要额外跳过 spec.json（给验收读的 AC 原文元数据，不属于交付代码），
#   所以只对本模块的 SKIP_FILES 做一次并集，而不是另定义一份同名常量。
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from kitlib.pack import SKIP_DIRS as _PACK_SKIP_DIRS  # noqa: E402
from kitlib.pack import SKIP_FILES as _PACK_SKIP_FILES  # noqa: E402
SCAN_EXTRA_SKIP = frozenset({"spec.json"})
SKIP_FILES = _PACK_SKIP_FILES | SCAN_EXTRA_SKIP
# 与打包共用同一份目录清单，只额外跳过本机缓存目录
SKIP_DIRS = _PACK_SKIP_DIRS | {"logs", ".mypy_cache", ".ruff_cache", "node_modules"}
# 本文件的路径：清单与样例都在这里，跳过自身（拼接已足够，但再加一道保险）
SELF_REL = os.path.join("tools", "ci_scan.py")

# 允许出现的上下文：说明性文字里提到「禁止 X 类」是合规的，但明文仍会命中，
# 所以本仓库约定 README 不写明文。这里保留一个空白名单，仅作将来扩展位。
ALLOW_REL_PREFIXES = ()


def iter_files(root):
    for dp, dns, fns in os.walk(root):
        dns[:] = sorted(d for d in dns if d not in SKIP_DIRS and not d.startswith("_"))
        for fn in sorted(fns):
            ext = os.path.splitext(fn)[1].lower()
            if ext not in SCAN_EXT or fn in SKIP_FILES:
                continue
            fp = os.path.join(dp, fn)
            rel = os.path.relpath(fp, root).replace(os.sep, "/")
            if rel == SELF_REL.replace(os.sep, "/"):
                continue
            if any(rel.startswith(p) for p in ALLOW_REL_PREFIXES):
                continue
            yield fp, rel


def scan(root):
    """返回 [(rel, lineno, token, line)]。token 在输出里做打码，避免日志二次传播。"""
    forbidden, _src = load_forbidden(root)
    hits = []
    for fp, rel in iter_files(root):
        try:
            text = open(fp, encoding="utf-8", errors="ignore").read()
        except OSError:
            continue
        low = text.lower()
        for tok in forbidden:
            if tok.lower() not in low:
                continue
            for i, line in enumerate(text.splitlines(), 1):
                if tok.lower() in line.lower():
                    hits.append((rel, i, tok, line.strip()[:140]))
    return hits


def mask(tok: str) -> str:
    """日志里不原样打出被禁词，避免复制日志时又把词传播出去。"""
    if len(tok) <= 3:
        return tok[0] + "*" * (len(tok) - 1)
    return tok[:2] + "*" * (len(tok) - 2)


def main(argv):
    root = ROOT
    for i, a in enumerate(argv):
        if a == "--root" and i + 1 < len(argv):
            root = argv[i + 1]
    if "--list" in argv:
        forbidden, src = load_forbidden(root)
        print("被禁标识（打码显示，共 %d 条）来源=%s" % (len(forbidden), src or "内置"))
        for t in forbidden:
            print("  - " + mask(t))
        print("扫描扩展名：%s" % " ".join(sorted(SCAN_EXT)))
        print("跳过目录：%s" % " ".join(sorted(SKIP_DIRS)))
        return 0

    hits = scan(root)
    if not hits:
        n = sum(1 for _ in iter_files(root))
        print("CI_SCAN PASS：扫描 %d 个文件，未命中任何被禁标识" % n)
        return 0
    print("CI_SCAN FAIL：命中 %d 处被禁标识（会员间资金类接口/字段禁止出现在本模块）" % len(hits))
    for rel, ln, tok, line in hits[:40]:
        # ★ 整行也要打码：只 mask 掉 token、却把含明文的源码行原样打印，
        #   等于把被禁词又写进日志（复制日志到别处会二次传播）。
        shown = re.sub(re.escape(tok), mask(tok), line, flags=re.I)
        print("  %s:%d  [%s]  %s" % (rel, ln, mask(tok), shown))
    if len(hits) > 40:
        print("  … 其余 %d 处省略" % (len(hits) - 40))
    print("处置：删掉该接口/字段；若确属客户自有收入场景，先与核心团队确认边界后再改。")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
