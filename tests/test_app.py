from pathlib import Path

import pytest
import requests
from fastapi.testclient import TestClient

from app import create_app
from scripts.generate_samples import samples
from src import models, ocr
from src.db import Ledger
from src.vision import Vision

CSRF = {"X-Requested-With": "SmartInvoiceAuditor"}


def test_demo_isolated_history_reset_and_return(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "ROOT", tmp_path)
    monkeypatch.delenv("INVOICE_DEMO_ONLY", raising=False)
    app = create_app(local=True, host="127.0.0.1")

    with TestClient(app) as client:
        st = client.get("/api/state").json()
        assert not st["public_mode"] and not st["demo"] and st["records"] == []

        st = client.put("/api/rules", json={"buyer_name": "测试本地企业"}, headers=CSRF).json()
        assert st["rules"]["buyer_name"] == "测试本地企业"

        st = client.post("/api/demo/load", json={"reset": False}, headers=CSRF).json()
        assert st["demo"] and len(st["records"]) == 9 and st["ledger_count"] == 1
        assert st["rules"]["buyer_name"] == models.DEMO_BUYER
        assert st["summary"]["pass_count"] == 3 and st["summary"]["reject_count"] == 3

        st = client.post("/api/batch/commit", headers=CSRF).json()
        assert st["locked"] and st["ledger_count"] == 4 and len(st["records"]) == 9

        st = client.post("/api/demo/load", json={"reset": False}, headers=CSRF).json()
        assert not st["locked"] and st["ledger_count"] == 4
        assert st["summary"]["reject_count"] == 6

        st = client.post("/api/demo/load", json={"reset": True}, headers=CSRF).json()
        assert st["ledger_count"] == 1 and st["summary"]["pass_count"] == 3

        st = client.post("/api/demo/leave", headers=CSRF).json()
        assert not st["demo"] and st["rules"]["buyer_name"] == "测试本地企业" and st["records"] == []
        assert not Ledger(tmp_path / "data/invoice_ledger.db").search()


@pytest.fixture
def demo_only(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "ROOT", tmp_path)
    original = Ledger.__init__

    def guarded(self, path=None):
        assert path is not None and Path(path).name == "demo.db"
        assert Path(path).parent.name.startswith("invoice-demo-")
        original(self, path)

    def forbidden(*args, **kwargs):
        pytest.fail("公开模式不应初始化视觉服务、联网或调用本地 OCR")

    monkeypatch.setattr(Ledger, "__init__", guarded)
    monkeypatch.setattr(Vision, "from_env", forbidden)
    monkeypatch.setattr(Vision, "read", forbidden)
    monkeypatch.setattr(ocr, "recognize", forbidden)
    monkeypatch.setattr(ocr, "available", forbidden)
    monkeypatch.setattr(requests.sessions.Session, "request", forbidden)
    yield
    assert not (tmp_path / "data").exists()


@pytest.mark.parametrize("local,flag,host", [
    (False, "1", "0.0.0.0"),
    (False, None, "0.0.0.0"),
    (False, "0", "127.0.0.1"),
    (False, "invalid", "0.0.0.0"),
    (True, None, "0.0.0.0"),
    (True, "1", "127.0.0.1"),
    (True, "invalid", "127.0.0.1"),
])
def test_public_demo_has_no_live_ledger_or_upload(local, flag, host, demo_only, monkeypatch):
    if flag is None:
        monkeypatch.delenv("INVOICE_DEMO_ONLY", raising=False)
    else:
        monkeypatch.setenv("INVOICE_DEMO_ONLY", flag)
    app = create_app(local=local, host=host)

    with TestClient(app) as client:
        st = client.get("/api/state").json()
        assert st["public_mode"] and st["demo"] and len(st["records"]) == 9
        caps = st["capabilities"]
        assert not caps["can_upload"] and not caps["can_edit"]
        assert not caps["can_leave_demo"] and not caps["can_delete_ledger"]

        assert client.post("/api/demo/leave", headers=CSRF).status_code == 403
        assert client.post("/api/batch/upload", files=[("files", ("a.xml", b"<x/>", "application/xml"))], headers=CSRF).status_code == 403
        assert client.put("/api/batch/records/0", json={}, headers=CSRF).status_code == 403
        assert client.delete("/api/batch/records/0", headers=CSRF).status_code == 403
        assert client.delete("/api/ledger/26330000000070000032", headers=CSRF).status_code == 403

        # 公开模式无法篡改仿真企业抬头
        updated = client.put("/api/rules", json={"buyer_name": "非法篡改企业", "max_total": "500.00"}, headers=CSRF).json()
        assert updated["rules"]["buyer_name"] == models.DEMO_BUYER
        assert updated["rules"]["max_total"] == "500.00"


