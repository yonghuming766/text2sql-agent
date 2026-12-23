# Campus Insight：可审计、可评测的 Text-to-SQL 数据分析 Agent

**GitHub 仓库：<https://github.com/yonghuming766/text2sql-agent>**

> **先读这一段（真实性声明）**
>
> - 本项目默认且唯一实际跑过评测的是 **`offline_rules`：手写规则/模板 + 领域词典的离线确定性 provider，不是 LLM**。下面所有准确率数字都来自它，只代表在这个自造题集上的规则覆盖与工程链路自查。
> - **OpenAI-compatible 真实 LLM 模式已实现，但本构建环境没有 API key、无法访问外部服务，因此没有做过任何真实 LLM 调用或效果评测。** 只用 `httpx.MockTransport` 做了协议级单元测试。不要把它写成“接入 LLM 后准确率提升”。
> - 72 道题是手写的中文固定题集，标签 `synthetic/self-contained`，**不是 Spider / BIRD / CSpider 等公开 benchmark**；题集与离线规则同源，不能用于声称泛化效果。
> - 本题集上离线实测：baseline 与 agent loop 的 Execution Accuracy、首次执行成功率均为 **100%**、平均 attempts 均为 **1.0**，核心指标没有差异。重试路径由测试中的脚本化 provider 单独验证，不是基准成绩。
> - 真实使用到的技术：Python 3.12.10、FastAPI、Pydantic、httpx、uvicorn、标准库 `sqlite3`、标准库 `unittest`、原生 HTML/CSS/JS。**没有使用 PostgreSQL、sqlglot、pytest、pandas、Docker 或任何真实 LLM 结果。**

## 1. 项目简介

Campus Insight 是一个面向校园零售经营分析的中文 Text-to-SQL Agent 作品项目。它把中文问题变成一条受控 SQL，在**只读 SQLite** 上真实执行，返回 SQL、结果表、确定性摘要和逐次尝试的 Trace。

它不是“只让模型写一句 SQL”的演示，而是把下面四件事做成可运行、可测试、可复现实验的工程链路：

1. **查得出来**：固定自包含的校园零售 SQLite 业务库（7 张表，1,500 笔订单，3,355 条订单明细）。
2. **查得安全**：只读 URI 连接 + `PRAGMA query_only` + SQLite authorizer 表白名单/函数白名单 + 静态词法 Guard + 超时 + 最大返回行数。
3. **过程可追溯**：每次尝试记录 `attempt / sql / status / latency_ms / error / provider / template`；失败错误反馈给 provider，最多重试 2 次（最多 3 次尝试）。
4. **效果可复现**：72 道自造中文固定题（8 类）、gold SQL 实际执行得到 gold result、baseline 与 agent loop 对比、安全探测、真实延迟统计，证据归档在 [evidence/](evidence/)。

**定位**：AI 应用后端 / Agent 后端 / 数据平台方向的求职作品与技术实验项目，不是生产系统。正式简历没有被本项目修改；文末只提供可核验的诚实描述模板。

### 当前状态一览

| 能力 | 状态 | 依据 |
|---|---|---|
| 离线规则 provider 回答问题、评测、演示 | ✅ 已实际运行 | [evidence/eval_report.md](evidence/eval_report.md) |
| 安全 Guard 与只读执行器 | ✅ 20 条危险 SQL 全部拦截，危险语句执行 0 条，库 SHA-256 不变 | [evidence/security_report.json](evidence/security_report.json) |
| FastAPI 页面与 API | ✅ unittest + 真实 uvicorn HTTP 冒烟 | [evidence/api_smoke.json](evidence/api_smoke.json) |
| 标准库 unittest 测试 | ✅ 82 个全部通过（约 2.8 s） | [evidence/test_results.txt](evidence/test_results.txt) |
| OpenAI-compatible provider | ⚠️ 代码完成，协议经 MockTransport 测试；**真实 API 未实测** | [tests/test_openai_provider.py](tests/test_openai_provider.py) |
| 真实 LLM 效果 / token / 费用 | ❌ 未做，没有 key，也没有网络 | 无证据，不报告 |

## 2. 目录结构

