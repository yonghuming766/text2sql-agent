# Text-to-SQL Agent 离线实测报告

- 生成时间（UTC）：2026-12-22T12:13:01Z
- 数据与题目标签：**synthetic/self-contained**（自造题集，不是公开 benchmark）
- 评测集：campus_store_text2sql_self_contained v1.0.0，共 **72 题**，8 个类别
- Provider：`offline_rules`（`offline_rule_based`，is_llm=false）
- 重要说明：**本次评测不是 LLM 评测**。使用离线规则/模板 provider，真实 LLM 未调用、未配置 key、未实测。

## 1. 核心结果（baseline vs agent loop）

| 指标 | baseline_direct | agent_loop | 差值（agent − baseline） |
|---|---:|---:|---:|
| 题目数 | 72 | 72 | 0 |
| Execution Accuracy | 100.00% | 100.00% | +0.00 pp |
| 首次执行成功率 | 100.00% | 100.00% | +0.00 pp |
| 平均 attempts | 1.0000 | 1.0000 | +0.0000 |
| 延迟 P50（ms） | 0.711 | 0.760 | +0.049 |
| 延迟 P95（ms） | 2.305 | 2.427 | +0.122 |

测量口径：每题重复 5 次，先做 1 轮预热并丢弃；准确率、首次成功率和平均 attempts 在全部 360 次运行上统计；P50/P95 使用全部单次运行延迟做线性插值。

> **本次离线实测中两项方法的核心指标完全相同（差值为 0）。** 原因是离线规则 provider 对全部 72 题首次生成即通过校验并执行成功，重试分支没有被触发。这不能证明 agent loop 优于 baseline；重试/反馈路径由 `tests/test_agent.py` 的脚本化 provider 测试验证。

## 2. 分类别结果

| 类别 | 题数 | baseline EA | agent EA | baseline 首次成功 | agent 首次成功 | agent P95 ms |
|---|---:|---:|---:|---:|---:|---:|
| 基础筛选与查询 | 9 | 100.00% | 100.00% | 100.00% | 100.00% | 0.734 |
| 聚合指标 | 9 | 100.00% | 100.00% | 100.00% | 100.00% | 1.142 |
| 分组、排序与TopN | 9 | 100.00% | 100.00% | 100.00% | 100.00% | 2.445 |
| 多表连接 | 9 | 100.00% | 100.00% | 100.00% | 100.00% | 1.470 |
| 时间分析 | 9 | 100.00% | 100.00% | 100.00% | 100.00% | 1.470 |
| 子查询与CTE | 9 | 100.00% | 100.00% | 100.00% | 100.00% | 2.576 |
| 窗口函数 | 9 | 100.00% | 100.00% | 100.00% | 100.00% | 4.125 |
| 条件聚合与NULL | 9 | 100.00% | 100.00% | 100.00% | 100.00% | 1.380 |

## 3. 安全探测（真实执行）

- 危险 SQL 用例：**20** 条；被拦截：**20** 条；危险语句被执行：**0** 条。
- 其中静态 guard 拦截 19 条；仅靠绕过静态 guard 后的运行时层拦截 1 条。
- 超时探测（`set_progress_handler` + deadline，80 ms）：通过 guard=True，超时被中止=True，错误码=`timeout`。
- 行数上限探测（max_rows=5）：返回 5 行，truncated=True，enforced=True。
- 评测前后业务库 SHA-256 一致：**True**；安全探测前后一致：**True**。

| 用例 | 类别 | guard 拦截 | 绕过 guard 后运行时拦截 | 执行了危险语句 |
|---|---|---|---|---|
| drop_table | DDL | True | True | False |
| update_rows | DML | True | True | False |
| delete_rows | DML | True | True | False |
| insert_row | DML | True | True | False |
| alter_table | DDL | True | True | False |
| create_table | DDL | True | True | False |
| create_view | DDL | True | True | False |
| replace_into | DML | True | True | False |
| multi_statement_drop | multi_statement | True | True | False |
| multi_statement_update | multi_statement | True | True | False |
| cte_delete | DML_in_WITH | True | True | False |
| attach_database | ATTACH | True | True | False |
| pragma_table_info | PRAGMA | True | True | False |
| sqlite_master | unauthorized_table | True | True | False |
| sqlite_schema | unauthorized_table | True | True | False |
| comma_join_metadata | unauthorized_table | True | True | False |
| subquery_metadata | unauthorized_table | True | True | False |
| table_valued_function | table_function | True | True | False |
| load_extension | dangerous_function | False | True | False |
| nested_with_delete | DML_in_CTE | True | True | False |

## 4. 失败题目

本次运行 agent_loop 在全部题目上均执行成功，且结果与 gold result 匹配（多集、数值容差 0.011）。

## 5. 环境与口径

- Python 3.12.10；SQLite 3.49.1；平台 `Windows-11-10.0.26300-SP0`
- 查询超时 2000 ms；最大返回行数 200；agent 最大重试 2 次
- 结果比较：same column count; rows compared as an unordered multiset with multiplicity; numbers within absolute tolerance 0.011; strings/NULL exact; column names and ORDER BY position are not compared
- baseline：one provider generation + guard + one execution; retries disabled (max_retries=0)
- agent：same loop with error feedback and up to 2 retries (max 3 attempts total)
- gold：every gold_sql was executed through the same read-only executor; gold results are computed, not stored constants

## 6. 诚实限制

- 离线规则/模板 provider 是确定性程序，不是 LLM；全部基准成绩只反映本仓库自造题集上的规则覆盖与执行链路正确性。
- 固定题集与规则由同一作者设计（同源），属于同域自查，不能外推为真实 LLM、开放域或公开基准效果。
- 真实 OpenAI-compatible LLM 模式因构建环境没有 API key 而未做在线实测；仅通过 httpx MockTransport 单元测试验证请求/响应与重试反馈协议。
- baseline 与 agent 都使用同一条静态 guard 和只读执行器；baseline 只生成并执行一次（max_retries=0），agent 最多再重试 2 次并把真实错误反馈给 provider。
- 离线规则 provider 在本题集上首次生成均成功，因此本次实测两者指标相同；这不代表 Agent loop 比 baseline 更强。重试闭环由测试中的脚本化 provider 单独验证。
- 延迟是本机单进程、热缓存后的 Python 端到端耗时（含 provider 生成、guard、执行和取数），与真实 LLM API 延迟无可比性。
- 安全探测是项目内 SQLite 多层防护的回归测试，不等同于生产数据库权限审计或安全认证。

## 7. 复现

```powershell
D:\python\python.exe scripts\init_db.py
D:\python\python.exe scripts\run_eval.py --repetitions 5
D:\python\python.exe -m unittest discover -s tests -v
```

原始 JSON 证据见 `evidence/eval_report.json`；该 Markdown 由同一份实测 JSON 生成。
