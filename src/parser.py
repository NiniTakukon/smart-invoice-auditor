"""单文件对应一张发票。缺失字段交给审核器，绝不用其他金额反推。"""
from __future__ import annotations

import io
import re
from pathlib import Path
from threading import RLock

import fitz
import pdfplumber

from . import ocr
from .models import InvoiceRecord, money, parse_date
from .native import parse_ofd, parse_xml
from .vision import Vision

PDF_LOCK = RLock()
NUM = r"(?:[0-9]{20}|[0-9]{8})(?![0-9])"
CASH = r"[+-]?\s*[¥￥]?\s*[+-]?[0-9][0-9,]*(?:\.[0-9]+)?"
LABELS = (
    "发票号码", "发票号", "开票日期", "购买方", "销售方", "购买方信息", "销售方信息",
    "名称", "纳税人识别号", "统一社会信用代码", "项目名称", "商品名称", "商品摘要",
    "价税合计", "不含税金额", "合计金额", "合计税额", "税额", "合计", "小写",
)


def _capture(pattern: str, text: str) -> str:
    match = re.search(pattern, text)
    return match.group(1).strip() if match else ""


def text_fields(text: str) -> dict:
    text = text.replace("\r", "\n").replace("：", ":")
    for label in LABELS:
        text = re.sub(r"[ \t]*".join(label), label, text)
    fields = {}
    number_label = r"(?:发票号码?|票据号码|票号)\s*:?\s*"
    numbers = re.findall(number_label + r"([0-9][0-9 \t]{6,60}[0-9])(?![0-9])", text)
    numbers = [re.sub(r"[ \t]", "", n) for n in numbers]
    numbers = [n for n in numbers if re.fullmatch(NUM, n)]
    if not numbers:
        numbers = re.findall(r"(?<![0-9])([0-9]{20})(?![0-9])", text)
    if len(set(numbers)) > 1:
        raise ValueError("同一文件存在多个票号")
    fields["invoice_number"] = next(iter(numbers), "")
    fields["invoice_date"] = _capture(
        r"(?:开票日期|开票时间|填开日期|日期)\s*:?\s*(\d{4}\s*[-./年]\s*\d{1,2}\s*[-./月]\s*\d{1,2}(?:[ \t]*日)?|\d{8})",
        text).replace(" ", "")

    # 同行并排的左右两栏，或上下分段的「名称 / 税号」。保持公司名称内部空格。
    name = r"(?:单位)?名称\s*:\s*([^\n]+?)" + (
        r"(?=\s*(?:(?:销(?:售)?方|购(?:买)?方)(?:信息)?\s*|名称\s*:|"
        r"统一社会信用代码|纳税人识别号|税号\s*:|地址[、,，]|开户行|$|\n))")
    tax = r"(?:统一社会信用代码\s*[/／]?\s*(?:纳税人识别号)?|纳税人识别号|税号)\s*:?\s*([0-9A-Za-z]{8,24})"
    header = re.split(r"项目名称|货物或应税|商品名称|商品摘要|不含税金额", text)[0]
    sides = ("购(?:买)?方", "销(?:售)?方")
    for attr, pattern in (("name", name), ("tax_id", tax)):
        values = re.findall(r"(?<!项目)(?<!商品)" + pattern, header)
        for i, side in enumerate(("buyer", "seller")):
            explicit = _capture(sides[i] + r"(?:信息)?[ :\n]*" + pattern, header)
            fields[side + "_" + attr] = explicit or (values[i].strip() if i < len(values) else "")
    items = re.findall(r"(?:项目名称|商品名称|商品摘要|货物或应税劳务[、,]?服务名称)\s*:\s*([^\n]+)", text)
    if not items:
        items = re.findall(r"(\*[^*\n]{1,30}\*[^\n]*?)(?=\s{2,}|\s+[-\d¥￥]|\n|$)", text)
    if not items:
        item = _capture(r"(?:项目名称|货物或应税劳务[、,]?服务名称)[^\n]*\n\s*([^\n]+)", text)
        if item and "合计" not in item:
            items = [re.split(r"\s{2,}|\s+\d", item)[0]]
    fields["item_summary"] = "、".join(dict.fromkeys(
        re.split(r"\s+\d+(?:\.\d+)?\s*%", i)[0].strip() for i in items))
    for attr, label in (
        ("amount_excl_tax", r"不含税金额|金额合计|合计金额"),
        ("tax_amount", r"合计税额|税额合计|税额(?=[ \t]*(?::|[¥￥0-9]))"),
        ("total_amount", r"小写[)）]?|价税合计(?:[（(]小写[）)])?|含税总额"),
    ):
        fields[attr] = _capture(r"(?:" + label + r")\s*:?\s*(" + CASH + ")", text).replace(" ", "")
    pair = re.search(r"(?<![价税额])合计\s*:?\s*(" + CASH + r")(?:\s+|(?=[¥￥]))(" + CASH + ")", text)
    if pair:
        for attr, value in zip(("amount_excl_tax", "tax_amount"), pair.groups()):
            if not fields[attr]:
                fields[attr] = value.replace(" ", "")
    return {k: v for k, v in fields.items() if v}