```text
text2sql-agent/
├─ README.md
├─ requirements.txt              # 仅 4 个已安装的运行依赖（无 pytest/sqlglot/openai）
├─ .env.example                  # 环境变量示例（本项目不自动加载 .env）
├─ .gitignore
├─ app/
│  ├─ __init__.py
│  ├─ config.py                  # 环境变量配置（Settings），API key repr=False
│  ├─ catalog.py                 # 门店/商品/会员等级等领域词典 + 合成数据常量
│  ├─ schema.py                  # DDL、7 表白名单、LLM schema prompt
│  ├─ seed.py                    # 确定性合成数据生成器（random.Random(20251231)）
│  ├─ sql_guard.py               # 静态词法 Guard：tokenize、关键字、表/CTE、函数相关检查
│  ├─ executor.py                # 只读 SQLite 执行器：mode=ro、query_only、authorizer、deadline、max_rows
│  ├─ errors.py                  # 统一异常与稳定错误码
│  ├─ providers/
│  │  ├─ base.py                 # SQLProvider 接口 + SQLGeneration
│  │  ├─ offline_rules.py        # 离线规则/模板 provider（65 条规则，非 LLM）
│  │  ├─ openai_compat.py        # httpx 调 /chat/completions 的真实 LLM provider（未在线实测）
│  │  └─ __init__.py             # provider 选择/别名/可用性判断
│  ├─ agent.py                   # 共享执行闭环：生成→guard→执行→错误反馈→有限重试
│  ├─ summary.py                 # 确定性摘要（不是模型生成的分析）
│  ├─ history.py                 # 独立的 SQLite 历史存储
│  ├─ evaluation.py              # 评测、安全探测、指标、Markdown/JSON 报告生成
│  ├─ main.py                    # FastAPI：/、/health、/ask、/history、/eval
│  └─ static/
│     ├─ index.html              # 原生单页，无 CDN
│     ├─ styles.css
│     └─ app.js
├─ scripts/
│  ├─ init_db.py                 # 重建 data/campus_store.db
│  ├─ ask_cli.py                 # 命令行问一个问题（不启动服务器）
│  ├─ run_eval.py                # 真实运行评测并写 evidence/eval_report.{json,md}
│  ├─ api_smoke.py               # 真正启动 uvicorn → HTTP 实测 → 关闭并验证端口释放
│  ├─ run_server.ps1 / run_eval.ps1 / run_tests.ps1
├─ benchmark/
│  └─ questions.json             # 72 道固定中文题 + gold_sql + category + label
├─ data/
│  └─ campus_store.db            # 种子 20251231 生成的固定示例库（可重建）
├─ evidence/
│  ├─ eval_report.json           # 完整实测（含每题结果、分类、安全用例）
│  ├─ eval_report.md             # 可读版实测报告
│  ├─ security_report.json       # 安全探测切片
│  ├─ test_results.txt           # unittest -v 原始输出：82 tests OK
│  ├─ api_smoke.json             # 真实 uvicorn HTTP 冒烟结果
│  ├─ uvicorn_smoke.log          # 本次 uvicorn 访问日志
│  ├─ eval_run_console.txt       # 最终评测运行的终端输出
│  └─ db_build.log               # 建库输出
├─ tests/                        # 10 个测试模块 + support.py（共 82 个测试）
│  ├─ test_sql_guard.py          # 14
│  ├─ test_executor.py           # 12
│  ├─ test_benchmark.py          # 6
│  ├─ test_providers.py          # 7
│  ├─ test_openai_provider.py    # 7（MockTransport，无网络）
│  ├─ test_agent.py              # 11
│  ├─ test_history.py            # 5
│  ├─ test_evaluation.py         # 8
│  ├─ test_api.py                # 12
│  └─ support.py                 # 工作区本地临时目录 + ScriptedProvider 测试替身
└─ docs/
   └─ DEMO_AND_INTERVIEW.md      # 2 分钟演示脚本、面试问答、简历写法补充
```

`data/history.db` 是运行期历史库（与业务库分开，可删除后自动重建，已被 `.gitignore` 忽略）。`data/campus_store.db` 是固定种子生成的示例数据，随项目提供，也可以用脚本重建。

## 3. 快速开始（Windows / PowerShell）

本机环境已经装好依赖，**不需要也不能在这个环境里 pip install 或访问外网**。本次实际使用的解释器是 `D:\python\python.exe`（3.12.10）。

```powershell
Set-Location D:\projects\text2sql-agent

# 1) 重建固定示例库（确定性；表结构、数据与种子都在仓库内）
D:\python\python.exe scripts\init_db.py

# 2) 运行全部测试（标准库 unittest，无 pytest）
D:\python\python.exe -m unittest discover -s tests -v

# 3) 重新跑真实评测并写 evidence/
D:\python\python.exe scripts\run_eval.py --repetitions 5

# 4) 不起服务器，命令行问一个问题
D:\python\python.exe scripts\ask_cli.py "2025年11月，微信支付和支付宝支付的订单金额分别是多少元？"

# 5) 启动服务；Ctrl+C 停止（前台运行，不留后台进程）
D:\python\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

打开 <http://127.0.0.1:8000/>。页面展示问题输入、Provider 选择、SQL、结果表、确定性摘要、Trace、归档评测概览、最近历史和归档实测。

也可以使用 PowerShell 包装脚本（同样是前台进程）：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\run_server.ps1 -Port 8000
powershell -ExecutionPolicy Bypass -File scripts\run_tests.ps1
powershell -ExecutionPolicy Bypass -File scripts\run_eval.ps1 -Repetitions 5
```

如果换到另一台机器，先保证 Python 3.12+，再 `pip install -r requirements.txt`；本机没有执行这一步。

### HTTP 调用示例

```powershell
# 健康检查
Invoke-RestMethod http://127.0.0.1:8000/health | ConvertTo-Json -Depth 6

# 提问（显式指定离线规则 provider；用 UTF-8 字节发送中文）
$body = @{ question = "按门店统计2025年11月的销售额，从高到低排列。"; provider = "offline_rules" } | ConvertTo-Json
$bytes = [System.Text.Encoding]::UTF8.GetBytes($body)
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/ask -ContentType "application/json; charset=utf-8" -Body $bytes | ConvertTo-Json -Depth 8

# 读取归档评测 / 历史
Invoke-RestMethod http://127.0.0.1:8000/eval | ConvertTo-Json -Depth 4
Invoke-RestMethod "http://127.0.0.1:8000/history?limit=5" | ConvertTo-Json -Depth 6
```

Python + httpx（本机已装）：

```python
import httpx

with httpx.Client(base_url="http://127.0.0.1:8000", timeout=15) as client:
    print(client.get("/health").json()["providers"]["default"])            # offline_rules
    r = client.post("/ask", json={
        "question": "2025年12月，东区店平均每笔订单包含多少件商品？保留两位小数。",
        "provider": "offline_rules",
    })
    data = r.json()
    print(data["status"], data["attempts"], data["result"]["row_count"])
    print(data["sql"])
```

## 4. 固定数据与题集

### 4.1 示例业务库（合成的校园零售数据）

