from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from .db import Ledger
from .models import DEMO_BUYER, DEMO_TAX_ID, InvoiceRecord, money

PASS, WARN, REJECT = "PASS 通过", "WARN 需复核", "REJECT 驳回"
SENSITIVE = ("烟", "酒", "茅台", "礼品卡", "购物卡", "美容", "保健品", "超市日用品")


@dataclass(frozen=True)
class Rules:
    buyer_name: str = DEMO_BUYER
    buyer_tax_id: str = DEMO_TAX_ID
    max_days: int = 90
    max_total: Decimal = Decimal("2000.00")
    keywords: tuple[str, ...] = SENSITIVE

    def __post_init__(self):
        if not self.buyer_name.strip() or not self.buyer_tax_id.strip():
            raise ValueError("请填写企业标准抬头和纳税人识别号")
        if self.max_days < 0 or money(self.max_total) is None or self.max_total < 0:
            raise ValueError("请检查超期天数与金额上限，金额精确到分")


@dataclass
class Result:
    record: InvoiceRecord
    status: str
    reasons: list[str]


def _compare(actual: str, expected: str, fail: str) -> str | None:
    if actual == expected:
        return None
    compact = lambda s: re.sub(r"\s", "", s)
    brackets = str.maketrans("（）", "()")
    a, b = compact(actual), compact(expected)
    details = []
    if a.translate(brackets) == b.translate(brackets):
        if actual.translate(brackets) != expected.translate(brackets):
            details.append("含多余空格或空白差异")
        if a != b:
            details.append("全半角括号差异")
    return fail + ("（" + "、".join(details) + "）" if details else "")


def audit(records: list[InvoiceRecord], rules: Rules, ledger: Ledger,
          *, today: date | None = None) -> list[Result]:
    today = today or date.today()
    history = ledger.lookup(r.invoice_number for r in records)
    first = {}
    groups = defaultdict(set)
    for r in records:
        if re.fullmatch(r"(?:[0-9]{8}|[0-9]{20})", r.invoice_number):
            number = int(r.invoice_number)
            for group in (r.seller_tax_id, r.seller_name):
                if group:
                    groups[group, len(r.invoice_number)].add(number)

    results = []
    for r in records:
        errors, warnings = [], []
        n = r.invoice_number
        if not re.fullmatch(r"(?:[0-9]{8}|[0-9]{20})", n):
            errors.append("发票号码缺失或格式错误（需 8 或 20 位）")
        if n:
            if n in first:
                errors.append(f"本批次重复，首次提交 #{first[n][0]} {first[n][1]}（{today}）")
            first.setdefault(n, (len(results) + 1, r.file_name))
            if n in history:
                h = history[n]
                errors.append(f"历史重复，首次报销 {h['imported_at'][:10]}，{h['file_name']}，批次 {h['batch']}")
        for reason in (
            _compare(r.buyer_name, rules.buyer_name, "购方名称不匹配" if r.buyer_name else "购方名称缺失"),
            _compare(r.buyer_tax_id, rules.buyer_tax_id, "购方税号缺失或错误"),
        ):
            if reason:
                errors.append(reason)
        for label, value in (("销方名称", r.seller_name), ("销方税号", r.seller_tax_id),
                             ("商品摘要", r.item_summary)):
            if not value.strip():
                errors.append(label + "缺失")
        if r.invoice_date is None:
            errors.append("开票日期缺失或无效")
        else:
            days = (today - r.invoice_date).days
            if days < 0:
                warnings.append("开票日期晚于当前日期")
            if r.invoice_date.year < today.year:
                warnings.append("跨年发票")
            if days > rules.max_days:
                warnings.append(f"超期，已开票 {days} 天（上限 {rules.max_days} 天）")
        amounts = [money(v) for v in (r.amount_excl_tax, r.tax_amount, r.total_amount)]
        for label, amount in zip(("不含税金额", "税额", "价税合计"), amounts):
            if amount is None:
                errors.append(label + "缺失或无效")
        if None not in amounts:
            diff = abs(amounts[0] + amounts[1] - amounts[2])
            if diff > Decimal("0.02"):
                errors.append(f"价税勾稽不符，差额 ¥{diff:,.2f}")
        if amounts[2] is not None and amounts[2] > rules.max_total:
            warnings.append(f"单笔超额，超过 ¥{rules.max_total:,.2f}")
        if re.fullmatch(r"(?:[0-9]{8}|[0-9]{20})", n):
            numbers = groups[r.seller_tax_id, len(n)] | groups[r.seller_name, len(n)]
            neighbors = [str(v).zfill(len(n)) for v in (int(n) - 1, int(n) + 1) if v in numbers]
            if neighbors:
                warnings.append("同一销方连号，请核实拆单风险，关联 " + "、".join(neighbors))
        hits = [k for k in rules.keywords if k and k in r.item_summary]
        if hits:
            warnings.append("敏感消费类目：" + "、".join(hits))
        if r.needs_confirmation:
            warnings.append(r.notice or "识别结果待人工核对")
        results.append(Result(r, REJECT if errors else WARN if warnings else PASS, errors + warnings))
    return results
