"""生成九张虚构票据，演示用 SQLite 与正式库始终分离。"""
from __future__ import annotations

import io
import sys
import zipfile
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET

import fitz

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.db import Ledger
from src.models import DEMO_BUYER, DEMO_TAX_ID, ROOT, InvoiceRecord, Source
from src.parser import PDF_LOCK, parse_invoice

EXAMPLES = [
    ("技术服务", "pdf", "10002351", "杭州青禾信息技术有限公司", "技术服务费", "600.00", 6),
    ("办公耗材", "xml", "20008210", "宁波一笺文具有限公司", "办公用纸", "200.00", 13),
    ("市内交通", "ofd", "30004800", "绍兴远行客运有限公司", "旅客运输服务", "100.00", 9),
    ("重复提交", "pdf", "10002351", "杭州青禾信息技术有限公司", "技术服务费", "600.00", 6),
    ("抬头有误", "xml", "40001001", "杭州山岚广告有限公司", "图文制作费", "300.00", 6),
    ("上年住宿", "pdf", "50005612", "金华白露旅店有限公司", "住宿费", "400.00", 6),
    ("连号采购", "pdf", "60001881", "杭州松石商贸有限公司", "文件收纳盒", "80.00", 13),
    ("连号超额", "ofd", "60001882", "杭州松石商贸有限公司", "茅台酒、购物卡", "2600.00", 13),
    ("已报销", "pdf", "70000032", "湖州知味餐饮有限公司", "餐饮服务", "350.00", 6),
]


def specimens(today: date) -> list[InvoiceRecord]:
    rows = []
    for i, (label, ext, suffix, seller, item, net, rate) in enumerate(EXAMPLES, 1):
        day = max(today.replace(month=1, day=1), today - timedelta(days=(i - 1) % 3))
        if i == 6:
            day = date(today.year - 1, 6, 8)
        amount = Decimal(net)
        tax = (amount * rate / 100).quantize(Decimal("0.01"))
        rows.append(InvoiceRecord(
            f"{i:02d}_{label}.{ext}", ext.upper(), "PDF文本" if ext == "pdf" else ext.upper(),
            f"{day.year % 100:02d}3300000000{suffix}", day,
            DEMO_BUYER if i != 5 else "杭州云杉科有限公司",
            DEMO_TAX_ID if i != 5 else DEMO_TAX_ID[:-1] + "Y",
            seller, "91330100MA" + suffix[0] + "001239X", item, amount, tax, amount + tax,
        ))
    return rows


def invoice_xml(r: InvoiceRecord, rate: int) -> bytes:
    root = ET.Element("EInvoice", xmlns="urn:example:einvoice")
    def group(name, **values):
        node = ET.SubElement(root, name)
        for key, value in values.items():
            ET.SubElement(node, key).text = str(value)
    group("Header", EInvoiceNumber=r.invoice_number, IssueTime=r.invoice_date, Remark="虚构演示，禁止报销")
    group("BuyerInformation", BuyerName=r.buyer_name, BuyerTaxpayerIdNum=r.buyer_tax_id)
    group("SellerInformation", SellerName=r.seller_name, SellerTaxpayerIdNum=r.seller_tax_id)
    group("ItemInformation", ItemName=r.item_summary, TaxRate=Decimal(rate) / 100)
    group("Total", TotalAmWithoutTax=r.amount_excl_tax, TotalTaxAm=r.tax_amount,
          TotalTaxIncludedAmount=r.total_amount)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def lines(r: InvoiceRecord) -> list[str]:
    return [
        f"发票号码：{r.invoice_number}", f"开票日期：{r.invoice_date:%Y年%m月%d日}",
        f"购买方名称：{r.buyer_name}", f"纳税人识别号：{r.buyer_tax_id}",
        f"销售方名称：{r.seller_name}", f"纳税人识别号：{r.seller_tax_id}",
        f"项目名称：{r.item_summary}", f"不含税金额：{r.amount_excl_tax}",
        f"税额：{r.tax_amount}", f"价税合计（小写）：￥{r.total_amount}",
    ]