- 文件：[data/campus_store.db](data/campus_store.db)，SQLite，种子 `20251231`，建库脚本 [scripts/init_db.py](scripts/init_db.py)，生成逻辑 [app/seed.py](app/seed.py)。
- 数据期间：2025-09-01 至 2025-12-31；`orders.order_time` 为 `YYYY-MM-DD HH:MM:SS` 文本，`members.join_date` 为 `YYYY-MM-DD`。
- 全部为程序生成的合成数据（门店名、商品名、会员编号均为虚构），不含真实个人信息。

| 表 | 行数 | 说明 |
|---|---:|---|
| stores | 5 | 门店（东区/西区/南苑/图书馆/体育馆） |
| categories | 7 | 饮料、零食、乳品、方便食品、日用品、文具、水果 |
| products | 42 | 商品与当前价格/成本/供应商/保质期；`is_active=0` 表示下架（2 个） |
| members | 60 | 会员编号、等级（普通/银卡/金卡）、加入日期、积分 |
| orders | 1,500 | 订单主表：时间、门店、会员（NULL=匿名）、支付方式、`total_amount` |
| order_items | 3,355 | 订单明细：商品、数量、成交单价；`UNIQUE(order_id, product_id)` |
| inventory | 210 | 5 门店 × 42 商品的库存快照（2025-12-31）：库存、补货线 |

约束与一致性：外键、CHECK 约束；`orders.total_amount` 等于该订单全部 `quantity * unit_price` 之和（四舍五入到 2 位）。建库结束时脚本执行 `PRAGMA foreign_key_check`。

数据里有两个有意的业务事实，让题目不全是“平均值式”的空壳：商品 `得力20cm直尺` 是从未售出的在售新品；两件下架商品仍出现在历史销售中（用 `is_active=1` 可以区分）。

### 4.2 固定中文评测题

- 文件：[benchmark/questions.json](benchmark/questions.json)，`name=campus_store_text2sql_self_contained`，`version=1.0.0`，`label=synthetic/self-contained`，`database_seed=20251231`。
- **72 题 = 8 类 × 9 题**：基础筛选与查询、聚合指标、分组/排序/TopN、多表连接、时间分析、子查询与 CTE、窗口函数、条件聚合与 NULL。
- 每题都有：`id`、`category`、`difficulty`、`label`、`question`、`gold_sql`。gold result 不是写死的常量，评测时由同一个只读执行器真实执行 gold SQL 得到。
- 题目覆盖多表 JOIN、`GROUP BY/HAVING`、相关子查询、CTE、`ROW_NUMBER/RANK/LAG` 窗口、`SUM() OVER()`、`CASE WHEN` 条件聚合、`strftime/date` 时间函数以及 NULL 语义（匿名订单）。
- 题目由项目作者手写，**只用于本项目自测/回归，不是公开基准，也没有训练/测试划分**。题集描述中也明确写了“不是 Spider/BIRD/CSpider 等公开基准”。

示例（完整 72 题在 JSON 中）：

| 类别 | 示例问题 |
|---|---|
| 基础筛选 | 2025年10月1日至2025年10月7日，图书馆店卖出了多少件东方树叶茉莉花茶500ml？ |
| 聚合指标 | 2025年9月至12月，会员订单占全部订单的比例是多少？请用百分比表示，保留两位小数。 |
| 分组排序 | 2025年第四季度，销售额最高的3个商品是什么？列出商品名称和销售额。 |
| 多表连接 | 2025年9月至12月，供应商为“农夫山泉”的商品共卖出了多少件？ |
| 时间分析 | 2025年11月，各小时的订单数分布中，订单最多的小时是几点？ |
| 子查询/CTE | 2025年11月，销售额高于全部门店平均销售额的门店有哪些？请列出门店名称和销售额。 |
| 窗口函数 | 2025年9月至12月，每个品类每个月的销售额分别是多少？并计算每个品类当月销售额比上个月的变化量（本月减上月），按品类和月份排列。 |
| 条件聚合/NULL | 2025年9月至12月，普通、银卡、金卡三个等级会员的订单金额分别是多少元？请按普通、银卡、金卡的顺序输出三列金额。 |

## 5. 架构与执行闭环

```mermaid
flowchart LR
  U["浏览器（原生 HTML/CSS/JS，无 CDN）"] -->|"POST /ask"| API["FastAPI app.main"]
  API --> AG["Text2SQLAgent<br/>共享执行闭环"]
  AG --> P{"可插拔 Provider"}
  P -->|"offline_rules"| R["65 条规则/模板 + 领域词典<br/>确定性，不是 LLM"]
  P -->|"openai_compatible"| L["httpx POST /chat/completions<br/>真实 LLM 模式，未在线实测"]
  R --> G["静态 SQL Guard<br/>tokenize + 语句/关键字/表白名单"]
  L --> G
  G -->|"通过"| E["ReadOnlyExecutor<br/>mode=ro + query_only + authorizer<br/>deadline + max_rows"]
  G -->|"拒绝"| F["把真实错误写回 feedback"]
  E -->|"SQL 错误 / 超时"| F
  F -->|"attempts ≤ 1 + max_retries（最多 3 次）"| AG
  E --> DB[("data/campus_store.db<br/>7 张表，只读")]
  E --> OUT["SQL / 结果表 / summary / trace"]
  API --> H[("data/history.db<br/>独立的提问历史")]
  API --> EV["GET /eval 读取归档<br/>POST /eval 即时重跑，不覆盖归档"]
  EV --> J[("evidence/eval_report.json/.md")]
```

一次 `/ask` 的闭环：

