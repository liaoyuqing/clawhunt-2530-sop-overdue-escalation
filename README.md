# 会员空间平台 · SOP 待办超时提醒与逐级升级

订单 S3-SOP-013（backend）。本服务负责 SOP 待办的超时扫描、截止前提醒、逾期标记、按工作日历逐级升级，以及主管侧的升级待办查询。只使用虚构数据，示例中的组织、会所、用户均为演示数据。

**公开仓库**：https://github.com/liaoyuqing/clawhunt-2530-sop-overdue-escalation （匿名可读）。

## 一、交付内容

- **周期超时扫描任务**：`python -m app.worker.scan` 常驻 worker，每轮按 `SOP_SCAN_INTERVAL_MINUTES`（默认 15，>=1）休眠后调用一次 `OverdueScanner.run(now)`；`notifier` 与 `site_managers` 必须显式注入，生产入口使用 `LoggingNotifier` 与 `SOP_SITE_MANAGERS_JSON` 配置的主管目录，不使用 `RecordingNotifier` / `IamStub.demo()`。worker 不经过 `POST /api/sop/scan/run`，不受 `SOP_STUB_AUTH_ENABLED=false` 的 HTTP 401 影响。
- 三级时间阶梯：截止前 4 个工作小时提醒执行人（默认值，可由模板或步骤覆盖为任意 >=1 的整数，但不能关闭）；到截止时间标记逾期并通知执行人（escalation_level=1）；超过截止 1 个工作日仍未完成则升级给待办所属会所的主管（escalation_level=2），通知附待办链接。
- 步骤 escalation=remind_only 时只提醒执行人，不产生 level=2 通知。
- 通知记录表 sop_notify_log：唯一键 (todo_id, escalation_level, notify_kind) 保证同一待办同一级别同一通知类型只落一行；投递失败的行可在后续扫描中重试，但仍复用原行。
- 查询接口 GET /api/sop/escalations/my：按当前登录用户过滤 level=2、target_user_id=本人、org_id=Principal.org_id 且未删除的升级记录；org_id 只来自服务端会话/令牌。
- 冻结时间测试：同一扫描函数在截止前 5 个工作小时（不提醒）、截止前 4 个工作小时（提醒）、截止（level=1）、截止后 1 个工作日（level=2）四个时点运行，断言通知对象、级别、时点与幂等性。
- Alembic 迁移、演示数据与命令行工具，以及本 README。

## 二、时间阶梯与判定顺序

扫描只加载 status in (pending, in_progress)、deleted_at is null、due_at <= now + lookahead_days 的待办，按 due_at 升序处理。对每个待办依次判定：

| 顺序 | 触发条件 | 动作 | escalation_level | 通知对象 | 幂等键中的 notify_kind |
| --- | --- | --- | --- | --- | --- |
| 1 | now >= due_at 前移 4 个工作小时，且 now < due_at | 截止前提醒 | 0 | 执行人 | remind_before_due |
| 2 | now >= due_at | 写入 overdue_at，通知执行人 | 1 | 执行人 | overdue |
| 3 | now >= add_working_days(due_at, 1) | 升级会所主管，附待办链接 | 2 | 待办所属会所主管 | escalate_manager |
| 3' | 同上，但步骤为 remind_only | 再次提醒执行人，不升级 | 1 | 执行人 | remind_repeat |

说明：

- 前移 4 个工作小时用工作日历 shift_working_hours(due_at, 4, direction=-1) 计算，跳过夜间、午休、周末与节假日；不是简单减 4 小时。
- 升级时点用 add_working_days(due_at, 1) 按工作日历推进，跨周末或节假日时自动落到下一个工作日，不是自然日 +1。
- 已完成（completed）、已跳过（skipped）、已取消（cancelled）的待办不在扫描范围；软删除（deleted_at 非空）同样跳过。
- 阈值解析优先级：步骤级覆盖 > 模板级覆盖 > 部署默认（4 个工作小时 / 1 个工作日）。remind_before_work_hours 只允许 >=1 的整数，配置可以调整数值但不能关闭提醒；Settings、EscalationPolicy 与数据库 CHECK 三处同时拒绝 0。
- 缺少会所主管时，本次升级不发送，记入扫描报告的 failures，不会退回给执行人；下一轮扫描会再次尝试。

## 三、幂等与并发安全

通知写入与去重由数据库唯一键兜底：

