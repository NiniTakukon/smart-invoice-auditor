"""静态界面组件。用户字段一律转义后显示。"""
import base64
from collections import Counter
from html import escape
from itertools import groupby
from pathlib import Path

import streamlit as st

from .auditor import PASS, WARN, REJECT
from .models import ZERO

PATHS = {
    "invoice": "M5 3h14v18l-3-2-4 2-4-2-3 2z M9 8h6M9 12h5",
    "money": "M6 4l6 7 6-7M6 11h12M6 15h12M12 11v10",
    "check": "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M8 12l3 3 5-6",
    "alert": "M10 4a2.4 2.4 0 0 1 4 0l8 14a2 2 0 0 1-2 3H4a2 2 0 0 1-2-3zM12 9v4m0 4h.01",
    "firm": "M4 21V4l11-2v19M15 8h5v13M2 21h20M8 7h3M8 11h3M8 15h3",
    "rule": "M3 7h7m4 0h7M3 17h12m4 0h2M10 5h4v4h-4zM15 15h4v4h-4z",
    "print": "M6 9V3h12v6M6 17H3V9h18v8h-3M6 14h12v7H6zM17 11h1",
    "lock": "M6 10h12v11H6zM8 10V7a4 4 0 0 1 8 0v3M12 14v3",
    "db": "M4 6a8 3 0 1 1 16 0 8 3 0 1 1-16 0M4 6v12a8 3 0 0 0 16 0V6M4 12a8 3 0 0 0 16 0",
    "sheet": "M3 4h18v16H3zM3 9h18M3 14h18M10 9v11",
    "folder": "M2 6h7l3 3h10v11H2zM2 12h20",
}


def _image(svg, size):
    payload = base64.b64encode(svg.encode()).decode()
    return f'<img width="{size}" height="{size}" alt="" src="data:image/svg+xml;base64,{payload}">'


def icon(name, size=18):
    color = {"alert": "#ad6a0c", "invoice": "#335ea5", "folder": "#335ea5",
             "print": "#ad6a0c", "db": "#516e82"}.get(name, "#087668")
    return _image(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
                  f'stroke="{color}" stroke-width="1.8" stroke-linecap="round" '
                  f'stroke-linejoin="round"><path d="{PATHS[name]}"/></svg>', size)


def styles():
    st.html("<style>" + Path(__file__).with_name("style.css").read_text(encoding="utf8") + "</style>")


def brand():
    logo = _image("""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 44 44">
    <rect x="0" width="44" height="44" rx="12" fill="#087668"/>
    <path d="M12 32V10h19v22l-5-3-4 3-5-3z" stroke="white" stroke-width="2.1" fill="none" stroke-linejoin="round"/>
    <path d="M17 19l4 4 6-7" stroke="#9ff5cd" stroke-width="2.5" stroke-linecap="round" fill="none"/>
    </svg>""", 41)
    st.html(f'<div class="brand">{logo}<div>票审工作台<small>SMART INVOICE AUDITOR</small></div></div>')


def mast(demo, online, *, public=False):
    privacy = "仅仿真数据" if public else "视觉接口已开启" if online else "离线解析"
    subtitle = ("本页面仅使用虚构演示数据，请勿输入真实企业信息或财务数据。" if public else
                "批量识别票据，核对金额与重复项，按开票日导出台账。")
    db = "演示库" if demo else "本地台账"
    st.html(f'''<div class="mast"><div><strong>数电发票智能审核</strong>
    <div class="aside">{subtitle}</div></div>
    <div class="hbox"><span class="chip {'orange' if online else 'green'}">{icon('lock',15)}{privacy}</span>
    <span class="chip {'blue' if demo else 'gray'}">{icon('db',15)}{db}</span></div></div>''')


def section(name, text):
    st.html(f'<div class="subhead">{icon(name)}{text}</div>')


def heading(text, hint=""):
    st.html(f'<div class="heading">{escape(text)}<span>{escape(hint)}</span></div>')


def empty(message, hint, kind):
    st.html(f'<div class="frame empty">{icon(kind,40)}<b>{message}</b><div class="hint">{hint}</div></div>')


