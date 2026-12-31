"""导出均在内存完成，文件按批次内位置对应，允许同名上传。"""
from __future__ import annotations

import io
import re
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import fitz
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

from .auditor import PASS, REJECT, WARN, Result
from .models import ZERO, Source, issue_order
from .parser import PDF_LOCK
from .vision import image_png

COLORS = {PASS: "E0F5EB", WARN: "FFF3CD", REJECT: "FDE5E5"}
CURRENCY = '"¥"#,##0.00;[Red]-"¥"#,##0.00;"¥"0.00'
HEAD = ["序号", "状态", "告警原因", "文件名", "发票号", "开票日期", "购方名称", "购方税号",
        "销方名称", "销方税号", "商品摘要", "不含税金额", "税额", "价税合计", "解析方式"]
HISTORY = {"invoice_number": "发票号", "invoice_date": "开票日期", "seller_name": "销方名称",
           "total_amount": "价税合计", "batch": "入库批次", "imported_at": "入库时间", "file_name": "文件名"}


def _sheet(ws, head, rows, totals):
    ws.freeze_panes = "A2"
    ws.sheet_view.showGridLines = False
    ws.auto_filter.ref = f"A1:{get_column_letter(len(head))}{len(rows) + 1}"
    widths = [0] * len(head)
    day_column = head.index("开票日期") if "开票日期" in head else None
    divider = Border(top=Side(style="medium", color="8FAFAB"))
    for i, values in enumerate([head, *rows, totals], 1):
        title, footer = i == 1, i == len(rows) + 2
        new_day = (day_column is not None and not footer and i > 2
                   and values[day_column] != rows[i - 3][day_column])
        color = ("155E55" if title else "DCECEB" if footer else
                 COLORS.get(values[1], "F2F7F7" if i % 2 == 0 else "FFFFFF"))
        ws.row_dimensions[i].height = 28 if title or footer else 36
        for col, value in enumerate(values, 1):
            cell = ws.cell(i, col)
            if isinstance(value, str):
                cell.value = ILLEGAL_CHARACTERS_RE.sub("", value)
                cell.data_type = "s"  # 上传的名称或原因即使以 = 开头也只写文本
            elif isinstance(value, Decimal):
                cell.value = format(value, "f")
                cell.data_type = "n"
                cell.number_format = CURRENCY
            else:
                cell.value = value
            cell.fill = PatternFill("solid", fgColor=color)
            if new_day:
                cell.border = divider
            if col - 1 == day_column and not title and value is not None:
                cell.number_format = "yyyy-mm-dd"
            cell.font = Font(name="Microsoft YaHei", size=10, bold=title or footer,
                             color="FFFFFF" if title else "203C42")
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            length = sum(2 if ord(c) > 127 else 1 for c in str(value or ""))
            widths[col - 1] = max(widths[col - 1], min(56, length + 5))
            if not title and length > 51:
                ws.row_dimensions[i].height = max(ws.row_dimensions[i].height, min(240, 17 * (length // 50 + 1)))
    for idx, width in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(idx)].width = max(width, 10)


def _bytes(wb):
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_excel(results: list[Result]) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    rows, sellers = [], defaultdict(list)
    for idx in issue_order([item.record for item in results]):
        result = results[idx]
        r = result.record
        sellers[r.seller_name or "（缺少销方）"].append(r.total_amount)
        rows.append([idx + 1, result.status, "；".join(result.reasons), r.file_name, r.invoice_number,
                     r.invoice_date, r.buyer_name, r.buyer_tax_id, r.seller_name, r.seller_tax_id,
                     r.item_summary, r.amount_excl_tax, r.tax_amount, r.total_amount, r.parse_method])
    for name, subset in [("审核结果明细", rows), ("异常告警清单", [x for x in rows if x[1] != PASS])]:
        totals = ["合计"] + [None] * (len(HEAD) - 1)
        for col in (11, 12, 13):
            totals[col] = sum((row[col] for row in subset if row[col] is not None), ZERO)
        _sheet(wb.create_sheet(name), HEAD, subset, totals)
    stats = [[seller, len(amounts), sum((v for v in amounts if v is not None), ZERO)]
             for seller, amounts in sellers.items()]
    _sheet(wb.create_sheet("按销方统计汇总"), ["销方名称", "张数", "价税合计"], stats,
           ["合计", len(rows), sum((s[2] for s in stats), ZERO)])
    return _bytes(wb)


def export_history(items: list[dict]) -> bytes:
    wb = Workbook()
    wb.active.title = "历史查重台账"
    ordered = sorted(items, key=lambda r: r["invoice_date"] or "", reverse=True)
    rows = [[Decimal(r[k]) if k == "total_amount" else r[k] for k in HISTORY] for r in ordered]
    _sheet(wb.active, list(HISTORY.values()), rows,
           ["合计", None, len(rows), sum((r[3] for r in rows), ZERO), None, None, None])
    return _bytes(wb)


def _safe(value, default):
    return re.sub(r'[<>:"/\\|?*\x00-\x1f\s]+', "", value).strip(". ") or default


def export_zip(results: list[Result], sources: list[Source], only_pass: bool = True) -> bytes:
    buf = io.BytesIO()
    used = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        for result, src in zip(results, sources, strict=True):
            if only_pass and result.status != PASS:
                continue
            r = result.record
            day = r.invoice_date.strftime("%Y%m%d") if r.invoice_date else "未知日期"
            amount = f"{r.total_amount:.2f}" if r.total_amount is not None else "未知金额"
            seller = re.sub(r"(股份有限公司|有限责任公司|有限公司)$", "", r.seller_name)
            base = f"{day}_{amount}_{_safe(seller, '未知销方')[:18]}_{_safe(r.invoice_number, '无票号')[:32]}"
            ext = _safe(Path(src.name).suffix.lower(), "bin")[:6]
            name = f"{base}.{ext}"
            count = 1
            while name.casefold() in used:
                count += 1
                name = f"{base}_{count}.{ext}"
            used.add(name.casefold())
            archive.writestr(name, src.data)
    return buf.getvalue()


@dataclass
class PrintJob:
    pdf: bytes
    pages: int
    slots: int
    skipped: list[str]


def _paper(doc, mode):
    w, h = fitz.paper_size("a4")
    sheet = doc.new_page(width=w, height=h)
    guides = {"color": (0.76, 0.78, 0.79), "width": 0.5, "dashes": "[3 4] 0"}
    sheet.draw_line((0, h / 2), (w, h / 2), **guides)
    if mode == 4:
        sheet.draw_line((w / 2, 0), (w / 2, h), **guides)
    return sheet


def export_a4(sources: list[Source], mode: int = 2) -> PrintJob:
    if mode not in (2, 4):
        raise ValueError("拼版只支持 2 合 1 或 4 合 1")
    skipped, slot = [], 0
    cols = mode // 2
    with PDF_LOCK, fitz.open() as doc:
        for source in sources:
            ext = Path(source.name).suffix.lower()
            if ext not in (".pdf", ".jpg", ".jpeg", ".png", ".bmp", ".webp"):
                continue
            try:
                is_pdf = ext == ".pdf"
                img = None if is_pdf else image_png(source.data)
                with (fitz.open(stream=source.data, filetype="pdf") if is_pdf else fitz.open()) as original:
                    if is_pdf and (original.needs_pass or not 1 <= len(original) <= 40):
                        raise ValueError("PDF 无法读取或超限")
                    for i in range(len(original) if is_pdf else 1):
                        if slot % mode == 0:
                            sheet = _paper(doc, mode)
                        cw, ch = sheet.rect.width / cols, sheet.rect.height / 2
                        x, y = slot % cols * cw, (slot % mode // cols) * ch
                        box = fitz.Rect(x + 13, y + 13, x + cw - 13, y + ch - 13)
                        if is_pdf:
                            sheet.show_pdf_page(box, original, i, keep_proportion=True)
                        else:
                            sheet.insert_image(box, stream=img, keep_proportion=True)
                        slot += 1
            except Exception:
                skipped.append(source.name)
                if len(doc) > (slot + mode - 1) // mode:
                    doc.delete_page(-1)
        pdf = doc.tobytes(garbage=4, deflate=True) if slot else b""
        return PrintJob(pdf, len(doc), slot, skipped)


def preview(pdf: bytes, page: int = 0) -> bytes:
    with PDF_LOCK, fitz.open(stream=pdf, filetype="pdf") as doc:
        p = doc[page]
        scale = min(2, 2200 / max(p.rect.width, p.rect.height))
        return p.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False).tobytes("png")