- 唯一键：uq_sop_notify_log_dedup (todo_id, escalation_level, notify_kind)。
- 写入语句：INSERT ... ON CONFLICT (todo_id, escalation_level, notify_kind) DO NOTHING RETURNING id。
- 判定：RETURNING 返回 id 表示本进程抢到了这条通知；返回空表示已有记录，计为 duplicates，不再发送。
- 不使用 rowcount 判定：PostgreSQL 对 INSERT ... ON CONFLICT 的 rowcount 返回 -1，SQLAlchemy 亦不保证该值；RETURNING 是跨 PostgreSQL 16 与 SQLite 3.45 的一致判据。
- 已存在的行若 delivery_status=failed，则复用该行重试：更新目标、链接、载荷与时间，投递成功后就地改为 sent，不新增行。
- 因此同一时点重复运行、多个进程同时扫描、甚至接口回放同一时刻，都不会重复发送同一条通知。

## 四、HTTP 接口

鉴权默认关闭；开发/测试显式 `SOP_STUB_AUTH_ENABLED=true` 后才接受请求头 X-Stub-User（IAM 桩）；生产替换为 S2-IAM 令牌校验，见第七节。所有时间以带时区的 ISO 8601 返回，统一为 UTC。

| 方法 | 路径 | 权限 | 主要参数 | 返回 |
| --- | --- | --- | --- | --- |
| GET | /healthz | 无 | 无 | status、service |
| GET | /api/sop/tasks | 登录用户（按 org 隔离） | status、site_id、assignee_user_id、overdue_only、limit（1..200）、offset | items、total、limit、offset |
| GET | /api/sop/notify-logs | 登录用户（按 org 隔离） | todo_id、escalation_level（0..2）、notify_kind、target_user_id、limit、offset | 通知记录分页 |
| GET | /api/sop/escalations/my | 登录用户 | status、include_closed、limit、offset | principal、items（升级待办 + 通知记录）、total、limit、offset |
| POST | /api/sop/scan/run | sop_admin 或 org_admin | 可选 JSON {now}，仅用于向过去回放；缺省用服务端时钟 | 扫描报告（候选数、提醒数、逾期数、升级数、重复数、重试数、失败、通知明细） |

状态码：未携带或未知 X-Stub-User 返回 401；非管理员调用扫描接口返回 403；未知 status 取值、naive 时间（不带时区）、`now` 超出 `SOP_SCAN_REPLAY_WINDOW_MINUTES` 或落在未来（服务器时刻 +1 分钟以上）均返回 422；查询成功返回 200。回放窗口只允许向过去补跑，禁止把扫描时钟往前推，以避免提前升级与通知竞态。

GET /api/sop/escalations/my 的默认行为：只返回 status in (pending, in_progress) 的待办；传 include_closed=true 或显式 status=completed/skipped/cancelled 可查看已关闭记录。结果按升级通知时间倒序。

## 五、数据模型（PostgreSQL 16，Alembic 版本 0001）

业务表统一包含 id(UUID)、org_id、site_id、created_at、created_by、updated_at、deleted_at（软删除）。金额字段本单不涉及。

| 表 | 作用 | 关键列与约束 |
| --- | --- | --- |
| sop_template | 模板 | org_id、code、name、remind_before_work_hours、escalation_after_work_days；唯一键 (org_id, code) |
| sop_step | 步骤 | template_id、code、name、seq、escalation（escalate/remind_only）、两级阈值覆盖；唯一键 (template_id, code) |
| sop_todo | 待办 | step_id、site_id、title、assignee_user_id、due_at、status、completed_at、overdue_at、escalated_at、escalation_level、link_url |
| sop_notify_log | 通知记录 | todo_id、escalation_level、notify_kind、target_user_id、target_role、channel、link_url、payload(JSON)、delivery_status、message_id、error、sent_at；唯一键 (todo_id, escalation_level, notify_kind) |
| sop_calendar_day | 日历覆盖 | org_id、site_id（可空=组织级）、work_date、is_workday、work_start、work_end、note；唯一键 (org_id, site_id, work_date) |

索引覆盖待办扫描条件（status、due_at、deleted_at）、通知查询（todo_id、escalation_level、target_user_id）与日历读取（org_id、work_date）。

## 六、工作日历对接点（S3-SOP-006）

本服务不自行维护节假日表，而是通过 CalendarProvider 读取：

