"""公开入口固定使用内置仿真数据。本机自用请运行 local_app.py。"""
from __future__ import annotations

import os
import re
import sqlite3
import tempfile
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import streamlit as st

from scripts.generate_samples import samples, seed_demo
from src import ocr, ui
from src.auditor import PASS, REJECT, WARN, SENSITIVE, Rules, audit
from src.db import Ledger
from src.exporter import HISTORY, export_a4, export_excel, export_history, export_zip, preview
from src.models import DEMO_BUYER, DEMO_TAX_ID, ROOT, Source, issue_order, money, parse_date
from src.parser import parse_invoice
from src.vision import Vision

state = st.session_state
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
EDIT = {"invoice_number": "发票号码", "invoice_date": "开票日期", "buyer_name": "购方名称",
        "buyer_tax_id": "购方税号", "seller_name": "销方名称", "seller_tax_id": "销方税号",
        "item_summary": "商品摘要", "amount_excl_tax": "不含税金额", "tax_amount": "税额",
        "total_amount": "价税合计"}


def change_batch(files, demo, *, records=None):
    state.demo = demo
    state.files = files
    state.records = records if records is not None else [parse_invoice(f.name, f.data) for f in files]
    state.batch = datetime.now().strftime("%Y%m%d-") + uuid4().hex[:8]
    state.snapshot = None
    state.jobs = {}
    state.revision = 0
    for name in ("filter", "edit", "keyword", "demo_search", "zip_selection", "delete_choice", "original"):
        state.pop(name, None)


def demo_db():
    if "sandbox" not in state:
        state.sandbox = tempfile.TemporaryDirectory(prefix="invoice-demo-")
        seed_demo(Ledger(Path(state.sandbox.name) / "demo.db"))
    return Ledger(Path(state.sandbox.name) / "demo.db")


def load_demo(reset=False):
    if not state.get("demo", False):
        state.saved_config = {k: state[k] for k in ("company", "taxid", "days", "limit", "words") if k in state}
    for key in ("company", "taxid", "days", "limit", "words", "allow_ai"):
        state.pop(key, None)
    if reset:
        state.pop("layout_mode", None)
        db = demo_db()
        db.clear()
        seed_demo(db)
    change_batch(samples(), True)


def leave_batch():
    if state.demo:
        state.update(state.get("saved_config", {}))
    change_batch([], False)


def remove_one(index):
    if state.public_mode or state.demo or state.snapshot is not None:
        return
    files, records = state.files.copy(), state.records.copy()
    del files[index], records[index]
    change_batch(files, False, records=records)


def sidebar(public):
    with st.sidebar:
        ui.brand()
        st.button("🚀 一键加载内置演示数据", type="primary", width="stretch", on_click=load_demo,
                  help="重新加载 9 张仿真发票，保留本次会话的演示入库记录。")
        if state.demo and not public:
            st.button("返回本地台账", icon=":material/arrow_back:", width="stretch", on_click=leave_batch)
        locked = state.snapshot is not None
        if public:
            ui.section("firm", "仿真企业")
            company, taxid = DEMO_BUYER, DEMO_TAX_ID
            st.text(f"{company}\n{taxid}")
        else:
            ui.section("firm", "企业信息")
            company = st.text_input("企业标准抬头", DEMO_BUYER, key="company", disabled=locked)
            taxid = st.text_input("纳税人识别号", DEMO_TAX_ID, key="taxid", disabled=locked)
        ui.section("rule", "审核规则")
        days = st.slider("超期天数", 0, 365, 90, key="days", disabled=locked)
        if public:
            cap = st.slider("单笔金额上限（元）", 100, 5000, 2000, 100, key="limit", disabled=locked)
            selected = st.pills("敏感词", SENSITIVE, selection_mode="multi", default=list(SENSITIVE),
                                key="words", disabled=locked)
            keywords = tuple(word for word in SENSITIVE if word in selected)
        else:
            cap = st.text_input("单笔金额上限（元）", "2000.00", key="limit", disabled=locked)
            words = st.text_area("敏感词（逗号分隔）", "，".join(SENSITIVE), height=86, key="words", disabled=locked)
            keywords = tuple(dict.fromkeys(w.strip() for w in re.split("[,，、\n]", words) if w.strip()))
        ui.section("print", "A4 拼版模式")
        mode = st.segmented_control("每页张数", [2, 4], default=2, format_func=lambda m: f"{m} 合 1",
                                    key="layout_mode", label_visibility="collapsed", width="stretch") or 2
        vision = Vision.from_env() if not public and not state.demo else None
        if vision and vision.ready:
            enabled = st.checkbox("改用视觉 API，允许发送扫描件或图片", key="allow_ai", disabled=bool(state.files))
            st.caption("开启后，本批图片与扫描件将发给所配置的服务商。请先确认数据授权。")
            if not enabled:
                vision = None
        elif public:
            st.html('<div class="privacy">本次会话有独立的临时台账。演示不接收上传文件，也不调用视觉模型。</div>')
        if not public and not (vision and vision.ready):
            vision = None
            if ocr.available():
                st.html('<div class="privacy">已启用本地 OCR。图片和扫描件在本机识别，XML、OFD 和文本 PDF 直接提取原始字段。</div>')
            else:
                st.caption("原生解析已启用。扫描件可人工补录，安装 requirements-local.txt 可启用本地 OCR。")
        try:
            rules = Rules(company, taxid, days, money(cap), keywords)
        except ValueError as exc:
            st.error(str(exc))
            st.stop()
        return rules, mode, vision


