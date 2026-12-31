"use strict";

const CSRF_HEADERS = { "X-Requested-With": "SmartInvoiceAuditor" };

const ui = {
  tone: localStorage.getItem("invoice_topbar_tone") || "blue",
  tab: "hub",
  filter: "ALL",
  query: "",
  ledgerQuery: "",
  selectedIdx: null,
  editMode: false,
  showUpload: false,
  mobileInspOpen: false,
  sidebarCollapsed: false,
  printPage: 0,
  state: null,
  ledgerData: null,
  visibleList: [],
  confirmAction: null,
};

function esc(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function fmtMoney(val) {
  if (val === null || val === undefined || val === "") return "—";
  const num = Number(val);
  if (Number.isNaN(num)) return esc(val);
  return "¥" + num.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function toast(msg, isError = false) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.toggle("is-error", isError);
  el.classList.remove("hidden");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.add("hidden"), isError ? 3600 : 2400);
}

async function api(url, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (options.method && options.method !== "GET") {
    Object.assign(headers, CSRF_HEADERS);
  }
  const res = await fetch(url, { credentials: "same-origin", ...options, headers });
  if (!res.ok) {
    let detail = `请求失败 (${res.status})`;
    try {
      const data = await res.json();
      if (data && data.detail) detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    } catch (_) {}
    throw new Error(detail);
  }
  return res.json();
}

function triggerDownload(url) {
  const a = document.createElement("a");
  a.href = url;
  a.rel = "noopener";
  document.body.appendChild(a);
  a.click();
  a.remove();
}

function openConfirm(title, message, onOk) {
  document.getElementById("confirm-title").textContent = title;
  document.getElementById("confirm-msg").textContent = message;
  ui.confirmAction = onOk;
  document.getElementById("confirm-modal").classList.remove("hidden");
}

function closeConfirm() {
  ui.confirmAction = null;
  document.getElementById("confirm-modal").classList.add("hidden");
}

async function refreshState() {
  ui.state = await api("/api/state");
  ui.printPage = Math.min(ui.printPage, Math.max(0, (ui.state.a4.pages || 1) - 1));
  renderAll();
  if (ui.tab === "ledger") {
    await refreshLedger();
  }
}

async function refreshLedger() {
  const q = encodeURIComponent(ui.ledgerQuery || "");
  ui.ledgerData = await api(`/api/ledger?keyword=${q}`);
  renderLedger();
}

async function uploadFiles(fileList) {
  const files = Array.from(fileList || []);
  if (!files.length) return;
  const form = new FormData();
  for (const f of files) form.append("files", f);
  const prog = document.getElementById("upload-progress");
  prog.classList.remove("hidden");
  prog.textContent = `正在识别并审核 ${files.length} 份发票，请稍候…`;
  try {
    ui.state = await api("/api/batch/upload", { method: "POST", body: form });
    ui.showUpload = false;
    ui.tab = "audit";
    ui.filter = "ALL";
    ui.editMode = false;
    renderAll();
    toast(`已成功导入并审核 ${files.length} 份发票`);
  } catch (err) {
    toast(err.message, true);
  } finally {
    prog.classList.add("hidden");
    document.getElementById("file-input").value = "";
  }
}

function renderTopbarAndSidebar(s) {
  const root = document.getElementById("erp-root");
  root.dataset.tone = ui.tone;
  document.getElementById("btn-toggle-tone").textContent =
    ui.tone === "blue" ? "顶栏：财务蓝 ⇄ 炭黑" : "顶栏：极简炭黑 ⇄ 财务蓝";

  const badge = document.getElementById("mode-badge");
  badge.textContent = s.public_mode ? "公开演示" : s.demo ? "演示沙箱" : "本机正式版";
  document.getElementById("top-entity").textContent = `主体：${s.rules.buyer_name}`;

  document.getElementById("btn-load-demo").classList.toggle("hidden", s.public_mode || s.demo);
  document.getElementById("btn-leave-demo").classList.toggle("hidden", !s.capabilities.can_leave_demo);
  document.getElementById("btn-reset-demo").classList.toggle("hidden", !s.demo);

  document.getElementById("side-upload-entry").classList.toggle("hidden", !s.capabilities.can_upload);
  document.getElementById("side-cnt-all").textContent = s.summary.total_count;
  document.getElementById("side-cnt-rej").textContent = s.summary.reject_count;
  document.getElementById("side-cnt-warn").textContent = s.summary.warn_count;
  document.getElementById("side-cnt-ledger").textContent = s.ledger_count;

  document.querySelectorAll("[data-side]").forEach((btn) => {
    const key = btn.dataset.side;
    btn.classList.toggle("active", (key === "hub" || key === "ledger" || key === "rules") && ui.tab === key);
  });
  document.querySelectorAll("[data-jump]").forEach((btn) => {
    if (!btn.classList.contains("side-sub")) return;
    const val = btn.dataset.jump;
    const match =
      (ui.tab === "audit" && val === "upload" && ui.showUpload) ||
      (ui.tab === "audit" && !ui.showUpload && (val === `audit:${ui.filter}` || (ui.filter === "PASS" && val === "audit:ALL"))) ||
      (ui.tab === "print" && val === `print:${s.layout_mode}`);
    btn.classList.toggle("active", match);
  });

  const footer = document.getElementById("sidebar-footer");
  if (s.public_mode) {
    footer.innerHTML = "<strong>公开演示 · 临时沙箱</strong>仅内置虚构样例，独立临时 SQLite，不支持上传真实发票。";
  } else if (s.demo) {
    footer.innerHTML = "<strong>演示沙箱模式</strong>当前操作写入独立临时库，正式 SQLite 台账不受影响。";
  } else if (s.capabilities.allow_vision) {
    footer.innerHTML = "<strong>本机模式 · 视觉接口已开启</strong>图片与扫描件将发往已配置模型服务商。";
  } else if (s.capabilities.ocr_available) {
    footer.innerHTML = "<strong>本机离线模式 · OCR 就绪</strong>扫描件在本机 RapidOCR 识别，数据不离机。";
  } else {
    footer.innerHTML = "<strong>本机离线模式 · 原生解析</strong>支持 XML/OFD/文本 PDF，扫描件可人工补录。";
  }
}