- 协议：CalendarProvider.for_scope(org_id, site_id) -> WorkCalendar。
- 默认实现 DbCalendarProvider：读取 sop_calendar_day，site_id 为空的行作为组织级默认，站点行覆盖组织级；缓存按 (org_id, site_id)。
- WorkCalendar 提供 is_workday、working_hours_between、shift_working_hours、add_working_days 四个纯函数；工作时段来自 WorkProfile（默认 09:00-18:00，午休 12:00-13:00，UTC+8 固定偏移）。
- 没有日历行的日期按周一至周五工作日、周末休息处理，作为导入前的兜底。
- 对接方式：S3-SOP-006 的节假日/调休维护功能只需把结果写入 sop_calendar_day（is_workday=false 表示节假日，true 表示调休上班）；本服务无需改动即可生效。若 S3-SOP-006 以 HTTP 提供日历，则实现一个新的 CalendarProvider 并在 factory.build_calendar_provider 中替换即可。

## 七、外部依赖桩、生产替换路径与部署前置条件

仓库内的桩只用于演示与测试。生产发布前必须按以下替换点接线，任何一处仍使用桩都会导致身份、升级对象或通知渠道不正确。

| 依赖 | 仓库内桩/默认实现 | 生产替换点（文件::函数或类） | 替换后的必要条件 |
| --- | --- | --- | --- |
| IAM / 登录态 | IamStub.demo()；get_principal 读 X-Stub-User | 解析 S2-IAM Bearer 令牌注入 Principal；删除桩头分支 | 生产置 SOP_STUB_AUTH_ENABLED=false（桩头一律 401）；org_id 只由令牌注入 |
| 会所主管目录 | app/services/iam.py::IamStub.manager_of 返回写死的演示主管 | 实现 app/services/iam.py::SiteManagerDirectory 协议，按 site_id 查询组织服务的会所成员/主管关系 | 每个启用会所至少一名主管；缺主管时扫描记 failures，不静默降级或改发执行人 |
| 通知发送 | app/services/notifier.py::RecordingNotifier / LoggingNotifier | 实现 Notifier.send(Notification) -> message_id，接入站内信或 IM | 失败抛异常；扫描写 delivery_status=failed，下一轮复用原行重试；发送幂等键使用通知记录 id |
| 工作日历 | StaticCalendarProvider（测试）与 DbCalendarProvider（读 sop_calendar_day） | 保持 DbCalendarProvider；若 S3-SOP-006 以 HTTP 提供日历，实现 CalendarProvider.for_scope 并在 app/services/factory.py::build_calendar_provider 替换 | 先导入节假日与调休；未导入日期按周一至周五兜底 |
| 调度 | 仓库内置常驻 worker：app/worker/scan.py（python -m app.worker.scan）；周期读 SOP_SCAN_INTERVAL_MINUTES（默认 15） | 部署时直接运行 worker，进程守护交给 systemd / Supervisor / Kubernetes Deployment；worker 使用配置的 Notifier 与主管目录，不调用 HTTP /scan/run | 每轮调用 OverdueScanner.run(now)；SOP_STUB_AUTH_ENABLED=false 的 HTTP 401 不影响 worker；多副本并发由唯一键兜底 |

### 7.1 周期扫描任务部署（app.worker.scan）

仓库内置常驻 worker，直接调用 `OverdueScanner.run(now)`，不依赖 HTTP `/api/sop/scan/run` 的鉴权（生产 `SOP_STUB_AUTH_ENABLED=false` 时该接口返回 401，worker 不受影响）：

```bash
python -m alembic upgrade head
export SOP_DATABASE_URL='postgresql+psycopg://<user>:<password>@<db-host>:5432/<database>'   # 仅经环境变量注入，不落盘
export SOP_SITE_MANAGERS_JSON='{"site-river":"u-river-lead","site-hill":"u-hill-lead"}'
python -m app.worker.scan            # 常驻：每轮结束 sleep(SOP_SCAN_INTERVAL_MINUTES*60) 秒后再触发下一轮
python -m app.worker.scan --once     # 单轮；也可用 --ticks N 后退出，或交给外部调度器按同一命令轮询
```

