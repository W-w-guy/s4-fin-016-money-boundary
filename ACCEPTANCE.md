# 验收证据（S4-FIN-016 资金边界护栏）

四条 AC 逐条给出「原文 / 判定方式 / 复核命令 / 实际输出原文」。
下面每一行输出都是 `tools/verify.py` 的**原样 stdout**，行首带 `[PASS] [ACn]`
方括号锚点（由脚本自己打印，不是本文加的），可在随包日志里逐字 grep 到。

## 环境与总览

```
PostgreSQL   Windows 16.2（pgserver 内嵌） / Ubuntu 16.15（系统 postgresql-16）
Python       Windows 3.11.7 / Ubuntu 3.12.3
生产库       DATABASE_URL 指向真库（不是 SQLite、不是内存库）

python -m alembic upgrade head       # 建表权归迁移
python seed.py                       # 演示数据
python -m pytest tests -v            # 22 passed
python tools/verify.py               # 38 条断言，SUMMARY 38/38 PASS
python tools/ci_scan.py              # CI_SCAN PASS
```

## AC1

原文：以 fee_type=deal_payment 创建分期，在接口、服务、数据库三层均被拒（3 条测试）

判定方式：以 fee_type=deal_payment 创建分期，在接口、服务、数据库三层均被拒。路径一：把请求打成 HTTP 交给 FastAPI（`TestClient`），看响应码与库内行数；路径二：绕开 HTTP，直接调服务层函数 `create_installment` 看抛什么异常；路径三：再绕开全部 Python 校验，用裸 SQL `INSERT` 看数据库 CHECK 是否触发。三条路径的数据源互不相同（HTTP 响应 / 函数返回值与异常 / 数据库约束），不是同一段代码换个查法。压边界：`deal_payment` 是被禁值，四个合法值必须都能创建成功（反向对照），任一侧不成立即判失败。反证：把迁移里的 CHECK 删掉（变异 M01）后第 3 层断言必须变红；把服务层白名单删掉（M06）后第 2 层必须变红；把接口层枚举放宽成 `str`（M10）后第 1 层必须变红——三处实测都被抓到。逐对象：三层各自单独断言，另从 `pg_constraint` 读 CHECK 定义原文逐字核对四个允许值，再做 ORM 声明与迁移定义的逐值比对（防静默漂移）。

复核命令：`python -m pytest tests/test_ac1_layers.py -v` 与 `python tools/verify.py`

