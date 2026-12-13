# 回款与开票 · 资金边界护栏（S4-FIN-016）

会员空间平台「回款与开票对接」模块的资金边界护栏。本模块**只记录客户自己的**
会籍费、租金、服务费与押金四类收入，不处理会员之间的任何资金。

四道护栏各有一层技术落点，互为兜底：

| 护栏 | 落点 | 被绕开时的下一道 |
| --- | --- | --- |
| ① `fee_type` 只允许四类自有收入 | Pydantic `Literal`（接口层，422） | 服务层白名单 → 数据库 CHECK |
| ② 成交事件不生成回款计划 | `CONSUMED_EVENTS` 白名单 | 事件日志记 rejected，可追溯 |
| ③ 户名与分期企业不一致只出建议 | 服务层户名比对 | 建议需财务确认并填说明 |
| ④ 代码库无会员间资金标识 | `tools/ci_scan.py` | CI 中命中即构建失败 |

## 快速开始

```bash
# 1. 准备 PostgreSQL 16（或用环境变量指向已有库；本包自带起库脚本）
python tools/pgdev.py start          # 本机内嵌 PG，固定端口 55435
export DATABASE_URL="postgresql+psycopg2://postgres@127.0.0.1:55435/receivable_demo"

# 2. 建表（建表权归迁移，不用 create_all）
python -m alembic upgrade head

# 3. 灌演示数据（四类收入各一期 + 一条自动核销 + 一条疑似代付 + 一条被拒成交事件）
python seed.py

# 4. 跑测试
python -m pytest tests -v            # 22 passed

# 5. 全量自检（AC1~AC4 逐条断言，连真库）
python tools/verify.py               # SUMMARY 30/30 PASS

# 6. CI 关键字检查
python tools/ci_scan.py              # CI_SCAN PASS
```

依赖：Python 3.11+、PostgreSQL 16、`sqlalchemy>=2.0`、`alembic>=1.13`、
`pydantic>=2`、`psycopg2-binary`、`fastapi`、`httpx`、`pytest`。

## 资金边界（第一类护栏）

`fee_type` 只允许四个值，逐字来自工单【本单范围】：

```
membership_fee   会籍费
rent             租金
service_fee      服务费
deposit          押金
```

三层各写一条测试（`tests/test_ac1_layers.py`），**互不依赖**：

1. **接口层** —— `app/schemas.py` 用 `FeeType = Literal[...]`，非法取值在请求解析阶段
   就被 FastAPI 拦成 422，请求体进不到服务层。测试断言 422 **且库里一行都没多**
   （不是「报错但已落库」）。
2. **服务层** —— `app/service.py::create_installment` 自己再查一次白名单，抛
   `FeeTypeNotAllowed`。这一层保护的是**非 HTTP 调用方**（定时任务、脚本、别的模块
   直接 import）。只靠接口层校验等于只保护了 HTTP 入口。
3. **数据库层** —— 迁移里的 `CHECK (fee_type IN (...))`。这一层能挡住绕过全部
   Python 校验、直接连库 `INSERT` 的写入。测试用裸 SQL 插入，断言捕获
   `IntegrityError` 且错误信息里点出 `ck_installment_fee_type`。

反向对照：四个合法值必须都能创建成功。只证明「坏的被拒」不够——一个恒拒绝的
实现也能让前三条全绿。

## 资源对接的成交事件（第二类护栏）

模块只消费 `CONSUMED_EVENTS` 里白名单事件（`billing.installment_due` /
`billing.installment_paid`）。`deal.closed` 这类成交事件**明确拒绝**，
并且**不生成任何回款计划**。

判据是「投递后分期表行数不变」，而不是「接口返回 rejected」——接口返回什么都
可以，库里一行都不许多才是这条要的东西。

拒绝会写进 `event_consumption_log`（`disposition='rejected'` + 非空 `reason`）。
这是有意的：静默丢弃会让排查时看不出事件曾经到过。

## 例外处理流程：疑似代付（第三类护栏）

