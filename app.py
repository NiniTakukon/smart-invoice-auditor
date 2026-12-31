"""公开演示入口固定使用内置仿真数据。本机正式自用请运行 python local_app.py。"""
from __future__ import annotations

import os
import re
import secrets
import sqlite3
import tempfile
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import quote
from uuid import uuid4

from fastapi import FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from scripts.generate_samples import samples, seed_demo
from src import models, ocr
from src.auditor import PASS, REJECT, SENSITIVE, WARN, Result, Rules, audit
from src.db import Ledger
from src.exporter import PrintJob, export_a4, export_excel, export_history, export_zip, preview
from src.models import DEMO_BUYER, DEMO_TAX_ID, ZERO, InvoiceRecord, Source, issue_order, money, parse_date
from src.parser import parse_invoice
from src.vision import Vision, image_png

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
COOKIE_NAME = "invoice_sid"
CSRF_HEADER = "X-Requested-With"
CSRF_VALUE = "SmartInvoiceAuditor"
ALLOWED_EXTS = {".pdf", ".xml", ".ofd", ".png", ".jpg", ".jpeg", ".bmp", ".webp"}
VIEWABLE_TYPES = {"PDF", "PNG", "JPG", "JPEG", "BMP", "WEBP"}
MAX_FILES = 100
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_BATCH_BYTES = 100 * 1024 * 1024
MAX_SESSIONS = 128
SESSION_TTL_SECONDS = 7200

EDIT_FIELDS = (
    "invoice_number",
    "invoice_date",
    "buyer_name",
    "buyer_tax_id",
    "seller_name",
    "seller_tax_id",
    "item_summary",
    "amount_excl_tax",
    "tax_amount",
    "total_amount",
)


def is_public_mode(*, local: bool, host: str) -> bool:
    """权限仅由入口与服务端绑定决定，客户端无法通过参数或 Cookie 切换。"""
    return not (
        local
        and host in {"127.0.0.1", "::1"}
        and os.getenv("INVOICE_DEMO_ONLY", "0").strip() == "0"
    )


def _new_batch_id() -> str:
    return datetime.now().strftime("%Y%m%d-") + uuid4().hex[:8]


def _money_str(value: Decimal | None) -> str | None:
    return f"{value:.2f}" if value is not None else None


def _content_disposition(filename: str) -> str:
    return f"attachment; filename*=UTF-8''{quote(filename)}"


def _download(data: bytes, filename: str, media_type: str) -> Response:
    return Response(
        content=data,
        media_type=media_type,
        headers={
            "Content-Disposition": _content_disposition(filename),
            "Cache-Control": "no-store",
        },
    )


