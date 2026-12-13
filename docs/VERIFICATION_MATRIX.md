# 验证矩阵（S4-FIN-016 资金边界护栏）

本表由 `logs/verify_ubuntu.log` 的实跑输出直接生成，未手工编辑任何一行。
每行对应 `tools/verify.py` 的一条断言，状态取自该次运行的真实结果。

## 逐条 AC 的断言

### [证据]

| 状态 | 断言 |
|---|---|
| PASS | 连的是真 PostgreSQL 且主版本为 16（不是 SQLite / 内存库） dialect=postgresql ｜ server_version=16.15 (Ubuntu 16.15-0ubuntu0.24.04.1) |

### [范围]

| 状态 | 断言 |
|---|---|
| PASS | 迁移建出四张业务表（问库，不问 ORM 声明） 实际=['alembic_version', 'event_consumption_log', 'payment_suggestions', 'receipts', 'receivable_installments'] |
| PASS | 交付物存在且非空：app/service.py（三层校验代码·服务层） 字节=8391（门槛 2000） |
| PASS | 交付物存在且非空：app/schemas.py（三层校验代码·接口层 schema） 字节=2128（门槛 800） |
| PASS | 交付物存在且非空：alembic/versions/0001_receivable_tables.py（三层校验代码·数据库 CHECK） 字节=5585（门槛 2000） |
| PASS | 交付物存在且非空：tools/ci_scan.py（CI 关键字检查脚本） 字节=6643（门槛 1500） |
| PASS | 交付物存在且非空：README.md（README（资金边界说明）） 字节=7597（门槛 2000） |
| PASS | 交付物存在且非空：tests/test_ac1_layers.py（AC1 三层测试） 字节=4855（门槛 1500） |
| PASS | 交付物存在且非空：tests/test_ac3_suggestion.py（AC3 建议流转测试） 字节=6020（门槛 1500） |
| PASS | README 覆盖工单点名四项（资金边界 / 例外处理流程 / CI 接线 / 对接点） 逐项命中={'资金边界': True, '例外处理流程': True, 'CI 接线': True, '对接点': True} |
| PASS | alembic upgrade head 退出码 0 rc=0 ｜ 尾行=- |
| PASS | downgrade base 后四张业务表残留数为 0（降级真删表，不是 pass） rc=0 ｜ 残留=0 |
| PASS | 再 upgrade head 后四张表全部重建 rc=0 ｜ 建回=4 张 |
| PASS | 业务表含统一审计字段 7 个（问 pg_attribute） 缺=[] ｜ 实际列=['id', 'org_id', 'site_id', 'created_at', 'created_by', 'updated_at', 'deleted_at', 'member_org_name', 'fee_type', 'period_no', 'amount_fen', 'due_date'] |
| PASS | pytest 全套通过 22 passed ｜ 尾行=['======================== 22 passed, 1 warning in 1.61s ========================='] |

### [AC1]

