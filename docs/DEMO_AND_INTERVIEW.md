# 演示脚本、面试问答与投递前检查

> 这份文档服务于 Campus Insight（校园零售 Text-to-SQL Agent）作品展示。所有数字以 `evidence/` 中的归档为准。**不要把离线规则 provider 的 100% 说成 LLM 效果。**

## 1. 两分钟演示脚本

演示前：

```powershell
Set-Location D:\projects\text2sql-agent
D:\python\python.exe scripts\init_db.py
D:\python\python.exe -m unittest discover -s tests -v
D:\python\python.exe scripts\run_eval.py --repetitions 5
D:\python\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

浏览器打开 <http://127.0.0.1:8000/>。不要同时启动第二个服务；演示结束用 `Ctrl+C` 停止 uvicorn。

1. **首页（约 15 秒）**：指出顶部“离线规则 · 非 LLM”标识、提示条和右侧运行状态（真实 LLM 未配置）。说明这是一个可离线运行的完整闭环，默认 Provider 不是大模型。
2. **问一个多表窗口查询（约 45 秒）**：点示例“品类月度环比”或粘贴：
   > 2025年9月至12月，每个品类每个月的销售额分别是多少？并计算每个品类当月销售额比上个月的变化量（本月减上月），按品类和月份排列。

   展示：返回 28 行；SQL 里有 CTE、JOIN、`LAG() OVER (PARTITION BY ...)`；下方有结果表、确定性摘要、Trace（attempt=1、status=ok、template=category_monthly_mom、耗时）。强调 28 行是 7 品类 × 4 个月。
3. **问一个条件聚合/空值题（约 20 秒）**：
   > 2025年9月至12月，匿名订单（member_id 为空）和会员订单的数量分别是多少笔？

   指出 `CASE WHEN member_id IS NULL` 的 NULL 语义，以及 provider 字段 `is_llm=false`。
4. **展示评测证据（约 25 秒）**：滚动到“离线实测 · 自我回归”。读出：72 道自造题；“synthetic / self-contained”；baseline 与 agent 都是 100%，平均 attempts 1.0；说明首次全部成功所以重试没有触发，不能证明 agent 更强；危险 SQL 20/20 拦截、0 条被执行。
5. **展示安全与重试证据（约 15 秒）**：
   - 可以点开报告里的口径和限制；提到 `evidence/security_report.json` 与 `evidence/test_results.txt`。
   - 说明重试/反馈路径由 `tests/test_agent.py` 的脚本化 provider 验证（首次 unknown column/Guard 拒绝 → 反馈 → 第二次成功），不是 benchmark 数字。
6. **结束**：Tab 或另一个终端里 `Ctrl+C` 停止服务器；可展示 `scripts/api_smoke.py` 的 `port_closed_after_shutdown=true` 证明没有留后台进程。

可选演示（命令行）：

```powershell
D:\python\python.exe scripts\ask_cli.py "2025年11月，各门店的销售额中有多少元来自校园卡支付？请按校园卡支付金额从高到低排列，输出门店名称和金额。"
```

可选演示（安全，不写库）：直接展示 `tests/test_sql_guard.py`、`tests/test_executor.py`，或 `evidence/eval_report.md` 的安全探测表与 `evidence/security_report.json`。不需要执行任何真实危险语句。

## 2. 面试官大概率会追问

### Q1：离线规则 72/72、100%，这是不是说明效果很好？

不是。题集是本项目作者手写的，规则也是同一作者按同一业务域写的——这是**同源自查/回归测试**，不是开放域泛化评估。它证明的是工程链路（SQL 生成、Guard、执行、结果比对、Trace）在固定库和固定题型上自洽。要证明 LLM 效果，需要另外的、未参与提示/规则设计的题集和真实 LLM 运行；本项目没有这两者。

### Q2：baseline 和 agent loop 指标一样，那 Agent loop 有什么意义？

本次离线规则首次就全部成功，重试没有被触发，所以核心指标必然一样；延迟差异是噪声。Agent loop 的价值在于**真实错误反馈与有限重试机制本身**：当 provider 会生成错误 SQL 时（真实 LLM 的典型情况），同一闭环可以把错误反馈给模型修正。这个路径用脚本化测试替身验证过：首次 unknown column → `execution_error` 与错误反馈 → 第二次修正成功；连续 3 次失败会停止并保留完整 Trace。真实 LLM 下能提升多少，本项目没有实测，不能声称。

### Q3：为什么用 SQLite？为什么没有按方案用 PostgreSQL / sqlglot / pytest？

这是环境约束下的可运行交付：本机 Python 只预装了 FastAPI/httpx 等，无 PostgreSQL 服务、无 sqlglot、无 pytest，且不能访问包源。用标准库 `sqlite3` + 自写词法 Guard + SQLite authorizer，保证零额外依赖也能真实运行与评测；unittest 是标准库。代价是：Guard 是词法/结构扫描而非完整 AST 解析；SQLite 没有服务端只读账号，只能做文件只读 + 运行时权限；没有 PostgreSQL 的并发/权限模型。README 明确写出了这些限制，没有把它们说成已使用。

### Q4：只读连接有了，为什么还要 Guard 和 authorizer？

纵深防御，且用途不同：

- 静态 Guard 给出**更早、更清晰的错误**，并拦截多语句、DDL/DML 关键字、表值函数等结构问题；
- 只读 URI + `query_only` 是数据库层硬边界；
- authorizer 在 SQLite 准备/执行时按操作码、真实表名和函数名放行，能拦住 Guard 漏掉或故意绕过的路径（例如 `load_extension` 静态放行，但运行时被拒）；
- progress handler 与 max_rows 约束资源消耗，不是语法问题。

我还在安全探测里**故意绕过静态 Guard** 直接调执行器，验证 20 条危险 SQL 在运行时层都失败、数据库 hash 不变。没有把“安全”只押在 `startswith("SELECT")` 上。

### Q5：你的 Guard 能防住所有 SQL 注入/绕过吗？

不能声称全部。它是词法级 + 结构扫描，基于手写 tokenizer、黑名单关键字、表/CTE 扫描和函数 allow-list；安全底线依赖只读连接 + authorizer + 超时/行数。测试覆盖了 DDL/DML、多语句、WITH 中的 DML、嵌套 WITH、元数据表、逗号连接、表值函数、`load_extension` 等 20 条及超时/行数。新版本 SQLite 扩展、未列入测试的合法函数组合、资源耗尽类攻击等不保证；生产化需要更强解析器、独立权限边界、限额与审计。SQL 只由 provider 产出，`/ask` 不接收“用户 SQL”参数。

### Q6：为什么结果比较容差 0.011？列名/行顺序怎么处理？

金额按元保留两位小数，浮点求和后可能带 `1e-15` 级误差，也可能一个查询四舍五入、另一个没有；用绝对容差 0.011 能覆盖一分钱以内的展示差异。字符串和 NULL 精确匹配，数值和字符串类型不互通。行按多重集比较（重复行次数要一致），列数必须一致、按位比较；**列名和行顺序不比较**，所以 Top-N 只要选出的行集合一样就算对，但排序是否严格不是本指标考量的内容。这是明确的评测口径，不代表业务上可以忽略排序。

### Q7：真实 LLM 模式怎么工作？为什么没评测？

`OpenAICompatibleProvider` 用 httpx 调 `{T2S_LLM_BASE_URL}/chat/completions`，system prompt 给 SQLite DDL、数据期间、只读/单语句/函数限制；user prompt 给问题，重试时追加“上一次 SQL + 失败状态 + 真实错误”。取 `choices[0].message.content`，去掉 ` ```sql ` 围栏后交给同一 Guard/执行器/反馈闭环。失败/超时/畸形响应都映射成 `provider_error` 并可重试。构建环境没有 API key、不能访问外部服务，所以真实模型调用和 LLM 评测都没做；只通过 `httpx.MockTransport` 验证了 URL、Authorization、payload、消息角色、反馈注入和错误映射，不能替代真实联调。