function renderHub(s) {
  const sum = s.summary;
  document.getElementById("hub-batch-id").textContent = s.demo ? "演示批次" : `批次 ${s.batch}`;
  document.getElementById("hub-c-all").textContent = `(${sum.total_count})`;
  document.getElementById("hub-c-rej").textContent = `(${sum.reject_count})`;
  document.getElementById("hub-c-warn").textContent = `(${sum.warn_count})`;
  document.getElementById("hub-c-pass").textContent = `(${sum.pass_count})`;
  document.getElementById("hub-c-ledger").textContent = `(${s.ledger_count})`;
  document.getElementById("hub-c-commit").textContent = s.locked ? "(已入库)" : `(${sum.pass_count} 张待入库)`;
  document.getElementById("hub-c-cap").textContent = `(${s.rules.max_days}天 / ${fmtMoney(s.rules.max_total)})`;
  document.getElementById("hub-c-words").textContent = `(${s.rules.keywords.length} 项)`;

  document.getElementById("hub-upload-link").classList.toggle("hidden", !s.capabilities.can_upload);
  document.getElementById("hub-demo-link").classList.toggle("hidden", s.public_mode || s.demo);

  document.getElementById("hub-kpi-grid").innerHTML = `
    <button type="button" data-hub-filter="PASS" class="hub-kpi-cell">
      <div class="hub-kpi-top">
        <span>审核通过（可报销金额）</span>
        <span class="mono">${sum.pass_count} 张</span>
      </div>
      <div class="hub-kpi-val mono">${fmtMoney(sum.pass_amount)}</div>
      <div class="hub-kpi-sub">已通过抬头、勾稽与查重校验</div>
    </button>
    <button type="button" data-hub-filter="REJECT" class="hub-kpi-cell">
      <div class="hub-kpi-top">
        <span>规则驳回</span>
        <span class="txt-reject">查看清单 →</span>
      </div>
      <div class="hub-kpi-val mono txt-reject">${sum.reject_count} <small>张</small></div>
      <div class="hub-kpi-sub mono">涉及金额 ${fmtMoney(sum.reject_amount)}</div>
    </button>
    <button type="button" data-hub-filter="WARN" class="hub-kpi-cell">
      <div class="hub-kpi-top">
        <span>需人工复核</span>
        <span class="txt-warn">查看清单 →</span>
      </div>
      <div class="hub-kpi-val mono txt-warn">${sum.warn_count} <small>张</small></div>
      <div class="hub-kpi-sub mono">涉及金额 ${fmtMoney(sum.warn_amount)}</div>
    </button>
    <button type="button" data-hub-filter="ALL" class="hub-kpi-cell">
      <div class="hub-kpi-top">
        <span>批次原始票面总额</span>
        <span class="mono">${sum.total_count} 份</span>
      </div>
      <div class="hub-kpi-val mono">${fmtMoney(sum.total_amount)}</div>
      <div class="hub-kpi-sub">${sum.missing_amount_count ? `${sum.missing_amount_count} 张缺少合计` : "含重复项，不作报销依据"}</div>
    </button>
  `;

  document.querySelectorAll("[data-hub-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      ui.tab = "audit";
      ui.filter = btn.dataset.hubFilter;
      ui.showUpload = false;
      renderAll();
    });
  });

  // 右侧快捷导入或演示说明
  const drop = document.getElementById("hub-dropzone");
  const notice = document.getElementById("hub-demo-notice");
  if (s.capabilities.can_upload) {
    drop.classList.remove("hidden");
    notice.classList.add("hidden");
  } else {
    drop.classList.add("hidden");
    notice.classList.remove("hidden");
    notice.textContent = s.public_mode
      ? "当前为公开演示模式：仅展示 9 张虚构发票，每个浏览器会话拥有独立临时 SQLite 库，请勿输入真实财务数据。"
      : s.locked
      ? `批次 ${s.batch} 已写入历史库并锁定快照。如需处理下一批发票，请在「批量智能审核」点击新建批次。`
      : "当前处于演示沙箱批次。点击顶栏「返回本地台账」即可切回本机正式模式批量导入真实发票。";
  }

  // 右侧生效口径表
  const kwPreview = s.rules.keywords.length
    ? `${s.rules.keywords.length} 项（${s.rules.keywords.slice(0, 3).join("、")}${s.rules.keywords.length > 3 ? "…" : ""}）`
    : "未启用";
  const kvRows = [
    ["企业标准抬头", s.rules.buyer_name, false],
    ["纳税人识别号", s.rules.buyer_tax_id, true],
    ["超期天数上限", `${s.rules.max_days} 天`, true],
    ["单笔金额上限", fmtMoney(s.rules.max_total), true],
    ["敏感消费词库", kwPreview, false],
    ["默认 A4 拼版", `${s.layout_mode} 合 1`, false],
  ];
  document.getElementById("hub-rule-kv").innerHTML = kvRows
    .map(
      ([k, v, isMono]) => `
      <div class="kv-row">
        <span class="kv-k">${esc(k)}</span>
        <span class="kv-v ${isMono ? "mono" : ""}" title="${esc(v)}">${esc(v)}</span>
      </div>`
    )
    .join("");

  // 最近入库台账
  const recentBox = document.getElementById("hub-recent-ledger");
  if (!s.recent_ledger.length) {
    recentBox.innerHTML = `<div class="kv-row"><span class="kv-k">历史台账暂无记录，审核通过并写入后在此展示。</span></div>`;
  } else {
    recentBox.innerHTML = s.recent_ledger
      .map(
        (row) => `
        <div class="kv-row">
          <div style="min-width:0;flex:1">
            <div class="cell-primary" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(row.seller_name)}</div>
            <div class="mono cell-sub">${esc(row.invoice_number)} · ${esc(row.invoice_date)}</div>
          </div>
          <span class="mono cell-total">${fmtMoney(row.total_amount)}</span>
        </div>`
      )
      .join("");
  }

  document.getElementById("hub-engine-box").innerHTML = `
    <strong>离线解析与精确勾稽</strong>
    XML、OFD 与文本 PDF 直接提取原生字段；所有金额按 Decimal 计算（价税容差 ±¥0.02），SQLite 唯一键防止重复报销。
  `;

  // 底部异常速览表
  const anoms = s.records.filter((r) => r.status !== "PASS");
  const wrap = document.getElementById("hub-anom-wrap");
  if (!s.records.length) {
    document.getElementById("hub-anom-title").textContent = "开始审核批次";
    document.getElementById("hub-anom-sub").textContent = "当前批次尚未导入发票";
    wrap.innerHTML = `
      <div class="empty-box" style="border:0;max-width:none;padding:34px 20px">
        <strong>拖入电子发票即可自动识别与查重</strong>
        支持 PDF、XML、OFD、PNG、JPG、WebP。也可以点击右上角「加载演示数据」先体验 9 张内置样例。
      </div>`;
  } else {
    document.getElementById("hub-anom-title").textContent = "当前批次异常待处理速览";
    document.getElementById("hub-anom-sub").textContent = `共 ${anoms.length} 张需关注（驳回 ${sum.reject_count} · 需复核 ${sum.warn_count}）`;
    if (!anoms.length) {
      wrap.innerHTML = `<div class="empty-box" style="border:0;max-width:none;padding:28px 20px"><strong>当前批次无异常票据</strong>全部 ${sum.total_count} 份发票均已通过审核，可直接导出台账或写入历史库。</div>`;
    } else {
      wrap.innerHTML = `
        <table class="erp-table">
          <thead>
            <tr>
              <th class="col-idx">序</th>
              <th class="col-status">状态</th>
              <th style="width:185px">文件</th>
              <th class="col-seller">销方 / 发票号码</th>
              <th class="col-total text-right">价税合计</th>
              <th>异常原因（点击直达核对）</th>
            </tr>
          </thead>
          <tbody>
            ${anoms
              .map(
                (r) => `
              <tr class="inv-row" data-hub-open="${r.index}">
                <td class="mono cell-sub nowrap">${String(r.display_index).padStart(2, "0")}</td>
                <td class="nowrap"><span class="st-flag st-${r.status}"><span class="st-sq"></span>${esc(r.status_label)}</span></td>
                <td class="nowrap cell-primary">${esc(r.file_name)}</td>
                <td class="nowrap">
                  <div class="cell-primary">${esc(r.seller_name || "—")}</div>
                  <div class="mono cell-sub">${esc(r.invoice_number || "待补票号")}</div>
                </td>
                <td class="text-right mono cell-total nowrap">${fmtMoney(r.total_amount)}</td>
                <td class="reason-cell ${r.status === "REJECT" ? "txt-reject" : ""}">${esc(r.reasons.join(" · ") || "—")}</td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>`;
      wrap.querySelectorAll("[data-hub-open]").forEach((tr) => {
        tr.addEventListener("click", () => {
          ui.tab = "audit";
          ui.filter = "ALL";
          ui.showUpload = false;
          ui.editMode = false;
          ui.selectedIdx = Number(tr.dataset.hubOpen);
          ui.mobileInspOpen = window.innerWidth < 1280;
          renderAll();
        });
      });
    }
  }
}

function renderAudit(s) {
  const sum = s.summary;
  const hasRecords = s.records.length > 0;

  document.getElementById("btn-toggle-upload").classList.toggle("hidden", !s.capabilities.can_upload);
  const newBtn = document.getElementById("btn-new-batch");
  newBtn.classList.toggle("hidden", s.public_mode || (!hasRecords && !s.demo));
  newBtn.textContent = s.demo ? "退出演示" : "新建批次";

  document.getElementById("btn-export-excel").disabled = !hasRecords;
  const zipOnly = document.getElementById("zip-scope").value === "1";
  document.getElementById("btn-dl-zip").disabled = !hasRecords || (zipOnly && sum.pass_count === 0);
  document.getElementById("btn-goto-print").disabled = s.a4.slots === 0;

  const commitBtn = document.getElementById("btn-commit");
  commitBtn.disabled = s.locked || sum.pass_count === 0;
  commitBtn.textContent = s.locked ? "已写入历史库" : `写入历史库 (${sum.pass_count})`;

  const banner = document.getElementById("locked-banner");
  if (s.locked) {
    banner.classList.remove("hidden");
    banner.textContent = `批次 ${s.batch} 已写入历史查重库。下方保留入库时的审核快照，仍可导出 Excel、ZIP 与 A4 拼版。`;
  } else {
    banner.classList.add("hidden");
  }

  document.getElementById("upload-bar").classList.toggle("hidden", !(ui.showUpload && s.capabilities.can_upload));

  const counts = { ALL: sum.total_count, PASS: sum.pass_count, WARN: sum.warn_count, REJECT: sum.reject_count };
  document.querySelectorAll("[data-cnt]").forEach((el) => {
    el.textContent = counts[el.dataset.cnt];
  });
  document.querySelectorAll("#filter-tabs .flt-tab").forEach((b) => {
    b.classList.toggle("active", b.dataset.filter === ui.filter);
  });

  document.getElementById("inline-kpi").innerHTML = `
    <span>通过可报销 <strong class="mono">${fmtMoney(sum.pass_amount)}</strong> (${sum.pass_count} 张)</span>
    <span style="color:#d1d5db">|</span>
    <span>批次原始总额 <strong class="mono">${fmtMoney(sum.total_amount)}</strong>（含重复）</span>
  `;

  const q = ui.query.trim().toLowerCase();
  const filtered = s.records.filter((r) => {
    if (ui.filter !== "ALL" && r.status !== ui.filter) return false;
    if (
      q &&
      !(
        r.seller_name.toLowerCase().includes(q) ||
        r.invoice_number.toLowerCase().includes(q) ||
        r.file_name.toLowerCase().includes(q) ||
        r.item_summary.toLowerCase().includes(q)
      )
    ) {
      return false;
    }
    return true;
  });
  ui.visibleList = filtered;

  if (filtered.length && !filtered.some((r) => r.index === ui.selectedIdx)) {
    ui.selectedIdx = filtered[0].index;
    ui.editMode = false;
  } else if (!filtered.length) {
    ui.selectedIdx = null;
    ui.editMode = false;
  }

  const tbody = document.getElementById("invoice-tbody");
  if (!hasRecords) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty-td">当前批次为空。点击上方「+ 导入发票」上传数电发票，或点顶栏「加载演示数据」体验 9 张内置样例。</td></tr>`;
  } else if (!filtered.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty-td">当前筛选或检索条件下没有匹配的发票。</td></tr>`;
  } else {
    const groups = [];
    for (const r of filtered) {
      const day = r.invoice_date || "待补开票日";
      if (!groups.length || groups[groups.length - 1].day !== day) {
        groups.push({ day, items: [r] });
      } else {
        groups[groups.length - 1].items.push(r);
      }
    }
    let html = "";
    for (const g of groups) {
      let daySum = 0;
      let missing = 0;
      for (const x of g.items) {
        if (x.total_amount === null) missing++;
        else daySum += Number(x.total_amount);
      }
      const missNote = missing ? ` · ${missing} 张缺少合计` : "";
      const daySumText = missing === g.items.length ? "—" : fmtMoney(daySum);
      html += `
        <tr class="day-row">
          <td colspan="7">
            <div class="day-flex">
              <div class="day-left">
                <strong class="mono">${esc(g.day)}</strong>
                <span>${g.items.length} 张${esc(missNote)}</span>
              </div>
              <div>日小计 <strong class="mono">${esc(daySumText)}</strong></div>
            </div>
          </td>
        </tr>`;
      for (const r of g.items) {
        const isSel = ui.selectedIdx === r.index;
        const reasonText = r.reasons.join(" · ") || "—";
        const subInfo = [r.parse_method, r.item_summary].filter(Boolean).join(" · ");
        html += `
          <tr class="inv-row ${isSel ? "selected" : ""}" data-row-idx="${r.index}">
            <td class="mono cell-sub nowrap">${String(r.display_index).padStart(2, "0")}</td>
            <td class="nowrap">
              <div class="file-cell">
                <span class="fmt-box mono">${esc(r.file_type)}</span>
                <div class="file-meta">
                  <div class="file-name" title="${esc(r.file_name)}">${esc(r.file_name)}</div>
                  <div class="file-sub" title="${esc(subInfo)}">${esc(subInfo)}</div>
                </div>
              </div>
            </td>
            <td class="nowrap"><span class="st-flag st-${r.status}"><span class="st-sq"></span>${esc(r.status_label)}</span></td>
            <td class="nowrap">
              <div class="cell-primary">${esc(r.seller_name || "—")}</div>
              <div class="mono cell-sub">${esc(r.invoice_number || "待补票号")}</div>
            </td>
            <td class="text-right nowrap">
              <div class="mono">${fmtMoney(r.amount_excl_tax)}</div>
              <div class="mono cell-sub">税 ${fmtMoney(r.tax_amount)}</div>
            </td>
            <td class="text-right mono cell-total nowrap">${fmtMoney(r.total_amount)}</td>
            <td class="reason-cell ${r.status === "REJECT" ? "txt-reject" : ""}">${esc(reasonText)}</td>
          </tr>`;
      }
    }
    tbody.innerHTML = html;
    tbody.querySelectorAll("tr.inv-row").forEach((tr) => {
      tr.addEventListener("click", () => {
        const nextIdx = Number(tr.dataset.rowIdx);
        if (ui.selectedIdx !== nextIdx) ui.editMode = false;
        ui.selectedIdx = nextIdx;
        ui.mobileInspOpen = window.innerWidth < 1280;
        renderAudit(ui.state);
      });
    });
  }

  document.getElementById("audit-foot-right").textContent =
    `显示 ${filtered.length} / ${s.records.length} 条 · 口径 ${s.rules.max_days} 天 / ${fmtMoney(s.rules.max_total)}`;

  renderInspector(s, filtered);
}

