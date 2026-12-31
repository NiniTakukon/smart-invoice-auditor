import io
import zipfile
from decimal import Decimal

import fitz
import pytest
from openpyxl import load_workbook
from PIL import Image

from src.auditor import PASS
from src.exporter import COLORS, export_a4, export_excel, export_history, export_zip, preview
from src.models import Source


def test_excel_structure_and_totals(results):
    book = load_workbook(io.BytesIO(export_excel(results)), data_only=True)
    assert book.sheetnames == ["审核结果明细", "异常告警清单", "按销方统计汇总"]
    detail, issues, by_seller = book.worksheets
    assert detail.max_row == 11 and issues.max_row == 8 and by_seller.max_row == 9
    assert all(row[1] != PASS for row in list(issues.values)[1:-1])
    assert all(s.freeze_panes == "A2" for s in book)
    assert detail["E2"].data_type == "s" and detail["E2"].value == results[0].record.invoice_number
    assert "#,##0.00" in detail["N2"].number_format and detail["N2"].data_type == "n"
    for i in range(2, 11):
        source = results[detail[f"A{i}"].value - 1]
        assert detail[f"B{i}"].fill.fgColor.rgb.endswith(COLORS[source.status])
        assert detail[f"D{i}"].value == source.record.file_name
    for sheet in (detail, issues):
        dates = [row[5] for row in list(sheet.values)[1:-1]]
        assert dates == sorted(dates, reverse=True)
        for i in range(3, sheet.max_row):
            if sheet[f"F{i}"].value != sheet[f"F{i-1}"].value:
                assert sheet[f"F{i}"].border.top.style == "medium"
    assert Decimal(str(detail["N11"].value)) == Decimal("5748.40")
    assert Decimal(str(issues["N8"].value)) == Decimal("4777.40")
    assert by_seller["B9"].value == 9 and by_seller["C9"].value == detail["N11"].value
    assert by_seller["B2"].value == 2 and by_seller["C2"].value == 1272
    for col in "LMN":
        assert Decimal(str(detail[f"{col}11"].value)) == sum(
            Decimal(str(detail[f"{col}{i}"].value)) for i in range(2, 11))


def test_unknown_dates_last_stable_and_no_mutation(results):
    results[0].record.invoice_date = None
    results[2].record.invoice_date = None
    original = [x.record.file_name for x in results]
    detail = load_workbook(io.BytesIO(export_excel(results))).worksheets[0]
    numbers = [row[0] for row in list(detail.values)[1:-1]]
    assert numbers == [4, 7, 2, 5, 8, 9, 6, 1, 3]
    assert [x.record.file_name for x in results] == original
    assert str(detail["N11"].value) == "5748.4"


def test_formula_like_input_and_history(results, ledger):
    results[0].record.file_name = "=1+1"
    detail = load_workbook(io.BytesIO(export_excel(results))).worksheets[0]
    assert detail["D2"].value == "=1+1" and detail["D2"].data_type == "s"
    hist = load_workbook(io.BytesIO(export_history(ledger.search()))).active
    assert hist["D3"].value == 371 and hist["A2"].data_type == "s"


@pytest.mark.parametrize("only_pass,count", [(True, 3), (False, 9)])
def test_zip_names_original_content(results, sources, only_pass, count):
    with zipfile.ZipFile(io.BytesIO(export_zip(results, sources, only_pass))) as z:
        assert len(set(z.namelist())) == count
        assert z.namelist()[0] == "20260430_636.00_杭州青禾信息技术_26330000000010002351.pdf"
        if not only_pass:
            assert z.namelist()[3].endswith("_2.pdf")
        for i, name in enumerate(z.namelist()):
            assert z.read(name) == sources[i].data


def test_zip_filename_safety(results, sources):
    results[0].record.seller_name = 'a:/?*\\b<>|"'
    with zipfile.ZipFile(io.BytesIO(export_zip(results, sources))) as z:
        assert "_ab_" in z.namelist()[0]


@pytest.mark.parametrize("mode,pages", [(2, 3), (4, 2)])
def test_paper_and_guides(sources, mode, pages):
    job = export_a4(sources, mode)
    assert (job.slots, job.pages, job.skipped) == (5, pages, [])
    with fitz.open(stream=job.pdf, filetype="pdf") as doc:
        assert len(doc) == pages
        for page in doc:
            assert tuple(page.rect)[2:] == fitz.paper_size("a4")
            assert len([d for d in page.get_drawings() if "3 4" in d["dashes"]]) == mode // 2
        assert doc[0].get_text().count("电子发票") == mode
    with Image.open(io.BytesIO(preview(job.pdf, pages - 1))) as im:
        assert im.size == (1190, 1684)


def test_image_and_multi_page_print(sources, png):
    with fitz.open(stream=sources[0].data, filetype="pdf") as doc:
        doc.fullcopy_page(0)
        two = doc.tobytes()
    jpg = io.BytesIO()
    Image.open(io.BytesIO(png)).save(jpg, "JPEG")
    files = [Source("img.jpg", jpg.getvalue()), Source("two.pdf", two),
             Source("bad.pdf", b"broken"), Source("img.png", png)]
    job = export_a4(files, 4)
    assert job.slots == 4 and job.pages == 1 and job.skipped == ["bad.pdf"]
    with fitz.open(stream=job.pdf, filetype="pdf") as doc:
        assert len(doc[0].get_image_info()) == 2
    assert not export_a4([sources[1], sources[2]]).pdf
    with pytest.raises(ValueError):
        export_a4(files, 3)