def invoice_pdf(r: InvoiceRecord, rate: int) -> bytes:
    ink, accent, muted = (0.10, 0.18, 0.24), (0.62, 0.22, 0.13), (0.34, 0.40, 0.47)
    with PDF_LOCK, fitz.open() as pdf:
        page = pdf.new_page(width=720, height=424)
        def put(x, y, text, size=12, color=ink):
            page.insert_text((x, y), text, fontname="china-s", fontsize=size, color=color)
        def rule(x1, y1, x2, y2):
            page.draw_line((x1, y1), (x2, y2), color=accent, width=0.65)
        put(30, 40, "电子发票（普通发票）", 22, accent)
        rule(30, 49, 251, 49)
        rule(30, 52, 251, 52)
        put(31, 76, "模拟票样   /   仅供测试", 11, muted)
        values = lines(r)
        put(373, 41, values[0], 12)
        put(373, 66, values[1], 12)
        page.draw_rect((28, 96, 692, 362), color=accent, width=0.8)
        for y in (178, 211, 277, 316):
            rule(28, y, 692, y)
        rule(360, 96, 360, 178)
        for i, x in ((2, 41), (4, 373)):
            put(x, 128, values[i])
            put(x, 155, values[i + 1])
        put(41, 200, "应税项目", 11, accent)
        put(393, 200, "税率", 11, accent)
        put(552, 200, "金额（元）", 11, accent)
        put(41, 245, values[6], 13)
        put(393, 245, f"{rate}%")
        put(552, 245, str(r.amount_excl_tax))
        put(41, 302, values[7])
        put(393, 302, values[8])
        put(41, 345, values[9], 15, accent)
        put(29, 393, "备注：本票据及交易信息均为虚构，不可用于报销或抵扣。", 11, muted)
        return pdf.tobytes(garbage=4, deflate=True)


def invoice_ofd(r: InvoiceRecord, rate: int) -> bytes:
    buf = io.BytesIO()
    ns = 'xmlns="http://www.ofdspec.org/2016"'
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("OFD.xml", f'<OFD {ns} Version="1.0" DocType="OFD"><DocBody>'
                   '<DocInfo><DocID>00000000000000000000000000000001</DocID></DocInfo>'
                   '<DocRoot>Doc_0/Document.xml</DocRoot></DocBody></OFD>')
        z.writestr("Doc_0/Document.xml", f'<Document {ns}><CommonData><MaxUnitID>50</MaxUnitID>'
                   '<PageArea><PhysicalBox>0 0 210 148</PhysicalBox></PageArea>'
                   '<PublicRes>PublicRes.xml</PublicRes></CommonData><Pages>'
                   '<Page ID="1" BaseLoc="Pages/Page_0/Content.xml"/></Pages>'
                   '<Attachments>Attachments.xml</Attachments></Document>')
        z.writestr("Doc_0/PublicRes.xml", f'<Res {ns} BaseLoc="Res"><Fonts>'
                   '<Font ID="2" FontName="SimSun"/></Fonts></Res>')
        z.writestr("Doc_0/Attachments.xml", f'<Attachments {ns}><Attachment ID="4" Name="发票">'
                   '<FileLoc>Attachments/invoice.xml</FileLoc></Attachment></Attachments>')
        z.writestr("Doc_0/Attachments/invoice.xml", invoice_xml(r, rate))
        objects = "".join(
            f'<TextObject ID="{i + 10}" Boundary="10 {8 + i * 11} 190 10" Font="2" Size="4">'
            f'<TextCode X="0" Y="6">{value}</TextCode></TextObject>'
            for i, value in enumerate(["电子发票（模拟票样，禁止报销）", *lines(r), f"税率：{rate}%"]))
        z.writestr("Doc_0/Pages/Page_0/Content.xml", f'<Page {ns}><Content><Layer ID="3">'
                   f'{objects}</Layer></Content></Page>')
    return buf.getvalue()


def samples(today: date | None = None) -> list[Source]:
    make = {"PDF": invoice_pdf, "OFD": invoice_ofd, "XML": invoice_xml}
    return [Source(r.file_name, make[r.file_type](r, spec[-1]))
            for r, spec in zip(specimens(today or date.today()), EXAMPLES)]


def seed_demo(ledger: Ledger, today: date | None = None) -> None:
    today = today or date.today()
    r = specimens(today)[-1]
    if not ledger.find(r.invoice_number):
        ledger.insert_many([replace(r, file_name="历史_餐饮.pdf")], "DEMO-001",
                           imported_at=datetime.combine(r.invoice_date, time(9, 30)))


def main():
    folder = ROOT / "data/samples"
    folder.mkdir(parents=True, exist_ok=True)
    today = date.today()
    for source, expected in zip(samples(today), specimens(today)):
        actual = parse_invoice(source.name, source.data)
        if replace(actual, raw_text_snippet="") != expected:
            raise ValueError(f"{source.name} 回读不符 {actual!r}")
        (folder / source.name).write_bytes(source.data)
        print(source.name, actual.invoice_number, actual.seller_name, actual.total_amount)
    demo = Ledger(ROOT / "data/demo_ledger.db")
    demo.clear()
    seed_demo(demo, today)
    print(f"已生成 {len(EXAMPLES)} 张样例，中文及全部字段回读一致。演示库预置 1 条。")


if __name__ == "__main__":
    main()