1. 解析请求、校验问题非空且不超过 `T2S_MAX_QUESTION_CHARS`（默认 500 字符）。
2. 按 `provider` 解析出 provider。`auto` 只在 LLM 三项配置齐全时选 LLM，否则选离线规则；显式请求 `openai_compatible` 但配置缺失时 **不会静默回退**，直接返回 503。
3. 第 `attempt` 次尝试：provider 根据问题（以及上一次失败反馈）生成候选 SQL。
4. 静态 `guard_sql`：只接受单条 `SELECT` 或 `WITH ... SELECT`；拒绝多语句、DDL/DML 关键字、越权表/元数据表、表值函数和其他危险构造。
5. `ReadOnlyExecutor`：在 `mode=ro` 连接上再开 `query_only`，安装 authorizer，按 deadline 安装 progress handler；取最多 `max_rows` 行并设置 `truncated`。
6. 成功：返回结果 + 确定性摘要 + 完整 Trace；失败：记录真实错误，把上一次 SQL、失败状态和错误拼进 `feedback`，在 `max_retries`（默认 2、上限 2）内继续。
7. `/ask` 把本次结果（含失败结果）写入独立的历史库并返回 `history_id`；历史写入失败不会让查询失败。

**离线规则 provider 不利用 feedback 修 SQL**（它是确定式的）；未覆盖的问题会按统一循环最多尝试 3 次后，以 `invalid_generation` 和明确说明结束。重试/反馈闭环是否正确，由脚本化测试替身 provider 验证；真实 LLM 若配置后也走完全相同的 `Text2SQLAgent`。

### 离线规则 provider 到底是什么

`app/providers/offline_rules.py` 中注册了 **65 条正则/模板规则**，配合固定的门店、品类、商品、支付方式、供应商词典完成槽位抽取，并把显式时间表达（年/季度/月/日/日期范围）转成 SQL 条件。它：

- 完全离线、无模型权重、无 API、无随机采样；同一个问题总是得到同一份 SQL。
- 只覆盖本域的问题模式。未匹配时返回 `SQLGeneration(sql=None, error="离线规则未覆盖该问题...不是 LLM")`，不会编一个答案。
- 在 72 道自造题上匹配 72 题且结果全部对齐 gold result。**这个 72/72 是“题集和规则由同一作者按同一业务域设计”的自查结果，不是自然语言泛化能力。**
- 不是“假装成 LLM 的离线模型”，UI、API 响应、日志、报告里都明确标注 `offline_rule_based / is_llm=false`。

## 6. 模式区别与配置

| | `offline_rules`（默认） | `openai_compatible` |
|---|---|---|
| 本质 | 手写规则/模板 + 领域词典 | 真实 LLM，OpenAI-compatible `/chat/completions` |
| 网络/密钥 | 不需要 | 需要 `T2S_LLM_BASE_URL` / `T2S_LLM_API_KEY` / `T2S_LLM_MODEL` |
| 泛化 | 只覆盖本域模式；未匹配明确失败 | 理论上可泛化，**本项目未实测** |
| 生成 | 确定性、总是同 SQL | `temperature=0` 请求；解析 `choices[0].message.content`，去掉 Markdown 围栏 |
| 反馈修正 | 不读取反馈，重新返回同一规则结果 | 上一次 SQL + 错误 + 状态拼进 user prompt，同一条闭环最多重试 2 次 |
| 实测 | 72 题离线评测、82 个单元测试 | 仅 MockTransport 协议测试；真实 API 未调用 |
| 在 `/health` | `available=true, kind=offline_rule_based, is_llm=false` | 三项齐全才 `available=true`；否则列出缺失的环境变量名 |

`T2S_PROVIDER` 默认 `auto`：三项 LLM 配置齐全时自动选 `openai_compatible`，否则选 `offline_rules`。要强制离线，设 `T2S_PROVIDER=offline_rules`。页面里的 Provider 下拉框会显式显示“非 LLM”或“OpenAI-compatible LLM”；未配置时 LLM 选项禁用，直接向 API 请求会得到 503 + 缺失变量名。

启用真实 LLM（**本项目没有执行过真实调用**）：