function digitalTicketHtml(r, rules) {
  const buyerBad = r.buyer_name !== rules.buyer_name;
  const taxBad = r.buyer_tax_id !== rules.buyer_tax_id;
  return `
    <div class="digital-ticket">
      <div class="dt-head">
        <span class="dt-title">数电发票结构化票面（${esc(r.file_type)}）</span>
        <span class="mono muted">${esc(r.invoice_date || "待补日期")}</span>
      </div>
      <div class="dt-grid">
        <div class="dt-row"><span class="muted">发票号码</span><span class="mono">${esc(r.invoice_number || "缺失")}</span></div>
        <div class="dt-row ${buyerBad ? "bad" : ""}"><span class="muted">购方名称</span><span>${esc(r.buyer_name || "缺失")}</span></div>
        <div class="dt-row ${taxBad ? "bad" : ""}"><span class="muted">购方税号</span><span class="mono">${esc(r.buyer_tax_id || "缺失")}</span></div>
        <div class="dt-row"><span class="muted">销方名称</span><span>${esc(r.seller_name || "缺失")}</span></div>
        <div class="dt-row"><span class="muted">销方税号</span><span class="mono">${esc(r.seller_tax_id || "缺失")}</span></div>
        <div class="dt-row"><span class="muted">商品摘要</span><span>${esc(r.item_summary || "缺失")}</span></div>
      </div>
      <div class="dt-foot">
        <span>不含税 ${fmtMoney(r.amount_excl_tax)} · 税额 ${fmtMoney(r.tax_amount)}</span>
        <span class="mono">价税合计 ${fmtMoney(r.total_amount)}</span>
      </div>
    </div>`;
}

