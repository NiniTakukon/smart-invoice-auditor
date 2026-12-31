from pathlib import Path

import pytest
import requests
import streamlit as st
from streamlit.testing.v1 import AppTest

from src import models, ocr
from src.auditor import PASS, REJECT, Rules, audit
from src.db import Ledger
from src.vision import Vision

APP = str(models.ROOT / "app.py")
LOCAL_APP = str(models.ROOT / "local_app.py")


def bind(monkeypatch, address):
    get = st.get_option
    monkeypatch.setattr(st, "get_option", lambda key: address if key == "server.address" else get(key))


def click(app, part):
    next(b for b in app.button if part in b.label).click().run()
    assert not app.exception


def test_demo_isolated_history_reset_and_return(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "ROOT", tmp_path)
    monkeypatch.delenv("INVOICE_DEMO_ONLY", raising=False)
    bind(monkeypatch, "127.0.0.1")
    app = AppTest.from_file(LOCAL_APP, default_timeout=20).run()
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


@pytest.fixture
def demo_only(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "ROOT", tmp_path)
    original = Ledger.__init__

    def guarded(self, path=None):
        assert path is not None and Path(path).name == "demo.db"
        assert Path(path).parent.name.startswith("invoice-demo-")
        original(self, path)

    def forbidden(*args, **kwargs):
        pytest.fail("公开模式不应初始化视觉服务、联网、上传或编辑发票")

    monkeypatch.setattr(Ledger, "__init__", guarded)
    monkeypatch.setattr(Vision, "from_env", forbidden)
    monkeypatch.setattr(Vision, "read", forbidden)
    monkeypatch.setattr(ocr, "recognize", forbidden)
    monkeypatch.setattr(ocr, "available", forbidden)
    monkeypatch.setattr(requests.sessions.Session, "request", forbidden)
    monkeypatch.setattr(st, "file_uploader", forbidden)
    monkeypatch.setattr(st, "data_editor", forbidden)
    yield
    assert not (tmp_path / "data").exists()


@pytest.mark.parametrize("entry,flag,address", [
    (APP, "1", "0.0.0.0"), (APP, None, None), (APP, "0", "127.0.0.1"),
    (APP, "invalid", "0.0.0.0"), (LOCAL_APP, None, "0.0.0.0"),
    (LOCAL_APP, "1", "127.0.0.1"), (LOCAL_APP, "invalid", "127.0.0.1")
])
def test_public_demo_has_no_live_ledger_or_upload(entry, flag, address, demo_only, monkeypatch):
    bind(monkeypatch, address)
    if flag is None:
        monkeypatch.delenv("INVOICE_DEMO_ONLY", raising=False)
    else:
        monkeypatch.setenv("INVOICE_DEMO_ONLY", flag)
    app = AppTest.from_file(entry, default_timeout=20).run()
    assert not app.exception and app.session_state["demo"]
    assert app.session_state["public_mode"] and len(app.session_state["records"]) == 9
    assert not app.get("file_uploader") and not app.text_input and not app.text_area and not app.toggle
    assert not any("退出演示" in b.label or "返回本地台账" in b.label for b in app.button)


def test_public_reset_and_per_session_database(demo_only):
    a = AppTest.from_file(APP, default_timeout=20).run()
    b = AppTest.from_file(APP, default_timeout=20).run()
    first = Ledger(Path(a.session_state["sandbox"].name) / "demo.db")
    second = Ledger(Path(b.session_state["sandbox"].name) / "demo.db")
    assert first.path != second.path
    click(a, "写入历史")
    assert len(first.search()) == 4 and len(second.search()) == 1
    click(a, "一键加载")
    assert sum(r.status == REJECT for r in audit(a.session_state["records"], Rules(), first)) == 6
    a.slider(key="limit").set_value(200).run()
    click(a, "一键重置")
    assert len(first.search()) == 1 and a.slider(key="limit").value == 2000
    assert sum(r.status == PASS for r in audit(a.session_state["records"], Rules(), first)) == 3


def test_public_session_recovers_from_empty_batch(demo_only):
    app = AppTest.from_file(APP, default_timeout=20).run()
    app.session_state["records"] = []
    app.session_state["demo"] = False
    app.run()
    assert not app.exception and app.session_state["demo"] and len(app.session_state["records"]) == 9
