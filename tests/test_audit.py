import sqlite3
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from src.auditor import PASS, REJECT, WARN, Rules, audit
from src.db import Ledger


def reasons(result):
    return " ".join(result.reasons)


def test_all_scenarios(results):
    assert [r.status for r in results] == [PASS] * 3 + [REJECT] * 2 + [WARN] * 3 + [REJECT]
    assert "本批次重复" in reasons(results[3]) and "01_技术服务.pdf" in reasons(results[3])
    assert "购方名称不匹配" in reasons(results[4]) and "税号缺失或错误" in reasons(results[4])
    assert "跨年" in reasons(results[5]) and "超期" in reasons(results[5])
    assert all("连号" in reasons(r) for r in results[6:8])
    assert all(t in reasons(results[7]) for t in ("单笔超额", "敏感", "茅台", "购物卡"))
    assert "历史重复" in reasons(results[8]) and "历史_餐饮.pdf" in reasons(results[8])


@pytest.mark.parametrize("gross, status", [
    ("0.30", PASS), ("0.28", PASS), ("0.32", PASS), ("0.33", REJECT), ("0.27", REJECT),
])
def test_decimal_boundary(valid, ledger, today, gross, status):
    r = replace(valid, amount_excl_tax=Decimal("0.10"), tax_amount=Decimal("0.20"),
                total_amount=Decimal(gross))
    result = audit([r], Rules(), ledger, today=today)[0]
    assert result.status == status
    assert ("价税勾稽" in reasons(result)) == (status == REJECT)


@pytest.mark.parametrize("key, value", [
    ("invoice_number", ""), ("invoice_date", None), ("seller_tax_id", ""),
    ("seller_name", ""), ("buyer_tax_id", ""), ("item_summary", ""),
    ("amount_excl_tax", None), ("tax_amount", None), ("total_amount", None),
    ("invoice_number", "1234567890123456789")])
def test_required_fields(valid, today, ledger, key, value):
    result = audit([replace(valid, **{key: value})], Rules(), ledger, today=today)[0]
    assert result.status == REJECT and result.reasons


def test_exact_identity(valid, ledger, today):
    rules = Rules(buyer_name="云杉（杭州）有限公司")
    r = replace(valid, buyer_name="云杉(杭州) 有限公司", buyer_tax_id=valid.buyer_tax_id.lower())
    result = audit([r], rules, ledger, today=today)[0]
    assert result.status == REJECT
    assert all(t in reasons(result) for t in ("空格", "全半角括号", "税号缺失或错误"))


def test_thresholds_and_custom_terms(valid, ledger, today):
    r = replace(valid, invoice_date=today - timedelta(days=90))
    assert audit([r], Rules(max_total=r.total_amount), ledger, today=today)[0].status == PASS
    item = audit([r], Rules(max_days=89, keywords=("服务",)), ledger, today=today)[0]
    assert item.status == WARN and "服务" in reasons(item) and "超期" in reasons(item)


def test_adjacent_numbers_leading_zeros_and_seller(valid, today, ledger):
    a = replace(valid, invoice_number="00000001")
    b = replace(valid, invoice_number="00000002")
    c = replace(valid, invoice_number="00000003", seller_name="另一家", seller_tax_id="123")
    results = audit([c, b, a], Rules(), ledger, today=today)
    assert [r.status for r in results] == [PASS, WARN, WARN]
    assert "00000002" in reasons(results[2])


def test_cross_batch_delete_search_and_clear(valid, ledger, today):
    assert ledger.insert_many([valid], "批次一", imported_at=datetime(2026, 4, 20, 9)) == 1
    db = Ledger(ledger.path)
    assert db.find(valid.invoice_number)["total_amount"] == "636.00"
    assert len(db.search("青禾")) == len(db.search("10002351", batch="批次一")) == 1
    assert db.search("'%") == [] and db.search(batch="批次二") == []
    result = audit([replace(valid, file_name="again.pdf")], Rules(), db, today=today)[0]
    assert result.status == REJECT and "2026-04-20" in reasons(result)
    assert valid.file_name in reasons(result)
    assert db.delete(valid.invoice_number) and ledger.search() == []
    db.insert_many([valid], "下一批")
    db.clear()
    assert not ledger.search()


def test_atomic_write_on_collision(ledger, records):
    ledger.insert_many([records[0]], "A")
    with pytest.raises(sqlite3.IntegrityError):
        ledger.insert_many([records[1], records[0]], "B")
    assert not ledger.find(records[1].invoice_number)
    assert len(ledger.search()) == 1


def test_pending_review(valid, ledger, today):
    result = audit([replace(valid, needs_confirmation=True)], Rules(), ledger, today=today)[0]
    assert result.status == WARN
