"""XML 与 OFD 原生字段读取，不解压到磁盘。"""
from __future__ import annotations

import io
import re
import zipfile
from collections import defaultdict
from xml.etree import ElementTree as ET

from defusedxml.ElementTree import fromstring

ALIASES = {
    "invoice_number": "EInvoiceNumber InvoiceNumber InvoiceNo EInvoiceNo InvoNo DigitalInvoiceNumber FPHM 发票号码 发票号",
    "invoice_date": "IssueTime IssueDate InvoiceDate InvoDate DateOfIssue KPRQ 开票日期 开票时间",
    "buyer_name": "BuyerName PurchaserName BuyerTaxpayerName GFMC GHDWMC 购买方名称 购方名称",
    "buyer_tax_id": "BuyerTaxpayerIdNum BuyerTaxpayerID BuyerTaxpayerIdNumber BuyerTaxID BuyerTaxNo BuyerIdNum PurchaserTaxID GFSBH GFNSRSBH 购买方纳税人识别号 购方税号",
    "seller_name": "SellerName SalesName SellerTaxpayerName XFMC XHDWMC 销售方名称 销方名称",
    "seller_tax_id": "SellerTaxpayerIdNum SellerTaxpayerID SellerTaxpayerIdNumber SellerTaxID SellerTaxNo SellerIdNum SalesTaxID XFSBH XFNSRSBH 销售方纳税人识别号 销方税号",
    "item_summary": "ItemName GoodsName GoodsOrServiceName GoodsServicesName ProductName ServiceName ProjectName ItemSummary HWMC XMMC SPMC 项目名称 商品名称 货物或应税劳务服务名称",
    "amount_excl_tax": "TotalAmWithoutTax TotalAmountWithoutTax TotalAmountExclTax TaxExclusiveAmount AmountExclTax AmountWithoutTax TotalNetAmount TotalAm HJJE 合计金额 不含税金额",
    "tax_amount": "TotalTaxAm TotalTaxAmount TaxTotal TotalTax HJSE 合计税额 税额",
    "total_amount": "TotalTax-includedAmount TotalAmWithTax TotalAmountWithTax TotalAmountIncludingTax TaxInclusiveAmount AmountIncludingTax AmountWithTax TotalWithTax JSHJ JSHJXX 价税合计 价税合计小写",
}


def tag(name: str) -> str:
    return re.sub(r"[-_\s]", "", name.split("}")[-1]).lower()


def xml_fields(root: ET.Element) -> dict:
    values = defaultdict(list)
    def visit(node, side="", detail=False, depth=0):
        if depth > 80:
            raise ValueError("XML 层数过多")
        key = tag(node.tag)
        if key in ("buyer", "buyerinformation", "purchaser", "buyerinfo", "购买方"):
            side = "buyer"
        if key in ("seller", "sellerinformation", "sellerinfo", "销售方"):
            side = "seller"
        detail = detail or key in ("item", "items", "iteminformation", "details", "detail",
                                     "goodsinformation", "invoiceline", "mx", "明细")
        if key in ("customdata", "meta", "field", "property"):
            key = tag(node.get("Name") or node.get("name") or key)
        val = node.text or node.get("Value") or ""
        if not len(node) and val.strip():
            if side and key in ("name", "taxpayeridnum", "taxpayerid", "taxid", "taxno"):
                key = side + key
            if detail and key == "name":
                key = "itemname"
            if not detail or key in ITEM_TAGS:
                values[key].append(val)
        for child in node:
            visit(child, side, detail, depth + 1)

    visit(root)
    result = {}
    for field, aliases in ALIASES.items():
        for alias in aliases.split():
            options = list(dict.fromkeys(values.get(tag(alias), [])))
            if options:
                if field == "item_summary":
                    result[field] = "、".join(options)
                elif len(options) == 1:
                    result[field] = options[0]
                else:
                    raise ValueError("同一文件含冲突字段")
                break
    if len(values["totalamount"]) == 1:
        field = "amount_excl_tax" if "total_amount" in result else "total_amount"
        result.setdefault(field, values["totalamount"][0])
    for field, key in [("tax_amount", "taxamount"), ("amount_excl_tax", "amount")]:
        if field not in result and len(values[key]) == 1:
            result[field] = values[key][0]
    return result


ITEM_TAGS = {tag(x) for x in ALIASES["item_summary"].split()}


def parse_xml(data: bytes) -> tuple[dict, str]:
    if len(data) > 8_000_000:
        raise ValueError("XML 文件过大")
    root = fromstring(data, forbid_dtd=True)
    return xml_fields(root), " | ".join(t.strip() for t in root.itertext() if t.strip())[:1600]


def page_text(root: ET.Element) -> str:
    positions = []
    for obj in root.iter():
        if tag(obj.tag) != "textobject":
            continue
        boundary = obj.get("Boundary", "0 0").split()
        x, y = map(float, boundary[:2])
        for child in obj.iter():
            if tag(child.tag) == "textcode" and child.text:
                positions.append((y + float(child.get("Y", 0)), x + float(child.get("X", 0)), child.text))
    if not positions or len({(y, x) for y, x, _ in positions}) == 1:
        return "\n".join(n.text for n in root.iter() if tag(n.tag) == "textcode" and n.text)
    rows = []
    baseline = None
    for y, x, value in sorted(positions):
        if baseline is None or y - baseline > 1.2:
            baseline = y
            rows.append([])
        rows[-1].append((x, value))
    return "\n".join("  ".join(t for _, t in sorted(row)) for row in rows)


def parse_ofd(data: bytes) -> tuple[dict, str]:
    fields, pages = {}, []
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        members = [m for m in archive.infolist() if m.filename.lower().endswith(".xml")]
        if len(members) > 300 or sum(m.file_size for m in members) > 24_000_000:
            raise ValueError("OFD 解压超限")
        for member in members:
            if member.file_size > 8_000_000:
                raise ValueError("OFD 内 XML 过大")
            root = fromstring(archive.read(member), forbid_dtd=True)
            native = xml_fields(root)
            for key, val in native.items():
                if key in fields and fields[key] != val:
                    raise ValueError("OFD 包含冲突字段")
                fields[key] = val
            lines = page_text(root)
            if lines:
                pages.append(lines)
    return fields, "\n".join(pages)
