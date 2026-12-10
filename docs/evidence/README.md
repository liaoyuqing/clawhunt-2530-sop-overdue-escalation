# 证据文件说明

本目录保存交付时可复核的原始命令输出。所有命令均在仓库根目录执行。

| 文件 | 生成命令 | 关键结论 |
| --- | --- | --- |
| pytest-sqlite.txt | python -m pytest -q | 64 passed（默认 SQLite 内存库） |
| pytest-pg16.txt | SOP_TEST_DATABASE_URL=postgresql+psycopg://... python -m pytest -q | 64 passed（PostgreSQL 16.16，独立 schema，测后 DROP） |
| collect-only.txt | python -m pytest --collect-only -q | 64 tests collected，逐条用例 ID |
| demo-scan.txt | python -m app.cli demo | 五个冻结时点的扫描摘要、9 条通知记录；种子 id 由 uuid5 固定，可逐条对账 |
| clock-demo.txt | python docs/clock_demo.py | 四行时间阶梯输出，无需数据库 |
| alembic-pg16.txt | python -m alembic upgrade head / check / current | 0001 (head)，No new upgrade operations detected. |
| env-versions.txt | python -V 与 importlib.metadata | Python 3.11.9、FastAPI 0.165.2、SQLAlchemy 2.1.10、Alembic 1.20.1、psycopg 3.3.9；PostgreSQL 16.16 + pgvector 0.8.7 |

PostgreSQL 连接串只通过环境变量传入，未写入仓库；证据输出里不含主机、口令或密钥。

复跑方式见仓库根目录 README 的「测试」一节。若使用 PostgreSQL，测试会在库内创建 s2530_<随机后缀> 独立 schema，结束后 DROP SCHEMA ... CASCADE，不触碰既有表。