| 状态 | 断言 |
|---|---|
| PASS | 第 1 层·接口层 返回 422（Pydantic Literal 拦截，请求进不到服务层） http=422 ｜ 首条错误=[{'type': 'literal_error', 'loc': ['body', 'fee_type'], 'msg': "Input should be 'membership_fee', 'rent', 'service_fee' |
| PASS | 第 1 层·接口层 被拒后库里一行都没多（不是「报错但已落库」） 拦截前=0 拦截后=0 |
| PASS | 第 2 层·服务层 抛 FeeTypeNotAllowed（绕过 Pydantic 也拦得住） 异常=FeeTypeNotAllowed ｜ 消息=fee_type='deal_payment' 不属于本模块可记录的收入类型；只允许 membership_fee/rent/service_fee/deposit。会员之间的成交 |
| PASS | 第 3 层·数据库 CHECK 触发 IntegrityError（绕过全部 Python 校验也拦得住） 约束名命中=True |
| PASS | 库内 CHECK 定义逐字含四个允许值（从 pg_constraint 读原文，不看我的常量） 逐值命中={'membership_fee': True, 'rent': True, 'service_fee': True, 'deposit': True} ｜ 定义=CHECK (((fee_type)::text = ANY ((ARRAY['membership_fee'::character varying, 'rent'::character varying, 'service_fee'::character varying, 'deposit'::ch |
| PASS | ORM 声明的 CHECK 与迁移一致（两处都含四个允许值，防静默漂移） ORM 侧逐值={'membership_fee': True, 'rent': True, 'service_fee': True, 'deposit': True} |
| PASS | 反向对照 四个合法值全部创建成功（证明不是「一律拒绝」） 成功=['membership_fee', 'rent', 'service_fee', 'deposit'] ｜ 异常=无 |

### [AC2]

| 状态 | 断言 |
|---|---|
| PASS | 投递 deal.closed 后分期表行数不变（这是本条的核心判据） 投递前=4 投递后=4 ｜ disposition=rejected |
| PASS | 事件被明确拒绝而非静默丢弃 disposition=rejected ｜ reason=成交类事件不属于本模块消费范围（会员之间的资金不由本模块处理） |
| PASS | 库里留下 rejected 日志且 reason 非空（可追溯） 最近 1 条=[('deal.closed', 'rejected')] |
| PASS | 反向对照 白名单内的 billing.installment_due 被 accepted（不是「全都不消费」） disposition=accepted |
| PASS | 成交类事件不在消费白名单内（常量层锁住边界） CONSUMED_EVENTS=['billing.installment_due', 'billing.installment_paid'] |

### [AC3]

| 状态 | 断言 |
|---|---|
| PASS | 户名不一致 → 结果是 suggested（不是 auto_matched） result=suggested ｜ 流水户名=示例会员企业乙有限公司 ｜ 分期企业=示例会员企业甲有限公司 |
| PASS | 分期仍为 pending、未被自动核销（paid_at 未写） 分期状态=pending |
| PASS | 流水未被标记为已匹配（matched_installment_id 为空） 流水状态=suggested ｜ matched=None |
| PASS | 建议状态为 pending_finance_confirm（等财务确认，不是自动通过） 建议状态=pending_finance_confirm |
| PASS | 财务确认不填说明被拒（空说明不允许核销） 异常=ValueError ｜ 状态仍=pending_finance_confirm |
| PASS | 填说明后确认成功 → 建议 confirmed 且分期变 paid（闭环可走通） 建议=confirmed ｜ 分期=paid |
| PASS | 反向对照 户名一致时自动核销（证明不是「一律转建议」） result=auto_matched ｜ 分期=paid |

### [AC4]

| 状态 | 断言 |
|---|---|
| PASS | 交付树真扫一遍 0 命中（交付件本身合规） CI_SCAN PASS：扫描 30 个文件，未命中任何被禁标识 |
| PASS | 注入含被禁标识的文件后扫描失败（rc=1，检查器真有判别力） rc=1 ｜ CI_SCAN FAIL：命中 1 处被禁标识（会员间资金类接口/字段禁止出现在本模块） |
| PASS | 命中日志对被禁标识打码（复制日志不会二次传播） 日志含明文=False |
| PASS | 反向对照 干净文件 0 命中（不是「一律 rc=1」） rc=0 ｜ CI_SCAN PASS：扫描 1 个文件，未命中任何被禁标识 |

## 缺陷注入（13 处，改交付物本身）

| 编号 | 注入内容 | 结果 |
|---|---|---|
| I01 | 删除 app/service.py | CAUGHT |
| I02 | 删除迁移文件 | CAUGHT |
| I03 | 删除 app/schemas.py | CAUGHT |
| I04 | 删除 tools/ci_scan.py | CAUGHT |
| I05 | 删除 README.md | CAUGHT |
| I06 | 把 README.md 截断到 300 字节 | CAUGHT |
| I07 | 删除 tests/test_ac1_layers.py | CAUGHT |
| I08 | 把迁移的 downgrade 改成空操作 | CAUGHT |
| I09 | 清空被禁词清单（检查器失明） | CAUGHT |
| I10 | 让命中判定恒不进入（检查器失明） | CAUGHT |
| I11 | 删掉服务层 fee_type 校验 | CAUGHT |
| I12 | 户名比对改成恒 True | CAUGHT |
| I13 | 把 deal.closed 加进消费白名单 | CAUGHT |

## 变异测试（11 处，改口径代码）

| 编号 | 变异内容 | 结果 |
|---|---|---|
| M01 | 迁移里去掉 fee_type CHECK | CAUGHT |
| M02 | CHECK 里少一个合法值（只留 3 个） | CAUGHT |
| M03 | 迁移的 downgrade 变空操作 | CAUGHT |
| M04 | ORM 的 site_id 列名改一字（与迁移漂移） | CAUGHT |
| M05 | ORM 的 CHECK 少一个合法值（与迁移漂移） | CAUGHT |
| M06 | 服务层不再校验 fee_type | CAUGHT |
| M07 | 把 deal.closed 纳入消费白名单 | CAUGHT |
| M08 | 户名比对恒 True（一律自动核销） | CAUGHT |
| M09 | 不再要求财务填写说明 | CAUGHT |
| M10 | 接口层枚举放宽成 str | CAUGHT |
| M11 | 清空被禁词清单 | CAUGHT |

## 可独立验收 vs 须集成后验收

| AC | 能否独立验收 | 说明 |
|---|---|---|
| AC1 三层拒绝 | 可独立 | 三层各自的测试与本单其他模块无关 |
| AC2 成交事件不生成计划 | 可独立 | 事件名白名单是模块内常量 |
| AC3 户名不一致只出建议 | 可独立 | 建议表与核销逻辑都在本模块 |
| AC4 CI 关键字检查 | 可独立 | 脚本自带造违规样例自证 |

## 不通过的处置

| 情形 | 处置 |
|---|---|
| 某条断言 FAIL | 判缺陷，整改后重跑全部 38 条，不接受只跑失败那条 |
| 变异/注入出现 MISSED 或 INVALID | 视为该条防线未被验证，与交付件缺陷同等严重，必须补断言后重跑 |
| 库版本或环境不符（非 PG16） | 判环境缺陷，先修环境再复验，不算通过 |
| 复验仍不过 | 提交前解决；已交付则申请返工轮次 |