@dataclass
class Session:
    sid: str
    public_mode: bool
    lock: threading.RLock = field(default_factory=threading.RLock)
    last_active: float = field(default_factory=time.monotonic)
    demo: bool = False
    files: list[Source] = field(default_factory=list)
    records: list[InvoiceRecord] = field(default_factory=list)
    batch: str = field(default_factory=_new_batch_id)
    snapshot: list[Result] | None = None
    jobs: dict[int, PrintJob] = field(default_factory=dict)
    revision: int = 0
    layout_mode: int = 2
    allow_vision: bool = False
    buyer_name: str = DEMO_BUYER
    buyer_tax_id: str = DEMO_TAX_ID
    max_days: int = 90
    max_total: Decimal = Decimal("2000.00")
    keywords: tuple[str, ...] = SENSITIVE
    saved_config: dict[str, Any] = field(default_factory=dict)
    sandbox: tempfile.TemporaryDirectory | None = None

    def demo_ledger(self) -> Ledger:
        if self.sandbox is None:
            self.sandbox = tempfile.TemporaryDirectory(prefix="invoice-demo-")
            seed_demo(Ledger(Path(self.sandbox.name) / "demo.db"))
        return Ledger(Path(self.sandbox.name) / "demo.db")

    def active_ledger(self) -> Ledger:
        if self.public_mode or self.demo:
            return self.demo_ledger()
        return Ledger(models.ROOT / "data/invoice_ledger.db")

    def rules(self) -> Rules:
        if self.public_mode:
            return Rules(DEMO_BUYER, DEMO_TAX_ID, self.max_days, self.max_total, self.keywords)
        return Rules(self.buyer_name, self.buyer_tax_id, self.max_days, self.max_total, self.keywords)

    def change_batch(self, files: list[Source], demo: bool, *, records: list[InvoiceRecord] | None = None) -> None:
        self.demo = demo
        self.files = files
        self.records = records if records is not None else [parse_invoice(f.name, f.data) for f in files]
        self.batch = _new_batch_id()
        self.snapshot = None
        self.jobs = {}
        self.revision = 0

    def load_demo(self, *, reset: bool = False) -> None:
        if not self.demo and not self.public_mode:
            self.saved_config = {
                "buyer_name": self.buyer_name,
                "buyer_tax_id": self.buyer_tax_id,
                "max_days": self.max_days,
                "max_total": self.max_total,
                "keywords": self.keywords,
                "allow_vision": self.allow_vision,
            }
        self.buyer_name = DEMO_BUYER
        self.buyer_tax_id = DEMO_TAX_ID
        self.max_days = 90
        self.max_total = Decimal("2000.00")
        self.keywords = SENSITIVE
        self.allow_vision = False
        if reset:
            self.layout_mode = 2
            db = self.demo_ledger()
            db.clear()
            seed_demo(db)
        else:
            self.demo_ledger()
        self.change_batch(samples(), True)

    def leave_batch(self) -> None:
        if self.public_mode:
            return
        if self.demo and self.saved_config:
            self.buyer_name = self.saved_config.get("buyer_name", DEMO_BUYER)
            self.buyer_tax_id = self.saved_config.get("buyer_tax_id", DEMO_TAX_ID)
            self.max_days = self.saved_config.get("max_days", 90)
            self.max_total = self.saved_config.get("max_total", Decimal("2000.00"))
            self.keywords = self.saved_config.get("keywords", SENSITIVE)
            self.allow_vision = self.saved_config.get("allow_vision", False)
        self.change_batch([], False)

    def ensure_ready(self) -> None:
        if self.public_mode and (not self.demo or not self.records):
            self.load_demo(reset=False)
            print("Demo session started: built-in samples, temporary SQLite, uploads off, vision off.",
                  flush=True)

    def results(self) -> list[Result]:
        self.ensure_ready()
        if self.snapshot is not None:
            return self.snapshot
        return audit(self.records, self.rules(), self.active_ledger())

    def print_job(self, mode: int | None = None) -> PrintJob:
        target = mode if mode in (2, 4) else self.layout_mode
        if target not in self.jobs:
            ordered = [self.files[i] for i in issue_order(self.records)]
            self.jobs[target] = export_a4(ordered, target)
        return self.jobs[target]

    def cleanup(self) -> None:
        if self.sandbox is not None:
            try:
                self.sandbox.cleanup()
            except Exception:
                pass
            self.sandbox = None


class SessionManager:
    def __init__(self, public_mode: bool):
        self.public_mode = public_mode
        self._lock = threading.Lock()
        self._sessions: dict[str, Session] = {}

    def _evict_locked(self, now: float) -> None:
        expired = [sid for sid, s in self._sessions.items() if now - s.last_active > SESSION_TTL_SECONDS]
        for sid in expired:
            self._sessions.pop(sid).cleanup()
        while len(self._sessions) >= MAX_SESSIONS:
            oldest = min(self._sessions.values(), key=lambda s: s.last_active)
            self._sessions.pop(oldest.sid).cleanup()

    def get_or_create(self, sid: str | None) -> tuple[Session, bool]:
        now = time.monotonic()
        with self._lock:
            if sid and sid in self._sessions:
                session = self._sessions[sid]
                session.last_active = now
                return session, False
            self._evict_locked(now)
            new_sid = secrets.token_urlsafe(24)
            session = Session(sid=new_sid, public_mode=self.public_mode, last_active=now)
            self._sessions[new_sid] = session
            return session, True

    def close_all(self) -> None:
        with self._lock:
            for session in self._sessions.values():
                session.cleanup()
            self._sessions.clear()