function renderInspector(s, visibleList) {
  const panel = document.getElementById("inspector-panel");
  const bd = document.getElementById("insp-backdrop");
  const showMob = ui.mobileInspOpen && window.innerWidth < 1280;
  panel.classList.toggle("mobile-open", showMob);
  bd.classList.toggle("hidden", !showMob);

  const editToggle = document.getElementById("insp-edit-toggle");
  const body = document.getElementById("insp-body");
  const item = visibleList.find((r) => r.index === ui.selectedIdx) || null;

  if (!item) {
    document.getElementById("insp-title").textContent = "原件对照核对";
    document.getElementById("insp-sub").textContent = "暂无选中发票";
    document.getElementById("insp-prev").disabled = true;
    document.getElementById("insp-next").disabled = true;
    editToggle.classList.add("hidden");
    body.innerHTML = `<div class="empty-box" style="border:0;padding:42px 12px"><strong>点击左侧任意发票行查看原件</strong>这里会常驻展示 PDF/图片票面、差异字段比对及本地人工校对表单，切换行时左侧表格不会挤压抖动。</div>`;
    return;
  }

  document.getElementById("insp-title").textContent = `#${String(item.display_index).padStart(2, "0")}  ${item.file_name}`;
  document.getElementById("insp-sub").textContent = item.invoice_number || "待补票号";

  editToggle.classList.toggle("hidden", !s.capabilities.can_edit);
  editToggle.textContent = ui.editMode ? "退出编辑" : "编辑字段";
  editToggle.classList.toggle("active-opt", ui.editMode);

  const pos = visibleList.findIndex((x) => x.index === item.index);
  document.getElementById("insp-prev").disabled = pos <= 0;
  document.getElementById("insp-next").disabled = pos < 0 || pos >= visibleList.length - 1;

  const previewUrl = `/api/batch/preview/${item.index}?b=${encodeURIComponent(s.batch)}&r=${s.revision}`;
  const previewBlock = item.viewable
    ? `<div class="preview-frame">
         <img id="insp-preview-img" src="${previewUrl}" alt="发票原件预览" />
         <div class="preview-caption">
           <span>原件预览（${esc(item.file_type)} · ${esc(item.parse_method)}）</span>
           <button type="button" id="btn-zoom-img" class="link-btn">点击放大查看</button>
         </div>
       </div>`
    : `<div class="preview-frame">${digitalTicketHtml(item, s.rules)}</div>`;

  const reasonsBlock = item.reasons.length
    ? `<div class="reason-list">${item.reasons
        .map(
          (msg) =>
            `<div class="reason-item ${item.status === "REJECT" ? "is-reject" : "is-warn"}"><strong>${esc(item.status_label)}</strong> · ${esc(msg)}</div>`
        )
        .join("")}</div>`
    : `<div class="reason-list"><div class="reason-item">全部确定性规则与查重校验均已通过。</div></div>`;

  let detailBlock = "";
  if (ui.editMode && s.capabilities.can_edit) {
    detailBlock = `
      <form id="insp-edit-form" class="edit-form">
        <div class="edit-grid">
          <div class="field-group span-2">
            <label>发票号码（8 位或 20 位文本）</label>
            <input name="invoice_number" class="ctrl-input-full mono" value="${esc(item.invoice_number)}" />
          </div>
          <div class="field-group">
            <label>开票日期（YYYY-MM-DD）</label>
            <input name="invoice_date" class="ctrl-input-full mono" value="${esc(item.invoice_date)}" placeholder="2026-12-31" />
          </div>
          <div class="field-group">
            <label>价税合计</label>
            <input name="total_amount" class="ctrl-input-full mono" value="${esc(item.total_amount ?? "")}" />
          </div>
          <div class="field-group">
            <label>不含税金额</label>
            <input name="amount_excl_tax" class="ctrl-input-full mono" value="${esc(item.amount_excl_tax ?? "")}" />
          </div>
          <div class="field-group">
            <label>税额</label>
            <input name="tax_amount" class="ctrl-input-full mono" value="${esc(item.tax_amount ?? "")}" />
          </div>
          <div class="field-group span-2">
            <label>购方名称</label>
            <input name="buyer_name" class="ctrl-input-full" value="${esc(item.buyer_name)}" />
          </div>
          <div class="field-group span-2">
            <label>购方税号</label>
            <input name="buyer_tax_id" class="ctrl-input-full mono" value="${esc(item.buyer_tax_id)}" />
          </div>
          <div class="field-group span-2">
            <label>销方名称</label>
            <input name="seller_name" class="ctrl-input-full" value="${esc(item.seller_name)}" />
          </div>
          <div class="field-group span-2">
            <label>销方税号</label>
            <input name="seller_tax_id" class="ctrl-input-full mono" value="${esc(item.seller_tax_id)}" />
          </div>
          <div class="field-group span-2">
            <label>商品摘要</label>
            <input name="item_summary" class="ctrl-input-full" value="${esc(item.item_summary)}" />
          </div>
        </div>
        ${
          item.needs_confirmation
            ? `<label class="inline-check"><input type="checkbox" name="confirmed" /><span>我已对照上方原件核对 OCR / 视觉识别 / 多页结果无误</span></label>`
            : ""
        }
        <div class="insp-actions">
          <button type="button" id="insp-cancel-edit" class="btn-flat">取消</button>
          <button type="submit" class="btn-solid">保存修改并重新审核</button>
        </div>
      </form>`;
  } else {
    const kv = [
      ["开票日期", item.invoice_date || "缺失", true, !item.invoice_date],
      ["购方名称", item.buyer_name || "缺失", false, item.buyer_name !== s.rules.buyer_name],
      ["购方税号", item.buyer_tax_id || "缺失", true, item.buyer_tax_id !== s.rules.buyer_tax_id],
      ["销方名称", item.seller_name || "缺失", false, !item.seller_name],
      ["销方税号", item.seller_tax_id || "缺失", true, !item.seller_tax_id],
      ["商品摘要", item.item_summary || "缺失", false, !item.item_summary],
      ["不含税 / 税额", `${fmtMoney(item.amount_excl_tax)} / ${fmtMoney(item.tax_amount)}`, true, item.amount_excl_tax === null || item.tax_amount === null],
      ["价税合计", fmtMoney(item.total_amount), true, item.total_amount === null || Number(item.total_amount) > Number(s.rules.max_total)],
    ];
    const kvHtml = kv
      .map(
        ([k, v, isMono, isBad]) => `
        <div class="insp-kv-row">
          <span class="k">${esc(k)}</span>
          <span class="v ${isMono ? "mono" : ""} ${isBad ? "bad" : ""}">${esc(v)}</span>
        </div>`
      )
      .join("");

    const snippetHtml = item.raw_text_snippet
      ? `<details class="snippet-details"><summary>查看原始提取文本片段</summary><pre class="snippet-pre mono">${esc(item.raw_text_snippet)}</pre></details>`
      : "";

    detailBlock = `
      <div class="insp-kv">${kvHtml}</div>
      ${snippetHtml}
      <div class="insp-actions">
        <div class="toolbar-group">
          <button type="button" id="insp-copy-no" class="btn-flat">复制发票号</button>
          ${s.capabilities.can_remove ? `<button type="button" id="insp-remove-one" class="btn-flat">移出批次</button>` : ""}
        </div>
        ${
          item.needs_confirmation && s.capabilities.can_edit
            ? `<button type="button" id="insp-quick-confirm" class="btn-solid">已对照原件核对无误</button>`
            : `<span class="muted">来源：${esc(item.parse_method)}</span>`
        }
      </div>`;
  }

  body.innerHTML = previewBlock + reasonsBlock + detailBlock;

  const openLightbox = () => {
    document.getElementById("lightbox-title").textContent = `#${String(item.display_index).padStart(2, "0")} ${item.file_name}`;
    document.getElementById("lightbox-img").src = previewUrl;
    document.getElementById("lightbox").classList.remove("hidden");
  };
  const imgEl = document.getElementById("insp-preview-img");
  if (imgEl) {
    imgEl.addEventListener("click", openLightbox);
    imgEl.addEventListener("error", () => {
      imgEl.replaceWith(Object.assign(document.createElement("div"), { className: "notice-box", textContent: "原件图像预览不可用，请在本机核对源文件。" }));
    });
  }
  const zoomBtn = document.getElementById("btn-zoom-img");
  if (zoomBtn) zoomBtn.addEventListener("click", openLightbox);

  const copyBtn = document.getElementById("insp-copy-no");
  if (copyBtn) {
    copyBtn.addEventListener("click", () => {
      if (!item.invoice_number) return toast("该票据缺少发票号码", true);
      navigator.clipboard?.writeText(item.invoice_number).catch(() => {});
      toast(`已复制票号：${item.invoice_number}`);
    });
  }

  const removeBtn = document.getElementById("insp-remove-one");
  if (removeBtn) {
    removeBtn.addEventListener("click", () => {
      openConfirm("从当前批次移除", `确定将「${item.file_name}」移出当前批次吗？此操作不会删除磁盘上的原始文件。`, async () => {
        try {
          ui.state = await api(`/api/batch/records/${item.index}`, { method: "DELETE" });
          ui.editMode = false;
          renderAll();
          toast("已从当前批次移除该票据");
        } catch (err) {
          toast(err.message, true);
        }
      });
    });
  }

  const quickConfirm = document.getElementById("insp-quick-confirm");
  if (quickConfirm) {
    quickConfirm.addEventListener("click", async () => {
      try {
        ui.state = await api(`/api/batch/records/${item.index}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            invoice_number: item.invoice_number,
            invoice_date: item.invoice_date,
            buyer_name: item.buyer_name,
            buyer_tax_id: item.buyer_tax_id,
            seller_name: item.seller_name,
            seller_tax_id: item.seller_tax_id,
            item_summary: item.item_summary,
            amount_excl_tax: item.amount_excl_tax ?? "",
            tax_amount: item.tax_amount ?? "",
            total_amount: item.total_amount ?? "",
            confirmed: true,
          }),
        });
        renderAll();
        toast("已标记为对照原件核对无误");
      } catch (err) {
        toast(err.message, true);
      }
    });
  }

  const editForm = document.getElementById("insp-edit-form");
  if (editForm) {
    document.getElementById("insp-cancel-edit").addEventListener("click", () => {
      ui.editMode = false;
      renderAudit(ui.state);
    });
    editForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(editForm);
      const payload = {
        invoice_number: String(fd.get("invoice_number") || ""),
        invoice_date: String(fd.get("invoice_date") || ""),
        buyer_name: String(fd.get("buyer_name") || ""),
        buyer_tax_id: String(fd.get("buyer_tax_id") || ""),
        seller_name: String(fd.get("seller_name") || ""),
        seller_tax_id: String(fd.get("seller_tax_id") || ""),
        item_summary: String(fd.get("item_summary") || ""),
        amount_excl_tax: String(fd.get("amount_excl_tax") || ""),
        tax_amount: String(fd.get("tax_amount") || ""),
        total_amount: String(fd.get("total_amount") || ""),
        confirmed: fd.get("confirmed") === "on",
      };
      try {
        ui.state = await api(`/api/batch/records/${item.index}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        ui.editMode = false;
        renderAll();
        toast("字段修改已保存并完成重新审核");
      } catch (err) {
        toast(err.message, true);
      }
    });
  }
}

function renderPrint(s) {
  const a4 = s.a4;
  document.querySelectorAll(".a4-btn").forEach((b) => {
    b.classList.toggle("active-opt", Number(b.dataset.a4) === s.layout_mode);
  });
  document.getElementById("print-meta").textContent = `${s.layout_mode} 合 1 · ${a4.slots} 个原始页面 · 共 ${a4.pages} 页`;
  document.getElementById("btn-print-dl").disabled = a4.pages === 0;

  const skippedEl = document.getElementById("print-skipped");
  if (a4.skipped && a4.skipped.length) {
    skippedEl.classList.remove("hidden");
    skippedEl.textContent = "以下原件未能完整拼版：" + a4.skipped.join("、");
  } else {
    skippedEl.classList.add("hidden");
  }

  const sel = document.getElementById("print-page-select");
  const wrap = document.getElementById("print-sheet-wrap");
  if (!a4.pages) {
    sel.innerHTML = `<option value="0">无页面</option>`;
    sel.disabled = true;
    wrap.innerHTML = `<div class="empty-box"><strong>暂无可打印的发票</strong>上传 PDF、PNG 或 JPG 后，这里会直接展示实际拼版效果。</div>`;
    return;
  }

  if (ui.printPage >= a4.pages) ui.printPage = 0;
  sel.disabled = false;
  sel.innerHTML = Array.from({ length: a4.pages }, (_, i) =>
    `<option value="${i}" ${i === ui.printPage ? "selected" : ""}>第 ${i + 1} 页 / 共 ${a4.pages} 页</option>`
  ).join("");

  const imgUrl = `/api/a4/preview?mode=${s.layout_mode}&page=${ui.printPage}&b=${encodeURIComponent(s.batch)}&r=${s.revision}`;
  wrap.innerHTML = `<img src="${imgUrl}" alt="A4 拼版预览第 ${ui.printPage + 1} 页" />`;
}

function renderLedger() {
  const s = ui.state;
  const data = ui.ledgerData;
  if (!s || !data) return;

  const textSearch = document.getElementById("ledger-search");
  const demoSel = document.getElementById("ledger-demo-select");
  textSearch.classList.toggle("hidden", s.public_mode);
  demoSel.classList.toggle("hidden", !s.public_mode);
  document.getElementById("ledger-act-th").classList.toggle("hidden", !s.capabilities.can_delete_ledger);

  if (s.public_mode) {
    const opts = [{ invoice_number: "", label: "全部演示记录" }, ...data.choices];
    demoSel.innerHTML = opts
      .map((o) => `<option value="${esc(o.invoice_number)}" ${o.invoice_number === ui.ledgerQuery ? "selected" : ""}>${esc(o.label)}</option>`)
      .join("");
  }

  document.getElementById("btn-ledger-export").disabled = data.rows.length === 0;
  document.getElementById("ledger-stats").textContent = `共 ${data.rows.length} 条记录 · 合计 ${fmtMoney(data.total_amount)}`;

  const tbody = document.getElementById("ledger-tbody");
  const cols = s.capabilities.can_delete_ledger ? 8 : 7;
  if (!data.rows.length) {
    tbody.innerHTML = `<tr><td colspan="${cols}" class="empty-td">${ui.ledgerQuery ? "暂无匹配的历史记录。" : "历史查重台账为空，审核通过并写入后即可在此检索。"}</td></tr>`;
    return;
  }
  tbody.innerHTML = data.rows
    .map(
      (row) => `
      <tr class="inv-row">
        <td class="mono cell-primary nowrap">${esc(row.invoice_number)}</td>
        <td class="mono nowrap">${esc(row.invoice_date)}</td>
        <td class="nowrap">${esc(row.seller_name)}</td>
        <td class="text-right mono cell-total nowrap">${fmtMoney(row.total_amount)}</td>
        <td class="nowrap">${esc(row.file_name)}</td>
        <td class="mono cell-sub nowrap">${esc(row.batch)}</td>
        <td class="mono cell-sub nowrap">${esc(row.imported_at)}</td>
        ${
          s.capabilities.can_delete_ledger
            ? `<td class="col-act nowrap"><button type="button" class="btn-flat btn-xs" data-del-ledger="${esc(row.invoice_number)}" data-del-seller="${esc(row.seller_name)}">删除</button></td>`
            : ""
        }
      </tr>`
    )
    .join("");

  tbody.querySelectorAll("[data-del-ledger]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const no = btn.dataset.delLedger;
      const seller = btn.dataset.delSeller;
      openConfirm("永久删除历史查重记录", `确认永久删除票号「${no}」（${seller}）吗？删除后该票号将不再触发历史重复校验。`, async () => {
        try {
          ui.state = await api(`/api/ledger/${encodeURIComponent(no)}`, { method: "DELETE" });
          await refreshLedger();
          renderTopbarAndSidebar(ui.state);
          renderHub(ui.state);
          toast(`已删除历史记录 ${no}`);
        } catch (err) {
          toast(err.message, true);
        }
      });
    });
  });
}