### Q8：为什么摘要不是 LLM 写的？

`summary.py` 只把真实结果行或真实错误格式化成中文，例如“查询成功，返回 28 行。首行：…”。`explanation` 来自规则模板描述，或 LLM 模式下的统一说明。这样做的好处是离线、可复现、不会在摘要里编造数字；代价是没有真正的经营分析/因果解读。如果以后接 LLM，可让模型仅基于结果表写解释，但那是未实现、未评测的扩展。

### Q9：如果现在让你把真实 LLM 评测补上，你会怎么做？

配置三项环境变量并固定模型快照/时间；选一个**独立于规则和 prompt 设计**的题集（自造第二批或公开数据集），同时保留 gold SQL/结果；用相同 Guard/执行器跑 baseline（max_retries=0）和 agent（最多 2 次重试），报告 Execution Accuracy、首次成功率、平均 attempts、P50/P95、token/费用、错误归因（schema 链接、JOIN、聚合、空值等）。区分“LLM 生成失败”“Guard 拒绝”“执行错误”“结果错误”；不把 Guard 拦截当成模型准确率，单独报告拦截率。再用原始 Trace 复核。当前 README 的 100% 不应直接与那批结果混在一起。

## 3. 代码地图（面试时按此定位）

| 想讲的问题 | 文件 / 入口 |
|---|---|
| 规则/模板如何工作、如何明确不是 LLM | `app/providers/offline_rules.py`、`app/providers/base.py` |
| LLM 协议与反馈注入 | `app/providers/openai_compat.py`、`tests/test_openai_provider.py` |
| 统一 Agent 闭环与 Trace | `app/agent.py`、`tests/test_agent.py` |
| 静态安全扫描 | `app/sql_guard.py`、`tests/test_sql_guard.py` |
| 只读连接 + authorizer + 超时 + 行数 | `app/executor.py`、`tests/test_executor.py` |
| 固定库生成 | `app/seed.py`、`app/catalog.py`、`scripts/init_db.py` |
| 72 题与 gold | `benchmark/questions.json`、`app/evaluation.py`、`evidence/eval_report.*` |
| API 与页面 | `app/main.py`、`app/static/*`、`tests/test_api.py` |
| 历史隔离 | `app/history.py`、`tests/test_history.py` |