def test_public_reset_and_per_session_database(demo_only):
    app = create_app(local=False, host="0.0.0.0")
    with TestClient(app) as a, TestClient(app) as b:
        sa = a.get("/api/state").json()
        sb = b.get("/api/state").json()
        assert sa["ledger_count"] == 1 and sb["ledger_count"] == 1

        a.post("/api/batch/commit", headers=CSRF)
        assert a.get("/api/state").json()["ledger_count"] == 4
        assert b.get("/api/state").json()["ledger_count"] == 1

        sa = a.post("/api/demo/load", json={"reset": False}, headers=CSRF).json()
        assert sa["summary"]["reject_count"] == 6

        a.put("/api/rules", json={"max_total": "200.00"}, headers=CSRF)
        sa = a.post("/api/demo/load", json={"reset": True}, headers=CSRF).json()
        assert sa["ledger_count"] == 1 and sa["rules"]["max_total"] == "2000.00"
        assert sa["summary"]["pass_count"] == 3


def test_public_session_recovers_from_empty_batch(demo_only):
    app = create_app(local=False, host="0.0.0.0")
    with TestClient(app) as client:
        client.get("/api/state")
        session = next(iter(app.state.sessions._sessions.values()))
        session.records = []
        session.demo = False
        st = client.get("/api/state").json()
        assert st["demo"] and len(st["records"]) == 9


def test_local_upload_edit_preview_export_and_csrf(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "ROOT", tmp_path)
    monkeypatch.delenv("INVOICE_DEMO_ONLY", raising=False)
    app = create_app(local=True, host="127.0.0.1")
    built = samples()

    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        assert client.get("/api/health").json()["status"] == "ok"

        # 缺少同源防 CSRF 头应拒绝写操作
        assert client.post("/api/demo/load", json={"reset": False}).status_code == 403

        # 本机上传 1 张正常 PDF 和 1 张抬头有误 XML
        up = client.post(
            "/api/batch/upload",
            files=[
                ("files", (built[0].name, built[0].data, "application/pdf")),
                ("files", (built[4].name, built[4].data, "application/xml")),
            ],
            headers=CSRF,
        )
        assert up.status_code == 200
        st = up.json()
        assert st["summary"]["total_count"] == 2
        assert st["summary"]["pass_count"] == 1 and st["summary"]["reject_count"] == 1

        # PDF 原件预览与 A4 拼版预览返回 PNG
        img = client.get("/api/batch/preview/0")
        assert img.status_code == 200 and img.headers["content-type"] == "image/png" and img.content.startswith(b"\x89PNG")
        a4_img = client.get("/api/a4/preview?mode=2&page=0")
        assert a4_img.status_code == 200 and a4_img.content.startswith(b"\x89PNG")

        # 行内修正抬头有误的 XML -> 重新审核转为 PASS
        bad = next(r for r in st["records"] if r["index"] == 1)
        edited = client.put(
            "/api/batch/records/1",
            json={
                "invoice_number": bad["invoice_number"],
                "invoice_date": bad["invoice_date"],
                "buyer_name": models.DEMO_BUYER,
                "buyer_tax_id": models.DEMO_TAX_ID,
                "seller_name": bad["seller_name"],
                "seller_tax_id": bad["seller_tax_id"],
                "item_summary": bad["item_summary"],
                "amount_excl_tax": bad["amount_excl_tax"],
                "tax_amount": bad["tax_amount"],
                "total_amount": bad["total_amount"],
                "confirmed": True,
            },
            headers=CSRF,
        ).json()
        assert edited["summary"]["pass_count"] == 2 and edited["summary"]["reject_count"] == 0

        # 导出 Excel、ZIP、A4 及入库后历史台账
        assert client.get("/api/export/excel").status_code == 200
        assert client.get("/api/export/zip?only_pass=1").status_code == 200
        assert client.get("/api/export/a4?mode=2").status_code == 200
        assert client.post("/api/batch/commit", headers=CSRF).status_code == 200
        assert client.get("/api/export/history").status_code == 200
        assert len(client.get("/api/ledger").json()["rows"]) == 2