def outputs():
    heading("审核后可导出")
    html = ""
    for kind, tint, title, hint in [("sheet", "green", "Excel 审核台账", "明细、异常清单、销方汇总"),
                                     ("folder", "blue", "ZIP 归档包", "按日期、金额和销方重命名"),
                                     ("print", "orange", "A4 拼版打印稿", "双拼或四拼，含裁剪虚线")]:
        html += (f'<div class="paper"><i class="badge {tint}">{icon(kind,24)}</i>'
                 f'<div><b>{title}</b><div class="hint">{hint}</div></div></div>')
    st.html(f'<div class="hbox">{html}</div>')


def metrics(results):
    counts = Counter(x.status for x in results)
    values = [x.record.total_amount for x in results if x.record.total_amount is not None]
    passed = sum((x.record.total_amount for x in results if x.status == PASS), ZERO)
    cards = [
        ("invoice", "blue", "发票总数", len(results), "当前批次 · 含重复项"),
        ("money", "green", "价税合计总额", f"<small>¥</small>{sum(values, ZERO):,.2f}",
         "全部已识别金额" if len(values) == len(results) else f"{len(results)-len(values)} 张缺少合计"),
        ("check", "green", "审核通过", counts[PASS], f"通过金额 ¥{passed:,.2f}"),
        ("alert", "orange", "驳回 / 需复核",
         f'{counts[REJECT]} <small>/</small> <span>{counts[WARN]}</span>', "需处理的异常票据"),
    ]
    html = "".join(f'<div class="kpi"><div class="card-label">{label}<i class="{color}">{icon(k)}</i></div>'
                   f'<div class="value">{v}</div><div class="hint">{caption}</div></div>'
                   for k, color, label, v, caption in cards)
    st.html(f'<div class="cards">{html}</div>')


def _cash(amount):
    return f"¥{amount:,.2f}" if amount is not None else "—"


def _row(index, result):
    r = result.record
    style = {PASS: "green", WARN: "orange", REJECT: "red"}[result.status]
    kind = {"PDF": "red", "OFD": "blue", "XML": "green"}.get(r.file_type, "gray")
    reasons = result.reasons.copy()
    if r.notice and r.notice not in reasons:
        reasons.insert(0, r.notice)
    reason = " · ".join(reasons) or "—"
    return f'''<tr class="invoice {style}-row"><td class="number">{index+1:02d}</td>
    <td class="cell"><div class="file"><i class="{kind}">{escape(r.file_type)}</i>
    <div>{escape(r.file_name)}<small>{escape(r.parse_method)}</small></div></div></td>
    <td><span class="badge {style}">{result.status.split()[1]}</span></td>
    <td class="cell">{escape(r.seller_name or '—')}<small>{escape(r.invoice_number or '待补票号')}</small></td>
    <td class="total">{_cash(r.amount_excl_tax)}<small>税额 {_cash(r.tax_amount)}</small></td>
    <td class="total">{_cash(r.total_amount)}</td><td class="reason">{escape(reason)}</td></tr>'''


def table(indexed):
    rows = []
    for day, members in groupby(indexed, key=lambda pair: pair[1].record.invoice_date):
        members = list(members)
        amounts = [x.record.total_amount for _, x in members if x.record.total_amount is not None]
        missing = len(members) - len(amounts)
        note = f" · {missing} 张缺少合计" if missing else ""
        subtotal = _cash(sum(amounts, ZERO)) if amounts else "—"
        rows.append(f'''<tr class="day"><td colspan="7"><div>
            <strong>{day or "待补开票日"}</strong><span>{len(members)} 张{note}</span>
            <span>价税小计 <b>{subtotal}</b></span></div></td></tr>''')
        rows.extend(_row(i, x) for i, x in members)
    st.html('''<div class="frame"><table><thead><tr><th>序号</th><th>文件 / 识别方式</th>
        <th>审核状态</th><th>销方 / 发票号码</th><th class="total">金额 / 税额</th>
        <th class="total">价税合计</th><th>审核原因</th></tr></thead><tbody>'''
            + "".join(rows) + "</tbody></table></div>")