function renderRules(s) {
  const locked = s.locked;
  const pub = s.public_mode;

  document.getElementById("rule-apply").disabled = locked;
  document.getElementById("rule-default").disabled = locked;
  document.getElementById("rule-status-hint").textContent = locked
    ? "当前批次已入库锁定，仅可切换 A4 拼版模式；新建批次或重置后可调整审核口径。"
    : "保存后实时重算当前批次全部发票";

  const buyerEl = document.getElementById("rule-buyer");
  const taxEl = document.getElementById("rule-taxid");
  const daysEl = document.getElementById("rule-days");
  const capEl = document.getElementById("rule-cap");
  const layoutEl = document.getElementById("rule-layout");

  buyerEl.value = s.rules.buyer_name;
  taxEl.value = s.rules.buyer_tax_id;
  buyerEl.disabled = pub || locked;
  taxEl.disabled = pub || locked;
  document.getElementById("rule-entity-hint").textContent = pub
    ? "公开演示模式固定使用仿真企业抬头与税号，不可修改"
    : "抬头与税号精确比对，含空格与全半角括号校验";

  daysEl.value = s.rules.max_days;
  daysEl.disabled = locked;
  capEl.value = s.rules.max_total;
  capEl.disabled = locked;
  document.getElementById("rule-threshold-hint").textContent = pub
    ? "演示模式支持调节超期天数（0-365）与单笔上限（100-5000 元）"
    : "金额精确到分，命中以下条件将标记为需人工复核";

  const textWrap = document.getElementById("rule-words-text-wrap");
  const checkWrap = document.getElementById("rule-words-checks-wrap");
  if (pub) {
    textWrap.classList.add("hidden");
    checkWrap.classList.remove("hidden");
    const activeSet = new Set(s.rules.keywords);
    document.getElementById("rule-words-checks").innerHTML = s.rules.sensitive_options
      .map(
        (w) => `
        <label class="inline-check">
          <input type="checkbox" name="pub_kw" value="${esc(w)}" ${activeSet.has(w) ? "checked" : ""} ${locked ? "disabled" : ""} />
          <span>${esc(w)}</span>
        </label>`
      )
      .join("");
  } else {
    textWrap.classList.remove("hidden");
    checkWrap.classList.add("hidden");
    const wordsEl = document.getElementById("rule-words");
    wordsEl.value = s.rules.keywords.join("，");
    wordsEl.disabled = locked;
  }

  layoutEl.value = String(s.layout_mode);

  const visionWrap = document.getElementById("rule-vision-wrap");
  const visionCb = document.getElementById("rule-vision");
  if (!pub && !s.demo && s.capabilities.vision_configured) {
    visionWrap.classList.remove("hidden");
    visionCb.checked = s.capabilities.allow_vision;
    visionCb.disabled = s.records.length > 0 || locked;
  } else {
    visionWrap.classList.add("hidden");
  }

  const pBox = document.getElementById("rule-privacy-box");
  if (pub) {
    pBox.textContent = "本次演示会话拥有独立的临时 SQLite 台账，不接收上传文件，也不调用任何外部模型接口。";
  } else if (s.capabilities.ocr_available) {
    pBox.textContent = "已启用本地 RapidOCR。图片与扫描件默认在本机 CPU 离线识别，XML、OFD 和文本 PDF 直接读取原生字段。";
  } else {
    pBox.textContent = "原生解析已启用。扫描件可对照原件人工补录；安装 requirements-local.txt 即可开启本地离线 OCR。";
  }
}

