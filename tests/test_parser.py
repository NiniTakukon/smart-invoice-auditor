import io
import json
import zipfile
from dataclasses import replace
from datetime import date
from decimal import Decimal

import fitz
import pytest
import requests

from scripts.generate_samples import specimens
from src.models import money, parse_date
from src.parser import parse_invoice, text_fields
from src.vision import FIELDS, Vision


@pytest.mark.parametrize("index", range(9))
def test_all_native_fields(index, today, sources):
    src = sources[index]
    parsed = parse_invoice(src.name, src.data)
    assert replace(parsed, raw_text_snippet="") == specimens(today)[index]
    assert parsed.raw_text_snippet
    assert isinstance(parsed.total_amount, Decimal)


def test_xml_namespaces_scoped_tags():
    raw = """<x:Invoice xmlns:x="urn:test"><FPHM>00123456</FPHM><KPRQ>20250102</KPRQ>
        <Buyer><Name>云杉（杭州） 有限公司</Name><TaxID>00112233</TaxID></Buyer>
        <Seller><Name>青禾</Name><TaxID>99887766</TaxID></Seller>
        <Items><Item><Name>纸张</Name><Amount>5</Amount></Item>
        <Item><Name>墨水</Name><Amount>10</Amount></Item></Items>
        <HJJE>15.00</HJJE><HJSE>0</HJSE><JSHJ>15</JSHJ></x:Invoice>"""
    r = parse_invoice("电子.XML", raw.encode())
    assert r.invoice_number == "00123456" and r.invoice_date == date(2025, 1, 2)
    assert r.buyer_name == "云杉（杭州） 有限公司" and r.seller_name == "青禾"
    assert r.item_summary == "纸张、墨水"
    assert r.amount_excl_tax == Decimal("15.00") and r.tax_amount == Decimal("0.00")


def test_ofd_layout_only(sources, today):
    out = io.BytesIO()
    name = "Doc_0/Pages/Page_0/Content.xml"
    with zipfile.ZipFile(io.BytesIO(sources[2].data)) as src, zipfile.ZipFile(out, "w") as dest:
        dest.writestr(name, src.read(name))
    result = parse_invoice(sources[2].name, out.getvalue())
    assert replace(result, raw_text_snippet="") == specimens(today)[2]


def test_pdf_two_columns_and_traditional_number():
    raw = """发票代码：123456789012   发票号码：00000102
    开票日期：2025 年 1 月 2 日
    名 称：甲方（北京）科技有限公司     名 称：乙方集团
    统一社会信用代码/纳税人识别号：1234567890    纳税人识别号：9876543210
    项目名称   单价  数量  金额   税率  税额
    *办公用品*墨水  1000.00 1
    合 计 ￥1,000.00   ￥130.00
    价税合计（大写）壹仟壹佰叁拾元整  （小写）￥1,130.00"""
    fields = text_fields(raw)
    assert fields["invoice_number"] == "00000102"
    assert fields["buyer_name"] == "甲方（北京）科技有限公司"
    assert fields["seller_name"] == "乙方集团"
    assert fields["seller_tax_id"] == "9876543210"
    assert fields["invoice_date"] == "2025年1月2日"
    assert fields["item_summary"] == "*办公用品*墨水"
    assert [money(fields[k]) for k in FIELDS[-3:]] == [Decimal("1000"), Decimal("130"), Decimal("1130")]


@pytest.mark.parametrize("value", [None, "", "NaN", "1,2.00", "0.001", 1.2, "Inf", "1e6", "12%"])
def test_ambiguous_amount_is_missing(value):
    assert money(value) is None


def test_invoice_digits_and_dates():
    assert text_fields("发 票 号 码 ： 0 0 0 1 2 3 4 5")["invoice_number"] == "00012345"
    assert "invoice_number" not in text_fields("发票号码：1234567890123456789")
    assert parse_date("20240229") == date(2024, 2, 29)
    assert parse_date("2025-02-29") is None
    assert parse_date("202501") is None


def test_alternate_amount_labels_and_zero_tax():
    r = parse_invoice("zero.xml", b"<Invoice><TotalAmount>12</TotalAmount><TaxAmount>0</TaxAmount>"
                      b"<AmountWithTax>12</AmountWithTax></Invoice>")
    assert r.amount_excl_tax == r.total_amount == Decimal("12.00")
    assert r.tax_amount == Decimal("0.00")


@pytest.mark.parametrize(("name", "data"), [
    ("bad.pdf", b"broken"), ("bad.ofd", b"broken"),
    ("xxe.xml", b'<!DOCTYPE x [<!ENTITY e "123">]><x>&e;</x>'),
    ("bad.xml", b"<i><FPHM>1</FPHM><FPHM>2</FPHM></i>")])
def test_invalid_input_falls_back(name, data):
    r = parse_invoice(name, data)
    assert r.parse_method == "人工" and r.notice and r.total_amount is None


def mock_config(valid):
    raw = json.dumps({k: str(getattr(valid, k)) for k in FIELDS})
    return Vision("", "", "", raw)


def test_no_network_for_native_or_unconfigured(monkeypatch, png, sources):
    monkeypatch.setattr("src.ocr.available", lambda: False)
    def forbid(*args, **kwargs):
        pytest.fail("不应调用网络")
    monkeypatch.setattr(requests, "post", forbid)
    config = Vision("secret", "https://example.invalid", "mock")
    for src in sources:
        assert parse_invoice(src.name, src.data, config).parse_method not in ("视觉AI", "人工")
    assert parse_invoice("a.png", png).parse_method == "人工"
    with fitz.open() as doc:
        doc.new_page().insert_text((10, 20), "incomplete invoice")
        assert parse_invoice("b.pdf", doc.tobytes(), config).parse_method == "PDF文本"


def test_scan_and_picture_mock(png, valid, monkeypatch):
    monkeypatch.setattr("src.ocr.available", lambda: False)
    with fitz.open() as doc:
        page = doc.new_page()
        page.insert_image(page.rect, stream=png)
        data = doc.tobytes()
    assert parse_invoice("scan.pdf", data).parse_method == "人工"
    for name, image in [("scan.pdf", data), ("photo.png", png)]:
        r = parse_invoice(name, image, mock_config(valid))
        assert r.parse_method == "视觉AI" and r.needs_confirmation
        assert r.total_amount == valid.total_amount
        assert r.invoice_number == valid.invoice_number


def test_vision_transport_strict_json(monkeypatch, png, valid):
    def fake(url, **kwargs):
        assert url == "https://example.invalid/v1/chat/completions"
        assert kwargs["json"]["response_format"] == {"type": "json_object"}
        assert kwargs["json"]["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/png;")
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps({"choices": [{"message": {"content": mock_config(valid).mock}}]}).encode()
        return response
    monkeypatch.setattr(requests, "post", fake)
    assert parse_invoice("a.png", png, Vision("key", "https://example.invalid/v1", "model")).needs_confirmation
    assert parse_invoice("a.png", png, Vision("", "", "", "{}")).parse_method == "人工"
