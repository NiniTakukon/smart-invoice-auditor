import io
from decimal import Decimal

import fitz
import pytest
import requests
from PIL import Image

from scripts.generate_samples import lines
from src import ocr
from src.auditor import WARN, Rules, audit
from src.exporter import preview
from src.parser import parse_invoice


def scan(image):
    with fitz.open() as doc:
        p = doc.new_page(width=720, height=424)
        p.insert_image(p.rect, stream=image)
        return doc.tobytes()


def test_layout_groups_boxes_and_normalizes_digits():
    def box(x, y, value):
        return [[(x, y), (x + 50, y), (x + 50, y + 18), (x, y + 18)], value, 0.99]
    boxes = [box(320, 23, "税额：６．００"), box(8, 23, "不含税金额：１００．００"),
             box(3, 1, "发票号码：０００１２３４５"), box(8, 48, "价税合计：￥１０６．００")]
    assert ocr.layout_text(boxes).splitlines() == [
        "发票号码：00012345", "不含税金额：100.00  税额：6.00", "价税合计：￥106.00"
    ]


def test_ocr_batch_does_not_send_files(monkeypatch, png, sources, valid, ledger, today):
    def forbidden(*args, **kwargs):
        pytest.fail("本地 OCR 不应外发数据")
    calls = []
    def recognize(data):
        calls.append(data)
        return "\n".join(lines(valid))

    monkeypatch.setattr(requests.sessions.Session, "request", forbidden)
    monkeypatch.setattr(ocr, "available", lambda: True)
    monkeypatch.setattr(ocr, "recognize", recognize)
    for s in sources:
        parse_invoice(s.name, s.data)
    assert not calls
    for ext in ("png", "jpg", "bmp", "webp", "pdf"):
        r = parse_invoice(f"file.{ext}", scan(png) if ext == "pdf" else png)
        assert r.parse_method == "本地OCR" and r.needs_confirmation
        assert r.invoice_number == valid.invoice_number and r.buyer_tax_id == valid.buyer_tax_id
        assert r.total_amount == Decimal("636.00")
        assert audit([r], Rules(), ledger, today=today)[0].status == WARN
    assert len(calls) == 5


@pytest.mark.parametrize("unreadable", ["", "发票号码：00000001\n发票号码：00000002"])
def test_ocr_empty_or_conflicting_numbers(monkeypatch, png, unreadable):
    monkeypatch.setattr(ocr, "available", lambda: True)
    monkeypatch.setattr(ocr, "recognize", lambda data: unreadable)
    r = parse_invoice("bad.png", png)
    assert r.parse_method == "人工" and r.notice and r.invoice_number == ""
    assert r.total_amount is None


@pytest.mark.skipif(not ocr.available(), reason="公开演示环境不安装本机 OCR 模型")
def test_real_offline_ocr(sources, valid, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("本地 OCR 不应访问网络")
    monkeypatch.setattr(requests.sessions.Session, "request", forbidden)
    image = preview(sources[0].data)
    jpg = io.BytesIO()
    Image.open(io.BytesIO(image)).save(jpg, "JPEG", quality=92)
    for name, data in [("picture.png", image), ("photo.jpg", jpg.getvalue()), ("scan.pdf", scan(image))]:
        r = parse_invoice(name, data)
        assert r.parse_method == "本地OCR" and r.needs_confirmation
        for attr in ("invoice_number", "invoice_date", "buyer_name", "buyer_tax_id", "seller_name",
                     "seller_tax_id", "item_summary", "amount_excl_tax", "tax_amount", "total_amount"):
            assert getattr(r, attr) == getattr(valid, attr), (name, attr, r.raw_text_snippet)