class RulesUpdate(BaseModel):
    buyer_name: str | None = None
    buyer_tax_id: str | None = None
    max_days: int | None = None
    max_total: str | int | None = None
    keywords: list[str] | str | None = None
    layout_mode: int | None = None
    allow_vision: bool | None = None


class RecordUpdate(BaseModel):
    invoice_number: str = ""
    invoice_date: str = ""
    buyer_name: str = ""
    buyer_tax_id: str = ""
    seller_name: str = ""
    seller_tax_id: str = ""
    item_summary: str = ""
    amount_excl_tax: str = ""
    tax_amount: str = ""
    total_amount: str = ""
    confirmed: bool = False


class DemoLoadRequest(BaseModel):
    reset: bool = False


def _status_code(status: str) -> str:
    return status.split()[0]


def _status_label(status: str) -> str:
    parts = status.split(maxsplit=1)
    return parts[1] if len(parts) > 1 else status


def _serialize_state(session: Session) -> dict[str, Any]:
    results = session.results()
    db = session.active_ledger()
    ledger_rows = sorted(db.search(), key=lambda r: (r["imported_at"], r["invoice_date"]), reverse=True)
    order = issue_order(session.records)

    pass_count = warn_count = reject_count = missing_count = 0
    total_sum = pass_sum = warn_sum = reject_sum = ZERO

    items = []
    for idx in order:
        res = results[idx]
        r = res.record
        code = _status_code(res.status)
        if code == "PASS":
            pass_count += 1
        elif code == "WARN":
            warn_count += 1
        else:
            reject_count += 1
        if r.total_amount is None:
            missing_count += 1
        else:
            total_sum += r.total_amount
            if code == "PASS":
                pass_sum += r.total_amount
            elif code == "WARN":
                warn_sum += r.total_amount
            else:
                reject_sum += r.total_amount

        reasons = res.reasons.copy()
        if r.notice and r.notice not in reasons:
            reasons.insert(0, r.notice)

        items.append({
            "index": idx,
            "display_index": idx + 1,
            "file_name": r.file_name,
            "file_type": r.file_type,
            "parse_method": r.parse_method,
            "invoice_number": r.invoice_number,
            "invoice_date": r.invoice_date.isoformat() if r.invoice_date else "",
            "buyer_name": r.buyer_name,
            "buyer_tax_id": r.buyer_tax_id,
            "seller_name": r.seller_name,
            "seller_tax_id": r.seller_tax_id,
            "item_summary": r.item_summary,
            "amount_excl_tax": _money_str(r.amount_excl_tax),
            "tax_amount": _money_str(r.tax_amount),
            "total_amount": _money_str(r.total_amount),
            "raw_text_snippet": r.raw_text_snippet,
            "notice": r.notice,
            "needs_confirmation": r.needs_confirmation,
            "viewable": r.file_type in VIEWABLE_TYPES,
            "status": code,
            "status_label": _status_label(res.status),
            "reasons": reasons,
        })

    vision_ready = False
    ocr_ready = False
    if not session.public_mode:
        if not session.demo:
            vision = Vision.from_env()
            vision_ready = vision.ready
        ocr_ready = ocr.available()

    job = session.print_job(session.layout_mode)
    rules = session.rules()

    return {
        "public_mode": session.public_mode,
        "demo": session.demo,
        "batch": session.batch,
        "locked": session.snapshot is not None,
        "revision": session.revision,
        "layout_mode": session.layout_mode,
        "capabilities": {
            "can_upload": not session.public_mode and not session.demo and session.snapshot is None,
            "can_edit": not session.public_mode and session.snapshot is None,
            "can_remove": not session.public_mode and not session.demo and session.snapshot is None,
            "can_leave_demo": not session.public_mode and session.demo,
            "can_delete_ledger": not session.public_mode,
            "ocr_available": ocr_ready,
            "vision_configured": vision_ready,
            "allow_vision": session.allow_vision if vision_ready else False,
        },
        "rules": {
            "buyer_name": rules.buyer_name,
            "buyer_tax_id": rules.buyer_tax_id,
            "max_days": rules.max_days,
            "max_total": f"{rules.max_total:.2f}",
            "keywords": list(rules.keywords),
            "sensitive_options": list(SENSITIVE),
        },
        "summary": {
            "total_count": len(results),
            "pass_count": pass_count,
            "warn_count": warn_count,
            "reject_count": reject_count,
            "missing_amount_count": missing_count,
            "total_amount": f"{total_sum:.2f}",
            "pass_amount": f"{pass_sum:.2f}",
            "warn_amount": f"{warn_sum:.2f}",
            "reject_amount": f"{reject_sum:.2f}",
        },
        "records": items,
        "a4": {
            "mode": session.layout_mode,
            "pages": job.pages,
            "slots": job.slots,
            "skipped": job.skipped,
        },
        "ledger_count": len(ledger_rows),
        "recent_ledger": ledger_rows[:5],
    }


