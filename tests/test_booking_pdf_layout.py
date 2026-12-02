"""Exercise the production PDF renderer without importing storage/auth startup."""
import ast
from copy import deepcopy
from io import BytesIO
from pathlib import Path

import pytest
from pypdf import PdfReader
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[1]


def renderer():
    namespace = dict(BytesIO=BytesIO, canvas=canvas, A4=A4, colors=colors, deepcopy=deepcopy)
    font_path = ROOT / "app/pdf_fonts.py"
    namespace["__file__"] = str(font_path)
    exec(compile(font_path.read_text(), str(font_path), "exec"), namespace)
    # Only pure renderer helpers: no data migration, accounts, or customer files.
    for path, names in [
        (ROOT / "app/account_booking.py", {"public_booking"}),
        (ROOT / "app/booking_confirmation.py", {"draw_text_fit", "create_booking_pdf_buffer"}),
    ]:
        tree = ast.parse(path.read_text())
        functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
        assert {node.name for node in functions} == names
        exec(compile(ast.Module(body=functions, type_ignores=[]), str(path), "exec"), namespace)
    return namespace["create_booking_pdf_buffer"]


def sample(count=1):
    return {
        "account_id": "private-not-for-pdf", "booking_record_no": "BK-SAMPLE",
        "booking_no": "BK-SAMPLE", "booking_reference": "REFERENCE-001",
        "booking_date": "2026-12-02", "shipment_no": "SHP-SAMPLE", "si_no": "SI-SAMPLE",
        "packing_no": "PK-SAMPLE", "bl_no": "BL-SAMPLE", "invoice_no": "INV-SAMPLE",
        "exporter": "Fictional Export Ltd", "consignee": "Fictional Buyer Ltd",
        "exporter_address": "101 Example Road, Busan, Korea",
        "consignee_address": "202 Sample Avenue, Los Angeles, USA",
        "exporter_email": "export@example.invalid", "exporter_phone": "+82 00 0000 0000",
        "consignee_email": "buyer@example.invalid", "carrier": "Fictional Carrier",
        "vessel": "Sample Vessel", "voyage_no": "V001", "container_type": "40HC",
        "container_count": "1", "etd": "2026-12-10", "eta": "2026-12-20",
        "cut_off_date": "2026-12-08", "loading_place": "Example Warehouse",
        "port_of_loading": "Busan", "port_of_discharge": "Los Angeles",
        "place_of_delivery": "Sample Distribution Center",
        "remarks": "Fictional sample only",
        "total_carton": str(count), "total_net_weight": str(count * 10),
        "total_gross_weight": str(count * 12),
        "items": [dict(name=f"Sample item {i:03}", hs_code="123456", quantity="20",
                       carton="1", net_weight="10", gross_weight="12")
                  for i in range(1, count + 1)],
    }


def read_pdf(payload):
    original = deepcopy(payload)
    data = renderer()(payload).getvalue()
    assert payload == original
    return data, PdfReader(BytesIO(data))


def text_positions(page):
    found = []
    def visit(text, cm, tm, font, size):
        if text.strip():
            found.append((text.strip(), tm[4], tm[5], size))
    page.extract_text(visitor_text=visit)
    return found


@pytest.mark.parametrize("count", [0, 1, 18, 40])
def test_booking_header_transport_and_table_do_not_overlap(count):
    data, pdf = read_pdf(sample(count))
    assert data.startswith(b"%PDF")
    for page in pdf.pages:
        positions = text_positions(page)
        def pos(text):
            return next(row for row in positions if row[0] == text)
        assert pos("Exporter Contact:")[2] - pos("Carrier:")[2] >= 24
        if any(row[0] == "HS Code" for row in positions):
            assert pos("Delivery:")[2] - pos("HS Code")[2] >= 24
        assert pos("Exporter Contact:")[3] == 9
        assert pos("Carrier:")[3] == 9
        assert all(15 <= row[2] <= A4[1] - 30 for row in positions)
    text = "\n".join(page.extract_text() for page in pdf.pages)
    for i in range(1, count + 1):
        assert text.count(f"Sample item {i:03}") == 1
    assert "private-not-for-pdf" not in text
    assert text.count("Total Cartons:") == 1
    assert text.count("Authorized Signature") == 1


@pytest.mark.parametrize("count", [10, 11, 12, 13, 14, 15, 28, 40])
def test_booking_totals_leave_room_for_signature(count):
    _, pdf = read_pdf(sample(count))
    rows = text_positions(pdf.pages[-1])
    total = next(r for r in rows if r[0].startswith("Total Gross Weight:"))
    signature = next(r for r in rows if r[0] == "Authorized Signature")
    assert total[2] - signature[2] >= 54
    assert signature[2] >= 60


def test_long_labels_do_not_shrink_following_labels():
    payload = sample()
    payload["exporter"] = "A very long fictional exporter name " * 8
    payload["consignee"] = "A very long fictional consignee name " * 8
    _, pdf = read_pdf(payload)
    positions = text_positions(pdf.pages[0])
    assert next(r for r in positions if r[0] == "Exporter Addr:")[3] == 9