- 周期：`Settings.scan_interval_minutes` 来自 `SOP_SCAN_INTERVAL_MINUTES`，默认 15，0/负数在启动时被 `Settings` 拒绝；`run_scan_loop` 每轮后按该值×60 秒调用注入的 `sleep`。
- 依赖注入：`run_scan_loop` / `run_scan_once` 的 `notifier: Notifier` 与 `site_managers: SiteManagerDirectory` 是必填参数；`python -m app.worker.scan` 与 `python -m app.cli scan` 通过 `app/services/runtime.py::load_scan_dependencies` 得到 `LoggingNotifier()` 与 `SOP_SITE_MANAGERS_JSON` 解析出的主管目录（不调用 `IamStub.demo()`）。缺少主管映射时启动报错并退出 2，不会退回演示目录。
- 接入真实渠道：向 `run_scan_loop` / `run_scan_once` 传入自有的 `Notifier` 与 `SiteManagerDirectory` 实现（或替换 `app/services/runtime.py` 的装配）即可，无需改扫描逻辑。
- 进程守护：交给 systemd、Supervisor 或 Kubernetes Deployment（单副本即可；多副本同时扫描也由唯一键保证不重发）。每轮一行 `sop.scan.worker` JSON 摘要，每条通知一行 `sop.notify` JSON；`SOP_LOG_LEVEL` 可调级别。
- 入口语义：`python -m app.cli demo` 仅用内存 SQLite、`RecordingNotifier` 和 `IamStub.demo()` 做打印演示，不得用于生产扫描；`python -m app.cli scan` 已改为与 worker 相同的配置化依赖（真实发送并写库），不再是内存演示。

部署前置条件：

1. 数据库：PostgreSQL 16，执行 python -m alembic upgrade head 到 0001；SOP_DATABASE_URL 只从环境变量或密钥管理注入；生产禁用 SOP_AUTO_CREATE_SCHEMA。
2. 身份：默认关闭桩头（SOP_STUB_AUTH_ENABLED=false，开发/测试显式置 true）；完成 S2-IAM 对接并移除 X-Stub-User 的信任，所有接口都从 Principal 取 org_id，禁止客户端传入 org_id 越权。
3. 主管目录：上线前核对每个会所的 manager_of 返回值；缺主管的会所会出现在扫描 failures 中，应配置告警。
4. 日历：S3-SOP-006 的节假日/调休写入 sop_calendar_day 后再开启升级，否则节假日可能被当作工作日。
5. 通知渠道：替换 Notifier 后先做一条测试通知，确认 message_id 回写、失败重试与站内信链接可打开。
6. 调度与观测：运行 python -m app.worker.scan（或把 python -m app.worker.scan --once 交给外部调度器），周期由 SOP_SCAN_INTERVAL_MINUTES 配置（默认 15）；部署前配置 SOP_SITE_MANAGERS_JSON；监控扫描 failures、duplicates 与 notify_log 中 failed 行；单实例故障不影响幂等。
7. 安全：数据库口令、IAM 密钥、通知渠道凭据只来自环境变量；对外仅暴露 HTTPS；日志不得打印令牌或完整连接串。

Redis 说明：本单的去重与幂等完全落在 PostgreSQL 唯一键上，不依赖 Redis；平台若需限制多副本同时扫描的无效开销，可在调度层加 Redis 分布式锁，这属于部署优化，不改变业务语义。

## 八、快速开始

环境要求：Python 3.11+、PostgreSQL 16（pgvector 镜像可用；本单业务表不使用向量列）。

```bash
python -m venv .venv
.venv\Scripts\activate        # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env           # 按实际数据库修改 SOP_DATABASE_URL；本地用桩头时另设 SOP_STUB_AUTH_ENABLED=true
python -m alembic upgrade head
uvicorn app.main:app --port 8000
```

健康检查与接口示例（X-Stub-User 取值来自演示目录）：

```bash
curl -s "$SOP_BASE_URL/healthz"
curl -s -H 'X-Stub-User: u-bob' "$SOP_BASE_URL/api/sop/escalations/my"
curl -s -H 'X-Stub-User: u-dave' -H 'Content-Type: application/json' -d '{"now": "2026-12-15T18:00:00+08:00"}' "$SOP_BASE_URL/api/sop/scan/run"
```

本地演示（内存 SQLite，五个冻结时点，无需数据库）：

```bash
python -m app.cli demo
```

`demo` 仅用于打印时间阶梯回放（内存 SQLite + `RecordingNotifier` + `IamStub.demo()`），不得用于生产或真实数据；真实扫描用 `python -m app.worker.scan`（常驻）、`python -m app.worker.scan --once` 或 `python -m app.cli scan`（单次，需设置 `SOP_SITE_MANAGERS_JSON`）。