function renderAll() {
  const s = ui.state;
  if (!s) return;
  renderTopbarAndSidebar(s);
  ["hub", "audit", "print", "ledger", "rules"].forEach((k) => {
    document.getElementById(`view-${k}`).classList.toggle("hidden", ui.tab !== k);
  });
  renderHub(s);
  renderAudit(s);
  renderPrint(s);
  renderRules(s);
}

function closeMobileSidebar() {
  document.getElementById("erp-sidebar").classList.remove("mobile-open");
  document.getElementById("side-backdrop").classList.add("hidden");
}

function bindDropzone(el) {
  ["dragenter", "dragover"].forEach((ev) =>
    el.addEventListener(ev, (e) => {
      e.preventDefault();
      el.classList.add("dragover");
    })
  );
  ["dragleave", "drop"].forEach((ev) =>
    el.addEventListener(ev, (e) => {
      e.preventDefault();
      el.classList.remove("dragover");
    })
  );
  el.addEventListener("drop", (e) => {
    if (ui.state && ui.state.capabilities.can_upload && e.dataTransfer?.files?.length) {
      uploadFiles(e.dataTransfer.files);
    }
  });
}

async function doCommitBatch() {
  try {
    ui.state = await api("/api/batch/commit", { method: "POST" });
    renderAll();
    toast("已将审核通过的发票写入历史查重库");
  } catch (err) {
    toast(err.message, true);
  }
}

