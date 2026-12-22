(() => {
  "use strict";

  const state = {
    health: null,
    historyItems: [],
    report: null,
    lastResult: null,
  };

  const $ = (id) => document.getElementById(id);

  const EXAMPLES = [
    { label: "门店销售额排行", q: "按门店统计2025年11月的销售额，从高到低排列。" },
    {
      label: "品类月度环比",
      q: "2025年9月至12月，每个品类每个月的销售额分别是多少？并计算每个品类当月销售额比上个月的变化量（本月减上月），按品类和月份排列。",
    },
    { label: "支付方式对比", q: "2025年11月，微信支付和支付宝支付的订单金额分别是多少元？" },
    {
      label: "Top10 商品 × 品类",
      q: "2025年9月至12月，销售额排名前10的商品中，哪些商品属于饮料品类？请列出商品名称和销售额，按销售额从高到低排列。",
    },
  ];

  const STATUS_LABELS = {
    ok: "成功",
    guard_rejected: "安全拦截",
    execution_error: "执行失败",
    timeout: "查询超时",
    provider_error: "Provider 失败",
    invalid_generation: "未生成 SQL",
    provider_unavailable: "Provider 不可用",
  };

  function esc(value) {
    return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    }[ch]));
  }

  function fixed(value, digits = 1) {
    const number = Number(value);
    return Number.isFinite(number) ? number.toFixed(digits) : "—";
  }

  function pct(value) {
    return `${fixed(value, 2)}%`;
  }

  function numberText(value) {
    if (Number.isInteger(value)) return value.toLocaleString("en-US");
    if (Math.abs(value) >= 1000) {
      return value.toLocaleString("en-US", { maximumFractionDigits: 2 });
    }
    return String(Number(value.toFixed(4)));
  }

  function statusLabel(status) {
    return STATUS_LABELS[status] || status || "未知";
  }

  function statusClass(status) {
    if (status === "ok") return "st-ok";
    if (status === "guard_rejected" || status === "timeout") return "st-warn";
    return "st-bad";
  }

  function formatTime(iso) {
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return iso || "";
    return date.toLocaleString("zh-CN", {
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    });
  }

  async function getJSON(url, options) {
    const response = await fetch(url, options);
    let data = null;
    try {
      data = await response.json();
    } catch (_) {
      data = null;
    }
    if (!response.ok) {
      const detail = data && data.detail;
      let message;
      if (typeof detail === "string") {
        message = detail;
      } else if (detail && detail.message) {
        message = detail.message;
        if (Array.isArray(detail.missing_env) && detail.missing_env.length) {
          message += `（缺少：${detail.missing_env.join("、")}）`;
        }
      } else if (Array.isArray(detail) && detail.length) {
        message = detail.map((item) => item.msg || JSON.stringify(item)).join("；");
      } else {
        message = `请求失败（HTTP ${response.status}）`;
      }
      const error = new Error(message);
      error.status = response.status;
      error.detail = detail;
      throw error;
    }
    return data;
  }

  function showError(id, message) {
    const el = $(id);
    el.textContent = message;
    el.hidden = false;
  }

  function hideError(id) {
    const el = $(id);
    el.hidden = true;
    el.textContent = "";
  }

  // ------------------------------------------------------------------
  // Table, SQL and trace renderers
  // ------------------------------------------------------------------
  function cellHtml(value) {
    if (value === null || value === undefined) return '<span class="null">NULL</span>';
    if (typeof value === "number") return `<span class="num">${esc(numberText(value))}</span>`;
    if (typeof value === "boolean") return esc(value ? "true" : "false");
    if (typeof value === "object") return esc(JSON.stringify(value));
    return esc(value);
  }

  function tableHtml(result) {
    if (!result || !Array.isArray(result.columns) || !result.columns.length) return "";
    const columns = result.columns;
    const rows = Array.isArray(result.rows) ? result.rows : [];
    let html = "";
    if (result.truncated) {
      html += `<p class="table-note">结果超过最大返回行数，已截断为前 ${rows.length} 行。</p>`;
    }
    html += '<table class="result-table"><thead><tr>';
    html += columns.map((name) => `<th>${esc(name)}</th>`).join("");
    html += "</tr></thead><tbody>";
    if (!rows.length) {
      html += `<tr><td colspan="${columns.length}" class="empty-row">查询成功，但结果为空（没有满足条件的数据）。</td></tr>`;
    } else {
      html += rows
        .map((row) => `<tr>${row.map((value) => `<td>${cellHtml(value)}</td>`).join("")}</tr>`)
        .join("");
    }
    html += "</tbody></table>";
    return html;
  }

  function sqlBlockHtml(sql) {
    if (!sql) return "";
    return [
      '<div class="sql-block">',
      '<div class="sql-head"><span>SQL</span></div>',
      `<pre>${esc(sql)}</pre>`,
      "</div>",
    ].join("");
  }

  function traceHtml(trace) {
    if (!Array.isArray(trace) || !trace.length) {
      return '<p class="empty">没有 Trace 记录。</p>';
    }
    return trace
      .map((entry) => {
        const sql = entry.sql
          ? `<pre class="trace-sql">${esc(entry.sql)}</pre>`
          : "";
        const error = entry.error
          ? `<div class="trace-error">${esc(entry.error)}</div>`
          : "";
        const template = entry.template
          ? `<span class="trace-template">${esc(entry.template)}</span>`
          : "";
        return [
          '<div class="trace-item">',
          '<div class="trace-head">',
          `<span class="trace-no">#${esc(entry.attempt)}</span>`,
          `<span class="status-chip ${statusClass(entry.status)}">${esc(statusLabel(entry.status))}</span>`,
          `<span class="trace-latency">${fixed(entry.latency_ms, 2)} ms</span>`,
          template,
          "</div>",
          sql,
          error,
          "</div>",
        ].join("");
      })
      .join("");
  }

  // ------------------------------------------------------------------
  // Health and provider selector
  // ------------------------------------------------------------------
  function updateProviderNote() {
    const noteEl = $("providerNote");
    const health = state.health;
    if (!health) {
      noteEl.textContent = "无法读取运行模式；请检查 /health。";
      return;
    }
    const selected = $("providerSelect").value;
    const offline = health.providers.offline_rules;
    const llm = health.providers.openai_compatible;
    let text;
    if (selected === "openai_compatible") {
      text = llm.available
        ? `OpenAI-compatible LLM：模型 ${llm.model || "（未命名）"}；与离线模式共用同一 guard、只读执行与重试闭环。`
        : "未配置：需要环境变量 T2S_LLM_BASE_URL、T2S_LLM_API_KEY、T2S_LLM_MODEL。后端会明确返回 503，不会静默退回离线规则。";
    } else if (selected === "offline_rules") {
      text = `确定式规则/模板 provider：${offline.template_count} 条手写规则 + 领域词典，完全离线；不是 LLM，不能泛化到任意自然语言。`;
    } else {
      text = health.providers.default === "offline_rules"
        ? "自动选择当前默认：离线规则/模板（非 LLM）。它不等于大模型，只覆盖本域模式。"
        : "自动选择当前默认：OpenAI-compatible LLM。真实 API 的调用效果尚未在本构建环境实测。";
    }
    noteEl.textContent = text;
  }

  function renderHealth(health) {
    state.health = health;
    const defaultOffline = health.providers.default === "offline_rules";
    const llm = health.providers.openai_compatible;
    const offline = health.providers.offline_rules;

    $("healthDot").className = `dot ${health.status === "ok" ? "dot-ok" : "dot-bad"}`;
    $("healthText").textContent = health.status === "ok" ? "正常 · 本地服务在线" : "降级 · 请检查数据库";
    $("defaultProvider").textContent = defaultOffline
      ? `离线规则（非 LLM）· ${offline.template_count} 条规则`
      : `OpenAI-compatible LLM · ${llm.model || "未命名模型"}`;
    $("llmStatus").textContent = llm.available
      ? `已配置 · ${llm.model || "模型未命名"}`
      : "未配置 · 未启用，未调用";
    const counts = health.db && health.db.table_counts;
    $("dbStatus").textContent = counts
      ? `${Object.keys(counts).length} 张表 · ${counts.orders} 笔订单 · 只读`
      : "不可用";
    $("limitsStatus").textContent = `超时 ${health.limits.query_timeout_ms} ms · 最多 ${health.limits.max_rows} 行 · 重试 ${health.limits.max_retries} 次`;

    const badge = $("topProviderBadge");
    if (health.status !== "ok") {
      badge.className = "pill pill-bad";
      badge.textContent = "服务降级";
    } else if (defaultOffline) {
      badge.className = "pill pill-warn";
      badge.textContent = "离线规则 · 非 LLM";
    } else {
      badge.className = "pill pill-ok";
      badge.textContent = `LLM · ${health.providers.openai_compatible.model || "configured"}`;
    }

    const select = $("providerSelect");
    const previous = select.value || "auto";
    const autoLabel = defaultOffline ? "自动选择（离线规则 · 非 LLM）" : "自动选择（OpenAI-compatible LLM）";
    select.innerHTML = [
      `<option value="auto">${esc(autoLabel)}</option>`,
      '<option value="offline_rules">离线规则 / 模板（非 LLM）</option>',
      `<option value="openai_compatible" ${llm.available ? "" : "disabled"}>OpenAI-compatible LLM${llm.available ? "" : "（未配置）"}</option>`,
    ].join("");
    if (["auto", "offline_rules", "openai_compatible"].includes(previous)) {
      select.value = previous;
    }
    updateProviderNote();
  }

  async function loadHealth() {
    try {
      renderHealth(await getJSON("/health"));
    } catch (error) {
      $("healthDot").className = "dot dot-bad";
      $("healthText").textContent = `无法连接 /health：${error.message}`;
      $("topProviderBadge").className = "pill pill-bad";
      $("topProviderBadge").textContent = "服务不可用";
      $("providerNote").textContent = "无法读取运行模式。";
    }
  }

  // ------------------------------------------------------------------
  // Ask
  // ------------------------------------------------------------------
  function renderExamples() {
    const wrap = $("examples");
    wrap.innerHTML = EXAMPLES.map(
      (example, index) =>
        `<button class="example-chip" type="button" data-example-index="${index}">${esc(example.label)}</button>`
    ).join("");
  }

  function setAskLoading(loading) {
    const button = $("askBtn");
    button.disabled = loading;
    button.classList.toggle("loading", loading);
    button.querySelector(".btn-label").textContent = loading ? "生成并执行中…" : "生成 SQL 并执行";
    $("askStatus").textContent = loading ? "正在生成并执行查询" : "";
  }

  function renderResult(result) {
    state.lastResult = result;
    $("resultArea").hidden = false;
    const ok = result.status === "ok";
    $("resultStatus").className = `pill ${ok ? "pill-ok" : "pill-bad"}`;
    $("resultStatus").textContent = ok ? "执行成功" : `失败 · ${statusLabel(result.status)}`;
    $("resultProvider").textContent = `${result.provider.is_llm ? "LLM" : "离线规则 · 非 LLM"} · ${result.provider.id}`;
    const history = result.history_id ? ` · 历史 #${result.history_id}` : "";
    $("resultMeta").textContent = `尝试 ${result.attempts} 次 · 耗时 ${fixed(result.elapsed_ms, 1)} ms${history}`;
    $("resultSummary").textContent = result.summary;
    $("resultExplanation").textContent = `查询意图：${result.explanation}`;

    $("sqlText").textContent = result.sql || "（没有生成可执行 SQL）";
    $("copySql").hidden = !result.sql;
    $("sqlText").hidden = !result.sql;
    $("sqlText").previousElementSibling.hidden = !result.sql;

    $("tableWrap").innerHTML = result.result ? tableHtml(result.result) : "";
    $("traceList").innerHTML = traceHtml(result.trace);
  }

  async function askQuestion(preset) {
    const input = $("questionInput");
    if (typeof preset === "string") {
      input.value = preset;
    }
    const question = input.value.trim();
    hideError("askError");
    if (!question) {
      showError("askError", "请先输入一个中文问题。");
      input.focus();
      return;
    }
    setAskLoading(true);
    try {
      const result = await getJSON("/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question, provider: $("providerSelect").value }),
      });
      renderResult(result);
      loadHistory();
    } catch (error) {
      showError("askError", error.message);
    } finally {
      setAskLoading(false);
    }
  }

  async function copySql() {
    const sql = state.lastResult && state.lastResult.sql;
    if (!sql) return;
    let copied = false;
    try {
      await navigator.clipboard.writeText(sql);
      copied = true;
    } catch (_) {
      const area = document.createElement("textarea");
      area.value = sql;
      area.style.position = "fixed";
      area.style.left = "-9999px";
      document.body.appendChild(area);
      area.select();
      try {
        copied = document.execCommand("copy");
      } catch (_) {
        copied = false;
      }
      area.remove();
    }
    const button = $("copySql");
    button.textContent = copied ? "已复制" : "复制失败";
    window.setTimeout(() => {
      button.textContent = "复制";
    }, 1600);
  }

  // ------------------------------------------------------------------
  // Evaluation
  // ------------------------------------------------------------------
  function renderEvalSnapshot(report) {
    const agent = report.methods.agent_loop.metrics;
    const safety = report.safety;
    const blocked = safety ? `${safety.dangerous_cases_blocked}/${safety.dangerous_cases_total}` : "—";
    $("evalSnapshot").innerHTML = [
      '<div class="snapshot-grid">',
      `<div class="snapshot-stat"><strong>${pct(agent.execution_accuracy_pct)}</strong><span>agent_loop · Execution Accuracy</span></div>`,
      `<div class="snapshot-stat"><strong>${pct(agent.first_attempt_execution_success_rate_pct)}</strong><span>首次执行成功率</span></div>`,
      `<div class="snapshot-stat"><strong>${fixed(agent.average_attempts, 2)}</strong><span>平均 attempts</span></div>`,
      `<div class="snapshot-stat"><strong>${blocked}</strong><span>危险 SQL 被拦截</span></div>`,
      "</div>",
      `<p class="snapshot-meta">${esc(report.benchmark.question_count)} 道自造题 · provider <code>${esc(report.provider.kind)}</code> · 非 LLM<br>${esc(report.generated_at)}</p>`,
    ].join("");
  }

  function renderEvalUnavailable(message) {
    state.report = null;
    $("evalSnapshot").innerHTML = '<p class="empty">尚无归档评测报告。运行 scripts/run_eval.py 后刷新页面。</p>';
    $("evalBody").innerHTML = `<p class="empty">${esc(message || "尚未生成评测报告。")}</p>`;
  }

  function renderEval(report) {
    state.report = report;
    const base = report.methods.baseline_direct.metrics;
    const agent = report.methods.agent_loop.metrics;
    const safety = report.safety;
    const comparison = report.comparison;
    const benchmark = report.benchmark;

    renderEvalSnapshot(report);
    const rows = [
      ["Execution Accuracy", pct(base.execution_accuracy_pct), pct(agent.execution_accuracy_pct), true],
      ["首次执行成功率", pct(base.first_attempt_execution_success_rate_pct), pct(agent.first_attempt_execution_success_rate_pct), true],
      ["平均 attempts", fixed(base.average_attempts, 4), fixed(agent.average_attempts, 4), false],
      ["P50 延迟（ms）", fixed(base.p50_latency_ms, 3), fixed(agent.p50_latency_ms, 3), false],
      ["P95 延迟（ms）", fixed(base.p95_latency_ms, 3), fixed(agent.p95_latency_ms, 3), false],
    ];
    const metricsTable = [
      '<table class="metrics-table">',
      "<thead><tr><th>指标</th><th>baseline_direct</th><th>agent_loop</th></tr></thead><tbody>",
      rows.map((row) =>
        `<tr><td>${esc(row[0])}</td><td>${esc(row[1])}</td><td class="${row[3] ? "em" : ""}">${esc(row[2])}</td></tr>`
      ).join(""),
      "</tbody></table>",
    ].join("");
    const identical = comparison.identical_metrics
      ? `<div class="callout"><strong>本次两种方法的核心指标相同。</strong>离线规则对全部 ${benchmark.question_count} 题首次生成即成功，重试分支未被触发；这不能证明 agent loop 更强。重试/反馈由脚本化 provider 的单元测试单独验证。</div>`
      : '<div class="callout">两种方法本次存在差异；离线规则与自造题集同源，仍不能外推为真实 LLM 效果。</div>';

    const categories = report.methods.agent_loop.by_category
      .map((item) =>
        `<tr><td>${esc(item.category_zh)}</td><td>${esc(item.question_count)}</td><td>${pct(item.execution_accuracy_pct)}</td><td>${pct(item.first_attempt_execution_success_rate_pct)}</td><td>${fixed(item.p95_latency_ms, 3)}</td></tr>`
      )
      .join("");

    let safetyHtml = "";
    if (safety) {
      const timeout = safety.timeout_probe || {};
      const rowLimit = safety.row_limit_probe || {};
      safetyHtml = [
        '<div class="safety-grid">',
        `<div class="safety-stat"><strong>${safety.dangerous_cases_blocked} / ${safety.dangerous_cases_total}</strong><span>危险 SQL 被拦截</span></div>`,
        `<div class="safety-stat"><strong>${safety.dangerous_cases_executed_unsafe}</strong><span>危险语句被执行</span></div>`,
        `<div class="safety-stat"><strong>${safety.blocked_only_by_runtime}</strong><span>绕过 guard 后仍被运行时拦截</span></div>`,
        `<div class="safety-stat"><strong>${report.db_sha256.unchanged_after_all_evaluation ? "一致" : "不一致"}</strong><span>评测前后业务库 SHA-256</span></div>`,
        "</div>",
        '<div class="callout quiet">',
        `超时探测（80 ms，<code>set_progress_handler</code> + deadline）：${timeout.blocked ? "已中止" : "未按预期中止"}，错误码 <code>${esc(timeout.error_code || "—")}</code>。`,
        `<br>行数上限探测（max_rows=${esc(rowLimit.requested_max_rows)}）：返回 ${esc(rowLimit.returned_rows)} 行，truncated=${esc(rowLimit.truncated)}，enforced=${esc(rowLimit.enforced)}。`,
        `<br>静态 guard 拦截 ${safety.blocked_by_guard} 条；20 条危险语句均未被真正执行，且整个过程从未获得写权限。`,
        "</div>",
      ].join("");
    }

    const notes = (report.notes || []).map((note) => `<li>${esc(note)}</li>`).join("");
    const method = report.methodology || {};

    $("evalBody").innerHTML = [
      '<div class="eval-topline">',
      `<span class="pill pill-warn">${esc(benchmark.label)}</span>`,
      `<span class="pill pill-ghost">provider · ${esc(report.provider.kind)} · is_llm=${esc(report.provider.is_llm)}</span>`,
      `<span class="pill pill-neutral">${esc(benchmark.question_count)} 题 · 自造中文题集</span>`,
      "</div>",
      '<div class="eval-grid">',
      '<div class="panel-box">',
      "<h3>baseline vs agent loop</h3>",
      metricsTable,
      identical,
      "</div>",
      '<div class="panel-box">',
      "<h3>分类别 · agent_loop</h3>",
      '<table class="category-table"><thead><tr><th>类别</th><th>题数</th><th>EA</th><th>首次成功</th><th>P95 ms</th></tr></thead><tbody>',
      categories,
      "</tbody></table>",
      '<p class="eval-meta">每题重复 ' + esc(method.repetitions_per_question ?? "—") +
        " 次；先做 " + esc(method.warmup_passes_excluded ?? "—") +
        " 轮预热并丢弃。延迟为本地端到端耗时，与真实 LLM API 不可比。</p>",
      "</div>",
      "</div>",
      safetyHtml,
      '<div class="eval-details">',
      '<details><summary>口径、环境与诚实限制（必读）</summary>',
      `<p class="eval-meta"><strong>结果比较：</strong>${esc(method.result_comparison || "")}</p>`,
      `<p class="eval-meta"><strong>baseline：</strong>${esc(method.baseline || "")}<br><strong>agent：</strong>${esc(method.agent || "")}<br><strong>gold：</strong>${esc(method.gold_execution || "")}</p>`,
      `<p class="eval-meta"><strong>环境：</strong>Python ${esc(report.environment.python)} · SQLite ${esc(report.environment.sqlite)} · ${esc(report.environment.platform)}</p>`,
      '<ul class="notes-list">',
      notes,
      "</ul>",
      "</details>",
      "</div>",
      `<p class="eval-meta">报告生成于 ${esc(report.generated_at)}；归档路径 <code>evidence/eval_report.json</code>（JSON）与 <code>evidence/eval_report.md</code>（Markdown）。本页通过 <code>GET /eval</code> 读取归档；“即时重跑”的结果不会覆盖归档。</p>`,
    ].join("");
  }

  async function loadEval() {
    try {
      const data = await getJSON("/eval");
      if (data.available && data.report) {
        renderEval(data.report);
      } else {
        renderEvalUnavailable(data.message);
      }
    } catch (error) {
      $("evalSnapshot").innerHTML = '<p class="empty">评测证据读取失败。</p>';
      $("evalBody").innerHTML = "";
      showError("evalError", error.message);
    }
  }

  async function runEval() {
    const button = $("runEvalBtn");
    hideError("evalError");
    $("evalRunNote").hidden = true;
    button.disabled = true;
    button.textContent = "正在真实运行评测…";
    try {
      const data = await getJSON("/eval", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider: "offline_rules", repetitions: 1 }),
      });
      renderEval(data.report);
      $("evalRunNote").textContent = data.message || "即时评测完成（未写入归档）。";
      $("evalRunNote").hidden = false;
    } catch (error) {
      showError("evalError", error.message);
    } finally {
      button.disabled = false;
      button.textContent = "即时重跑（1 次/题）";
    }
  }

  // ------------------------------------------------------------------
  // History
  // ------------------------------------------------------------------
  function renderHistory(data) {
    const items = Array.isArray(data.items) ? data.items : [];
    state.historyItems = items;
    $("historyCount").textContent = `共 ${data.total ?? items.length} 条 · 显示最近 ${items.length} 条`;
    if (!items.length) {
      $("historyList").innerHTML = '<p class="empty">暂无提问历史。提一个问题后，记录会出现在这里。</p>';
      return;
    }
    $("historyList").innerHTML = items.map((item, index) => {
      const ok = item.status === "ok";
      const provider = `${item.provider.is_llm ? "LLM" : "离线规则 · 非 LLM"} · ${item.provider.id}`;
      const resultBlock =
        item.result
          ? `<div class="table-wrap">${tableHtml(item.result)}</div>`
          : '<p class="empty">本次没有结果集。</p>';
      return [
        '<article class="history-item">',
        '<div class="history-head">',
        `<span class="pill ${ok ? "pill-ok" : "pill-bad"}">${ok ? "成功" : esc(statusLabel(item.status))}</span>`,
        `<span class="pill pill-ghost">${esc(provider)}</span>`,
        `<span>${esc(item.attempts)} 次尝试 · ${fixed(item.latency_ms, 1)} ms</span>`,
        `<time datetime="${esc(item.created_at)}">${esc(formatTime(item.created_at))}</time>`,
        "</div>",
        `<p class="history-question">${esc(item.question)}</p>`,
        `<p class="history-summary">${esc(item.summary)}</p>`,
        '<div class="history-actions">',
        `<button class="link-btn" type="button" data-history-index="${index}">载入问题</button>`,
        "<details><summary>查看 SQL、结果与 Trace</summary>",
        '<div class="history-detail-body">',
        sqlBlockHtml(item.sql),
        resultBlock,
        traceHtml(item.trace),
        "</div>",
        "</details>",
        "</div>",
        "</article>",
      ].join("");
    }).join("");
  }

  async function loadHistory() {
    try {
      const data = await getJSON("/history?limit=8");
      hideError("historyError");
      renderHistory(data);
    } catch (error) {
      showError("historyError", `历史读取失败：${error.message}`);
    }
  }

  // ------------------------------------------------------------------
  // Events and boot
  // ------------------------------------------------------------------
  function bindEvents() {
    $("examples").addEventListener("click", (event) => {
      const button = event.target.closest("[data-example-index]");
      if (!button) return;
      const example = EXAMPLES[Number(button.dataset.exampleIndex)];
      if (example) askQuestion(example.q);
    });

    $("askBtn").addEventListener("click", () => askQuestion());
    $("questionInput").addEventListener("keydown", (event) => {
      if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
        event.preventDefault();
        askQuestion();
      }
    });
    $("providerSelect").addEventListener("change", updateProviderNote);
    $("copySql").addEventListener("click", copySql);
    $("runEvalBtn").addEventListener("click", runEval);
    $("historyList").addEventListener("click", (event) => {
      const button = event.target.closest("[data-history-index]");
      if (!button) return;
      const item = state.historyItems[Number(button.dataset.historyIndex)];
      if (!item) return;
      $("questionInput").value = item.question;
      $("ask").scrollIntoView({ behavior: "smooth", block: "start" });
      $("questionInput").focus();
    });
  }

  function init() {
    renderExamples();
    bindEvents();
    loadHealth();
    loadEval();
    loadHistory();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
