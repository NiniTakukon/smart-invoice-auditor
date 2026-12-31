from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEMO_BUYER = "杭州云杉科技有限公司"
DEMO_TAX_ID = "91330106MA2B12345X"
CENT = Decimal("0.01")
ZERO = Decimal("0.00")


def money(value: str | int | Decimal | None) -> Decimal | None:
    """只接受明确的分或更高单位。空白、坏千分位、浮点和非有限值都不能当 0。"""
    if value is None or isinstance(value, float):
        return None
    text = str(value).strip().lstrip("¥￥").strip().replace("−", "-")
    if not re.fullmatch(r"[+-]?(?:[0-9]{1,14}|[0-9]{1,3}(?:,[0-9]{3}){1,4})(?:\.[0-9]{1,2}0*)?", text):
        return None
    return Decimal(text.replace(",", "")).quantize(CENT)


def parse_date(value: str | date | None) -> date | None:
    if isinstance(value, date):
        return value
    text = (value or "").strip()
    if re.fullmatch(r"[0-9]{8}", text):
        text = f"{text[:4]}-{text[4:6]}-{text[6:]}"
    match = re.fullmatch(
        r"(\d{4})[-./年](\d{1,2})[-./月](\d{1,2})日?(?:[ T]\d{2}:\d{2}.*)?", text
    )
    if match:
        try:
            return date(*map(int, match.groups()))
        except ValueError:
            pass
    return None


@dataclass
class InvoiceRecord:
    file_name: str
    file_type: str
    parse_method: str
    invoice_number: str = ""
    invoice_date: date | None = None
    buyer_name: str = ""
    buyer_tax_id: str = ""
    seller_name: str = ""
    seller_tax_id: str = ""
    item_summary: str = ""
    amount_excl_tax: Decimal | None = None
    tax_amount: Decimal | None = None
    total_amount: Decimal | None = None
    raw_text_snippet: str = ""
    notice: str = ""
    needs_confirmation: bool = False


@dataclass(frozen=True)
class Source:
    name: str
    data: bytes


def issue_order(records: list[InvoiceRecord]) -> list[int]:
    """最新开票日优先，同日保持导入顺序，缺少日期的记录放在最后。"""
    return sorted(range(len(records)), key=lambda i: (
        records[i].invoice_date is not None, records[i].invoice_date or date.min
    ), reverse=True)