def _pdf(data: bytes) -> tuple[dict, str, int]:
    with PDF_LOCK, fitz.open(stream=data, filetype="pdf") as doc:
        if doc.needs_pass or not 1 <= len(doc) <= 40:
            raise ValueError("加密、空文件或页数超限")
        text = "\n".join(p.get_text() for p in doc)
        fields = text_fields(text)
        if len(fields) < 10:
            try:
                with pdfplumber.open(io.BytesIO(data)) as alternate:
                    layout = "\n".join(page.extract_text() or "" for page in alternate.pages)
            except Exception:
                layout = ""
            if layout:
                other = text_fields(layout)
                if len(other) > len(fields):
                    text, fields = layout, other
        return fields, text, len(doc)


def _scan_page(data: bytes, page_index: int) -> bytes:
    with PDF_LOCK, fitz.open(stream=data, filetype="pdf") as doc:
        page = doc[page_index]
        scale = min(2.8, 2000 / max(page.rect.width, page.rect.height))
        return page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False).tobytes("png")


def _record(name: str, ext: str, method: str, values: dict, text: str) -> InvoiceRecord:
    values = dict(values)
    values["invoice_date"] = parse_date(values.get("invoice_date"))
    for key in ("amount_excl_tax", "tax_amount", "total_amount"):
        values[key] = money(values.get(key))
    return InvoiceRecord(name, ext, method, **values, raw_text_snippet=text[:1600])


def parse_invoice(file_name: str, data: bytes, vision: Vision | None = None) -> InvoiceRecord:
    """不传 vision 时完全离线。单个损坏文件不会中断整个批次。"""
    ext = Path(file_name).suffix.lstrip(".").upper()
    manual = InvoiceRecord(file_name, ext, "人工")
    try:
        if not data or len(data) > 20 * 1024**2:
            raise ValueError("文件为空或过大")
        if ext == "XML":
            fields, text = parse_xml(data)
            return _record(file_name, ext, "XML", fields, text)
        if ext == "OFD":
            fields, text = parse_ofd(data)
            return _record(file_name, ext, "OFD", {**text_fields(text), **fields}, text or str(fields))
        pages = 1
        if ext == "PDF":
            fields, text, pages = _pdf(data)
            if text.strip():
                result = _record(file_name, ext, "PDF文本", fields, text)
                if pages > 1:
                    result.needs_confirmation = True
                    result.notice = "多页 PDF，请核对是否只有一张发票及总金额"
                return result
        elif ext not in ("PNG", "JPG", "JPEG", "BMP", "WEBP"):
            raise ValueError("不支持此格式")
    except Exception:
        manual.notice = "文件损坏、受保护、超限或含冲突信息，请检查原件并人工补录"
        return manual
    if not (vision and vision.ready):
        if not ocr.available():
            manual.notice = "本机未安装离线 OCR，请安装 requirements-local.txt 或按原件人工补录"
            return manual
        try:
            text = "\n".join(ocr.recognize(_scan_page(data, i) if ext == "PDF" else data)
                             for i in range(pages))
            manual.raw_text_snippet = text[:1600]
            if not text.strip():
                manual.notice = "OCR 未读到清晰文字，请换清晰原件或人工补录"
                return manual
            fields = text_fields(text)
            result = _record(file_name, ext, "本地OCR", fields, text)
            result.needs_confirmation = True
            result.notice = ("多页扫描件，请核对是否为同一张发票及全部金额" if pages > 1
                             else "OCR 待核对，请对照原件确认票号、税号和金额")
            return result
        except ValueError as exc:
            manual.notice = ("发现多个发票号码，请按票拆分后重新导入" if "多个票号" in str(exc)
                             else "OCR 无法读取此原件，请检查图片或人工补录")
        except Exception:
            manual.notice = "本地 OCR 未能完成，请检查离线依赖或人工补录"
        return manual
    try:
        image = _scan_page(data, 0) if ext == "PDF" else data
        fields = vision.read(image)
        result = _record(file_name, ext, "视觉AI", fields, str(fields))
        result.needs_confirmation = True
        result.notice = ("仅识别第一页，请核对全部页面" if pages > 1 else "视觉识别结果待人工核对")
        return result
    except Exception:
        manual.notice = "视觉识别失败或返回格式异常，请人工补录"
        return manual
