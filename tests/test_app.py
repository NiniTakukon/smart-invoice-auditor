from pathlib import Path

from streamlit.testing.v1 import AppTest

from src import models
from src.auditor import PASS, REJECT, Rules, audit
from src.db import Ledger

APP = str(models.ROOT / "app.py")


def click(app, part):
    next(b for b in app.button if part in b.label).click().run()
    assert not app.exception


def test_demo_isolated_history_reset_and_return(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "ROOT", tmp_path)
    monkeypatch.delenv("INVOICE_DEMO_ONLY", raising=False)
    app = AppTest.from_file(APP, default_timeout=20).run()
    assert not app.exception and not app.session_state["demo"]
    app.text_input(key="company").set_value("测试本地企业").run()
    click(app, "一键加载")
    state = app.session_state
    db = Ledger(Path(state["sandbox"].name) / "demo.db")
    assert len(db.search()) == 1 and len(state["records"]) == 9
    assert app.text_input(key="company").value == models.DEMO_BUYER
    click(app, "写入历史")
    assert len(db.search()) == 4 and len(state["snapshot"]) == 9
    click(app, "一键加载")
    check = audit(state["records"], Rules(), db)
    assert sum(x.status == REJECT for x in check) == 6
    click(app, "一键重置")
    assert len(db.search()) == 1
    assert sum(x.status == PASS for x in audit(state["records"], Rules(), db)) == 3
    click(app, "退出演示")
    assert app.text_input(key="company").value == "测试本地企业"
    assert not state["demo"] and not Ledger(tmp_path / "data/invoice_ledger.db").search()


def test_public_demo_has_no_live_ledger_or_upload(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "ROOT", tmp_path)
    monkeypatch.setenv("INVOICE_DEMO_ONLY", "1")
    app = AppTest.from_file(APP, default_timeout=20).run()
    assert not app.exception and app.session_state["demo"]
    assert not app.get("file_uploader") and not (tmp_path / "data/invoice_ledger.db").exists()
    assert not any("退出演示" in b.label or "返回本地台账" in b.label for b in app.button)