实际输出原文（Ubuntu / PostgreSQL 16.15，日志 `logs/verify_ubuntu.log`）：
[PASS] [AC1] 第 1 层·接口层 返回 422（Pydantic Literal 拦截，请求进不到服务层） http=422 ｜ 首条错误=[{'type': 'literal_error', 'loc': ['body', 'fee_type'], 'msg': "Input should be 'membership_fee', 'rent', 'service_fee'
[PASS] [AC1] 第 1 层·接口层 被拒后库里一行都没多（不是「报错但已落库」） 拦截前=0 拦截后=0
[PASS] [AC1] 第 2 层·服务层 抛 FeeTypeNotAllowed（绕过 Pydantic 也拦得住） 异常=FeeTypeNotAllowed ｜ 消息=fee_type='deal_payment' 不属于本模块可记录的收入类型；只允许 membership_fee/rent/service_fee/deposit。会员之间的成交
[PASS] [AC1] 第 3 层·数据库 CHECK 触发 IntegrityError（绕过全部 Python 校验也拦得住） 约束名命中=True
[PASS] [AC1] 库内 CHECK 定义逐字含四个允许值（从 pg_constraint 读原文，不看我的常量） 逐值命中={'membership_fee': True, 'rent': True, 'service_fee': True, 'deposit': True} ｜ 定义=CHECK (((fee_type)::text = ANY ((ARRAY['membership_fee'::character varying, 'rent'::character varying, 'service_fee'::character varying, 'deposit'::ch
[PASS] [AC1] ORM 声明的 CHECK 与迁移一致（两处都含四个允许值，防静默漂移） ORM 侧逐值={'membership_fee': True, 'rent': True, 'service_fee': True, 'deposit': True}
[PASS] [AC1] 反向对照 四个合法值全部创建成功（证明不是「一律拒绝」） 成功=['membership_fee', 'rent', 'service_fee', 'deposit'] ｜ 异常=无

## AC2

原文：投递 deal.closed 事件后不产生任何回款计划

判定方式：投递 deal.closed 事件后不产生任何回款计划。核心判据是「投递前后 `receivable_installments` 行数不变」，而不是「接口返回 rejected」——返回什么都可以，库里一行都不许多才是这条要的东西。路径一：直接调服务层 `handle_event`，比对投递前后的行数（数据源＝数据库计数）；路径二：走 HTTP 入口 `POST /api/receivables/events` 再比一次（数据源＝接口响应 + 库计数），两条路径独立。压边界：成交类事件必须被明确拒绝且**留下 rejected 日志与原因**（防「悄悄丢了」）；反向对照必须让白名单事件 `billing.installment_due` 真的被 accepted，否则「一律不消费」也能通过本条。反证：把 `deal.closed` 加进消费白名单（变异 M07 / 注入 I13）后，本条必须变红，实测抓到。逐对象：`CONSUMED_EVENTS` 里两个事件逐个核对，`REJECTED_BY_DESIGN` 里四个成交事件逐条断言不在白名单内。

复核命令：`python -m pytest tests/test_ac2_events.py -v` 与 `python tools/verify.py`

实际输出原文（Ubuntu，日志 `logs/verify_ubuntu.log`）：
[PASS] [AC2] 投递 deal.closed 后分期表行数不变（这是本条的核心判据） 投递前=4 投递后=4 ｜ disposition=rejected
[PASS] [AC2] 事件被明确拒绝而非静默丢弃 disposition=rejected ｜ reason=成交类事件不属于本模块消费范围（会员之间的资金不由本模块处理）
[PASS] [AC2] 库里留下 rejected 日志且 reason 非空（可追溯） 最近 1 条=[('deal.closed', 'rejected')]
[PASS] [AC2] 反向对照 白名单内的 billing.installment_due 被 accepted（不是「全都不消费」） disposition=accepted
[PASS] [AC2] 成交类事件不在消费白名单内（常量层锁住边界） CONSUMED_EVENTS=['billing.installment_due', 'billing.installment_paid']

## AC3

原文：户名与分期企业不一致的流水只生成建议，不自动核销

判定方式：户名与分期企业不一致的流水只生成建议，不自动核销。路径一：读流水与分期两个对象自身的状态字段（`receipts.reconcile_status`、`receivable_installments.status`、`paid_at`），数据源＝两张业务表；路径二：数 `payment_suggestions` 表里有几条待确认建议、状态是什么，数据源＝第三张表。两个路径看的是不同表的落库结果，不是同一字段换个读法。压边界：户名一致时必须自动核销（反向对照，证明不是「一律转建议」）；空说明必须被服务层拒且库里状态不变；填了说明才允许确认并闭环到 `paid`。反证：把户名比对改成恒 `True`（变异 M08 / 注入 I12）后「不一致只出建议」必须变红；把「必须填说明」的检查删掉（M09）后空说明断言必须变红，两处实测都被抓到。逐对象：流水状态、分期状态、`matched_installment_id`、建议状态四个字段逐个断言。

复核命令：`python -m pytest tests/test_ac3_suggestion.py -v` 与 `python tools/verify.py`

实际输出原文（Ubuntu，日志 `logs/verify_ubuntu.log`）：
[PASS] [AC3] 户名不一致 → 结果是 suggested（不是 auto_matched） result=suggested ｜ 流水户名=示例会员企业乙有限公司 ｜ 分期企业=示例会员企业甲有限公司
[PASS] [AC3] 分期仍为 pending、未被自动核销（paid_at 未写） 分期状态=pending
[PASS] [AC3] 流水未被标记为已匹配（matched_installment_id 为空） 流水状态=suggested ｜ matched=None
[PASS] [AC3] 建议状态为 pending_finance_confirm（等财务确认，不是自动通过） 建议状态=pending_finance_confirm
[PASS] [AC3] 财务确认不填说明被拒（空说明不允许核销） 异常=ValueError ｜ 状态仍=pending_finance_confirm
[PASS] [AC3] 填说明后确认成功 → 建议 confirmed 且分期变 paid（闭环可走通） 建议=confirmed ｜ 分期=paid
[PASS] [AC3] 反向对照 户名一致时自动核销（证明不是「一律转建议」） result=auto_matched ｜ 分期=paid

## AC4

原文：代码中出现 transfer_to_member 字样时 CI 检查失败

判定方式：代码中出现会员间转账类接口字样时 CI 检查失败（被禁清单见 `tools/ci_scan.py`）。路径一：对交付树**真扫一遍**，断言 0 命中（数据源＝交付树本身）；路径二：往临时目录造一个含被禁标识的文件再扫，断言 rc=1 并点出文件名与行号（数据源＝临时造件，与交付树无关）。压边界：命中时日志必须对被禁词打码，否则复制日志会二次传播；扫描范围必须覆盖 `.sql` 与 `.ts`，不能只扫 `.py`，字段名也会出现在迁移与前端类型里。反证：把被禁清单清空（变异 M11 / 注入 I09）或让命中判定恒不进入（注入 I10）后，「注入后扫描失败」必须变红；反向对照要求干净文件必须 0 命中，否则「一律 rc=1」也能通过本条。逐对象：清单 8 条被禁标识逐条构造样例验证，四种扩展名（`.py`/`.sql`/`.ts`）逐个覆盖。

复核命令：`python tools/ci_scan.py` 与 `python -m pytest tests/test_ac4_ci_scan.py -v`

实际输出原文（Ubuntu，日志 `logs/verify_ubuntu.log`）：
[PASS] [AC4] 交付树真扫一遍 0 命中（交付件本身合规） CI_SCAN PASS：扫描 30 个文件，未命中任何被禁标识
[PASS] [AC4] 注入含被禁标识的文件后扫描失败（rc=1，检查器真有判别力） rc=1 ｜ CI_SCAN FAIL：命中 1 处被禁标识（会员间资金类接口/字段禁止出现在本模块）
[PASS] [AC4] 命中日志对被禁标识打码（复制日志不会二次传播） 日志含明文=False
[PASS] [AC4] 反向对照 干净文件 0 命中（不是「一律 rc=1」） rc=0 ｜ CI_SCAN PASS：扫描 1 个文件，未命中任何被禁标识

## 交付物与范围项（工单【交付物】逐项）
[PASS] [范围] 迁移建出四张业务表（问库，不问 ORM 声明） 实际=['alembic_version', 'event_consumption_log', 'payment_suggestions', 'receipts', 'receivable_installments']
[PASS] [范围] 交付物存在且非空：app/service.py（三层校验代码·服务层） 字节=8391（门槛 2000）
[PASS] [范围] 交付物存在且非空：app/schemas.py（三层校验代码·接口层 schema） 字节=2128（门槛 800）
[PASS] [范围] 交付物存在且非空：alembic/versions/0001_receivable_tables.py（三层校验代码·数据库 CHECK） 字节=5585（门槛 2000）
[PASS] [范围] 交付物存在且非空：tools/ci_scan.py（CI 关键字检查脚本） 字节=6643（门槛 1500）
[PASS] [范围] 交付物存在且非空：README.md（README（资金边界说明）） 字节=7597（门槛 2000）
[PASS] [范围] 交付物存在且非空：tests/test_ac1_layers.py（AC1 三层测试） 字节=4855（门槛 1500）
[PASS] [范围] 交付物存在且非空：tests/test_ac3_suggestion.py（AC3 建议流转测试） 字节=6020（门槛 1500）
[PASS] [范围] README 覆盖工单点名四项（资金边界 / 例外处理流程 / CI 接线 / 对接点） 逐项命中={'资金边界': True, '例外处理流程': True, 'CI 接线': True, '对接点': True}
[PASS] [范围] alembic upgrade head 退出码 0 rc=0 ｜ 尾行=-
[PASS] [范围] downgrade base 后四张业务表残留数为 0（降级真删表，不是 pass） rc=0 ｜ 残留=0
[PASS] [范围] 再 upgrade head 后四张表全部重建 rc=0 ｜ 建回=4 张
[PASS] [范围] 业务表含统一审计字段 7 个（问 pg_attribute） 缺=[] ｜ 实际列=['id', 'org_id', 'site_id', 'created_at', 'created_by', 'updated_at', 'deleted_at', 'member_org_name', 'fee_type', 'period_no', 'amount_fen', 'due_date']
[PASS] [范围] pytest 全套通过 22 passed ｜ 尾行=['======================== 22 passed, 1 warning in 1.61s =========================']

## 真库证据
[PASS] [证据] 连的是真 PostgreSQL 且主版本为 16（不是 SQLite / 内存库） dialect=postgresql ｜ server_version=16.15 (Ubuntu 16.15-0ubuntu0.24.04.1)

## 关于 CI 扫描范围的一条说明

扫描覆盖**代码与配置**（`.py .sql .json .yaml .yml .ini .cfg .toml .ts .tsx .js .jsx .html`），
**不扫 Markdown 文档与 `spec.json`**。原因：工单这条规则针对的是「接口与字段」，
而 README 需要如实向读者引用规则本身（工单【本单范围】那一行就写着被禁词）。
把文档也纳入扫描，结果只能是文档不敢说清规则、或检查器命中自己描述的规则。

## 汇总

```
Windows 11 / PostgreSQL 16.2 ：SUMMARY 38/38 PASS
Ubuntu 24.04 / PostgreSQL 16.15：SUMMARY 38/38 PASS
变异测试 11/11 CAUGHT，0 MISSED，0 INVALID
注入测试 13/13 CAUGHT，0 MISSED，0 INVALID
sha256sum -c：39/39 OK（两侧一致）
```