def _check_csrf(request: Request) -> None:
    if request.headers.get(CSRF_HEADER) != CSRF_VALUE:
        raise HTTPException(status_code=403, detail="缺少必要的同源安全请求头")


def create_app(*, local: bool = False, host: str = "0.0.0.0") -> FastAPI:
    public = is_public_mode(local=local, host=host)
    manager = SessionManager(public_mode=public)
    web_dir = Path(__file__).resolve().parent / "web"

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        manager.close_all()

    api = FastAPI(title="数电发票智能审核工作台", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    api.state.public_mode = public
    api.state.sessions = manager

    if web_dir.is_dir():
        api.mount("/static", StaticFiles(directory=web_dir), name="static")

    def get_session(request: Request) -> tuple[Session, bool]:
        session, is_new = manager.get_or_create(request.cookies.get(COOKIE_NAME))
        return session, is_new

    def attach_cookie(response: Response, session: Session, is_new: bool) -> Response:
        if is_new:
            response.set_cookie(
                key=COOKIE_NAME,
                value=session.sid,
                httponly=True,
                samesite="lax",
                path="/",
            )
        response.headers["Cache-Control"] = "no-store"
        return response

    @api.get("/")
    def index():
        return FileResponse(web_dir / "index.html", headers={"Cache-Control": "no-store"})

    @api.get("/api/health")
    def health():
        return JSONResponse({"status": "ok", "public_mode": public}, headers={"Cache-Control": "no-store"})

    @api.get("/api/state")
    def state_endpoint(request: Request):
        session, is_new = get_session(request)
        with session.lock:
            payload = _serialize_state(session)
        return attach_cookie(JSONResponse(payload), session, is_new)

    @api.post("/api/demo/load")
    def load_demo_endpoint(request: Request, body: DemoLoadRequest | None = None):
        _check_csrf(request)
        session, is_new = get_session(request)
        reset = bool(body.reset) if body else False
        with session.lock:
            session.load_demo(reset=reset)
            payload = _serialize_state(session)
        return attach_cookie(JSONResponse(payload), session, is_new)

    @api.post("/api/demo/leave")
    def leave_demo_endpoint(request: Request):
        _check_csrf(request)
        if public:
            raise HTTPException(status_code=403, detail="公开演示模式不能切换到本地台账")
        session, is_new = get_session(request)
        with session.lock:
            session.leave_batch()
            payload = _serialize_state(session)
        return attach_cookie(JSONResponse(payload), session, is_new)

    @api.put("/api/rules")
    def update_rules_endpoint(request: Request, body: RulesUpdate):
        _check_csrf(request)
        session, is_new = get_session(request)
        with session.lock:
            session.ensure_ready()
            if session.snapshot is not None:
                if body.layout_mode in (2, 4):
                    session.layout_mode = body.layout_mode
                    return attach_cookie(JSONResponse(_serialize_state(session)), session, is_new)
                raise HTTPException(status_code=400, detail="当前批次已入库锁定，无法修改审核规则")

            if body.layout_mode is not None:
                if body.layout_mode not in (2, 4):
                    raise HTTPException(status_code=400, detail="A4 拼版仅支持 2 合 1 或 4 合 1")
                session.layout_mode = body.layout_mode

            buyer = DEMO_BUYER if public else (body.buyer_name if body.buyer_name is not None else session.buyer_name)
            tax_id = DEMO_TAX_ID if public else (body.buyer_tax_id if body.buyer_tax_id is not None else session.buyer_tax_id)
            days = session.max_days if body.max_days is None else body.max_days
            if public and not (0 <= days <= 365):
                raise HTTPException(status_code=400, detail="超期天数须在 0 到 365 之间")

            if body.max_total is None:
                cap = session.max_total
            else:
                cap = money(body.max_total)
                if cap is None:
                    raise HTTPException(status_code=400, detail="请检查金额上限格式，金额精确到分")
                if public and not (Decimal("100.00") <= cap <= Decimal("5000.00")):
                    raise HTTPException(status_code=400, detail="演示模式金额上限须在 100 至 5000 元之间")

            if body.keywords is None:
                keywords = session.keywords
            elif isinstance(body.keywords, str):
                parsed = tuple(dict.fromkeys(w.strip() for w in re.split(r"[,，、\n]", body.keywords) if w.strip()))
                keywords = tuple(w for w in SENSITIVE if w in parsed) if public else parsed
            else:
                parsed = tuple(dict.fromkeys(w.strip() for w in body.keywords if isinstance(w, str) and w.strip()))
                keywords = tuple(w for w in SENSITIVE if w in parsed) if public else parsed

            try:
                Rules(buyer, tax_id, days, cap, keywords)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

            session.buyer_name = buyer
            session.buyer_tax_id = tax_id
            session.max_days = days
            session.max_total = cap
            session.keywords = keywords

            if not public and body.allow_vision is not None:
                if session.files:
                    raise HTTPException(status_code=400, detail="已有待审发票时不可切换视觉接口，请新建批次后再调整")
                session.allow_vision = bool(body.allow_vision)

            payload = _serialize_state(session)
        return attach_cookie(JSONResponse(payload), session, is_new)

    @api.post("/api/batch/upload")
    async def upload_endpoint(request: Request, files: list[UploadFile] = File(...)):
        _check_csrf(request)
        if public:
            raise HTTPException(status_code=403, detail="公开演示模式不支持上传真实发票")
        session, is_new = get_session(request)
        raw_uploads: list[tuple[str, bytes]] = []
        for f in files:
            name = Path(f.filename or "未命名发票").name
            ext = Path(name).suffix.lower()
            if ext not in ALLOWED_EXTS:
                raise HTTPException(status_code=400, detail=f"不支持的文件类型：{name}")
            data = await f.read()
            if len(data) > MAX_FILE_BYTES:
                raise HTTPException(status_code=400, detail=f"单份文件超过 20 MB 上限：{name}")
            raw_uploads.append((name, data))

        with session.lock:
            if session.demo:
                raise HTTPException(status_code=403, detail="演示批次不支持上传，请先返回本地台账")
            if session.snapshot is not None:
                raise HTTPException(status_code=400, detail="当前批次已入库锁定，请先新建批次")
            total_count = len(session.files) + len(raw_uploads)
            total_bytes = sum(len(s.data) for s in session.files) + sum(len(d) for _, d in raw_uploads)
            if total_count > MAX_FILES or total_bytes > MAX_BATCH_BYTES:
                raise HTTPException(status_code=400, detail="单批最多 100 个文件、合计 100 MB，请分批上传。")

            vision = Vision.from_env() if session.allow_vision else None
            if vision and not vision.ready:
                vision = None

            sources = session.files.copy()
            records = session.records.copy()
            for name, data in raw_uploads:
                src = Source(name, data)
                sources.append(src)
                records.append(parse_invoice(src.name, src.data, vision))
            session.change_batch(sources, False, records=records)
            payload = _serialize_state(session)
        return attach_cookie(JSONResponse(payload), session, is_new)

    @api.put("/api/batch/records/{index}")
    def edit_record_endpoint(request: Request, index: int, body: RecordUpdate):
        _check_csrf(request)
        if public:
            raise HTTPException(status_code=403, detail="公开演示模式不支持编辑字段")
        session, is_new = get_session(request)
        with session.lock:
            if session.snapshot is not None:
                raise HTTPException(status_code=400, detail="当前批次已入库锁定，无法修改字段")
            if not (0 <= index < len(session.records)):
                raise HTTPException(status_code=404, detail="发票索引不存在")
            old = session.records[index]
            values: dict[str, Any] = {k: getattr(body, k).strip() for k in EDIT_FIELDS}
            values["invoice_date"] = parse_date(values["invoice_date"])
            for field_name in ("amount_excl_tax", "tax_amount", "total_amount"):
                values[field_name] = money(values[field_name])

            changed = any(getattr(old, k) != values[k] for k in EDIT_FIELDS)
            still_confirm = old.needs_confirmation and not body.confirmed
            session.records[index] = replace(
                old,
                **values,
                parse_method="人工" if changed else old.parse_method,
                notice=old.notice if still_confirm else "",
                needs_confirmation=still_confirm,
            )
            session.revision += 1
            session.jobs = {}
            payload = _serialize_state(session)
        return attach_cookie(JSONResponse(payload), session, is_new)

    @api.delete("/api/batch/records/{index}")
    def remove_record_endpoint(request: Request, index: int):
        _check_csrf(request)
        if public:
            raise HTTPException(status_code=403, detail="公开演示模式不支持移除发票")
        session, is_new = get_session(request)
        with session.lock:
            if session.demo or session.snapshot is not None:
                raise HTTPException(status_code=400, detail="当前状态不可移除票据")
            if not (0 <= index < len(session.records)):
                raise HTTPException(status_code=404, detail="发票索引不存在")
            files = session.files.copy()
            records = session.records.copy()
            del files[index], records[index]
            session.change_batch(files, False, records=records)
            payload = _serialize_state(session)
        return attach_cookie(JSONResponse(payload), session, is_new)

    @api.post("/api/batch/commit")
    def commit_batch_endpoint(request: Request):
        _check_csrf(request)
        session, is_new = get_session(request)
        with session.lock:
            if session.snapshot is not None:
                raise HTTPException(status_code=400, detail="当前批次已入库，请勿重复写入")
            results = session.results()
            passed = [x.record for x in results if x.status == PASS]
            if not passed:
                raise HTTPException(status_code=400, detail="当前批次没有审核通过的发票可写入历史库")
            try:
                session.active_ledger().insert_many(passed, session.batch)
            except sqlite3.IntegrityError as exc:
                raise HTTPException(status_code=409, detail="历史库刚刚发生变化，本次写入已全部回滚。请刷新并重新审核。") from exc
            session.snapshot = results
            payload = _serialize_state(session)
        return attach_cookie(JSONResponse(payload), session, is_new)

    @api.get("/api/batch/preview/{index}")
    def original_preview_endpoint(request: Request, index: int):
        session, is_new = get_session(request)
        with session.lock:
            session.ensure_ready()
            if not (0 <= index < len(session.records)):
                raise HTTPException(status_code=404, detail="发票不存在")
            record = session.records[index]
            src = session.files[index]
            if record.file_type not in VIEWABLE_TYPES:
                raise HTTPException(status_code=404, detail="当前格式无图像层预览")
            try:
                png = preview(src.data) if record.file_type == "PDF" else image_png(src.data, 1600)
            except Exception as exc:
                raise HTTPException(status_code=422, detail="原件预览渲染失败") from exc
        return attach_cookie(Response(content=png, media_type="image/png"), session, is_new)

    @api.get("/api/a4/preview")
    def a4_preview_endpoint(request: Request, mode: int = 2, page: int = 0):
        if mode not in (2, 4):
            raise HTTPException(status_code=400, detail="仅支持 2 合 1 或 4 合 1")
        session, is_new = get_session(request)
        with session.lock:
            session.ensure_ready()
            job = session.print_job(mode)
            if not job.pdf or not (0 <= page < job.pages):
                raise HTTPException(status_code=404, detail="暂无可预览的拼版页面")
            png = preview(job.pdf, page)
        return attach_cookie(Response(content=png, media_type="image/png"), session, is_new)

    @api.get("/api/ledger")
    def ledger_list_endpoint(request: Request, keyword: str = ""):
        session, is_new = get_session(request)
        with session.lock:
            session.ensure_ready()
            db = session.active_ledger()
            all_rows = db.search()
            if public:
                valid_keys = {r["invoice_number"] for r in all_rows}
                clean_kw = keyword.strip() if keyword.strip() in valid_keys else ""
            else:
                clean_kw = keyword.strip()
            rows = sorted(db.search(clean_kw), key=lambda r: r["invoice_date"], reverse=True)
            total = sum((Decimal(r["total_amount"]) for r in rows), ZERO)
            payload = {
                "demo": session.demo,
                "public_mode": public,
                "rows": rows,
                "total_amount": f"{total:.2f}",
                "choices": [
                    {"invoice_number": r["invoice_number"], "label": f"{r['seller_name']} · {r['invoice_number']}"}
                    for r in all_rows
                ],
            }
        return attach_cookie(JSONResponse(payload), session, is_new)

    @api.delete("/api/ledger/{invoice_number}")
    def ledger_delete_endpoint(request: Request, invoice_number: str):
        _check_csrf(request)
        if public:
            raise HTTPException(status_code=403, detail="公开演示模式不支持删除历史台账")
        session, is_new = get_session(request)
        with session.lock:
            deleted = session.active_ledger().delete(invoice_number)
            if not deleted:
                raise HTTPException(status_code=404, detail="未找到指定票号记录")
            payload = _serialize_state(session)
        return attach_cookie(JSONResponse(payload), session, is_new)

    @api.get("/api/export/excel")
    def export_excel_endpoint(request: Request):
        session, is_new = get_session(request)
        with session.lock:
            results = session.results()
            if not results:
                raise HTTPException(status_code=400, detail="当前批次为空，无法导出")
            data = export_excel(results)
        return attach_cookie(_download(data, "报销审核汇总台账.xlsx", XLSX_MIME), session, is_new)

    @api.get("/api/export/zip")
    def export_zip_endpoint(request: Request, only_pass: bool = True):
        session, is_new = get_session(request)
        with session.lock:
            results = session.results()
            if not results or (only_pass and not any(x.status == PASS for x in results)):
                raise HTTPException(status_code=400, detail="当前范围没有可打包的发票")
            data = export_zip(results, session.files, only_pass)
        return attach_cookie(_download(data, "发票归档包.zip", "application/zip"), session, is_new)

    @api.get("/api/export/a4")
    def export_a4_endpoint(request: Request, mode: int | None = None):
        session, is_new = get_session(request)
        with session.lock:
            session.ensure_ready()
            target = mode if mode in (2, 4) else session.layout_mode
            job = session.print_job(target)
            if not job.pdf:
                raise HTTPException(status_code=400, detail="当前批次没有可打印的 PDF 或图片")
            data = job.pdf
        return attach_cookie(_download(data, "A4拼版打印.pdf", "application/pdf"), session, is_new)

    @api.get("/api/export/history")
    def export_history_endpoint(request: Request, keyword: str = ""):
        session, is_new = get_session(request)
        with session.lock:
            session.ensure_ready()
            db = session.active_ledger()
            if public:
                valid = {r["invoice_number"] for r in db.search()}
                clean_kw = keyword.strip() if keyword.strip() in valid else ""
            else:
                clean_kw = keyword.strip()
            rows = sorted(db.search(clean_kw), key=lambda r: r["invoice_date"], reverse=True)
            if not rows:
                raise HTTPException(status_code=400, detail="暂无可导出的历史记录")
            data = export_history(rows)
        return attach_cookie(_download(data, "历史查重台账.xlsx", XLSX_MIME), session, is_new)

    return api


app = create_app(local=False)

if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", "8501"))
    uvicorn.run(app, host="0.0.0.0", port=port)
