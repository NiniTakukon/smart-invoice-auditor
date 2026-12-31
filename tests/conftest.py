from datetime import date
from io import BytesIO

import pytest
from PIL import Image

from scripts.generate_samples import samples, seed_demo, specimens
from src.auditor import Rules, audit
from src.db import Ledger
from src.parser import parse_invoice


@pytest.fixture(scope="session")
def today():
    return date(2026, 4, 30)


@pytest.fixture(scope="session")
def sources(today):
    return samples(today)


@pytest.fixture
def records(sources):
    return [parse_invoice(s.name, s.data) for s in sources]


@pytest.fixture
def valid(today):
    return specimens(today)[0]


@pytest.fixture
def ledger(tmp_path):
    return Ledger(tmp_path / "ledger.db")


@pytest.fixture
def results(today, ledger, records):
    seed_demo(ledger, today)
    return audit(records, Rules(), ledger, today=today)


@pytest.fixture
def png():
    buf = BytesIO()
    Image.new("RGB", (480, 240), "#087668").save(buf, "PNG")
    return buf.getvalue()
