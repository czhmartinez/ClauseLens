/* ClauseLens 合同审查 · Word 加载项 taskpane 逻辑（P2.6）。
   流程：登录拿 token → 读当前 Word 文档纯文本 → POST /contracts + /review/{id} → 渲染双层结果；
   「插入标准条款」→ GET /clauses/recommend → 选中插入光标处。
   红线2：涉密/海外敏感由后端路由硬约束走本地，本加载项只传敏感度、不选模型。 */

(function () {
  let token = null;
  let apiBase = "http://127.0.0.1:8008";
  let lastContractId = null;   // 最近一次审查上传的合同 id（「复制审批要点」用）

  const $ = (id) => document.getElementById(id);
  const show = (id) => $(id).classList.remove("hidden");
  const hide = (id) => $(id).classList.add("hidden");

  function setStatus(t) { $("status").textContent = t || ""; }

  async function api(path, opts = {}) {
    const headers = Object.assign({ "Content-Type": "application/json" }, opts.headers || {});
    if (token) headers["Authorization"] = "Bearer " + token;
    const res = await fetch(apiBase + path, Object.assign({}, opts, { headers }));
    if (!res.ok) throw new Error("HTTP " + res.status + ": " + (await res.text()).slice(0, 200));
    return res.status === 204 ? null : res.json();
  }

  // 读当前 Word 文档纯文本（Office.js；无 Office 环境=浏览器调试时回退提示）
  function getDocText() {
    return new Promise((resolve, reject) => {
      if (typeof Office === "undefined" || !Office.context || !Office.context.document) {
        return reject(new Error("请在 Word 中打开本加载项（Office.js 环境不可用）。"));
      }
      Office.context.document.getSelectedDataAsync(Office.CoercionType.Text, (r) => {
        if (r.status === Office.AsyncResultStatus.Succeeded && r.value && r.value.trim()) {
          resolve(r.value);
        } else {
          // 无选区则读全文
          Office.context.document.getFileAsync(Office.FileType.Text, (f) => {
            if (f.status === Office.AsyncResultStatus.Succeeded) {
              f.value.getSliceAsync(0, (s) => {
                f.value.closeAsync();
                if (s.status === Office.AsyncResultStatus.Succeeded) resolve(s.value || "");
                else reject(new Error("读取文档正文失败"));
              });
            } else reject(new Error("未选中文本，且读取全文失败"));
          });
        }
      });
    });
  }

  function riskCard(r) {
    const lv = r.level || "中";
    return `<div class="card ${lv === "高" ? "high" : lv === "中" ? "med" : "low"}">
      <div><span class="t">${escapeHtml(r.clause_ref || r.issue || "风险")}</span><span class="lv ${lv}">${lv}风险</span></div>
      ${r.issue ? `<div class="d">${escapeHtml(r.issue)}</div>` : ""}
      ${r.legal_basis ? `<div class="basis">常法依据：${escapeHtml(r.legal_basis)}</div>` : ""}
      ${r.suggestion ? `<div class="d" style="color:#5B7B45">建议：${escapeHtml(r.suggestion)}</div>` : ""}
    </div>`;
  }
  function ruleCard(r) {
    const st = r.status;
    if (st !== "违反" && st !== "需确认") return "";
    return `<div class="card ${st === "违反" ? "high" : "med"}">
      <div><span class="t">${escapeHtml(r.name)}</span><span class="lv ${st}">${st}</span></div>
      ${r.reason ? `<div class="d">${escapeHtml(r.reason)}</div>` : ""}
      ${r.condition ? `<div class="basis">内规依据：${escapeHtml(r.condition)}</div>` : ""}
      ${r.remediation ? `<div class="d" style="color:#5B7B45">整改：${escapeHtml(r.remediation)}</div>` : ""}
    </div>`;
  }
  function escapeHtml(s) { return String(s || "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }

  async function doReview() {
    setStatus("读取文档…");
    $("results").innerHTML = "";
    $("copy-keyinfo-btn").disabled = true;
    try {
      const text = await getDocText();
      if (!text.trim()) { setStatus("未读到合同文本（请选中文本或在 Word 中打开文档）。"); return; }
      const sensitivity = $("sens").value;
      const depth = $("depth").value;
      setStatus("上传合同…");
      const c = await api("/contracts", { method: "POST", body: JSON.stringify({ text, sensitivity }) });
      setStatus("双层审查中（内规→常法）…");
      const rv = await api(`/review/${c.id}`, { method: "POST", body: JSON.stringify({ depth }) });

      const g = rv.gate ? rv.gate.status : "—";
      let html = `<div class="gate ${g}">内规门槛：${g}${rv.matched_category ? " · " + escapeHtml(rv.matched_category) : ""}</div>`;
      const internal = (rv.internal || []).map(ruleCard).join("");
      const legal = (rv.legal && rv.legal.risks || []).map(riskCard).join("");
      if (internal) html += `<div class="sec-title">内规问题（${(rv.internal || []).filter(r => r.status === "违反" || r.status === "需确认").length}）</div>` + internal;
      if (legal) html += `<div class="sec-title">常法风险（${(rv.legal.risks || []).length}）</div>` + legal;
      if (!internal && !legal) html += `<div class="empty">未发现需修改的问题点 ✓</div>`;
      $("results").innerHTML = html;
      lastContractId = c.id;
      $("copy-keyinfo-btn").disabled = false;
      setStatus(`完成 · 整体风险 ${rv.legal ? rv.legal.overall_risk : "—"}`);
    } catch (e) {
      setStatus("审查失败：" + (e.message || e));
    }
  }

  // 复制审批要点：显式触发关键信息提炼（POST compute：有缓存直接拿、无缓存现算）→ 填报文本进剪贴板（贴 OA/友空间审批单）
  async function copyKeyInfo() {
    if (!lastContractId) { setStatus("请先「审查当前文档」（生成合同记录）。"); return; }
    try {
      setStatus("提炼关键信息…");
      const d = await api(`/contracts/${lastContractId}/key-info/compute`, { method: "POST", body: JSON.stringify({ refresh: false }) });
      const text = d.approval_text ||
        (d.fields || []).map((f) => `【${f.label}】${(f.value || "").trim() || "（未填写）"}`).join("\n") +
        (d.summary ? `\n\n【审批摘要】${d.summary}` : "");
      await navigator.clipboard.writeText(text);
      setStatus("审批要点已复制，可直接粘贴到审批单。");
    } catch (e) {
      setStatus("复制审批要点失败：" + (e.message || e));
    }
  }

  async function insertClause() {
    try {
      setStatus("拉取标准条款…");
      // 以当前文档问题点推荐；无问题点则拉通用高频条款
      const rec = await api("/clauses/recommend", { method: "POST", body: JSON.stringify({ issues: ["违约金", "争议解决条款有利性"] }) });
      const items = rec.items || [];
      if (!items.length) { setStatus("条款库暂无匹配条款（请先在规则后台维护条款库）。"); return; }
      const pick = items[0];
      const text = `\n${pick.title}\n${pick.body}\n`;
      if (typeof Office !== "undefined" && Office.context && Office.context.document) {
        Office.context.document.setSelectedDataAsync(text, { coercionType: Office.CoercionType.Text }, (r) => {
          setStatus(r.status === Office.AsyncResultStatus.Succeeded ? `已插入条款「${pick.title}」` : "插入失败");
        });
      } else {
        setStatus("（浏览器调试）条款：" + pick.title + " —— " + pick.body.slice(0, 40) + "…");
      }
    } catch (e) {
      setStatus("插入失败：" + (e.message || e));
    }
  }

  async function doLogin() {
    apiBase = $("api-base").value.trim().replace(/\/$/, "");
    $("login-err").textContent = "";
    try {
      const r = await fetch(apiBase + "/auth/login", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username: $("u").value.trim(), password: $("p").value }),
      });
      if (!r.ok) throw new Error("登录失败 HTTP " + r.status);
      const j = await r.json();
      token = j.access_token;
      hide("login-view"); show("main-view");
      setStatus("已连接 · " + apiBase);
    } catch (e) {
      $("login-err").textContent = "连接失败：" + (e.message || e);
    }
  }

  if (typeof Office !== "undefined" && Office.onReady) {
    Office.onReady(() => { /* Office 就绪 */ });
  }
  $("login-btn").onclick = doLogin;
  $("review-btn").onclick = doReview;
  $("insert-clause-btn").onclick = insertClause;
  $("copy-keyinfo-btn").onclick = copyKeyInfo;
})();