async function doLoadDemo(reset) {
  try {
    ui.state = await api("/api/demo/load", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reset }),
    });
    ui.editMode = false;
    ui.printPage = 0;
    ui.ledgerQuery = "";
    renderAll();
    if (ui.tab === "ledger") await refreshLedger();
    toast(reset ? "已重置演示批次与临时台账" : "已加载 9 张内置演示发票");
  } catch (err) {
    toast(err.message, true);
  }
}

async function doLeaveBatch() {
  try {
    const wasDemo = ui.state?.demo;
    ui.state = await api("/api/demo/leave", { method: "POST" });
    ui.editMode = false;
    ui.selectedIdx = null;
    ui.printPage = 0;
    renderAll();
    toast(wasDemo ? "已返回本地正式台账" : "已清空工作区并新建批次");
  } catch (err) {
    toast(err.message, true);
  }
}

function wireEvents() {
  document.getElementById("btn-toggle-sidebar").addEventListener("click", () => {
    const sb = document.getElementById("erp-sidebar");
    if (window.innerWidth < 1024) {
      const open = !sb.classList.contains("mobile-open");
      sb.classList.toggle("mobile-open", open);
      document.getElementById("side-backdrop").classList.toggle("hidden", !open);
    } else {
      ui.sidebarCollapsed = !ui.sidebarCollapsed;
      sb.classList.toggle("collapsed", ui.sidebarCollapsed);
    }
  });
  document.getElementById("side-backdrop").addEventListener("click", closeMobileSidebar);

  document.getElementById("btn-brand-home").addEventListener("click", () => {
    ui.tab = "hub";
    renderAll();
  });

  document.getElementById("btn-toggle-tone").addEventListener("click", () => {
    ui.tone = ui.tone === "blue" ? "mono" : "blue";
    localStorage.setItem("invoice_topbar_tone", ui.tone);
    renderTopbarAndSidebar(ui.state);
  });

  document.getElementById("btn-load-demo").addEventListener("click", () => doLoadDemo(false));
  document.getElementById("btn-leave-demo").addEventListener("click", doLeaveBatch);
  document.getElementById("btn-reset-demo").addEventListener("click", () => doLoadDemo(true));
  document.getElementById("btn-ledger-reset-demo").addEventListener("click", () => doLoadDemo(true));

  document.querySelectorAll("[data-side]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      ui.tab = btn.dataset.side;
      if (ui.tab === "audit") ui.showUpload = false;
      closeMobileSidebar();
      renderAll();
      if (ui.tab === "ledger") await refreshLedger();
    });
  });

  document.querySelectorAll("[data-jump]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const target = btn.dataset.jump;
      if (target.startsWith("audit:")) {
        ui.tab = "audit";
        ui.filter = target.split(":")[1];
        ui.showUpload = false;
      } else if (target === "upload") {
        ui.tab = "audit";
        ui.filter = "ALL";
        ui.showUpload = true;
      } else if (target.startsWith("print:")) {
        const mode = Number(target.split(":")[1]);
        ui.tab = "print";
        if (ui.state && ui.state.layout_mode !== mode) {
          try {
            ui.state = await api("/api/rules", {
              method: "PUT",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ layout_mode: mode }),
            });
            ui.printPage = 0;
          } catch (err) {
            toast(err.message, true);
          }
        }
      } else if (target === "ledger") {
        ui.tab = "ledger";
      } else if (target === "rules") {
        ui.tab = "rules";
      }
      closeMobileSidebar();
      renderAll();
      if (ui.tab === "ledger") await refreshLedger();
    });
  });

  document.querySelectorAll("[data-act]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const act = btn.dataset.act;
      if (act === "excel") triggerDownload("/api/export/excel");
      else if (act === "zip-pass") triggerDownload("/api/export/zip?only_pass=1");
      else if (act === "zip-all") triggerDownload("/api/export/zip?only_pass=0");
      else if (act === "ledger-excel") triggerDownload(`/api/export/history?keyword=${encodeURIComponent(ui.ledgerQuery || "")}`);
      else if (act === "commit") doCommitBatch();
      else if (act === "load-demo") doLoadDemo(false);
    });
  });

  // 文件上传触发
  const fileInput = document.getElementById("file-input");
  const openPicker = () => fileInput.click();
  document.getElementById("hub-pick-btn").addEventListener("click", openPicker);
  document.getElementById("btn-pick-files").addEventListener("click", openPicker);
  fileInput.addEventListener("change", () => uploadFiles(fileInput.files));
  bindDropzone(document.getElementById("hub-dropzone"));
  bindDropzone(document.getElementById("audit-dropzone"));

  // 审单页按钮
  document.getElementById("btn-toggle-upload").addEventListener("click", () => {
    ui.showUpload = !ui.showUpload;
    renderAudit(ui.state);
  });
  document.getElementById("btn-close-upload").addEventListener("click", () => {
    ui.showUpload = false;
    renderAudit(ui.state);
  });
  document.getElementById("btn-new-batch").addEventListener("click", doLeaveBatch);
  document.getElementById("btn-export-excel").addEventListener("click", () => triggerDownload("/api/export/excel"));
  document.getElementById("zip-scope").addEventListener("change", () => renderAudit(ui.state));
  document.getElementById("btn-dl-zip").addEventListener("click", () => {
    const only = document.getElementById("zip-scope").value;
    triggerDownload(`/api/export/zip?only_pass=${only}`);
  });
  document.getElementById("btn-goto-print").addEventListener("click", () => {
    ui.tab = "print";
    renderAll();
  });
  document.getElementById("btn-commit").addEventListener("click", doCommitBatch);

  document.querySelectorAll("#filter-tabs .flt-tab").forEach((b) => {
    b.addEventListener("click", () => {
      ui.filter = b.dataset.filter;
      renderAudit(ui.state);
    });
  });
  document.getElementById("search-input").addEventListener("input", (e) => {
    ui.query = e.target.value;
    renderAudit(ui.state);
  });

  // 右侧核对面板控制
  document.getElementById("insp-edit-toggle").addEventListener("click", () => {
    ui.editMode = !ui.editMode;
    renderAudit(ui.state);
  });
  document.getElementById("insp-prev").addEventListener("click", () => {
    const pos = ui.visibleList.findIndex((x) => x.index === ui.selectedIdx);
    if (pos > 0) {
      ui.selectedIdx = ui.visibleList[pos - 1].index;
      ui.editMode = false;
      renderAudit(ui.state);
    }
  });
  document.getElementById("insp-next").addEventListener("click", () => {
    const pos = ui.visibleList.findIndex((x) => x.index === ui.selectedIdx);
    if (pos >= 0 && pos < ui.visibleList.length - 1) {
      ui.selectedIdx = ui.visibleList[pos + 1].index;
      ui.editMode = false;
      renderAudit(ui.state);
    }
  });
  const closeMobInsp = () => {
    ui.mobileInspOpen = false;
    renderAudit(ui.state);
  };
  document.getElementById("insp-close-mobile").addEventListener("click", closeMobInsp);
  document.getElementById("insp-backdrop").addEventListener("click", closeMobInsp);

  // 键盘 ↑ / ↓ 逐票连审 & Esc 关闭弹窗
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      document.getElementById("lightbox").classList.add("hidden");
      closeConfirm();
      return;
    }
    if (ui.tab !== "audit" || ui.editMode || !ui.visibleList.length) return;
    const tag = (document.activeElement?.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select") return;
    const pos = ui.visibleList.findIndex((x) => x.index === ui.selectedIdx);
    if (e.key === "ArrowDown" && pos >= 0 && pos < ui.visibleList.length - 1) {
      e.preventDefault();
      ui.selectedIdx = ui.visibleList[pos + 1].index;
      renderAudit(ui.state);
    } else if (e.key === "ArrowUp" && pos > 0) {
      e.preventDefault();
      ui.selectedIdx = ui.visibleList[pos - 1].index;
      renderAudit(ui.state);
    }
  });

  // A4 拼版控制
  document.querySelectorAll(".a4-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const mode = Number(btn.dataset.a4);
      try {
        ui.state = await api("/api/rules", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ layout_mode: mode }),
        });
        ui.printPage = 0;
        renderAll();
      } catch (err) {
        toast(err.message, true);
      }
    });
  });
  document.getElementById("print-page-select").addEventListener("change", (e) => {
    ui.printPage = Number(e.target.value) || 0;
    renderPrint(ui.state);
  });
  document.getElementById("btn-print-dl").addEventListener("click", () => {
    triggerDownload(`/api/export/a4?mode=${ui.state.layout_mode}`);
  });

  // 历史台账检索与导出
  let ledgerTimer = null;
  document.getElementById("ledger-search").addEventListener("input", (e) => {
    ui.ledgerQuery = e.target.value;
    clearTimeout(ledgerTimer);
    ledgerTimer = setTimeout(() => refreshLedger().catch((err) => toast(err.message, true)), 180);
  });
  document.getElementById("ledger-demo-select").addEventListener("change", (e) => {
    ui.ledgerQuery = e.target.value;
    refreshLedger().catch((err) => toast(err.message, true));
  });
  document.getElementById("btn-ledger-export").addEventListener("click", () => {
    triggerDownload(`/api/export/history?keyword=${encodeURIComponent(ui.ledgerQuery || "")}`);
  });

  // 审核规则保存与恢复默认
  document.getElementById("rule-apply").addEventListener("click", async () => {
    const s = ui.state;
    const payload = {
      max_days: Number(document.getElementById("rule-days").value),
      max_total: document.getElementById("rule-cap").value.trim(),
      layout_mode: Number(document.getElementById("rule-layout").value),
    };
    if (s.public_mode) {
      payload.keywords = Array.from(document.querySelectorAll('input[name="pub_kw"]:checked')).map((el) => el.value);
    } else {
      payload.buyer_name = document.getElementById("rule-buyer").value.trim();
      payload.buyer_tax_id = document.getElementById("rule-taxid").value.trim();
      payload.keywords = document.getElementById("rule-words").value;
      if (!s.demo && s.capabilities.vision_configured && s.records.length === 0) {
        payload.allow_vision = document.getElementById("rule-vision").checked;
      }
    }
    try {
      ui.state = await api("/api/rules", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      ui.tab = "audit";
      renderAll();
      toast("审核口径已更新，批次已重新审核");
    } catch (err) {
      toast(err.message, true);
    }
  });

  document.getElementById("rule-default").addEventListener("click", () => {
    const s = ui.state;
    if (!s.public_mode) {
      document.getElementById("rule-buyer").value = "杭州云杉科技有限公司";
      document.getElementById("rule-taxid").value = "91330106MA2B12345X";
      document.getElementById("rule-words").value = s.rules.sensitive_options.join("，");
    } else {
      document.querySelectorAll('input[name="pub_kw"]').forEach((cb) => {
        cb.checked = true;
      });
    }
    document.getElementById("rule-days").value = "90";
    document.getElementById("rule-cap").value = "2000.00";
    document.getElementById("rule-layout").value = "2";
    toast("已填入默认口径，点击「保存口径并重新审核」生效");
  });

  // 弹窗关闭
  document.getElementById("lightbox-close").addEventListener("click", () => {
    document.getElementById("lightbox").classList.add("hidden");
  });
  document.getElementById("lightbox").addEventListener("click", (e) => {
    if (e.target.id === "lightbox") document.getElementById("lightbox").classList.add("hidden");
  });
  document.getElementById("confirm-cancel").addEventListener("click", closeConfirm);
  document.getElementById("confirm-cancel-x").addEventListener("click", closeConfirm);
  document.getElementById("confirm-ok").addEventListener("click", async () => {
    const fn = ui.confirmAction;
    closeConfirm();
    if (fn) await fn();
  });
}

document.addEventListener("DOMContentLoaded", async () => {
  wireEvents();
  try {
    await refreshState();
  } catch (err) {
    toast(err.message || "初始化失败，请刷新页面重试", true);
  }
});