def uploader(vision):
    if state.public_mode or state.demo or state.snapshot is not None:
        return
    uploads = st.file_uploader("批量导入发票", type=["pdf", "xml", "ofd", "png", "jpg", "jpeg", "bmp", "webp"],
                               accept_multiple_files=True, label_visibility="collapsed", key="upload-" + state.batch)
    if uploads:
        size = sum(len(f.data) for f in state.files) + sum(f.size for f in uploads)
        if len(uploads) + len(state.files) > 100 or size > 100 * 1024**2:
            st.error("单批最多 100 个文件、合计 100 MB，请分批上传。")
            return
        progress = st.progress(0, text="准备识别…")
        sources, records = state.files.copy(), state.records.copy()
        for i, f in enumerate(uploads, 1):
            progress.progress((i - 1) * 100 // len(uploads), text=f"正在识别第 {i} / {len(uploads)} 份发票")
            source = Source(f.name, f.getvalue())
            sources.append(source)
            records.append(parse_invoice(source.name, source.data, vision))
        progress.progress(100, text="正在审核…")
        change_batch(sources, False, records=records)
        st.rerun()


def editor(indexed):
    st.caption("双击单元格修改。日期填 YYYY-MM-DD，金额精确到分，票号和税号按文本录入。横向滚动可查看全部字段。")
    rows = []
    for i, x in indexed:
        r = x.record
        values = {label: str(v) if (v := getattr(r, k)) is not None else "" for k, label in EDIT.items()}
        rows.append({"文件": r.file_name, **values, "已核对": False})
    with st.form("revise"):
        edited = st.data_editor(rows, column_config={
            **{label: st.column_config.TextColumn(width=190 if "号" in label or "名称" in label else 120)
               for label in EDIT.values()},
            "文件": st.column_config.TextColumn(pinned=True, width=165),
            "已核对": st.column_config.CheckboxColumn(help="确认已对照原件核对 OCR、视觉识别或多页结果")},
            column_order=["文件", "已核对", *EDIT.values()], disabled=["文件"], hide_index=True,
            key=f"editor-{state.batch}-{state.revision}-{state['filter']}", width="stretch")
        if st.form_submit_button("保存修改并重新审核", icon=":material/refresh:", type="primary"):
            for (idx, result), old, new in zip(indexed, rows, edited, strict=True):
                if new == old:
                    continue
                values = {k: new[label] or "" for k, label in EDIT.items()}
                values["invoice_date"] = parse_date(values["invoice_date"])
                for field in ("amount_excl_tax", "tax_amount", "total_amount"):
                    values[field] = money(values[field])
                confirm = result.record.needs_confirmation and not new["已核对"]
                changed = any(new[label] != old[label] for label in EDIT.values())
                state.records[idx] = replace(result.record, **values,
                                             parse_method="人工" if changed else result.record.parse_method,
                                             notice=result.record.notice if confirm else "",
                                             needs_confirmation=confirm)
            state.revision += 1
            state.jobs = {}
            st.rerun()


def batch_details(results, public):
    left, right = st.columns([4, 1], vertical_alignment="center")
    with left:
        ui.heading("审核明细", "演示批次" if state.demo else f"批次 {state.batch}")
    if not public:
        right.button("退出演示" if state.demo else "新建批次", on_click=leave_batch, width="stretch",
                     help="清空当前工作区，不删除历史台账。")
    else:
        right.button("重置演示", on_click=load_demo, args=(True,), icon=":material/restart_alt:", width="stretch")
    if state.snapshot is not None:
        st.success(f"批次 {state.batch} 已入库。下方保留入库时的审核结果，仍可导出。")
    left, right = st.columns([4, 1], vertical_alignment="center")
    labels = {"全部": "全部", PASS: "通过", WARN: "需复核", REJECT: "驳回"}
    status = left.segmented_control("筛选状态", list(labels), default="全部", key="filter",
                                    format_func=lambda x: f"{labels[x]}  {sum(x == '全部' or v.status == x for v in results)}",
                                    label_visibility="collapsed") or "全部"
    editing = not public and state.snapshot is None and right.toggle("编辑字段", key="edit")
    indexed = [(i, results[i]) for i in issue_order(state.records) if status in ("全部", results[i].status)]
    if not indexed:
        st.info("当前筛选条件下没有发票。")
    else:
        if editing:
            editor(indexed)
        else:
            ui.table(indexed)
        if any(x.record.needs_confirmation for _, x in indexed):
            st.caption("识别结果需核对。请对照下方原件，在「编辑字段」中勾选相应发票的「已核对」并保存。")
        with st.expander("核对发票原件与识别结果", icon=":material/find_in_page:", expanded=bool(editing)):
            choices = {i: f"{i+1:02d}  {x.record.file_name}" for i, x in indexed}
            index = st.selectbox("选择票据", list(choices), format_func=choices.get, key="original")
            r = state.records[index]
            if r.notice:
                st.info(r.notice)
            viewable = r.file_type in ("PNG", "JPG", "JPEG", "BMP", "WEBP", "PDF")
            left, right = st.columns([2, 3]) if viewable else (st.container(), None)
            left.text("\n".join(f"{label}　{getattr(r, k) if getattr(r, k) is not None else '—'}"
                                for k, label in EDIT.items()))
            if right is not None:
                try:
                    src = state.files[index]
                    if r.file_type == "PDF":
                        right.image(preview(src.data), width="stretch")
                    else:
                        from src.vision import image_png
                        right.image(image_png(src.data, 1600), width="stretch")
                except Exception:
                    right.caption("原件预览不可用，请在本机核对源文件。")
            if not public and not state.demo and state.snapshot is None and not editing:
                left.button("从批次移除此票", icon=":material/remove_circle_outline:", on_click=remove_one,
                            args=(index,), help="仅移出当前批次，不删除磁盘上的原文件。")
            if r.raw_text_snippet:
                st.code(r.raw_text_snippet, language=None, wrap_lines=True)
    return editing


def print_job(mode):
    if mode not in state.jobs:
        ordered = [state.files[i] for i in issue_order(state.records)]
        state.jobs = {mode: export_a4(ordered, mode)}
    return state.jobs[mode]


def exports(results, ledger, mode):
    job = print_job(mode)
    passed = [x.record for x in results if x.status == PASS]
    ui.heading("归档与入库", "按整个批次处理，不受上方筛选影响")
    only = st.radio("ZIP 归档范围", ["仅打包通过项", "全部打包"], key="zip_selection", horizontal=True,
                    label_visibility="collapsed") == "仅打包通过项"
    b, c = st.columns(2)
    b.download_button("ZIP 发票归档包", export_zip(results, state.files, only), "发票归档包.zip",
                      "application/zip", width="stretch", disabled=only and not passed, on_click="ignore",
                      icon=":material/folder_zip:")
    c.download_button("A4 拼版 PDF", job.pdf, "A4拼版打印.pdf", "application/pdf", width="stretch",
                      disabled=not job.pdf, on_click="ignore", icon=":material/print:")
    st.caption(f"Excel 汇总全部票据，A4 包含所有可打印的 PDF 和图片。仅通过的 {len(passed)} 张可入库。")
    if job.skipped:
        st.warning("以下原件未能完整拼版：" + "、".join(job.skipped))
    if st.button("✅ 将通过审核的发票写入历史查重库", type="primary", width="stretch",
                 disabled=not passed or state.snapshot is not None):
        try:
            ledger.insert_many(passed, state.batch)
        except sqlite3.IntegrityError:
            st.error("历史库刚刚发生变化，本次写入已全部回滚。请刷新并重新审核。")
        else:
            state.snapshot = results
            st.rerun()


def printing(mode):
    job = print_job(mode)
    if not job.pdf:
        ui.empty("暂无可打印的发票", "上传 PDF、PNG 或 JPG 后，这里会展示实际拼版效果。", "print")
        return
    left, right = st.columns([3, 1], vertical_alignment="center")
    with left:
        ui.heading("A4 拼版预览", f"{mode} 合 1　·　{job.slots} 个原始页面　·　共 {job.pages} 页")
    right.download_button("下载打印稿", job.pdf, "A4拼版打印.pdf", "application/pdf", icon=":material/download:",
                          width="stretch", key="preview_dl", on_click="ignore")
    page = st.selectbox("预览页码", range(job.pages), format_func=lambda i: f"第 {i+1} 页 / 共 {job.pages} 页",
                        key=f"print_page_{state.batch}_{mode}")
    st.caption("XML 和 OFD 仅参与审核及归档。打印时请选择 A4 纸、实际大小，按浅灰虚线裁切。")
    if job.skipped:
        st.warning("未完整拼版：" + "、".join(job.skipped))
    st.image(preview(job.pdf, page), width=800)


def history(db, public):
    ui.heading("历史查重台账", "独立演示库" if state.demo else "本机 SQLite")
    left, right = st.columns([3, 1], vertical_alignment="bottom")
    if public:
        choices = {"": "全部演示记录"}
        choices.update({r["invoice_number"]: f"{r['seller_name']} · {r['invoice_number']}" for r in db.search()})
        keyword = left.selectbox("按销方与票号筛选", list(choices), format_func=choices.get, key="demo_search")
        if keyword not in choices:
            keyword = ""
    else:
        keyword = left.text_input("发票号或销方", key="keyword", placeholder="输入部分票号或公司名称")
    rows = sorted(db.search(keyword.strip()), key=lambda row: row["invoice_date"], reverse=True)
    right.download_button("导出检索结果", export_history(rows), "历史查重台账.xlsx", XLSX,
                          width="stretch", disabled=not rows, on_click="ignore", icon=":material/download:")
    if rows:
        st.dataframe([{label: row[key] for key, label in HISTORY.items()} for row in rows],
                     width="stretch", hide_index=True)
        if not public:
            delete_record(rows, db)
    else:
        st.info("暂无匹配记录。" if keyword else "历史台账为空，通过审核并写入后即可在这里查询。")
    st.button("一键重置演示数据", on_click=load_demo, args=(True,), icon=":material/restart_alt:",
              help="切换到演示批次并恢复一条预置历史。正式台账始终保留。")


def delete_record(rows, db):
    with st.expander("删除单条记录", icon=":material/delete_outline:"):
        options = {r["invoice_number"]: r["seller_name"] for r in rows}
        number = st.selectbox("选择票号", list(options), format_func=lambda n: f"{n} · {options[n]}",
                              key="delete_choice")
        sure = st.checkbox("确认永久删除此条记录", key="confirm_" + number + str(state.demo))
        if st.button("删除所选记录", disabled=not sure):
            db.delete(number)
            st.rerun()


def main(*, local=False):
    st.set_page_config(page_title="数电发票智能审核 · 票审工作台", page_icon="🧾", layout="wide",
                       initial_sidebar_state="expanded")
    # 权限只由入口和服务端配置决定，不能通过 URL、表单或旧会话切换。
    public = not (local and st.get_option("server.address") in {"127.0.0.1", "::1"}
                  and os.getenv("INVOICE_DEMO_ONLY", "0").strip() == "0")
    if state.get("public_mode") != public:
        state.clear()
        state.public_mode = public
    if public:
        if not state.get("demo") or not state.get("records"):
            load_demo()
            print("Demo session started: built-in samples, temporary SQLite, uploads off, vision off.",
                  flush=True)
        db = demo_db()
    else:
        if "records" not in state:
            change_batch([], False)
        db = demo_db() if state.demo else Ledger(ROOT / "data/invoice_ledger.db")
    ui.styles()
    rules, mode, vision = sidebar(public)
    results = state.snapshot or audit(state.records, rules, db)
    title, excel = st.columns([4, 1], vertical_alignment="center")
    with title:
        ui.mast(state.demo, bool(vision), public=public)
    blocked = not results or bool(state.get("edit"))
    excel.download_button("导出 Excel 台账", b"" if blocked else export_excel(results),
                          "报销审核汇总台账.xlsx", XLSX, type="primary", width="stretch",
                          icon=":material/download:", on_click="ignore", disabled=blocked,
                          help="保存修改并关闭编辑后导出" if state.get("edit") else
                               "按开票日从新到旧导出整个批次，含异常清单和销方汇总")
    first_tab = "批量智能审核" if public else "批量上传与智能审核"
    work, print_tab, past = st.tabs([f":material/fact_check: {first_tab}",
                                     ":material/print: A4 拼版打印预览", ":material/database: 历史查重台账库"])
    with work:
        ui.metrics(results)
        if public and not results:
            st.error("演示数据暂时不可用，请重新加载演示。")
        elif not results:
            ui.heading("批量导入发票", "每个文件一张发票，支持图片及扫描 PDF")
            uploader(vision)
            ui.outputs()
        else:
            if not public and not state.demo and state.snapshot is None and not state.get("edit"):
                with st.expander("继续添加发票", icon=":material/add_circle_outline:"):
                    uploader(vision)
            if not batch_details(results, public):
                exports(results, db, mode)
            else:
                st.info("保存后关闭编辑模式，即可导出与入库。")
    with print_tab:
        printing(mode)
    with past:
        history(db, public)


if __name__ == "__main__":
    main()