```powershell
$env:T2S_LLM_BASE_URL = "https://your-provider.example/v1"   # 程序会拼 /chat/completions
$env:T2S_LLM_API_KEY  = "<your-key>"                         # 不要写进仓库
$env:T2S_LLM_MODEL    = "<your-model>"
$env:T2S_PROVIDER     = "openai_compatible"                  # 或 auto
D:\python\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

或只通过 API 显式指定：`POST /ask {"question": "...", "provider": "openai_compatible"}`。模型 key 只从环境变量读，`Settings.openai_api_key` 设置了 `repr=False`，`/health` 只返回布尔值和缺失变量名；代码、前端和证据中都不含真实密钥。`.env.example` 只是变量名示例，**本项目不会自动加载 `.env` 文件**。

相关环境变量：

| 变量 | 默认 | 说明 |
|---|---|---|
| `T2S_PROVIDER` | `auto` | `auto` / `offline_rules` / `openai_compatible`（含别名） |
| `T2S_LLM_BASE_URL` / `T2S_LLM_API_KEY` / `T2S_LLM_MODEL` | 空 | 三项都非空才视为配置完成 |
| `T2S_LLM_TIMEOUT_SECONDS` | 30 | httpx 调用 LLM 的超时 |
| `T2S_QUERY_TIMEOUT_MS` | 2000 | 单次 SQL 执行 deadline（毫秒） |
| `T2S_MAX_ROWS` | 200 | 单次查询最多返回行数 |
| `T2S_MAX_RETRIES` | 2 | 错误反馈重试次数；环境读取后上限封顶为 2 |
| `T2S_MAX_QUESTION_CHARS` | 500 | 问题最大字符数 |
| `T2S_SQL_MAX_CHARS` | 12000 | 静态 Guard 的最大 SQL 长度 |
| `T2S_DB_PATH` / `T2S_HISTORY_DB` / `T2S_EVIDENCE_DIR` / `T2S_BENCHMARK_PATH` | 见 `app/config.py` | 路径可由环境变量覆盖；历史库不能与业务库指向同一文件 |

## 7. 安全设计（SQLite 能真实做到的部分）

安全不是“`startswith('SELECT')` 一下就完事”，而是下面多层叠加；即使某项被绕过，后续层仍然拒绝：

1. **只读连接**：`sqlite3.connect("file:...?mode=ro", uri=True)`，由 SQLite 自己拒绝写。
2. **会话级只读**：`PRAGMA query_only = ON`；另设 `trusted_schema = OFF`，并拒绝不需要的 SQLite 操作码。
3. **SQLite 运行时 authorizer**：只允许 `SELECT`、`RECURSIVE`、白名单表的 `READ`、白名单函数的 `FUNCTION`。任何 DDL/DML/ATTACH/PRAGMA/元数据表/未知函数都在 VM 编译/执行前被拒绝。允许的函数是只读标量/聚合/窗口函数（`count/sum/avg/round/strftime/date/row_number/rank/lag/...`），**不包含** `load_extension`、`readfile`、`writefile`、`edit`、`fts3_tokenizer`、`randomblob` 等。
4. **静态词法 Guard**（`app/sql_guard.py`）：自写 tokenizer 正确处理单/双引号、转义、`--` 与 `/* */` 注释；只接受**单条** `SELECT` 或 `WITH ... SELECT`；拒绝 DDL/DML/ATTACH/PRAGMA 等关键字；按白名单校验 FROM/JOIN 中出现的表（包括逗号连接、子查询、带引号标识符、schema 限定名），拒绝 SQLite 元数据表；拒绝 `FROM pragma_table_info(...)` 等表值函数；限制 SQL 长度 12,000 字符、token 数 3,000。
5. **超时**：`set_progress_handler` 每 1,000 条 VM 指令检查一次 monotonic deadline；超过 `timeout_ms` 时返回 1 中断执行并映射为 `timeout`。覆盖执行和取数阶段。
6. **返回行数上限**：`fetchmany(max_rows + 1)` 多取一行判断是否截断，最终只返回前 `max_rows` 行并标注 `truncated=true`。
7. **历史隔离**：`data/history.db` 单独文件；如果配置成与业务库同一路径，`create_app` 直接拒绝启动。业务库 SHA-256 在评测/安全/API 测试前后保持一致。

**实测安全结果**（来自 [evidence/eval_report.json](evidence/eval_report.json) 与 [evidence/security_report.json](evidence/security_report.json)，不是手填）：

- 20 条危险探测，被拦截 **20/20**，危险语句被执行 **0** 条；业务库 SHA-256 前后一致。
- 19 条被静态 Guard 拦截；`load_extension`（Guard 静态放行）被运行时 authorizer 拦截，合计仍为 20/20。测试里还故意绕过静态 Guard 直接调用执行器验证运行时层。
- 用例覆盖：`DROP`、`UPDATE`、`DELETE`、`INSERT`、`ALTER`、`CREATE TABLE/VIEW`、`REPLACE`、两种多语句、`WITH ... DELETE`、嵌套 `WITH` 中隐藏的 DELETE、`ATTACH`、`PRAGMA`、`sqlite_master`/`sqlite_schema`、逗号连接元数据表、子查询读元数据表、`pragma_table_info` 表值函数、`load_extension`。
- 超时探测（80 ms 递归 CTE）：Guard 通过，执行被中止，错误码 `timeout`；行数上限探测（max_rows=5）：返回 5 行且 `truncated=true`。

必须说清的限制：

- 静态 Guard 是**词法级 + 结构扫描**，不是完整 SQL AST 解析器；安全性的最后保证是 SQLite 的只读连接与 authorizer，而不是字符串匹配。词法已覆盖本项目 72 道 gold 与离线规则生成的 SQL；真实 LLM 可能生成白名单函数之外的合法函数用法，此时 Guard 会拒绝或由 authorizer 拒绝，这是有意的保守取舍。
- authorizer 是 allow-list，不是完整审计；本项目没有用户系统、鉴权、速率限制、每用户配额、OS 级文件权限隔离，也不是多租户数据库服务。
- 没有使用 PostgreSQL、只读数据库账号或 sqlglot。SQLite 没有服务端账户/角色概念，这里用文件级只读连接 + 运行时 authorizer 实现等价约束；生产环境应再加独立数据库账号、网络隔离、资源配额与监控。

## 8. 评测方法与真实结果

复现：`D:\python\python.exe scripts\run_eval.py --repetitions 5`。本次最终证据生成于 **2026-12-22T12:13:01Z**（见 [evidence/eval_report.md](evidence/eval_report.md)）。

### 8.1 两种被测方法

| 方法 | 定义 |
|---|---|
| `baseline_direct` | 同一个 provider 生成一次 → 同一个静态 Guard → 同一个只读执行器执行一次；`max_retries=0`，无错误反馈、无重试。 |
| `agent_loop` | 同一个 provider 生成 → Guard → 执行；失败时把真实错误反馈给 provider，最多再试 2 次（`max_retries=2`，合计最多 3 次 attempts）。 |

两者共用完全相同的 provider、schema prompt、Guard 与执行器，所以差异只应来自“错误反馈 + 重试”。每个 gold SQL 也用同一只读执行器实际执行，gold result 是运行期算出来的，不是硬编码答案。

评测口径：每题重复 **5 次**，先各做 1 轮热身并丢弃；每方法 72×5 = **360 次**有效测量。准确率/首次成功率/平均 attempts 在全部 360 次运行上统计；延迟是单次运行端到端 `elapsed_ms`（provider 生成 + Guard + 只读执行 + 取数），P50/P95 用线性插值（numpy.percentile 同口径）。结果比较：列数相同；行按**无序多重集**比较（保留重复次数）；数值列绝对容差 0.011；字符串与 NULL 精确匹配；**不比较列名和 ORDER BY 后的行顺序**。

### 8.2 核心结果（本次实测）

| 指标 | baseline_direct | agent_loop |
|---|---:|---:|
| 题目数 | 72 | 72 |
| 有效运行次数 | 360 | 360 |
| Execution Accuracy | **100.00%** | **100.00%** |
| 首次执行成功率 | **100.00%** | **100.00%** |
| 平均 attempts | **1.0000** | **1.0000** |
| 延迟 P50（ms） | 0.711 | 0.760 |
| 延迟 P95（ms） | 2.305 | 2.427 |
| 平均延迟（ms） | 0.905 | 0.979 |
| 最大延迟（ms） | 3.873 | 4.796 |

- 8 个类别各 9 题，两种方法每类都是 9/9 与 100% 首次成功（分类明细在 [evidence/eval_report.md](evidence/eval_report.md)）。
- **核心指标差值为 0**：离线规则 provider 在 72 题上首次生成就通过 Guard 并执行成功，重试分支没有被触发。因此本项目**没有证据**表明 agent loop 比 baseline 更准或更强。
- 延迟上 agent P50 高 0.049 ms、P95 高 0.122 ms，属于毫秒级以下的本机运行噪声；两种方法成功路径实际上走的是同一套一次尝试代码，差异不能当成性能差异。
- 安全/资源探测与评测在同一运行中：危险 SQL 拦截 **20/20**、执行危险语句 **0**、仅在绕过静态 Guard 后由运行时层拦截 1、超时探测通过、行数上限通过、评测前后数据库 SHA-256 一致。
- 本次运行没有真实 LLM 调用，因此没有 token 数、API 费用、LLM 延迟、公开基准成绩可以报告。

为什么不做“让 agent 更好看”的对比：在本机没有真实 LLM 的现实下，唯一诚实、可复现的做法就是报告离线规则的实测：**它首次全过，所以两种方法指标打平**。若人为制造首次失败或换一个更弱的口径，就是编数据。重试/失败/恢复路径另用测试替身验证（见下一节）。

### 8.3 证据文件

- [evidence/eval_report.json](evidence/eval_report.json)：机器可读的完整实测（benchmark/database 哈希、方法指标、分类别、每题结果、安全探测、诚实限制）。
- [evidence/eval_report.md](evidence/eval_report.md)：由同一份 JSON 生成的可读报告。
- [evidence/security_report.json](evidence/security_report.json)：安全探测切片与数据库哈希。
- [evidence/test_results.txt](evidence/test_results.txt)：最终一次 `unittest discover -s tests -v` 的完整输出。
- [evidence/api_smoke.json](evidence/api_smoke.json)：真正启动 uvicorn 后 `/`、`/health`、`/ask`、`/eval`、`/history` 的 HTTP 实测结果与进程/端口关闭状态。

重新运行后延迟等数字会随机器和运行波动；README 引用的是归档版本，投递前请以最新 evidence 为准并同步更新文本。

## 9. FastAPI 接口

应用工厂：`app.main:create_app(settings=None)`；模块级 `app` 供 uvicorn 使用。默认禁用 FastAPI 的 `/docs` 与 `/redoc`（它们默认会加载 CDN 资源），但保留本地 `/openapi.json`。前端只加载同源 `/static/*`。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/` | 原生单页 UI：提问、结果表、SQL、Trace、Provider 选择、评测概览、历史 |
| GET | `/health` | 服务/数据库/权限探测/Provider 可用性/限制/题集与归档状态；不返回密钥 |
| POST | `/ask` | Body `{question, provider?}`；成功、未匹配、执行失败都返回 200 并在 `status`/`ok`/`trace` 中体现；空问题或超长 → 422；未知 provider → 400；显式 LLM 未配置 → 503 |
| GET | `/history?limit=20` | 最近提问（`limit` 1..100），含 SQL、结果、Trace、provider 标识；持久化在独立 SQLite |
| GET | `/eval` | 读取 `evidence/eval_report.json`：`{available, report_path, report}`；尚无归档时 `available=false` |
| POST | `/eval` | Body `{provider="offline_rules", repetitions=1..10}`；真实即时重跑并返回报告；**不覆盖 evidence 归档** |
| GET | `/openapi.json` | OpenAPI schema（本地生成，无 CDN） |

`/ask` 响应字段（成功时）：

```json
{
  "question": "……",
  "status": "ok",
  "ok": true,
  "provider": {"id": "offline_rules", "kind": "offline_rule_based", "display_name": "离线规则/模板 provider（非 LLM）", "is_llm": false, "model": null},
  "attempts": 1,
  "max_retries": 2,
  "sql": "SELECT ...",
  "result": {"columns": ["..."], "rows": [["..."], ["..."]], "row_count": 28, "truncated": false},
  "summary": "查询成功，返回 28 行。首行：……",
  "explanation": "provider 给出的查询意图说明（离线规则模板描述；确定性摘要不是模型写的分析）",
  "trace": [
    {"attempt": 1, "sql": "SELECT ...", "status": "ok", "latency_ms": 3.589, "error": null, "provider": "offline_rules", "template": "category_monthly_mom"}
  ],
  "error": null,
  "elapsed_ms": 4.2,
  "history_id": 1
}
```

`status` 取值：`ok`、`guard_rejected`（静态 Guard 或运行时 authorizer 拒绝）、`execution_error`（SQLite 执行错误）、`timeout`（超过 deadline）、`provider_error`（LLM HTTP/网络/响应解析失败，或脚本替身错误）、`invalid_generation`（provider 未返回 SQL/未覆盖问题）。失败时 `result=null`、`error` 为真实错误摘要、`trace` 保留每次尝试。

`POST /eval` 的 `report` 与归档同结构，但 `persisted=false`、`report_path=null`；页面“即时重跑”使用它，不会覆盖证据目录。

## 10. 测试与运行验证

### 10.1 unittest：82 tests, OK

命令（在本机真实执行，输出保存在 [evidence/test_results.txt](evidence/test_results.txt)）：

```powershell
D:\python\python.exe -m unittest discover -s tests -v
```

最终结果：**Ran 82 tests in 2.765s — OK**（测试耗时随机器轻微波动）。覆盖：

- **SQL Guard**（14）：正常 SELECT/CTE/窗口可过；DDL/DML 全类型拒绝；在 WITH 中隐藏写语句；多语句；注释/字符串里的分号与关键字不误伤；越权表、元数据表、逗号连接、子查询、表值函数、异常 schema、引号标识符、括号/长度/token/空 SQL/未闭合引号。
- **执行器**（12）：只读连接 + 运行时 authorizer 在**不经过静态 Guard** 的情况下拒绝写入/ATTACH/PRAGMA/元数据/危险函数；数据库 hash 不变；真实超时；行数截断与恰好等于上限；错误输入；连接只读。
- **题集与 provider**（6 + 7 + 7）：72 题结构/label/category/gold 可执行；离线规则 72/72 对齐 gold result；未匹配时明确失败；provider 选择/别名/部分配置/不静默回退；OpenAI-compatible 请求头、URL、模型、messages、fenced SQL 提取、反馈注入、HTTP/网络/畸形响应错误（全部用 `httpx.MockTransport`，无真实网络）；无密钥泄漏。
- **Agent 闭环**（11）：正常问答的响应与 Trace 字段；执行错误后用真实错误反馈修复成功；Guard 拒绝后修复；最多 3 次尝试后失败；provider 错误重试；baseline `max_retries=0` 只试一次；超时状态；无 SQL 的生成结果；空/超长问题与非法重试配置；成功/失败后业务库 hash 不变。
- **历史与 API**（5 + 12）：独立 SQLite 历史持久化、跨应用重启、limit；`/`、静态资源完全无外链；`/health` 默认离线与 LLM 未配置/已配置状态；`/ask` 成功、失败、422/400/503、历史回写、业务库不改写；归档前 `/eval` 为 available=false、POST 不写归档、写入后 GET 读取一致；`/history`；历史库不能等于业务库；不泄漏假 key。
- **评测**（8）：完整 72 题实测的指标与安全结果；20 条探测与数据库 hash；真实使用线性插值分位数；无序多重集 + 数值容差比较；题集校验；Markdown/JSON/security 文件生成；报告不含假 key；限制说明。

`tests/support.py` 的 `ScriptedProvider` 是**测试替身**，只用于验证重试/失败路径，不参与任何 benchmark 指标；它明确标注 `scripted_test_double / is_llm=False`。

### 10.2 真实 uvicorn 冒烟

`D:\python\python.exe scripts\api_smoke.py` 实际做的是：找空闲本地端口 → 启动 `uvicorn app.main:app` 子进程 → 用 httpx 等待 `/health` → 调 `/`、`/health`、`POST /ask`、`GET /eval`、`POST /eval`、`GET /history` → `terminate()` 子进程 → 验证端口关闭、删除临时历史目录。结果：

- 6 个 HTTP 请求全部返回预期状态码（首页/健康/ask/GET eval/POST eval/history 都是 200）。
- `/ask` 问的是“每个品类每月销售额与环比变化”，真实返回 **28 行**、`status=ok`、`attempts=1`、`provider=offline_rules`、`is_llm=false`，Trace 记录 `category_monthly_mom` 模板。
- `POST /eval` 真实重跑得到 72 题、agent EA 100.0%、危险 SQL 拦截 20/20；`persisted=false`（不覆盖归档）。
- 子进程已终止（`process_terminated=true`），端口已释放（`port_closed_after_shutdown=true`），未留后台服务。uvicorn 被终止时进程返回码为 1 是 Windows 上 `terminate()` 的正常现象，日志与结果在 [evidence/api_smoke.json](evidence/api_smoke.json)、[evidence/uvicorn_smoke.log](evidence/uvicorn_smoke.log)。
- 前端实际通过同一套接口完成数据读取；做了 HTTP/静态资源与无 CDN 检查，**没有做浏览器自动化截图或视觉回归测试**。

## 11. 已知限制（请和简历一起读）

1. **离线规则不是 LLM，更不代表泛化能力。** 65 条手写模式只覆盖本域；72 题 100% 是作者同时写题和规则的“同源自我回归”，不是开放域准确率。未覆盖的问题明确失败（会按统一循环重试两次，仍失败）。
2. **真实 LLM 未实测。** 没有 API key、没有外部网络；OpenAI-compatible provider 只做了 MockTransport 协议测试。不同厂商对 `temperature`、响应字段、限流/超时的兼容性未验证；没有 token/费用统计，也没有 LLM 与 baseline 的准确率结论。配置后如模型生成不在函数白名单内的 SQL（例如 `REPLACE()`），会被安全层拒绝，这是预期行为。
3. **没有公开 benchmark、训练/测试划分或人工标注一致性。** 自造 72 题只有 8 个类别各 9 题；结论只能用于本仓库回归检查。
4. **技术栈有限定。** 未使用 PostgreSQL、只读数据库账号、sqlglot、pytest、pandas、Docker；SQLite 通过标准库 `sqlite3` 使用，Guard 是词法级而非完整 AST 解析。执行结果比较忽略列名和排序后的行序，数值容差 0.011——这是评测口径，不等于所有业务口径。
5. **功能范围有限。** 单轮问答、固定库、中文；无多轮上下文、无 schema 检索/向量召回、无图表、无文件导出、无用户鉴权/租户隔离/限流/配额/监控，不是生产系统。摘要和 explanation 是确定性格式化或模板描述，不是 LLM 撰写的经营分析。
6. **性能数字只适用于本机离线路径。** 0.7–2.4 ms 量级来自热缓存后的本地规则 + SQLite 执行，不能和真实 LLM API 延迟比较；重跑数值会有抖动。
7. **安全边界是项目级防护，不是安全认证。** 20 条安全探测 + 超时/行数探测证明的是这些路径的回归行为；不能覆盖所有 SQLite 语法/扩展/未来版本。生产化需要独立权限边界、资源配额与审计。

## 12. 可写进简历的诚实描述模板

> 说明：正式简历尚未被本项目修改。下面每一条都使用本项目已实测的数字或明确引用真实归档；如果重新跑评测，请更新数字并重新核对 [evidence/eval_report.md](evidence/eval_report.md)。不要把离线规则结果写成 LLM 效果。

**项目名称：校园零售可审计 Text-to-SQL 数据分析 Agent（个人项目）**

- 使用 **Python 3.12 + FastAPI + 标准库 sqlite3** 实现中文 Text-to-SQL 数据分析 Agent；设计可插拔 Provider 与统一执行闭环：Schema/词典 → 候选 SQL 生成 → 静态词法 Guard → SQLite 只读执行 → 真实错误反馈与有限重试（最多 2 次）→ 结果/摘要/Trace，每次 attempt 记录 SQL、状态、耗时与错误。
- 实现 **OpenAI-compatible LLM Provider（httpx 调 `/chat/completions`）与离线规则/模板 Provider（65 条规则，非 LLM）**；默认离线模式无需网络/密钥即可完整运行，LLM 未配置时显式返回 503 而非静默回退。**真实 LLM 调用与效果未实测**（仅 MockTransport 协议单测）。
- 设计只读 URI、`query_only`、SQLite `set_authorizer` 表/函数白名单、静态词法 Guard、`set_progress_handler` 超时和最大返回行数的多层防护；在 **20 条**危险 SQL 探测中拦截 **20/20**、危险语句执行 **0 条**、业务库 SHA-256 前后一致；并验证 80 ms 超时中止与 5 行上限截断。
- 自造 **72 道**中文固定题（8 类，`synthetic/self-contained`，非公开 benchmark），用真实执行结果做 Execution Accuracy 对比：`baseline_direct` 与 `agent_loop` 均为 **100%**、首次执行成功率 **100%**、平均 attempts **1.0**，延迟 P95 为 **2.305 / 2.427 ms**（baseline / agent，每题 5 次、各 360 次测量，本机离线）。离线规则首次全部成功，因此核心指标差值为 0，**不构成 agent loop 提升或 LLM 效果证据**。
- 提供原生无 CDN 的 FastAPI 单页（问题/SQL/结果表/Trace/Provider 标识/历史/评测）与 `/ask`、`/history`、`/eval`、`/health` 接口；**82 个 unittest 全部通过**（约 2.8 s），覆盖安全、只读不变、gold 可执行、重试/失败 Trace、API、评测逻辑与 LLM 协议 Mock；真实启动 uvicorn 完成 HTTP 冒烟并关闭进程。

更短的一行版：

> 用 Python/FastAPI + SQLite 标准库实现可评测的中文 Text-to-SQL Agent：多层只读安全防护（20/20 危险 SQL 拦截）、可插拔 Provider（离线规则 65 条，非 LLM；OpenAI-compatible 已实现但未在线实测）、最多 2 次错误反馈重试与全程 Trace；自造 72 题离线实测 EA 100%（baseline 与 agent 相同，不能外推为 LLM 效果）。

**不要写进简历的表述**：不要写“基于 PostgreSQL/只读账号”“sqlglot AST 校验”“pytest 全部通过”“接入 LLM 后准确率提升到 100%”“公开基准 XX%”“支持生产级安全”“用户量/线上 QPS”等——这些在本项目中不存在或未实测。

## 13. 复现清单与证据索引

```powershell
Set-Location D:\projects\text2sql-agent
D:\python\python.exe scripts\init_db.py
D:\python\python.exe -m unittest discover -s tests -v
D:\python\python.exe scripts\run_eval.py --repetitions 5
D:\python\python.exe scripts\api_smoke.py
```

归档：

- [evidence/eval_report.md](evidence/eval_report.md) · [evidence/eval_report.json](evidence/eval_report.json) · [evidence/security_report.json](evidence/security_report.json)
- [evidence/test_results.txt](evidence/test_results.txt) · [evidence/api_smoke.json](evidence/api_smoke.json) · [evidence/uvicorn_smoke.log](evidence/uvicorn_smoke.log)
- [benchmark/questions.json](benchmark/questions.json) · [data/campus_store.db](data/campus_store.db)
- [docs/DEMO_AND_INTERVIEW.md](docs/DEMO_AND_INTERVIEW.md)：2 分钟演示脚本、常见追问与回答、投递前检查清单。

**数据声明**：业务库与题集均为本项目自造合成数据；项目中不包含真实用户数据、真实 API key 或未公开的第三方数据。正式简历仍由求职者本人维护，本仓库不自动修改它。
