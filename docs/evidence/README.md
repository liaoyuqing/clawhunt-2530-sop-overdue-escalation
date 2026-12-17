# 证据文件说明

本目录保存交付时可复核的原始命令输出。所有命令均在仓库根目录执行。

| 文件 | 生成命令 | 关键结论 |
| --- | --- | --- |
| pytest-sqlite.txt | python -m pytest -q | 74 passed（默认 SQLite 内存库，4.94s） |
| pytest-pg16.txt | SOP_TEST_DATABASE_URL=postgresql+psycopg://... python -m pytest -q | 67 passed（PostgreSQL 16.16，独立 schema，测后 DROP；上一轮证据，本轮未重跑全部 PG 用例；当前 74 用例在 SQLite 全量通过） |
| collect-only.txt | python -m pytest --collect-only -q | 74 tests collected，逐条用例 ID |
| pytest-original-four.txt | python -m pytest tests/test_frozen_time_ladder.py tests/test_idempotency.py tests/test_escalation_target.py tests/test_remind_only.py -q | 18 passed（1.43s），原有四个验收文件仍全部通过 |
| demo-scan.txt | python -m app.cli demo | 五个冻结时点的扫描摘要、9 条通知记录；种子 id 由 uuid5 固定，可逐条对账 |
| clock-demo.txt | python docs/clock_demo.py | 四行时间阶梯输出，无需数据库 |
| alembic-pg16.txt | python -m alembic upgrade head / check / current | 0001 (head)，No new upgrade operations detected. |
| env-versions.txt | python -V 与 importlib.metadata | Python 3.11.9、FastAPI 0.165.2、SQLAlchemy 2.1.10、Alembic 1.20.1、psycopg 3.3.9；PostgreSQL 16.16 + pgvector 0.8.7 |
| worker-smoke.txt | python -m app.cli init-db / seed-demo；python -m app.worker.scan --once（两次，第二次验证幂等）；缺 SOP_SITE_MANAGERS_JSON 一次；独立临时库上 python -m app.cli scan --now 2026-12-15T18:00:00+08:00 | worker：临时 SQLite，首次 exit=0，candidates=3、overdue_marks=3、escalations=2、remind_only=1，6 条 sop.notify 日志含 u-hill-lead / u-river-lead 主管升级；第二次 exit=0、duplicates=6、新通知 0；缺主管映射 exit=2。SOP_STUB_AUTH_ENABLED=false。cli scan：exit=0，6 条 sop.notify JSON 日志（含两位主管），报告 notifications 与日志 message_id 一致。临时库文件在仓库外，运行后删除 |

PostgreSQL 连接串只通过环境变量传入，未写入仓库；证据输出里不含主机、口令或密钥。worker-smoke.txt 同样只使用示例主管映射（虚构 user_id）与 SQLite，不含真实凭据。

复跑方式见仓库根目录 README 的「测试」一节。若使用 PostgreSQL，测试会在库内创建 s2530_<随机后缀> 独立 schema，结束后 DROP SCHEMA ... CASCADE，不触碰既有表。