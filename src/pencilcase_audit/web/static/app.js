/* ==========================================================================
   差生文具检测仪 (Pencilcase Audit) 前端交互控制器
   所有计费、重叠、评分与省钱计算均由后端 Python 引擎完成，确保单一事实来源。
   ========================================================================== */

(() => {
  "use strict";

  const state = {
    demo: document.body.dataset.defaultDemo === "1",
    tab: "overview",
    roastLevel: "normal",
    bootstrap: null,
    tools: [],
    toolsSummary: null,
    report: null,
    scanSnapshot: null,
    scanFilter: "detected",
    selectedScanKeys: new Set(),
    gitSnapshot: null,
    gitWindowDays: 30,
    rxFilter: "all",
    simActions: {}, // { [toolId]: { action: 'keep'|'cancel'|'downgrade'|'resell', target_monthly_cny?: string } }
    simResult: null,
  };

  // --------------------------------------------------------------------------
  // 工具函数与 API 封装
  // --------------------------------------------------------------------------
  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtMoney(val, symbol = "¥") {
    if (val === null || val === undefined || val === "") return "待补充";
    const num = Number(val);
    if (Number.isNaN(num)) return String(val);
    return `${symbol}${num.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  }

  function apiUrl(path, params = {}) {
    const u = new URL(path, window.location.origin);
    if (state.demo) u.searchParams.set("demo", "true");
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== "") u.searchParams.set(k, String(v));
    });
    return u.toString();
  }

  async function apiFetch(path, options = {}, params = {}) {
    const headers = Object.assign({ "Content-Type": "application/json" }, options.headers || {});
    if (state.demo) headers["X-Demo-Mode"] = "1";
    const res = await fetch(apiUrl(path, params), Object.assign({}, options, { headers }));
    if (!res.ok) {
      let detail = `请求失败 (${res.status})`;
      try {
        const err = await res.json();
        if (err && err.detail) {
          detail = typeof err.detail === "string" ? err.detail : JSON.stringify(err.detail);
        }
      } catch (_) {}
      throw new Error(detail);
    }
    return res.json();
  }

  function showToast(msg, isError = false) {
    const container = $("#toast-container");
    const el = document.createElement("div");
    el.className = `toast ${isError ? "toast-error" : ""}`;
    el.textContent = msg;
    container.appendChild(el);
    setTimeout(() => {
      el.style.opacity = "0";
      el.style.transition = "opacity 0.25s";
      setTimeout(() => el.remove(), 260);
    }, 3000);
  }

  function catLabel(catKey) {
    const cats = (state.bootstrap && state.bootstrap.categories) || {};
    return (cats[catKey] && cats[catKey].label) || catKey;
  }

  function cycleLabel(cycle) {
    const map = (state.bootstrap && state.bootstrap.billing_cycles) || {};
    return map[cycle] || cycle;
  }

  function statusLabel(st) {
    const map = (state.bootstrap && state.bootstrap.statuses) || {};
    return map[st] || st;
  }

  function currencySymbol(code) {
    const map = (state.bootstrap && state.bootstrap.currency_symbols) || {};
    return map[code] || `${code} `;
  }

  // --------------------------------------------------------------------------
  // 视图切换与全局数据刷新
  // --------------------------------------------------------------------------
  function switchTab(tabName) {
    state.tab = tabName;
    $$(".nav-tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === tabName));
    $$(".view-section").forEach((s) => s.classList.toggle("active", s.id === `view-${tabName}`));
    if (tabName === "simulator") {
      renderSimulatorList();
      runSimulation();
    }
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function updateDemoUI() {
    $("#demo-banner").classList.toggle("hidden", !state.demo);
    const btn = $("#btn-toggle-demo");
    btn.textContent = state.demo ? "退出演示模式" : "进入演示体验";
    btn.classList.toggle("btn-primary", state.demo);
    btn.classList.toggle("btn-outline", !state.demo);
    $("#link-export-ics").href = apiUrl("/api/export/renewals.ics");
  }

  async function refreshAll(saveSnapshot = false) {
    try {
      const [boot, toolsRes, reportRes, scanRes, gitRes] = await Promise.all([
        apiFetch("/api/bootstrap"),
        apiFetch("/api/tools", {}, {
          category: $("#ledger-cat-filter")?.value || "all",
          status: $("#ledger-status-filter")?.value || "all",
          search: $("#ledger-search")?.value || "",
          sort_by: $("#ledger-sort")?.value || "recent",
        }),
        apiFetch("/api/report", {}, { roast_level: state.roastLevel, save_snapshot: saveSnapshot }),
        apiFetch("/api/scan/latest"),
        apiFetch("/api/git/latest"),
      ]);

      state.bootstrap = boot;
      state.tools = toolsRes.items || [];
      state.toolsSummary = toolsRes.summary || {};
      state.report = reportRes;
      state.scanSnapshot = scanRes.snapshot || null;
      state.gitSnapshot = gitRes.snapshot || null;

      populateCategorySelects();
      updateDemoUI();
      renderHeader();
      renderOverview();
      renderLedger();
      renderReport();
      renderScanResults();
      renderGitResult();
      renderSimulatorList();
      if (state.tab === "simulator") {
        await runSimulation();
      }
    } catch (err) {
      showToast(err.message || "加载数据失败", true);
    }
  }

  async function refreshLedgerOnly() {
    try {
      const toolsRes = await apiFetch("/api/tools", {}, {
        category: $("#ledger-cat-filter").value,
        status: $("#ledger-status-filter").value,
        search: $("#ledger-search").value,
        sort_by: $("#ledger-sort").value,
      });
      state.tools = toolsRes.items || [];
      state.toolsSummary = toolsRes.summary || {};
      renderLedger();
    } catch (err) {
      showToast(err.message, true);
    }
  }

  function populateCategorySelects() {
    const cats = (state.bootstrap && state.bootstrap.categories) || {};
    const filterSel = $("#ledger-cat-filter");
    const prevFilter = filterSel.value || "all";
    filterSel.innerHTML = `<option value="all">全部分类</option>` +
      Object.entries(cats).map(([k, v]) => `<option value="${esc(k)}">${esc(v.label)}</option>`).join("");
    filterSel.value = cats[prevFilter] ? prevFilter : "all";

    const formSel = $("#tf-category");
    const prevForm = formSel.value || "ai_llm";
    formSel.innerHTML = Object.entries(cats)
      .map(([k, v]) => `<option value="${esc(k)}">${esc(v.label)}</option>`)
      .join("");
    formSel.value = cats[prevForm] ? prevForm : Object.keys(cats)[0];
  }

  function renderHeader() {
    const rep = state.report;
    if (!rep) return;
    $("#header-archive-id").textContent = rep.archive_id;
    $("#nav-tool-count").textContent = String(rep.billing.active_tool_count);
    $$("#roast-switcher .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.roast === state.roastLevel);
    });
  }

  // --------------------------------------------------------------------------
  // VIEW 1: 体检中心
  // --------------------------------------------------------------------------
  function renderOverview() {
    const rep = state.report;
    if (!rep) return;

    const isEmpty = rep.billing.total_tool_count === 0;
    $("#overview-onboarding").classList.toggle("hidden", !isEmpty);
    $("#overview-dashboard").classList.toggle("hidden", isEmpty);
    if (isEmpty) return;

    const score = rep.score.index_score;
    const scoreEl = $("#ov-score");
    scoreEl.textContent = String(score);
    scoreEl.style.color = score >= 60 ? "var(--red)" : score >= 40 ? "var(--amber)" : "var(--green)";
    $("#ov-rank").textContent = `【${rep.score.rank.title}】`;
    $("#ov-cred").textContent = `可信度：${rep.score.credibility_level} · ${rep.score.credibility_note}`;

    const stamp = $("#ov-stamp");
    stamp.textContent = rep.score.rank.stamp_text;
    stamp.classList.toggle("healthy", score < 40);

    $("#ov-headline").textContent = rep.headline_diagnosis;
    $("#ov-monthly").textContent = fmtMoney(rep.billing.monthly_recurring_cny);
    $("#ov-annual").textContent = fmtMoney(rep.billing.annual_recurring_cny);
    $("#ov-sunk").textContent = fmtMoney(rep.billing.one_time_sunk_total_cny);
    $("#ov-saveable").textContent = fmtMoney(rep.annual_saveable_cny);
    $("#ov-paid-count").textContent = `${rep.billing.active_paid_subscription_count} 项持续付费订阅`;
    $("#ov-idle-count").textContent = `${rep.billing.idle_tool_count} 件闲置吃灰工具`;

    const firstEq = (rep.equivalents || []).find((e) => e.count > 0);
    $("#ov-eq-hint").textContent = firstEq
      ? `约等于 ${firstEq.emoji} ${firstEq.count} ${firstEq.label}`
      : "账单健康，暂无明显浪费";

    // 配置 vs 干活条
    const ratio = rep.billing.overall_config_ratio;
    if (ratio === null || ratio === undefined) {
      $("#ov-cfg-pct").textContent = "未记录工时";
      $("#ov-cfg-bar").style.width = "0%";
      $("#ov-work-bar").style.width = "0%";
    } else {
      const pct = Math.round(ratio * 100);
      $("#ov-cfg-pct").textContent = `折腾占 ${pct}%`;
      $("#ov-cfg-bar").style.width = `${pct}%`;
      $("#ov-work-bar").style.width = `${100 - pct}%`;
    }
    $("#ov-cfg-hours").textContent = `${rep.billing.total_config_hours}h`;
    $("#ov-work-hours").textContent = `${rep.billing.total_work_hours}h`;
    $("#ov-cfg-roast").textContent = rep.config_diagnosis;

    // 即将续费
    const renewBox = $("#ov-renewals-list");
    const renewals = rep.upcoming_renewals || [];
    if (!renewals.length) {
      renewBox.innerHTML = `<p class="muted small-text">未来 45 天内暂无已登记的续费项目。可在台账中填写“下次续费日期”开启预警。</p>`;
    } else {
      renewBox.innerHTML = renewals.slice(0, 5).map((r) => {
        const badgeCls = r.warning_level === "danger" ? "tag-red" : r.warning_level === "warning" ? "tag-amber" : "tag-chip";
        const dayStr = r.days_until < 0 ? `已过 ${Math.abs(r.days_until)} 天` : r.days_until === 0 ? "今天扣费" : `${r.days_until} 天后`;
        return `
          <div class="renewal-row">
            <div>
              <strong>${esc(r.name)}</strong>
              ${r.is_idle ? '<span class="tag-chip tag-red">闲置</span>' : ""}
              ${r.auto_renew ? '<span class="tag-chip tag-amber">自动续费</span>' : ""}
              <div class="muted xs-text">${esc(r.note)}</div>
            </div>
            <div style="text-align:right">
              <div class="mono"><strong>${fmtMoney(r.monthly_cost_cny)}/月</strong></div>
              <span class="tag-chip ${badgeCls} mono">${esc(r.next_renewal_date)} (${dayStr})</span>
            </div>
          </div>
        `;
      }).join("");
    }

    // 重点处刑速览
    const topBox = $("#ov-top-prescriptions");
    const topItems = (rep.prescriptions || []).filter((p) => p.action !== "keep").slice(0, 3);
    const showList = topItems.length ? topItems : (rep.prescriptions || []).slice(0, 3);
    topBox.innerHTML = showList.map((p, i) => renderPrescriptionCardHtml(p, i + 1, true)).join("");
  }

  // --------------------------------------------------------------------------
  // VIEW 2: 本机体检 & Git 活跃度
  // --------------------------------------------------------------------------
  function appendTerminalLine(text, cls = "") {
    const term = $("#scan-terminal");
    const div = document.createElement("div");
    div.className = `term-line ${cls}`;
    div.textContent = text;
    term.appendChild(div);
    term.scrollTop = term.scrollHeight;
  }

  async function startLocalScan() {
    const btn = $("#btn-run-scan");
    btn.disabled = true;
    const term = $("#scan-terminal");
    term.innerHTML = "";
    appendTerminalLine("$ pencilcase-audit --scan --readonly", "term-dim");
    appendTerminalLine("正在检查您的赛博文具盒……", "term-warn");

    const progWrap = $("#scan-progress-wrap");
    const progFill = $("#scan-progress-fill");
    const progText = $("#scan-progress-text");
    progWrap.classList.remove("hidden");
    progFill.style.width = "5%";
    progText.textContent = "准备中";

    const finishScan = (snapshot) => {
      state.scanSnapshot = snapshot;
      state.selectedScanKeys.clear();
      (snapshot.items || []).forEach((it) => {
        if (it.status === "detected") state.selectedScanKeys.add(it.key);
      });
      progFill.style.width = "100%";
      progText.textContent = "100%";
      appendTerminalLine("----------------------------------------", "term-dim");
      (snapshot.summary_lines || []).forEach((ln) => appendTerminalLine(`✓ ${ln}`, "term-ok"));
      appendTerminalLine("", "");
      appendTerminalLine(`初步诊断：${snapshot.diagnosis_line}`, "term-warn");
      btn.disabled = false;
      renderScanResults();
      refreshAll();
      showToast(`本机体检完成：检测到 ${snapshot.total_detected} 项本地工具`);
    };

    if (typeof EventSource !== "undefined") {
      try {
        const es = new EventSource(apiUrl("/api/scan/stream"));
        es.onmessage = (ev) => {
          const msg = JSON.parse(ev.data);
          if (msg.type === "progress") {
            const pct = Math.min(99, Math.round((msg.current / Math.max(msg.total, 1)) * 100));
            progFill.style.width = `${pct}%`;
            progText.textContent = `${pct}% (${msg.current}/${msg.total})`;
            appendTerminalLine(`[${String(msg.current).padStart(2, "0")}/${msg.total}] ${msg.message}`, "term-dim");
          } else if (msg.type === "complete") {
            es.close();
            finishScan(msg.snapshot);
          } else if (msg.type === "error") {
            es.close();
            btn.disabled = false;
            showToast(`扫描异常：${msg.message}`, true);
          }
        };
        es.onerror = async () => {
          es.close();
          try {
            const res = await apiFetch("/api/scan/run", { method: "POST" });
            finishScan(res.snapshot);
          } catch (err) {
            btn.disabled = false;
            showToast(err.message, true);
          }
        };
        return;
      } catch (_) {}
    }

    try {
      const res = await apiFetch("/api/scan/run", { method: "POST" });
      finishScan(res.snapshot);
    } catch (err) {
      btn.disabled = false;
      showToast(err.message, true);
    }
  }

  function renderScanResults() {
    const snap = state.scanSnapshot;
    if (!snap) return;

    $("#scan-platform-badge").textContent = `${snap.platform} · ${snap.total_detected} 项检出`;
    $("#scan-last-time").textContent = `上次体检：${snap.scanned_at.replace("T", " ").slice(0, 19)}`;

    // 扩展插件区
    const extBox = $("#scan-extensions-box");
    const exts = snap.extensions || [];
    if (exts.length) {
      extBox.classList.remove("hidden");
      extBox.innerHTML = exts.map((e) => {
        const aiText = e.ai_extensions && e.ai_extensions.length
          ? `含 AI 插件：${e.ai_extensions.join("、")}`
          : e.note;
        const badge = e.status === "detected"
          ? `<span class="tag-chip tag-green mono">${e.total_count} 个扩展</span>`
          : `<span class="tag-chip">${e.status === "not_detected" ? "未检测到" : "跳过"}</span>`;
        return `<div class="ext-row"><div><strong>${esc(e.editor)} 扩展</strong> <span class="muted xs-text">${esc(aiText)}</span></div>${badge}</div>`;
      }).join("");
    }

    const items = snap.items || [];
    const filtered = items.filter((it) => state.scanFilter === "all" || it.status === state.scanFilter);
    const container = $("#scan-items-list");

    const statusBadgeMap = {
      detected: `<span class="tag-chip tag-green">已检测到</span>`,
      not_detected: `<span class="tag-chip">未检测到</span>`,
      unsupported: `<span class="tag-chip tag-amber">暂不支持</span>`,
      error: `<span class="tag-chip tag-red">检测失败</span>`,
    };

    if (!filtered.length) {
      container.innerHTML = `<p class="muted">当前筛选状态下没有检测条目。</p>`;
    } else {
      container.innerHTML = filtered.map((it) => {
        const checked = state.selectedScanKeys.has(it.key) ? "checked" : "";
        const canSelect = it.status === "detected";
        return `
          <label class="scan-item-card status-${esc(it.status)}">
            <input type="checkbox" class="scan-pick-cb" data-key="${esc(it.key)}" ${checked} ${canSelect ? "" : "disabled"} />
            <div style="flex:1;min-width:0">
              <div style="display:flex;justify-content:space-between;gap:6px;align-items:center">
                <strong>${esc(it.name)}</strong>
                ${statusBadgeMap[it.status] || ""}
              </div>
              <div class="muted xs-text" style="margin-top:3px">${esc(catLabel(it.category))}${it.version ? ` · <span class="mono">${esc(it.version)}</span>` : ""}</div>
              <div class="muted xs-text" style="margin-top:2px">${esc(it.evidence)}</div>
            </div>
          </label>
        `;
      }).join("");
    }

    updateScanSelectionCounter();
  }

  function updateScanSelectionCounter() {
    const count = state.selectedScanKeys.size;
    $("#scan-selected-count").textContent = String(count);
    $("#btn-import-scanned").disabled = count === 0;
  }

  async function importSelectedScannedTools() {
    if (!state.scanSnapshot || state.selectedScanKeys.size === 0) return;
    const picked = (state.scanSnapshot.items || []).filter((it) => state.selectedScanKeys.has(it.key));
    try {
      const res = await apiFetch("/api/scan/import", {
        method: "POST",
        body: JSON.stringify({
          items: picked.map((it) => ({
            key: it.key,
            name: it.name,
            category: it.category,
            suggested_preset_id: it.suggested_preset_id,
            tags: it.tags,
          })),
        }),
      });
      const skipMsg = res.skipped_duplicates.length ? `（跳过重复 ${res.skipped_duplicates.length} 项）` : "";
      showToast(`已导入 ${res.created_count} 项工具至个人台账${skipMsg}`);
      await refreshAll();
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function runGitAnalysis() {
    const raw = $("#git-paths-input").value || "";
    const paths = raw.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
    if (!paths.length) {
      showToast("请先输入至少一个本地 Git 仓库目录路径", true);
      return;
    }
    try {
      const res = await apiFetch("/api/git/analyze", {
        method: "POST",
        body: JSON.stringify({ paths, window_days: state.gitWindowDays }),
      });
      state.gitSnapshot = res.snapshot;
      renderGitResult();
      await refreshAll();
      showToast(`Git 活跃度分析完成：近 ${res.snapshot.window_days} 天共 ${res.snapshot.total_commits} 次提交`);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function skipGitAnalysis() {
    try {
      await apiFetch("/api/git", { method: "DELETE" });
      state.gitSnapshot = null;
      $("#git-paths-input").value = "";
      renderGitResult();
      await refreshAll();
      showToast("已跳过 Git 活跃度检测，评分权重已自动重分配");
    } catch (err) {
      showToast(err.message, true);
    }
  }

  function renderGitResult() {
    const box = $("#git-result-box");
    const snap = state.gitSnapshot;
    if (!snap || snap.repo_count === 0) {
      box.innerHTML = `<div class="muted small-text">尚未提供 Git 仓库数据。跳过此模块完全不影响其余评估，也不会将您判定为零产出。</div>`;
      return;
    }

    if (!snap.git_available) {
      box.innerHTML = `<div class="tag-chip tag-amber">未检测到 Git 命令</div><p class="small-text" style="margin:6px 0 0">${esc(snap.note)}</p>`;
      return;
    }

    const reposHtml = (snap.repos || []).map((r) => {
      const cls = r.status === "ok" ? "tag-green" : r.status === "empty" ? "tag-amber" : "tag-red";
      return `<div class="renewal-row"><span><strong>${esc(r.label)}</strong></span><span class="tag-chip ${cls} mono">${esc(r.message || r.status)}</span></div>`;
    }).join("");

    box.innerHTML = `
      <div class="git-kpi-strip mono">
        <div class="git-kpi-cell"><span class="muted xs-text">近 ${snap.window_days} 天提交</span><strong>${snap.total_commits}</strong></div>
        <div class="git-kpi-cell"><span class="muted xs-text">活跃天数</span><strong>${snap.active_days} 天</strong></div>
        <div class="git-kpi-cell"><span class="muted xs-text">日均提交</span><strong>${snap.avg_commits_per_day}</strong></div>
        <div class="git-kpi-cell"><span class="muted xs-text">最长连续</span><strong>${snap.longest_streak_days} 天</strong></div>
      </div>
      ${reposHtml}
      <div class="muted xs-text" style="margin-top:6px">${esc(snap.note)}</div>
    `;
  }

  // --------------------------------------------------------------------------
  // VIEW 3: 文具台账
  // --------------------------------------------------------------------------
  function renderLedger() {
    const sum = state.toolsSummary || {};
    $("#ls-active").textContent = String(sum.active_tool_count || 0);
    $("#ls-idle").textContent = String(sum.idle_tool_count || 0);
    $("#ls-monthly").textContent = fmtMoney(sum.monthly_recurring_cny || 0);
    $("#ls-annual").textContent = fmtMoney(sum.annual_recurring_cny || 0);
    $("#ls-sunk").textContent = fmtMoney(sum.one_time_sunk_total_cny || 0);

    const tbody = $("#ledger-tbody");
    const emptyEl = $("#ledger-empty");
    if (!state.tools.length) {
      tbody.innerHTML = "";
      emptyEl.classList.remove("hidden");
      return;
    }
    emptyEl.classList.add("hidden");

    tbody.innerHTML = state.tools.map((t) => {
      const c = t.computed || {};
      const nativeTxt = t.billing_cycle === "free"
        ? "免费"
        : (t.amount ? `${currencySymbol(t.currency)}${t.amount} (${cycleLabel(t.billing_cycle)})` : `金额未填 (${cycleLabel(t.billing_cycle)})`);

      const costMain = t.billing_cycle === "one_time"
        ? `${fmtMoney(c.amortized_monthly_cny)}/月摊`
        : `${fmtMoney(c.monthly_recurring_cny)}/月`;

      let cpuTxt = "¥0.00/次";
      let cpuCls = "";
      if (t.status === "cancelled") {
        cpuTxt = "已停用";
      } else if (c.cost_per_use_cny === null) {
        cpuTxt = Number(c.amortized_monthly_cny) > 0 ? "∞ (零使用)" : "—";
        if (Number(c.amortized_monthly_cny) > 0) cpuCls = "text-red";
      } else {
        cpuTxt = `${fmtMoney(c.cost_per_use_cny)}/次`;
        if (Number(c.cost_per_use_cny) >= 25) cpuCls = "text-red";
      }

      const cfgPct = c.config_ratio !== null && c.config_ratio !== undefined ? Math.round(c.config_ratio * 100) : null;
      const cfgHtml = cfgPct !== null
        ? `<div class="mini-bar-wrap"><div class="mini-bar-track"><div class="mini-bar-fill" style="width:${cfgPct}%"></div></div><div class="mono xs-text">${cfgPct}% 配置</div></div>`
        : `<span class="muted xs-text">未填工时</span>`;

      const statusCls = t.status === "active" ? "tag-green" : t.status === "idle" ? "tag-red" : "tag-chip";
      const badges = [
        t.is_essential ? `<span class="mini-tag">必需品</span>` : "",
        t.is_irreplaceable ? `<span class="mini-tag">不可替代</span>` : "",
        t.bundle_group ? `<span class="mini-tag">套餐:${esc(t.bundle_group)}</span>` : "",
        t.auto_renew && t.status !== "cancelled" ? `<span class="mini-tag text-red">自动续费</span>` : "",
      ].filter(Boolean).join("");

      const tagHtml = (t.tags || []).slice(0, 4).map((tg) => `<span class="mini-tag">#${esc(tg)}</span>`).join("");

      return `
        <tr class="${t.status === "cancelled" ? "row-cancelled" : ""}">
          <td>
            <div class="tool-name-main">${esc(t.name)}</div>
            <div class="tool-tags-row">${badges}${tagHtml}</div>
            ${c.bundle_note ? `<div class="xs-text muted" style="margin-top:2px">${esc(c.bundle_note)}</div>` : ""}
            ${t.notes ? `<div class="xs-text muted" style="margin-top:2px">${esc(t.notes)}</div>` : ""}
          </td>
          <td>
            <div>${esc(catLabel(t.category))}</div>
            <div class="muted xs-text mono">${esc(nativeTxt)}</div>
            ${t.next_renewal_date ? `<div class="xs-text muted mono">续费：${esc(t.next_renewal_date)}</div>` : ""}
          </td>
          <td class="num-col mono">
            <div><strong>${esc(costMain)}</strong></div>
            ${t.billing_cycle === "one_time" && Number(c.purchase_sunk_cny) > 0 ? `<div class="xs-text muted">买断 ${fmtMoney(c.purchase_sunk_cny)}</div>` : ""}
          </td>
          <td class="num-col mono">
            <div>${t.weekly_uses} 次/周</div>
            <div class="xs-text ${cpuCls}"><strong>${esc(cpuTxt)}</strong></div>
          </td>
          <td>${cfgHtml}</td>
          <td>
            <button type="button" class="tag-chip ${statusCls} btn-cycle-status" data-id="${t.id}" data-status="${t.status}" title="点击快速切换状态">
              ${esc(statusLabel(t.status))}
            </button>
          </td>
          <td class="act-col">
            <button type="button" class="btn btn-sm btn-outline btn-edit-tool" data-id="${t.id}">编辑</button>
            <button type="button" class="btn btn-sm btn-danger-outline btn-del-tool" data-id="${t.id}">删除</button>
          </td>
        </tr>
      `;
    }).join("");
  }

  // --------------------------------------------------------------------------
  // VIEW 4: 诊断报告 & 导出预览
  // --------------------------------------------------------------------------
  function renderPrescriptionCardHtml(p, idx, compact = false) {
    const costStat = p.is_hardware && p.billing_cycle === "one_time"
      ? `<span>一次性购入 <strong>${fmtMoney(p.purchase_cost_cny)}</strong></span>`
      : `<span>月均 <strong>${fmtMoney(p.monthly_cost_cny)}</strong></span>` +
        (Number(p.annual_saveable_cny) > 0 ? `<span class="text-green">预计年省 <strong>${fmtMoney(p.annual_saveable_cny)}</strong></span>` : "");

    const cpuStat = p.cost_per_use_cny === null
      ? (Number(p.monthly_cost_cny) > 0 ? "单次成本 ∞" : "")
      : `单次 ${fmtMoney(p.cost_per_use_cny)}`;

    const quickCancelBtn = (!compact && (p.action === "cancel_now" || p.action === "merge") && p.billing_cycle !== "one_time")
      ? `<button type="button" class="btn btn-sm btn-outline btn-mark-cancelled" data-id="${p.tool_id}">标记为已退订</button>`
      : "";

    return `
      <article class="rx-card col-${esc(p.action_color)}">
        <div class="rx-top">
          <div class="rx-title mono">${String(idx).padStart(2, "0")} / ${esc(p.name)}</div>
          <span class="tag-chip tag-${p.action_color === "yellow" ? "amber" : esc(p.action_color)}">${esc(p.action_badge)}</span>
        </div>
        <div class="rx-stats mono">
          ${costStat}
          <span>每周 ${p.weekly_uses} 次</span>
          ${cpuStat ? `<span>${esc(cpuStat)}</span>` : ""}
        </div>
        <p class="rx-roast-text">${esc(p.roast)}</p>
        <div class="rx-foot">
          <span class="muted xs-text">${esc(p.reason)}</span>
          ${quickCancelBtn}
        </div>
      </article>
    `;
  }

  function renderReport() {
    const rep = state.report;
    if (!rep) return;

    const score = rep.score.index_score;
    const scoreColor = score >= 60 ? "var(--red)" : score >= 40 ? "var(--amber)" : "var(--green)";

    $("#rep-archive-line").textContent = `ARCHIVE ${rep.archive_id} · ${rep.generated_at.slice(0, 10)}`;
    const scoreEl = $("#rep-score");
    scoreEl.textContent = String(score);
    scoreEl.style.color = scoreColor;
    $("#rep-rank").textContent = `【${rep.score.rank.title}】`;
    $("#rep-credibility").textContent = `数据可信度：${rep.score.credibility_level} · ${rep.score.credibility_note}`;

    const stamp = $("#rep-stamp");
    stamp.textContent = rep.score.rank.stamp_text;
    stamp.classList.toggle("healthy", score < 40);

    // 10 格刻度条
    const gauge = $("#rep-gauge");
    gauge.innerHTML = Array.from({ length: 10 }, (_, i) => {
      const filled = score >= (i + 1) * 10 || (score > i * 10 && score - i * 10 >= 5);
      return `<div class="gauge-cell" style="background:${filled ? scoreColor : "#e1dacb"}"></div>`;
    }).join("");

    $("#rep-headline").textContent = rep.headline_diagnosis;
    $("#rep-monthly").textContent = fmtMoney(rep.billing.monthly_recurring_cny);
    $("#rep-annual").textContent = fmtMoney(rep.billing.annual_recurring_cny);
    $("#rep-sunk").textContent = fmtMoney(rep.billing.one_time_sunk_total_cny);
    $("#rep-saveable").textContent = fmtMoney(rep.annual_saveable_cny);

    // 原币种汇总说明
    const natives = rep.billing.native_currency_totals || {};
    const nativeParts = Object.entries(natives).map(([cur, d]) => {
      const sym = currencySymbol(cur);
      const segs = [];
      if (Number(d.monthly_recurring) > 0) segs.push(`月订阅 ${sym}${d.monthly_recurring}`);
      if (Number(d.one_time_sunk) > 0) segs.push(`买断 ${sym}${d.one_time_sunk}`);
      return `${cur}: ${segs.join(" / ")}`;
    });
    $("#rep-native-currencies").textContent = nativeParts.length
      ? `原币种账单明细：${nativeParts.join("  |  ")}（已按设置汇率透明折算为 CNY）`
      : "尚未记录带金额的消费项。";

    // 五维明细
    $("#rep-dimensions").innerHTML = (rep.score.dimensions || []).map((d) => {
      const wPct = Math.round(d.effective_weight * 100);
      const pct = d.score !== null ? Math.round(d.score) : 0;
      const cls = pct >= 65 ? "" : pct >= 40 ? "mid" : "low";
      const valText = d.score !== null ? `${pct} / 100` : "已降级跳过";
      return `
        <div class="dim-block">
          <div class="dim-head">
            <span><strong>${esc(d.label)}</strong> <span class="muted xs-text">${d.evaluated ? `(有效权重 ${wPct}%)` : "(未计入)"}</span></span>
            <span class="mono">${esc(valText)}</span>
          </div>
          <div class="dim-bar-track"><div class="dim-bar-fill ${cls}" style="width:${pct}%"></div></div>
          <div class="muted xs-text">${esc(d.detail)}</div>
        </div>
      `;
    }).join("");

    // 分类占比
    const cats = rep.billing.category_breakdown || [];
    $("#rep-category-bars").innerHTML = cats.length
      ? cats.map((c) => `
          <div class="dim-block">
            <div class="dim-head">
              <span>${esc(c.label)} <span class="muted xs-text">(${c.tool_count} 件)</span></span>
              <span class="mono">${fmtMoney(c.amortized_monthly_cny)}/月 · ${c.share_pct}%</span>
            </div>
            <div class="dim-bar-track"><div class="dim-bar-fill mid" style="width:${Math.min(100, c.share_pct)}%"></div></div>
          </div>
        `).join("")
      : `<p class="muted small-text">暂无分类消费数据。</p>`;

    $("#rep-config-diag").textContent = rep.config_diagnosis;
    $("#rep-git-diag").textContent = rep.git_diagnosis;

    // 功能重叠
    const clusters = rep.overlap.clusters || [];
    $("#rep-overlap-badge").textContent = `${clusters.length} 组重叠 · ${rep.overlap.redundant_tool_ids.length} 件冗余`;
    $("#rep-overlaps").innerHTML = clusters.length
      ? clusters.map((cl) => `
          <div class="overlap-card sev-${esc(cl.severity)}">
            <div class="overlap-head">
              <strong>${esc(cl.title)}</strong>
              <span class="tag-chip ${cl.severity === "high" ? "tag-red" : "tag-amber"}">
                ${cl.severity === "high" ? "高度重叠" : "部分重叠"} · 相似度 ${Math.round(cl.similarity * 100)}%
              </span>
            </div>
            <p class="overlap-roast">${esc(cl.roast)}</p>
            <div class="muted xs-text">${esc(cl.summary)}</div>
            <div class="overlap-members">
              ${cl.members.map((m) => {
                const isKeep = cl.recommended_keep_ids.includes(m.tool_id);
                return `
                  <div class="overlap-member-pill ${isKeep ? "keep-winner" : ""}">
                    <div style="display:flex;justify-content:space-between;gap:4px">
                      <strong>#${m.keep_rank} ${esc(m.name)}</strong>
                      <span class="tag-chip ${isKeep ? "tag-green" : "tag-red"}">${isKeep ? "建议保留" : "可精简"}</span>
                    </div>
                    <div class="muted xs-text mono">每周 ${m.weekly_uses} 次 · 月费 ${fmtMoney(m.monthly_cost_cny)}</div>
                    <div class="muted xs-text">${esc(m.keep_reason)}</div>
                  </div>
                `;
              }).join("")}
            </div>
          </div>
        `).join("")
      : `<p class="muted small-text">✓ 恭喜！未检测到明显的功能重叠，你的文具职责划分十分清晰。</p>`;

    // 劝退处刑榜
    renderPrescriptionsList();

    // 成就墙
    const achs = rep.achievements || [];
    const unlockedCnt = achs.filter((a) => a.unlocked).length;
    $("#rep-ach-count").textContent = `${unlockedCnt} / ${achs.length}`;
    $("#rep-achievements").innerHTML = achs.map((a) => `
      <div class="ach-card ${a.unlocked ? "unlocked" : ""}">
        <div class="ach-head">
          <strong>${esc(a.icon)} ${esc(a.title)}</strong>
          <span class="tag-chip mono ${a.unlocked ? "tag-red" : ""}">${a.unlocked ? "已解锁" : "未触发"}</span>
        </div>
        <div class="xs-text muted" style="margin-top:4px">${esc(a.unlocked ? a.roast : a.description)}</div>
        ${a.unlocked && a.evidence ? `<div class="xs-text mono" style="margin-top:4px;color:var(--red)">依据：${esc(a.evidence)}</div>` : ""}
      </div>
    `).join("");

    // 历史体检趋势
    $("#rep-cancelled-saved").textContent = `已退订止损 ${fmtMoney(rep.billing.cancelled_annual_saved_cny)}/年`;
    renderHistoryTrend(rep.history || []);

    // 更新实时小票预览
    renderLiveReceiptPreview();
  }

  function renderPrescriptionsList() {
    const rep = state.report;
    if (!rep) return;
    const all = rep.prescriptions || [];
    const filtered = state.rxFilter === "all" ? all : all.filter((p) => p.action === state.rxFilter);
    const box = $("#rep-prescriptions");
    if (!filtered.length) {
      box.innerHTML = `<p class="muted small-text">当前处方分类下没有工具记录。</p>`;
      return;
    }
    box.innerHTML = filtered.map((p, idx) => renderPrescriptionCardHtml(p, idx + 1, false)).join("");
  }

  function renderHistoryTrend(history) {
    const chartBox = $("#rep-history-chart");
    const tableBox = $("#rep-history-table");
    if (!history.length) {
      chartBox.innerHTML = `<p class="muted small-text">暂无历史体检快照。点击上方「保存体检快照」即可开始记录差生指数变化趋势。</p>`;
      tableBox.innerHTML = "";
      return;
    }

    const ordered = [...history].reverse().slice(-8);
    if (ordered.length >= 2) {
      const w = 420;
      const h = 110;
      const pad = 24;
      const stepX = (w - pad * 2) / Math.max(ordered.length - 1, 1);
      const pts = ordered.map((item, i) => {
        const x = pad + i * stepX;
        const y = h - pad - (item.index_score / 100) * (h - pad * 2);
        return { x, y, item };
      });
      const poly = pts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
      chartBox.innerHTML = `
        <svg viewBox="0 0 ${w} ${h}" style="width:100%;height:115px;background:var(--bg-alt);border:1px solid var(--line);margin-bottom:10px">
          <line x1="${pad}" y1="${h - pad}" x2="${w - pad}" y2="${h - pad}" stroke="#cbc2b1" stroke-dasharray="3,3"/>
          <polyline fill="none" stroke="#c62829" stroke-width="2.5" points="${poly}" />
          ${pts.map((p) => `
            <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="4" fill="#c62829" />
            <text x="${p.x.toFixed(1)}" y="${(p.y - 8).toFixed(1)}" text-anchor="middle" font-size="10" font-family="Consolas,monospace" fill="#1b1d1f">${p.item.index_score}</text>
          `).join("")}
        </svg>
      `;
    } else {
      chartBox.innerHTML = `<p class="muted xs-text" style="margin-bottom:8px">再保存一次快照即可生成趋势折线图。</p>`;
    }

    tableBox.innerHTML = history.slice(0, 6).map((h) => `
      <div class="renewal-row mono">
        <span>${esc(h.created_at.slice(0, 10))} · ${esc(h.rank_title)}</span>
        <span>指数 <strong>${h.index_score}</strong> · 月费 ${fmtMoney(h.monthly_recurring_cny)}</span>
      </div>
    `).join("");
  }

  function renderLiveReceiptPreview() {
    const rep = state.report;
    if (!rep) return;
    const anon = $("#exp-anonymize").checked;
    const showToolNames = $("#exp-tool-names").checked;
    const showPrices = $("#exp-prices").checked;
    const variant = document.querySelector('input[name="export-variant"]:checked')?.value || "receipt";
    const alias = anon ? "匿名装备爱好者" : (rep.display_alias || "匿名装备爱好者");
    const cfgPct = rep.billing.overall_config_ratio !== null && rep.billing.overall_config_ratio !== undefined
      ? `${Math.round(rep.billing.overall_config_ratio * 100)}%`
      : "未记录";
    const firstEq = (rep.equivalents || []).find((e) => e.count > 0);
    const scoreCol = rep.score.index_score >= 60 ? "var(--red)" : rep.score.index_score >= 40 ? "var(--amber)" : "var(--green)";
    const privacyMode = [
      anon ? "已匿名" : "实名昵称",
      showToolNames ? "显示工具名" : "脱敏工具名",
      showPrices ? "显示明细价" : "脱敏单项价",
    ].join(" · ");

    $("#live-receipt-preview").innerHTML = `
      <div class="rcpt-center">
        <div class="rcpt-title">差生文具检测中心</div>
        <div class="mono xs-text muted">PENCILCASE AUDIT CENTER</div>
        <div class="xs-text" style="margin-top:2px">${variant === "full" ? "个人生产力装备完整体检报告" : "个人生产力装备社死小票"}</div>
      </div>
      <div class="rcpt-dash"></div>
      <div class="rcpt-row"><span>档案编号</span><span class="mono">${esc(rep.archive_id)}</span></div>
      <div class="rcpt-row"><span>检测日期</span><span class="mono">${esc(rep.generated_at.slice(0, 10))}</span></div>
      <div class="rcpt-row"><span>检测对象</span><span>${esc(alias)}</span></div>
      <div class="rcpt-row"><span>脱敏状态</span><span class="xs-text muted">${esc(privacyMode)}</span></div>
      <div class="rcpt-dash"></div>
      <div class="rcpt-center">
        <div class="rcpt-score mono" style="color:${scoreCol}">${rep.score.index_score} <span style="font-size:16px;color:var(--muted)">/ 100</span></div>
        <div style="font-weight:700;font-size:16px;margin-top:4px">【${esc(rep.score.rank.title)}】</div>
      </div>
      <div class="rcpt-dash"></div>
      <div class="rcpt-row"><span>已登记工具</span><strong class="mono">${rep.billing.active_tool_count} 件</strong></div>
      <div class="rcpt-row"><span>持续付费订阅</span><strong class="mono">${rep.billing.active_paid_subscription_count} 项</strong></div>
      <div class="rcpt-row"><span>闲置工具</span><strong class="mono">${rep.billing.idle_tool_count} 件</strong></div>
      <div class="rcpt-row"><span>月均订阅支出</span><strong class="mono">${fmtMoney(rep.billing.monthly_recurring_cny)}</strong></div>
      <div class="rcpt-row"><span>配置时间占比</span><strong class="mono">${cfgPct}</strong></div>
      <div class="rcpt-dash"></div>
      <div class="rcpt-center" style="font-weight:700;color:var(--red);margin-bottom:4px">主治医师意见</div>
      <div style="font-size:12px;line-height:1.5">${esc(rep.headline_diagnosis)}</div>
      <div class="rcpt-dash"></div>
      <div class="rcpt-center">
        <div class="xs-text muted">年度预计可节省</div>
        <div class="mono text-green" style="font-size:24px;font-weight:700;margin:2px 0">${fmtMoney(rep.annual_saveable_cny)}</div>
        ${firstEq ? `<div class="xs-text">相当于 ${firstEq.emoji} ${firstEq.count} ${esc(firstEq.label)}</div>` : ""}
      </div>
      <div class="rcpt-dash"></div>
      <div class="rcpt-center xs-text muted">建议三个月后复查</div>
      <div class="rcpt-barcode"></div>
      <div class="rcpt-center mono xs-text muted">pencilcase-audit</div>
    `;
  }

  function triggerReportExport(fmt) {
    const variant = document.querySelector('input[name="export-variant"]:checked')?.value || "receipt";
    const url = apiUrl("/api/export/report", {
      format: fmt,
      variant,
      anonymize: $("#exp-anonymize").checked,
      include_tool_names: $("#exp-tool-names").checked,
      include_price_details: $("#exp-prices").checked,
      roast_level: state.roastLevel,
    });
    const a = document.createElement("a");
    a.href = url;
    a.download = "";
    document.body.appendChild(a);
    a.click();
    a.remove();
    showToast(`正在生成并下载 ${fmt.toUpperCase()} 报告……`);
  }

  // --------------------------------------------------------------------------
  // VIEW 5: 省钱模拟器
  // --------------------------------------------------------------------------
  function renderSimulatorList() {
    const rep = state.report;
    if (!rep) return;

    const subBox = $("#sim-sub-list");
    const hwBox = $("#sim-hw-list");
    const rxById = Object.fromEntries((rep.prescriptions || []).map((p) => [p.tool_id, p]));

    const paidSubs = (rep.billing.items || []).filter(
      (bi) => bi.tool.status !== "cancelled" && !bi.bundled_secondary && Number(bi.monthly_recurring_cny) > 0
    );
    const hardwares = (rep.billing.items || []).filter(
      (bi) => bi.tool.status !== "cancelled" && bi.tool.billing_cycle === "one_time" && Number(bi.purchase_sunk_cny) > 0
    );

    if (!paidSubs.length) {
      subBox.innerHTML = `<p class="muted small-text">暂无正在扣费的持续订阅项。</p>`;
    } else {
      subBox.innerHTML = paidSubs.map((bi) => {
        const t = bi.tool;
        const cur = state.simActions[t.id] || { action: "keep", target_monthly_cny: "0" };
        const rx = rxById[t.id];
        const isSelected = cur.action !== "keep";
        return `
          <div class="sim-item-row ${isSelected ? "selected-action" : ""}" data-sim-id="${t.id}">
            <div>
              <strong>${esc(t.name)}</strong>
              ${rx ? `<span class="tag-chip tag-${rx.action_color === "yellow" ? "amber" : esc(rx.action_color)}">${esc(rx.action_label)}</span>` : ""}
              <div class="muted xs-text mono">当前月均 ${fmtMoney(bi.monthly_recurring_cny)} · 年化 ${fmtMoney(bi.annual_recurring_cny)} · 每周 ${t.weekly_uses} 次</div>
            </div>
            <div class="sim-actions-wrap">
              <div class="segmented-control">
                <button type="button" class="seg-btn sim-act-btn ${cur.action === "keep" ? "active" : ""}" data-id="${t.id}" data-act="keep">保留</button>
                <button type="button" class="seg-btn sim-act-btn ${cur.action === "downgrade" ? "active" : ""}" data-id="${t.id}" data-act="downgrade">降档</button>
                <button type="button" class="seg-btn sim-act-btn ${cur.action === "cancel" ? "active" : ""}" data-id="${t.id}" data-act="cancel">退订</button>
              </div>
              <input type="number" min="0" step="1" class="input mono sim-target-input ${cur.action === "downgrade" ? "" : "hidden"}"
                data-target-id="${t.id}" value="${esc(cur.target_monthly_cny ?? "0")}" placeholder="降后月费¥" title="降档后的目标月费（人民币）" />
            </div>
          </div>
        `;
      }).join("");
    }

    if (!hardwares.length) {
      hwBox.innerHTML = `<p class="muted small-text">暂无一次性购入的硬件/买断项目。</p>`;
    } else {
      hwBox.innerHTML = hardwares.map((bi) => {
        const t = bi.tool;
        const cur = state.simActions[t.id] || { action: "keep" };
        return `
          <div class="sim-item-row ${cur.action === "resell" ? "selected-action" : ""}">
            <div>
              <strong>${esc(t.name)}</strong>
              <div class="muted xs-text mono">购入原价 ${fmtMoney(bi.purchase_sunk_cny)} · 每周 ${t.weekly_uses} 次</div>
            </div>
            <div class="segmented-control">
              <button type="button" class="seg-btn sim-act-btn ${cur.action === "keep" ? "active" : ""}" data-id="${t.id}" data-act="keep">保留</button>
              <button type="button" class="seg-btn sim-act-btn ${cur.action === "resell" ? "active" : ""}" data-id="${t.id}" data-act="resell">考虑出二手</button>
            </div>
          </div>
        `;
      }).join("");
    }
  }

  async function runSimulation() {
    const actions = Object.entries(state.simActions).map(([id, cfg]) => ({
      tool_id: Number(id),
      action: cfg.action,
      target_monthly_cny: cfg.action === "downgrade" ? String(cfg.target_monthly_cny ?? "0") : null,
    }));
    try {
      const res = await apiFetch("/api/savings/simulate", {
        method: "POST",
        body: JSON.stringify({ actions, roast_level: state.roastLevel }),
      });
      state.simResult = res;
      renderSimulationResult(res);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  function renderSimulationResult(res) {
    $("#sim-annual-save").textContent = fmtMoney(res.annual_savings_cny);
    $("#sim-monthly-save").textContent = fmtMoney(res.monthly_savings_cny);
    $("#sim-3yr-save").textContent = fmtMoney(res.three_year_savings_cny);

    $("#sim-m-before").textContent = fmtMoney(res.before_monthly_cny);
    $("#sim-m-after").textContent = fmtMoney(res.after_monthly_cny);
    $("#sim-s-before").textContent = String(res.before_score);
    $("#sim-s-after").textContent = String(res.after_score);
    const deltaEl = $("#sim-s-delta");
    deltaEl.textContent = res.score_delta !== 0 ? `(${res.score_delta > 0 ? "+" : ""}${res.score_delta})` : "";
    deltaEl.className = res.score_delta < 0 ? "text-green" : res.score_delta > 0 ? "text-red" : "";

    $("#sim-r-before").textContent = res.before_rank;
    $("#sim-r-after").textContent = res.after_rank;
    $("#sim-o-before").textContent = `${res.before_overlap_clusters} 组`;
    $("#sim-o-after").textContent = `${res.after_overlap_clusters} 组`;

    const hwNote = $("#sim-hw-note");
    if (res.resell_hardware_count > 0) {
      hwNote.classList.remove("hidden");
      hwNote.textContent = `另有 ${res.resell_hardware_count} 件一次性硬件（原值 ${fmtMoney(res.resell_hardware_original_cny)}）已标记考虑出二手；按财务规范，已购沉没成本未计入上方年度退订现金节省。`;
    } else {
      hwNote.classList.add("hidden");
    }

    $("#sim-equivalents").innerHTML = (res.equivalents || []).map((eq) => `
      <div class="eq-card">
        <span class="eq-emoji">${esc(eq.emoji)}</span>
        <div>
          <strong class="mono">${eq.count}</strong> ${esc(eq.label)}
          <div class="muted xs-text mono">约 ¥${eq.unit_price}/份</div>
        </div>
      </div>
    `).join("");

    $("#sim-closing").textContent = res.closing_roast || "";
  }

  // --------------------------------------------------------------------------
  // 弹窗：新增 / 编辑工具（含直观折腾比例滑块）
  // --------------------------------------------------------------------------
  function openModal(id) {
    $(`#${id}`).classList.remove("hidden");
  }

  function closeModal(id) {
    $(`#${id}`).classList.add("hidden");
  }

  function renderRatioSliderVisual(pct) {
    const blocks = Math.round(pct / 5);
    const bar = "█".repeat(blocks) + "░".repeat(20 - blocks);
    $("#tf-ratio-label").textContent = `折腾 ${pct}% · 干活 ${100 - pct}%`;
    $("#tf-ratio-ascii").textContent = `折腾配置 ${bar} ${pct}%`;
    let hint = "比例健康，工具在为你服务。";
    if (pct >= 80) hint = "诊断预警：您似乎正在从事专业的软件装修工作。";
    else if (pct >= 60) hint = "偏高警告：调配置的时间已经超过干活时间。";
    else if (pct >= 40) hint = "轻度折腾：偶尔调调插件和配色，仍在可控范围。";
    $("#tf-ratio-hint").textContent = hint;
  }

  function syncHoursToSlider() {
    const ch = parseFloat($("#tf-config-h").value) || 0;
    const wh = parseFloat($("#tf-work-h").value) || 0;
    const total = ch + wh;
    const pct = total > 0 ? Math.round((ch / total) * 100) : 0;
    $("#tf-ratio-slider").value = String(pct);
    renderRatioSliderVisual(pct);
  }

  function openToolModal(tool = null) {
    $("#form-tool").reset();
    $("#tf-id").value = tool ? String(tool.id) : "";
    $("#modal-tool-title").textContent = tool ? `编辑记录：${tool.name}` : "新增文具 / 订阅记录";

    if (tool) {
      $("#tf-name").value = tool.name;
      $("#tf-category").value = tool.category;
      $("#tf-cycle").value = tool.billing_cycle;
      $("#tf-amount").value = tool.amount !== null && tool.amount !== undefined ? tool.amount : "";
      $("#tf-currency").value = tool.currency || "CNY";
      $("#tf-weekly").value = tool.weekly_uses;
      $("#tf-status").value = tool.status;
      $("#tf-lifespan").value = tool.expected_lifespan_months || 36;
      $("#tf-config-h").value = tool.config_hours;
      $("#tf-work-h").value = tool.work_hours;
      $("#tf-tags").value = (tool.tags || []).join(", ");
      $("#tf-bundle").value = tool.bundle_group || "";
      $("#tf-purchase-date").value = tool.purchase_date || "";
      $("#tf-renewal-date").value = tool.next_renewal_date || "";
      $("#tf-auto-renew").checked = Boolean(tool.auto_renew);
      $("#tf-essential").checked = Boolean(tool.is_essential);
      $("#tf-irreplaceable").checked = Boolean(tool.is_irreplaceable);
      $("#tf-notes").value = tool.notes || "";
    } else {
      $("#tf-currency").value = "CNY";
      $("#tf-weekly").value = "2";
      $("#tf-lifespan").value = "36";
      $("#tf-config-h").value = "1.5";
      $("#tf-work-h").value = "3.5";
    }
    syncHoursToSlider();
    openModal("modal-tool");
  }

  async function submitToolForm(e) {
    e.preventDefault();
    const id = $("#tf-id").value;
    const rawAmt = $("#tf-amount").value.trim();
    const payload = {
      name: $("#tf-name").value.trim(),
      category: $("#tf-category").value,
      billing_cycle: $("#tf-cycle").value,
      amount: rawAmt === "" ? null : rawAmt,
      currency: $("#tf-currency").value,
      weekly_uses: parseFloat($("#tf-weekly").value) || 0,
      status: $("#tf-status").value,
      expected_lifespan_months: parseInt($("#tf-lifespan").value, 10) || 36,
      config_hours: parseFloat($("#tf-config-h").value) || 0,
      work_hours: parseFloat($("#tf-work-h").value) || 0,
      tags: $("#tf-tags").value.split(/[,，]/).map((s) => s.trim()).filter(Boolean),
      bundle_group: $("#tf-bundle").value.trim(),
      purchase_date: $("#tf-purchase-date").value || null,
      next_renewal_date: $("#tf-renewal-date").value || null,
      auto_renew: $("#tf-auto-renew").checked,
      is_essential: $("#tf-essential").checked,
      is_irreplaceable: $("#tf-irreplaceable").checked,
      notes: $("#tf-notes").value.trim(),
    };

    try {
      if (id) {
        await apiFetch(`/api/tools/${id}`, { method: "PUT", body: JSON.stringify(payload) });
        showToast(`已更新「${payload.name}」`);
      } else {
        await apiFetch("/api/tools", { method: "POST", body: JSON.stringify(payload) });
        showToast(`已登记「${payload.name}」`);
      }
      closeModal("modal-tool");
      await refreshAll();
    } catch (err) {
      showToast(err.message, true);
    }
  }

  // --------------------------------------------------------------------------
  // 弹窗：批量预设添加
  // --------------------------------------------------------------------------
  function openPresetsModal() {
    const presets = (state.bootstrap && state.bootstrap.presets) || [];
    const grouped = {};
    presets.forEach((p) => {
      grouped[p.category] = grouped[p.category] || [];
      grouped[p.category].push(p);
    });

    $("#presets-container").innerHTML = Object.entries(grouped).map(([cat, list]) => `
      <div>
        <div class="preset-cat-title">${esc(catLabel(cat))}</div>
        <div class="preset-grid">
          ${list.map((p) => {
            const priceHint = p.billing_cycle === "free"
              ? "免费"
              : (p.amount ? `参考 ${currencySymbol(p.currency)}${p.amount}/${cycleLabel(p.billing_cycle)}` : "金额自填");
            return `
              <label class="preset-item">
                <input type="checkbox" class="preset-cb" value="${esc(p.id)}" />
                <div>
                  <strong>${esc(p.name)}</strong>
                  <div class="muted xs-text mono">${esc(priceHint)}</div>
                </div>
              </label>
            `;
          }).join("")}
        </div>
      </div>
    `).join("");

    $("#presets-selected-info").textContent = "已选 0 项";
    openModal("modal-presets");
  }

  // --------------------------------------------------------------------------
  // 弹窗：设置（汇率、等价物、自定义分类）
  // --------------------------------------------------------------------------
  function openSettingsModal() {
    const st = (state.bootstrap && state.bootstrap.settings) || {};
    $("#st-alias").value = st.display_alias || "匿名装备爱好者";

    const rates = st.exchange_rates || {};
    $("#st-rates-grid").innerHTML = Object.entries(rates).map(([code, val]) => `
      <div class="form-row">
        <label>${esc(code)} → CNY</label>
        <input type="number" step="0.001" min="0.001" class="input mono st-rate-input" data-code="${esc(code)}" value="${esc(val)}" ${code === "CNY" ? "readonly" : ""} />
      </div>
    `).join("");

    const eqs = st.equivalents || [];
    $("#st-eq-grid").innerHTML = eqs.map((eq, idx) => `
      <div class="form-row">
        <label>${esc(eq.emoji)} ${esc(eq.label)}（参考单价 ¥）</label>
        <input type="number" step="1" min="1" class="input mono st-eq-input" data-idx="${idx}" value="${esc(eq.unit_price)}" />
      </div>
    `).join("");

    $("#st-new-cat-key").value = "";
    $("#st-new-cat-label").value = "";
    openModal("modal-settings");
  }

  async function submitSettingsForm(e) {
    e.preventDefault();
    const cur = (state.bootstrap && state.bootstrap.settings) || {};
    const rates = Object.assign({}, cur.exchange_rates || {});
    $$(".st-rate-input").forEach((inp) => {
      rates[inp.dataset.code] = inp.value;
    });

    const eqs = (cur.equivalents || []).map((eq) => Object.assign({}, eq));
    $$(".st-eq-input").forEach((inp) => {
      const idx = Number(inp.dataset.idx);
      if (eqs[idx]) eqs[idx].unit_price = Math.max(1, parseFloat(inp.value) || eqs[idx].unit_price);
    });

    const customCats = Object.assign({}, cur.custom_categories || {});
    const newKey = $("#st-new-cat-key").value.trim().toLowerCase().replace(/[^a-z0-9_-]/g, "");
    const newLabel = $("#st-new-cat-label").value.trim();
    if (newKey && newLabel) {
      customCats[newKey] = { label: newLabel, short: newLabel.slice(0, 4), icon: "USR" };
    }

    const nextSettings = {
      roast_level: state.roastLevel,
      display_alias: $("#st-alias").value.trim() || "匿名装备爱好者",
      exchange_rates: rates,
      equivalents: eqs,
      custom_categories: customCats,
    };
    try {
      await apiFetch("/api/settings", { method: "PUT", body: JSON.stringify(nextSettings) });
      closeModal("modal-settings");
      await refreshAll();
      showToast("参数设置已保存，全部账单与报告已实时重算");
    } catch (err) {
      showToast(err.message, true);
    }
  }

  // --------------------------------------------------------------------------
  // 事件绑定
  // --------------------------------------------------------------------------
  function bindEvents() {
    // 主导航 & 页面跳转按钮
    $$(".nav-tab").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });
    document.addEventListener("click", (e) => {
      const jumpBtn = e.target.closest("[data-jump]");
      if (jumpBtn) switchTab(jumpBtn.dataset.jump);

      const closeBtn = e.target.closest("[data-close-modal]");
      if (closeBtn) closeModal(closeBtn.dataset.closeModal);
    });

    // 毒舌档位切换
    $$("#roast-switcher .seg-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        state.roastLevel = btn.dataset.roast;
        if (state.bootstrap && state.bootstrap.settings) {
          const updated = Object.assign({}, state.bootstrap.settings, { roast_level: state.roastLevel });
          await apiFetch("/api/settings", { method: "PUT", body: JSON.stringify(updated) }).catch(() => {});
        }
        await refreshAll();
        showToast(`已切换至${btn.textContent}模式`);
      });
    });

    // 演示模式切换与重置
    const toggleDemo = async () => {
      state.demo = !state.demo;
      state.simActions = {};
      await refreshAll();
      showToast(state.demo ? "已进入演示体验模式（与真实数据完全隔离）" : "已返回你的真实个人台账");
    };
    $("#btn-toggle-demo").addEventListener("click", toggleDemo);
    $("#btn-exit-demo").addEventListener("click", toggleDemo);
    $("#btn-onboard-demo").addEventListener("click", async () => {
      state.demo = true;
      state.simActions = {};
      await refreshAll();
      switchTab("report");
      showToast("已开启演示体验模式，欢迎围观示例诊断报告！");
    });
    $("#btn-reset-demo").addEventListener("click", async () => {
      await apiFetch("/api/demo/reset", { method: "POST" });
      state.simActions = {};
      await refreshAll();
      showToast("演示数据已恢复至初始状态");
    });

    // 体检中心快捷按钮
    $("#btn-ov-add-tool").addEventListener("click", () => openToolModal(null));
    $("#btn-ov-presets").addEventListener("click", openPresetsModal);
    $("#btn-onboard-presets").addEventListener("click", openPresetsModal);

    // 扫描器与 Git 活跃度
    $("#btn-run-scan").addEventListener("click", startLocalScan);
    $$("#scan-status-filters .pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.scanFilter = btn.dataset.scanFilter;
        $$("#scan-status-filters .pill").forEach((b) => b.classList.toggle("active", b === btn));
        renderScanResults();
      });
    });
    $("#scan-items-list").addEventListener("change", (e) => {
      const cb = e.target.closest(".scan-pick-cb");
      if (!cb) return;
      if (cb.checked) state.selectedScanKeys.add(cb.dataset.key);
      else state.selectedScanKeys.delete(cb.dataset.key);
      updateScanSelectionCounter();
    });
    $("#btn-import-scanned").addEventListener("click", importSelectedScannedTools);

    $$("#git-window-switcher .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.gitWindowDays = Number(btn.dataset.days);
        $$("#git-window-switcher .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
      });
    });
    $("#btn-run-git").addEventListener("click", runGitAnalysis);
    $("#btn-skip-git").addEventListener("click", skipGitAnalysis);

    // 台账筛选、排序与 CRUD
    $("#ledger-search").addEventListener("input", refreshLedgerOnly);
    $("#ledger-cat-filter").addEventListener("change", refreshLedgerOnly);
    $("#ledger-status-filter").addEventListener("change", refreshLedgerOnly);
    $("#ledger-sort").addEventListener("change", refreshLedgerOnly);

    $("#btn-add-tool").addEventListener("click", () => openToolModal(null));
    $("#btn-open-presets").addEventListener("click", openPresetsModal);
    $("#btn-empty-presets").addEventListener("click", openPresetsModal);
    $("#btn-export-json").addEventListener("click", () => {
      window.location.href = apiUrl("/api/data/export");
    });

    $("#input-import-json").addEventListener("change", async (e) => {
      const file = e.target.files[0];
      if (!file) return;
      try {
        const text = await file.text();
        const data = JSON.parse(text);
        const res = await apiFetch("/api/data/import", {
          method: "POST",
          body: JSON.stringify({ data, replace: false }),
        });
        showToast(`成功导入 ${res.imported_count} 条记录`);
        await refreshAll();
      } catch (err) {
        showToast(`导入失败：${err.message}`, true);
      } finally {
        e.target.value = "";
      }
    });

    // 清空台账二次确认
    $("#btn-clear-ledger").addEventListener("click", () => {
      $("#clear-confirm-check").checked = false;
      $("#btn-confirm-clear").disabled = true;
      openModal("modal-clear");
    });
    $("#clear-confirm-check").addEventListener("change", (e) => {
      $("#btn-confirm-clear").disabled = !e.target.checked;
    });
    $("#btn-confirm-clear").addEventListener("click", async () => {
      try {
        await apiFetch("/api/tools/clear", { method: "POST", body: JSON.stringify({ confirm: true }) });
        closeModal("modal-clear");
        state.simActions = {};
        await refreshAll();
        showToast("台账已清空");
      } catch (err) {
        showToast(err.message, true);
      }
    });

    // 台账表格行内操作
    $("#ledger-tbody").addEventListener("click", async (e) => {
      const editBtn = e.target.closest(".btn-edit-tool");
      if (editBtn) {
        const t = state.tools.find((item) => item.id === Number(editBtn.dataset.id));
        if (t) openToolModal(t);
        return;
      }
      const delBtn = e.target.closest(".btn-del-tool");
      if (delBtn) {
        const id = Number(delBtn.dataset.id);
        await apiFetch(`/api/tools/${id}`, { method: "DELETE" });
        await refreshAll();
        showToast("已删除该工具记录");
        return;
      }
      const statusBtn = e.target.closest(".btn-cycle-status");
      if (statusBtn) {
        const id = Number(statusBtn.dataset.id);
        const order = ["active", "idle", "cancelled"];
        const next = order[(order.indexOf(statusBtn.dataset.status) + 1) % order.length];
        await apiFetch(`/api/tools/${id}`, { method: "PUT", body: JSON.stringify({ status: next }) });
        await refreshAll();
        showToast(`状态已切换为：${statusLabel(next)}`);
      }
    });

    // 工具表单提交与滑块联动
    $("#form-tool").addEventListener("submit", submitToolForm);
    $("#tf-ratio-slider").addEventListener("input", (e) => {
      const pct = Number(e.target.value);
      const total = Math.max((parseFloat($("#tf-config-h").value) || 0) + (parseFloat($("#tf-work-h").value) || 0), 5);
      $("#tf-config-h").value = ((total * pct) / 100).toFixed(1);
      $("#tf-work-h").value = ((total * (100 - pct)) / 100).toFixed(1);
      renderRatioSliderVisual(pct);
    });
    $("#tf-config-h").addEventListener("input", syncHoursToSlider);
    $("#tf-work-h").addEventListener("input", syncHoursToSlider);

    // 批量预设弹窗
    $("#presets-container").addEventListener("change", () => {
      const cnt = $$(".preset-cb:checked").length;
      $("#presets-selected-info").textContent = `已选 ${cnt} 项`;
    });
    $("#btn-confirm-presets").addEventListener("click", async () => {
      const ids = $$(".preset-cb:checked").map((el) => el.value);
      if (!ids.length) {
        showToast("请先勾选至少一个预设工具", true);
        return;
      }
      try {
        const res = await apiFetch("/api/tools/presets", {
          method: "POST",
          body: JSON.stringify({ preset_ids: ids }),
        });
        closeModal("modal-presets");
        await refreshAll();
        showToast(`已批量添加 ${res.created_count} 项预设装备`);
      } catch (err) {
        showToast(err.message, true);
      }
    });

    // 报告页交互
    $("#btn-save-snapshot").addEventListener("click", async () => {
      await refreshAll(true);
      showToast("已保存本次体检快照至历史记录");
    });
    $("#btn-jump-export").addEventListener("click", () => {
      $("#export-studio").scrollIntoView({ behavior: "smooth" });
    });
    $$("#rx-filter-pills .pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.rxFilter = btn.dataset.rx;
        $$("#rx-filter-pills .pill").forEach((b) => b.classList.toggle("active", b === btn));
        renderPrescriptionsList();
      });
    });
    $("#rep-prescriptions").addEventListener("click", async (e) => {
      const cancelBtn = e.target.closest(".btn-mark-cancelled");
      if (!cancelBtn) return;
      const id = Number(cancelBtn.dataset.id);
      await apiFetch(`/api/tools/${id}`, {
        method: "PUT",
        body: JSON.stringify({ status: "cancelled", auto_renew: false }),
      });
      await refreshAll();
      showToast("已将该订阅标记为「已退订」，恭喜止损！");
    });

    // 导出预览与下载
    $$('input[name="export-variant"], #exp-anonymize, #exp-tool-names, #exp-prices').forEach((el) => {
      el.addEventListener("change", renderLiveReceiptPreview);
    });
    $$("[data-export-fmt]").forEach((btn) => {
      btn.addEventListener("click", () => triggerReportExport(btn.dataset.exportFmt));
    });

    // 省钱模拟器交互
    const simContainer = $("#view-simulator");
    simContainer.addEventListener("click", async (e) => {
      const actBtn = e.target.closest(".sim-act-btn");
      if (!actBtn) return;
      const id = Number(actBtn.dataset.id);
      const act = actBtn.dataset.act;
      const prev = state.simActions[id] || { target_monthly_cny: "0" };
      state.simActions[id] = { action: act, target_monthly_cny: prev.target_monthly_cny ?? "0" };
      renderSimulatorList();
      await runSimulation();
    });
    simContainer.addEventListener("input", async (e) => {
      const inp = e.target.closest(".sim-target-input");
      if (!inp) return;
      const id = Number(inp.dataset.targetId);
      state.simActions[id] = { action: "downgrade", target_monthly_cny: inp.value || "0" };
      await runSimulation();
    });
    $("#btn-sim-apply-recs").addEventListener("click", async () => {
      if (!state.report) return;
      state.simActions = {};
      (state.report.prescriptions || []).forEach((p) => {
        if (p.action === "cancel_now" || p.action === "merge") {
          state.simActions[p.tool_id] = { action: "cancel" };
        } else if (p.action === "downgrade") {
          const half = Math.max(0, Math.round(Number(p.monthly_cost_cny) * 0.5));
          state.simActions[p.tool_id] = { action: "downgrade", target_monthly_cny: String(half) };
        } else if (p.action === "resell") {
          state.simActions[p.tool_id] = { action: "resell" };
        }
      });
      renderSimulatorList();
      await runSimulation();
      showToast("已一键载入主治医师全部劝退建议");
    });
    $("#btn-sim-reset").addEventListener("click", async () => {
      state.simActions = {};
      renderSimulatorList();
      await runSimulation();
    });

    // 参数设置弹窗
    $("#btn-open-settings").addEventListener("click", openSettingsModal);
    $("#form-settings").addEventListener("submit", submitSettingsForm);
  }

  // 初始化启动
  document.addEventListener("DOMContentLoaded", () => {
    bindEvents();
    refreshAll();
  });
})();