## 4. 投递前检查清单

- [ ] 重新运行 `D:\python\python.exe -m unittest discover -s tests -v`，确认输出 `Ran 82 tests ... OK`（若后续加了测试，数量同步改）。
- [ ] 重新运行 `D:\python\python.exe scripts\run_eval.py --repetitions 5`，把 README 与简历中的数字对齐最新 `evidence/eval_report.md`。
- [ ] 打开 <http://127.0.0.1:8000/> 实际点一次示例；确认页面顶部/侧栏/结果里都明确标注“非 LLM”。
- [ ] 确认没有遗留后台 `uvicorn`：`Get-NetTCPConnection -State Listen | Where-Object LocalPort -eq 8000` 应无输出；用 `Ctrl+C` 或终止你启动的进程。
- [ ] `git status`（若已初始化仓库）不应包含真实 `.env`、真实 API key、`data/history.db`。
- [ ] 简历里保留“离线规则/模板、非 LLM、真实 LLM 未实测、benchmark 为自造”的限定词；不要把 100% 写成真实 LLM 或公开基准结果。
- [ ] 正式简历由求职者本人另行修改；本项目只提供描述模板，不自动改任何简历文件。

## 5. 可以主动说出的不足

- 规则是手写模板，覆盖不具泛化性；真实 LLM 效果未知。
- 72 道自造题没有独立测试集、没有难度分布/标注一致性分析。
- SQLite、本地单进程，无鉴权、无水平扩展、无并发压测、无生产监控。
- 延迟只反映本地规则 + SQLite，不含网络/模型推理；本项目没有 LLM 延迟/费用数据。
- FastAPI 默认 Swagger/Redoc 因依赖 CDN 被关闭，只保留 `/openapi.json`；前端未做浏览器自动化视觉测试。