演示数据：组织 org-demo；会所 site-river（主管 u-bob）与 site-hill（主管 u-carol）；执行人 u-alice；SOP 管理员 u-dave；模板 daily-close-check，步骤 close-check（escalate）与 close-photo（remind_only）。

## 九、配置项（仅环境变量）

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| SOP_DATABASE_URL | sqlite+pysqlite:///:memory: | 生产填 PostgreSQL 16 连接串 |
| SOP_TODO_LINK_TEMPLATE | https://sop.example/console/todos/{todo_id} | 待办链接模板；待办自身的 link_url 优先 |
| SOP_REMIND_BEFORE_WORK_HOURS | 4 | 截止前提醒的工作小时数，只接受 >=1；0 或负数启动即报错 |
| SOP_ESCALATE_AFTER_WORK_DAYS | 1 | 逾期后升级的工作日数 |
| SOP_SCAN_INTERVAL_MINUTES | 15 | worker 扫描周期（分钟，>=1）；每轮结束休眠该值×60 秒 |
| SOP_SITE_MANAGERS_JSON | （worker/CLI scan 必填） | JSON 对象 `{"site_id":"manager_user_id"}`；worker 与 cli scan 的主管目录来源，缺少时启动退出码 2，不回退演示目录 |
| SOP_LOG_LEVEL | INFO | worker 与 cli scan 的日志级别（DEBUG/INFO/WARNING/ERROR） |
| SOP_LOOKAHEAD_DAYS | 14 | 扫描预加载窗口 |
| SOP_TZ_OFFSET_HOURS | 8 | 工作日历固定时区偏移 |
| SOP_WORK_START / SOP_WORK_END | 09:00 / 18:00 | 工作时段 |
| SOP_BREAK_START / SOP_BREAK_END | 12:00 / 13:00 | 午休时段，留空表示无午休 |
| SOP_NOTIFY_CHANNEL | inapp | 通知渠道标识，写入通知记录 |
| SOP_AUTO_CREATE_SCHEMA | false | 仅本地开发用；生产以 Alembic 为准 |
| SOP_STUB_AUTH_ENABLED | false | 默认关闭；开发/测试需显式 true，生产保持 false（X-Stub-User 一律 401） |
| SOP_SCAN_REPLAY_WINDOW_MINUTES | 60 | /scan/run 的 now 相对服务器时间的最大偏移；0 关闭回放 |

## 十、测试

默认使用 SQLite 内存库；设置 SOP_TEST_DATABASE_URL 后同一套用例在 PostgreSQL 16 上运行，测试为每个会话创建独立 schema 并在结束时 DROP CASCADE。

```bash
python -m pytest -q
SOP_TEST_DATABASE_URL=postgresql+psycopg://user:password@host:5432/db python -m pytest -q
```

离线时钟示例（不需要数据库）：`python docs/clock_demo.py`，按 13:00 / 14:00 / 18:00 / 次日 18:00 四个时点输出空、remind_before_due、overdue、escalate_manager。

本机实测（本轮）：SQLite 74 passed（4.94s，`docs/evidence/pytest-sqlite.txt`）。PostgreSQL 16.16 的上一轮 67 passed 记录仍见 `docs/evidence/pytest-pg16.txt`；本轮新增的 7 个 worker 用例在 SQLite 全量验证，未在本轮重跑全部 PG 用例。原有四个验收文件（test_frozen_time_ladder、test_idempotency、test_escalation_target、test_remind_only）显式重跑 18 passed（1.43s，`docs/evidence/pytest-original-four.txt`）。逐文件用例数（pytest --collect-only -q 统计）：