流水对方户名与目标分期的企业不一致时，系统**不自动核销**，只生成一条
`payment_suggestions` 记录（`status='pending_finance_confirm'`）并通知财务。

财务处理这一步有两条硬约束：

1. **必须填写说明**（`confirm_note`）。空说明在服务层被拒（`ValueError`），
   在数据库层也被 `CHECK` 挡住——即便有人直接 `UPDATE` 也写不进去。
2. **必须由财务确认**，不允许任何自动路径把建议直接改成 `confirmed`。

确认后：建议 → `confirmed`，分期 → `paid`，流水 → `confirmed` 且挂上分期 id。
驳回后：建议 → `rejected`，流水回 `unmatched`，分期保持 `pending`。

户名比对做**最小归一**（去空白、全角转半角、去常见标点），**不做模糊匹配**。
`示例会员企业甲有限公司` 与 `示例会员企业乙有限公司` 不会被判成同一家。

## CI 关键字检查（第四类护栏）

工单要求：代码库中禁止出现会员间转账、托管、代收代付类接口与字段，CI 中加
关键字检查，命中时构建失败。

```bash
python tools/ci_scan.py            # 0 命中 → rc=0
python tools/ci_scan.py --list     # 打印被禁清单（打码）与扫描范围
```

被禁清单在 `tools/ci_scan.py` 里用**字符串拼接**构造，不在任何被扫描文件中留明文——
否则检查器会命中自己。命中日志同样**打码**：把被禁词写进 CI 日志等于二次传播。

扫描覆盖**代码与配置**：`.py .sql .json .yaml .yml .ini .cfg .toml .ts .tsx .js .jsx .html`。
字段名也会出现在迁移 SQL 与前端类型定义里，只扫 `.py` 会漏。

**不扫 Markdown 文档与 `spec.json`**：这条规则针对的是「接口与字段」，而本 README
需要如实引用规则本身（工单原文里就写着被禁词）。把文档也纳入扫描，结果只能是
文档不敢说清规则、或检查器命中自己描述的规则。`spec.json` 是给验收读的 AC 原文
元数据，不是交付代码。

被禁词清单位于仓库根 `_forbidden_terms.txt`（下划线前缀，不进交付包、不参与扫描）。
若该文件缺失，脚本回退到内置清单（同样用字符串拼接构造，不在源码里留明文）。

CI 里接线（GitHub Actions）：

```yaml
- name: 资金边界关键字检查
  run: python tools/ci_scan.py
```

## 目录

```
app/schemas.py           接口层校验（Pydantic Literal）
app/service.py           服务层校验 + 户名比对 + 建议流转 + 事件消费
app/models.py            SQLAlchemy 2 模型（含 ORM 侧 CHECK）
app/api.py               FastAPI 路由
app/schema.py            建表权归迁移（DROP SCHEMA → upgrade head）
alembic/versions/0001_receivable_tables.py   建表 + 库级 CHECK + downgrade 真删
tools/ci_scan.py         CI 关键字检查
tools/verify.py          AC1~AC4 全量断言（入口）
app/checks.py            断言实现
tools/mutate.py          变异测试（11 处，改口径代码）
tools/inject.py          注入测试（13 处，改交付物本身）
seed.py                  演示数据
tests/                   22 个用例，按 AC 分四个文件
```

## 对接点（依赖 S3-MATCH）

本单依赖 S3-MATCH（供需、匹配与商机）。按【统一技术约定】用接口桩先行，
对接点为事件投递：外部把事件 POST 到 `/api/receivables/events`，
body `{"event_name": "...", "payload": {...}}`。
本模块只按 `event_name` 判定是否消费，不解析 payload 结构——接真实 S3-MATCH 时
只需确认事件名与本模块白名单一致即可。

## 数据与保密

全部数据虚构：会员企业名统一以「示例」开头，不含真实企业名与人名；
金额一律以「分」存整数；交付件内不出现客户名称。

---

> 交付说明：本 README 只描述做了什么，不给分维度自评。