| 测试文件 | 用例数 | 覆盖点 |
| --- | --- | --- |
| test_frozen_time_ladder.py | 4 | 截止前 5 工作小时不提醒、4 工作小时提醒、截止逾期、次日升级；跨周末升级；阈值文案 |
| test_idempotency.py | 6 | 同刻重跑、连跑三次、双扫描器实例、唯一键冲突、失败重试、ON CONFLICT RETURNING 抢占语义 |
| test_escalation_target.py | 5 | 升级到待办所属会所主管、目录置换后目标互换、执行人不收 level=2、无主管降级 |
| test_remind_only.py | 3 | remind_only 逾期不升级、重跑不重发、无主管不失败 |
| test_scan_scope.py | 7 | 关闭状态/软删除/超出预加载窗口不扫、默认策略、naive 时间拒绝 |
| test_work_calendar.py | 12 | 工作小时前移、午休、跨周末、节假日/调休、边界与异常 |
| test_threshold_overrides.py | 11 | 步骤/模板/部署默认三级阈值、默认 4 工作小时、0 被 Settings/Policy/数据库拒绝、环境变量解析、15 分钟默认值 |
| test_api_escalations.py | 12 | 主管查询隔离、跨 org 同 user_id 不可见、401/403/422、关闭记录可见性、扫描接口回放、健康检查 |
| test_auth_hardening.py | 7 | 默认关闭/显式启用、任务列表拒绝、越窗回放 422、未来时刻 422、30 秒偏差允许、窗内不新增通知 |
| test_scan_worker.py | 7 | worker 周期默认 15 与配置覆盖、每轮 run(now) 次数与时刻、LoggingNotifier 与配置主管目录、HTTP 401 独立性、CLI scan 配置化、配置缺失拒绝 |
| 合计 | 74 | — |

验收条款与测试的对应关系：

| 验收条款 | 测试函数（文件::函数） |
| --- | --- |
| 冻结时间覆盖三个时点 | test_frozen_time_ladder.py::test_three_frozen_instants_on_the_same_scan_function |
| 重复运行不重复发送 | test_idempotency.py::test_second_run_at_the_same_instant_sends_nothing；test_idempotency.py::test_three_consecutive_runs_keep_one_row_per_kind |
| 升级到待办所属会所主管 | test_escalation_target.py::test_each_backlog_item_escalates_to_its_own_site_manager；test_escalation_target.py::test_manager_lookup_is_not_hardcoded |
| remind_only 不升级 | test_remind_only.py::test_remind_only_step_stops_at_the_executor |

原始输出见 docs/evidence/ 目录（pytest-sqlite.txt、pytest-pg16.txt、collect-only.txt、demo-scan.txt、alembic-pg16.txt、env-versions.txt、clock-demo.txt、worker-smoke.txt、pytest-original-four.txt）。

## 十一、目录结构

```text
app/
  api/            deps.py（鉴权/会话依赖）、routes_sop.py（四个接口）
  domain/         clock.py（可注入时钟）、work_calendar.py（工作日历纯函数）、status.py
  models/         base.py（UUID/审计/软删除）、sop.py（五张表）
  schemas/        sop.py（响应模型，UTC 序列化）
  services/       scanner.py（核心扫描）、calendar_provider.py、iam.py、notifier.py、factory.py、runtime.py（worker/CLI 依赖装配）、demo_data.py
  worker/         scan.py（常驻周期入口 run_scan_once / run_scan_loop / main）
  config.py       Settings.from_env（全部配置来自环境变量）
  db.py           引擎/会话/方言 insert
  cli.py          init-db / seed-demo / scan（配置化单次）/ demo（仅内存演示）
  main.py         create_app 与 /healthz
migrations/       Alembic 环境与 0001 迁移
  tests/            74 个用例与工厂
docs/evidence/    实测输出（另有 docs/clock_demo.py 纯标准库时钟示例）
```

## 十二、边界与已知限制

- 工作日历使用固定 UTC+8 偏移，不含夏令时；面向有夏令时地区部署时，应把 WorkProfile 的时区来源改为 IANA 时区并补充相应测试。
- 节假日与调休数据由 S3-SOP-006 导入；未导入的日期按周一至周五处理，可能在节假日误判为工作日。
- 通知渠道在本仓库为 `LoggingNotifier`（每条通知一行 JSON 日志并返回 message_id）；真实站内信/IM 发送需实现 Notifier 接口并注入 worker；失败会在下一轮扫描重试，重试间隔取决于 `SOP_SCAN_INTERVAL_MINUTES`。
- 主管目录在 S2-IAM 提供前由 `SOP_SITE_MANAGERS_JSON` 配置（生产入口不会退回 `IamStub.demo()`）；上线前应替换为 S2-IAM 的 SiteManagerDirectory 实现。
- POST /api/sop/scan/run 的 now 回放只用于补跑与排障，不能撤回已发送通知；回放同一时刻是幂等的。
- 扫描为拉取式批处理，单批处理量与预加载窗口（默认 14 天）相关；超大数据集可按 org_id 分片调度。
- 演示数据、会所名称、用户名均为虚构，不含任何客户名称或真实个人信息。