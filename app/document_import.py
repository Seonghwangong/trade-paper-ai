"""Read-only file extraction. Saving uses the existing authenticated invoice flow."""
from __future__ import annotations

import csv
import hashlib
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from io import BytesIO, StringIO
import json
from pathlib import Path
import re
import unicodedata
from xml.etree import ElementTree as ET
from zipfile import ZipFile, BadZipFile

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse

from app.account_company import load_account_company
from app.routers.company import ACCOUNT_COMPANIES_FILE

router = APIRouter()
MAX_FILE = 8 * 1024 * 1024
MAX_TEXT = 200_000
MAX_ITEMS = 100
ALIASES = {
    'name': ('description', 'description of goods', 'item description', 'product', 'product name', 'item', 'item name', '품명', '품목', '제품명'),
    'specification': ('specification', 'specifications', 'spec', 'specs', '규격', '제품 규격'),
    'quantity': ('quantity', 'qty', '수량'),
    'unit_price': ('unit price', 'unitprice', 'price', 'price per unit', '단가'),
    'unit': ('unit', 'uom', '단위'),
    'amount': ('amount', 'total', 'line total', '금액'),
    'hs_code': ('hs code', 'hscode', 'hs', 'HS 코드', '세번'),
    'origin': ('origin', 'country of origin', '원산지'),
}
META = {
    'seller': ('seller', 'exporter', 'shipper', '수출자', '판매자', '공급자'),
    'buyer': ('buyer', 'importer', 'consignee', 'sold to', 'bill to', '수입자', '거래처', '구매자'),
    'seller_address': ('seller address', 'exporter address', '수출자 주소'),
    'buyer_address': ('buyer address', 'consignee address', '수입자 주소', '거래처 주소'),
    'buyer_email': ('buyer email', '수입자 이메일'),
    'currency': ('currency', '통화'),
    'invoice_date': ('invoice date', 'date', '발행일', '작성일', '송장 날짜'),
    'trade_term': ('incoterms', 'incoterm', 'trade term', '무역조건', '인도조건'),
    'payment_term': ('payment terms', 'payment term', '결제조건'),
    'source_reference': ('invoice no', 'invoice number', 'invoice #', '송장번호'),
}


def normalized(value):
    return re.sub(r'[\W_]+', '', unicodedata.normalize('NFKC', str(value)).casefold())


HEADER_MAP = {normalized(alias): key for key, aliases in ALIASES.items() for alias in aliases}
META_MAP = {normalized(alias): key for key, aliases in META.items() for alias in aliases}


def number(value):
    text = str(value).strip()
    # Only unambiguous dot decimals (including .5) and groups of three digits.
    if not re.fullmatch(r'(?:(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d{1,6})?|\.\d{1,6})', text):
        return ''
    try:
        result = Decimal(text.replace(',', ''))
        if result > Decimal('1000000000000'):
            return ''
        return format(result, 'f')
    except InvalidOperation:
        return ''


def _date(value):
    value = str(value).strip()
    if re.fullmatch(r'\d{4}[./-]\d{1,2}[./-]\d{1,2}', value):
        y, m, d = map(int, re.split('[./-]', value))
        try:
            return date(y, m, d).isoformat()
        except ValueError:
            pass
    return ''


def _excel_date(value, date1904):
    """Decode only whole-day values in explicitly date-formatted numeric cells."""
    try:
        serial = Decimal(value)
        if not serial.is_finite() or not 0 <= serial <= 3_000_000 or serial != serial.to_integral_value():
            return value
        days = int(serial)
        if date1904:
            return (date(1904, 1, 1) + timedelta(days=days)).isoformat()
        # Excel's serial 60 denotes the nonexistent 1900-02-29. Do not invent a day.
        if days == 0 or days == 60:
            return value
        return (date(1899, 12, 31) + timedelta(days=days - (days > 60))).isoformat()
    except (InvalidOperation, ValueError, OverflowError):
        return value


def parse_rows(rows):
    fields, items, warnings = {}, [], []
    headers = None
    header_width = 0
    skipped = 0
    raw_lines = []
    pending_meta = {}
    def remember(key, value):
        if key == 'currency':
            value = value.upper()
        if key in fields and fields[key] != value:
            warnings.append('conflicting_' + key)
        else:
            fields[key] = value
    for row in rows:
        cells = [str(c).strip()[:1000] for c in row]
        if not any(cells):
            continue
        raw_lines.append('\t'.join(cells))
        mapped, header_currencies = {}, []
        for i, cell in enumerate(cells):
            key = (HEADER_MAP | META_MAP).get(normalized(cell))
            labelled_currency = re.fullmatch(r'(.+?)\s*\(([A-Za-z]{3})\)', cell)
            if key is None and labelled_currency:
                key = HEADER_MAP.get(normalized(labelled_currency[1]))
                if key in {'unit_price', 'amount'}:
                    header_currencies.append(labelled_currency[2])
                else:
                    key = None
            if key:
                mapped[i] = key
        if 'name' in mapped.values() and 'quantity' in mapped.values():
            if len(set(mapped.values())) != len(mapped):
                warnings.append('duplicate_headers')
                headers = None
            else:
                headers = mapped
                header_width = len(cells)
                for currency in header_currencies:
                    remember('currency', currency)
            pending_meta = {}
            continue
        if pending_meta:
            for index, key in pending_meta.items():
                value = cells[index] if index < len(cells) else ''
                if value and normalized(value) not in META_MAP and ':' not in value:
                    remember(key, value)
            pending_meta = {}
            continue
        # Keep complete table rows with an explicit quantity or price for review,
        # even when the name is a metadata label (e.g. Date). Short metadata
        # rows such as Buyer,123 must not be turned into unpriced items.
        table_values = {key: cells[i] if i < len(cells) else ''
                        for i, key in (headers or {}).items()}
        core_columns = [i for i, key in (headers or {}).items()
                        if key in {'name', 'quantity', 'unit_price'}]
        price_text = table_values.get('unit_price', '')
        price_prefix = re.fullmatch(r'([A-Za-z]{3})\s+(.+)', price_text)
        explicit_price = number(price_prefix[2] if price_prefix else price_text)
        item_row = bool(len(core_columns) == 3 and all(i < len(cells) for i in core_columns)
                        and table_values.get('name')
                        and (number(table_values.get('quantity', '')) or explicit_price))
        meta_found = False
        for i, cell in enumerate(cells if not item_row else []):
            parts = re.split(r'\s*[:：]\s*', cell, maxsplit=1)
            label = parts[0]
            key = META_MAP.get(normalized(label))
            if key:
                value = parts[1] if len(parts) == 2 else (cells[i + 1] if i + 1 < len(cells) else '')
                if value and normalized(value) not in META_MAP:
                    remember(key, value)
                else:
                    pending_meta[i] = key
                meta_found = True
        if meta_found or not headers:
            continue
        # A product such as "Total station" is not a summary row. Require the
        # whole cell to be a total label, optionally followed by its amount.
        if re.fullmatch(r'(?:grand\s*total|sub\s*total|total|합계|총계)\s*(?::\s*)?(?:(?:[A-Z]{3}|[$€£₩])?\s*[\d,.]+(?:\s*[A-Z]{3})?)?', cells[0], re.I):
            headers = None
            continue
        # Extra nonempty cells can indicate a broken delimiter/column shift.
        # Retain the original row for review instead of assigning wrong numbers.
        if any(cells[header_width:]):
            warnings.append('column_mismatch')
            skipped += 1
            continue
        item = {key: cells[i] if i < len(cells) else '' for i, key in headers.items()}
        for key in META:
            if key in item:
                value = item.pop(key)
                if value:
                    remember(key, value)
        if not item.get('name'):
            skipped += 1
            continue
        # Keep explicit product specifications in the shared description used by
        # both PDFs. Never infer them from packaging dimensions or master data.
        specification = item.pop('specification', '')
        if specification:
            item['name'] += ' / ' + specification
            warnings.append('specification_joined')
        # A named source item still needs review when both numeric values are
        # blank (for example after skipping formulas). Do not silently lose it.
        if len(items) >= MAX_ITEMS:
            raise ValueError('too_many_items')
        for key in ('quantity', 'unit_price', 'amount'):
            if key in item or key != 'amount':
                raw = item.get(key, '')
                money = re.fullmatch(r'([A-Za-z]{3})\s+(.+)', raw) if key != 'quantity' else None
                if money:
                    remember('currency', money[1])
                    raw = money[2]
                item[key] = number(raw)
        if item.get('amount') and item.get('quantity') and item.get('unit_price'):
            if abs(Decimal(item['quantity']) * Decimal(item['unit_price']) - Decimal(item['amount'])) > Decimal('.01'):
                item['check_amount'] = True
        items.append(item)
    if skipped:
        warnings.append('unrecognized_rows')
    if not items:
        warnings.append('no_items')
    for key in ('seller', 'buyer', 'invoice_date', 'currency'):
        fields.setdefault(key, '')
    fields['invoice_date'] = _date(fields['invoice_date'])
    currency = fields['currency'].upper()
    fields['currency'] = currency if re.fullmatch(r'[A-Z]{3}', currency) and 'conflicting_currency' not in warnings else ''
    return {'fields': fields, 'items': items, 'warnings': sorted(set(warnings)), 'source_text': '\n'.join(raw_lines)[:MAX_TEXT]}


def text_rows(text):
    """Columns are tabs (PDF/OCR geometry) or two spaces; no guessed numbers."""
    rows = []
    for line in text.splitlines():
        cells = re.split(r'\t| {2,}', line.strip())
        rows.append(cells)
    return rows


def spreadsheet_rows(data, filename, sheet_index=0):
    if filename.lower().endswith('.csv'):
        try:
            # Excel Unicode exports identify their byte order explicitly.
            # Never guess UTF-16 for unmarked input or fall back from a bad BOM.
            if data.startswith((b'\xff\xfe', b'\xfe\xff')):
                try:
                    text = data.decode('utf-16')
                except UnicodeDecodeError as exc:
                    raise ValueError('encoding') from exc
            else:
                text = data.decode('utf-8-sig')
        except UnicodeDecodeError:
            try:
                text = data.decode('cp949')
            except UnicodeDecodeError as exc:
                raise ValueError('encoding') from exc
        if len(text) > MAX_TEXT:
            raise ValueError('too_large')
        # Let csv recognize CR/LF records while preserving quoted line breaks.
        try:
            dialect = csv.Sniffer().sniff(text[:8192], delimiters=',;\t')
        except csv.Error:
            # Metadata rows can have fewer columns than the item table, which
            # defeats Sniffer for Excel's tab-separated Unicode exports.
            dialect = csv.excel
            candidates = []
            for delimiter in ',;\t':
                for row in csv.reader(StringIO(text[:8192], newline=''), delimiter=delimiter):
                    headers = {HEADER_MAP.get(normalized(cell)) for cell in row}
                    if {'name', 'quantity'} <= headers:
                        candidates.append(delimiter)
                        break
            if len(candidates) == 1:
                rows = list(csv.reader(StringIO(text, newline=''), delimiter=candidates[0]))
            else:
                rows = list(csv.reader(StringIO(text, newline=''), dialect))
        else:
            rows = list(csv.reader(StringIO(text, newline=''), dialect))
        if len(rows) > 2000 or any(len(r) > 100 for r in rows):
            raise ValueError('too_large')
        return rows, ['CSV'], []
    if not filename.lower().endswith('.xlsx'):
        raise ValueError('unsupported')
    try:
        with ZipFile(BytesIO(data)) as archive:
            infos = archive.infolist()
            if len(infos) > 2000 or sum(i.file_size for i in infos) > 20 * 1024 * 1024:
                raise ValueError('too_large')
            if any(i.flag_bits & 1 for i in infos):
                raise ValueError('encrypted')
            ns = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
            def xml(name):
                content = archive.read(name)
                if b'<!DOCTYPE' in content.upper() or b'<!ENTITY' in content.upper():
                    raise ValueError('invalid_file')
                return ET.fromstring(content)
            workbook = xml('xl/workbook.xml')
            properties = workbook.find('s:workbookPr', ns)
            epoch = properties.attrib.get('date1904', '0') if properties is not None else '0'
            if epoch not in {'0', 'false', '1', 'true'}:
                raise ValueError('invalid_file')
            date1904 = epoch in {'1', 'true'}
            date_styles = set()
            zero_pad_styles = {}
            if 'xl/styles.xml' in archive.namelist():
                styles = xml('xl/styles.xml')
                formats = {int(fmt.attrib['numFmtId']): fmt.attrib.get('formatCode', '').lower()
                           for fmt in styles.findall('s:numFmts/s:numFmt', ns)}
                for index, style in enumerate(styles.findall('s:cellXfs/s:xf', ns)):
                    format_id = int(style.attrib.get('numFmtId', '0'))
                    if style.attrib.get('applyNumberFormat') in {'0', 'false'}:
                        continue
                    if format_id in {14, 15} or formats.get(format_id, '').split(';')[0] in {'yyyy-mm-dd', 'yyyy/mm/dd', 'yyyy.mm.dd'}:
                        date_styles.add(index)
                    if re.fullmatch(r'0{2,20}', formats.get(format_id, '')):
                        zero_pad_styles[index] = len(formats[format_id])
            sheets = workbook.findall('s:sheets/s:sheet', ns)
            if sheet_index < 0 or sheet_index >= len(sheets):
                raise ValueError('invalid_sheet')
            rels = {r.attrib['Id']: r.attrib['Target'] for r in xml('xl/_rels/workbook.xml.rels') if r.attrib.get('TargetMode') != 'External'}
            rid = sheets[sheet_index].attrib.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')
            target = rels.get(rid, '')
            target = target.lstrip('/') if target.startswith('/') else 'xl/' + target
            if '..' in target.split('/') or not target.startswith('xl/worksheets/'):
                raise ValueError('invalid_file')
            strings = []
            if 'xl/sharedStrings.xml' in archive.namelist():
                strings = [''.join(t.text or '' for t in si.findall('.//s:t', ns)) for si in xml('xl/sharedStrings.xml')]
            rows, warnings = [], []
            for row in xml(target).findall('s:sheetData/s:row', ns):
                values = {}
                for cell in row.findall('s:c', ns):
                    ref = cell.attrib.get('r', '')
                    letters = re.match(r'[A-Z]+', ref)
                    if not letters:
                        continue
                    col = 0
                    for char in letters[0]:
                        col = col * 26 + ord(char) - 64
                    if col > 100:
                        raise ValueError('too_large')
                    if cell.find('s:f', ns) is not None:
                        warnings.append('formulas_skipped')
                        value = ''  # Never execute formulas or trust a stale cached result.
                    elif cell.attrib.get('t') == 'inlineStr':
                        value = ''.join(t.text or '' for t in cell.findall('.//s:t', ns))
                    else:
                        value = cell.findtext('s:v', '', ns)
                        if cell.attrib.get('t') == 's':
                            index = int(value)
                            if not 0 <= index < len(strings):
                                raise ValueError('invalid_file')
                            value = strings[index]
                        elif cell.attrib.get('t') == 'b':
                            # Excel stores booleans as 0/1; these are not order numbers.
                            value = {'1': 'TRUE', '0': 'FALSE', 'true': 'TRUE', 'false': 'FALSE'}.get(value, '')
                        elif cell.attrib.get('t', 'n') == 'n':
                            style_index = int(cell.attrib.get('s', '0'))
                            if style_index in date_styles:
                                value = _excel_date(value, date1904)
                            elif style_index in zero_pad_styles and re.fullmatch(r'[0-9]{1,20}', value):
                                value = str(int(value)).zfill(zero_pad_styles[style_index])
                    values[col - 1] = value
                rows.append([values.get(i, '') for i in range(max(values, default=-1) + 1)])
                if len(rows) > 2000 or sum(len(str(c)) for c in rows[-1]) > MAX_TEXT:
                    raise ValueError('too_large')
            if sum(len(str(c)) for row in rows for c in row) > MAX_TEXT:
                raise ValueError('too_large')
            return rows, [s.attrib.get('name', 'Sheet') for s in sheets], sorted(set(warnings))
    except (BadZipFile, ET.ParseError, KeyError, IndexError, RuntimeError, OverflowError) as exc:
        raise ValueError('invalid_file') from exc


def _account(request):
    user = request.scope.get('trade_paper_user') or {}
    account = str(user.get('account_id', '')).strip()
    if not account:
        raise HTTPException(401, 'Login required')
    if user.get('role') == 'Viewer':
        raise HTTPException(403, 'Viewer role is read-only')
    return account


@router.get('/import-document', response_class=HTMLResponse)
def import_page(request: Request):
    from app import order_ai
    account = _account(request)
    lang = 'ko' if request.query_params.get('lang', request.cookies.get('tp_language', 'en')) == 'ko' else 'en'
    company = load_account_company(account, ACCOUNT_COMPANIES_FILE)
    user = request.scope.get('trade_paper_user') or {}
    draft_scope = hashlib.sha256((account + '\0' + str(user.get('email', '')).strip().casefold()).encode()).hexdigest()
    repeat_no = request.query_params.get('repeat_invoice', '').strip()
    repeat_draft = repeat_invoice_draft(account, repeat_no) if repeat_no else None
    bootstrap = json.dumps({'lang': lang, 'ai_enabled': order_ai.available(account), 'ai_usage': order_ai.usage(account), 'draft_scope': draft_scope, 'repeat_draft': repeat_draft, 'company': {k: company.get(k, '') for k in ('name', 'address')}}, ensure_ascii=False).replace('<', '\\u003c')
    template = Path(__file__).with_name('templates').joinpath('document_import.html').read_text()
    return HTMLResponse(template.replace('__LANG__', lang).replace('__BOOTSTRAP__', bootstrap), headers={'Cache-Control': 'no-store'})


def repeat_invoice_draft(account, invoice_no):
    """Read a tenant-owned invoice into an unsaved, explicitly reviewed new order."""
    from app.invoice import _owned_invoice
    record = _owned_invoice(invoice_no, account)
    if record.get('archived_at'):
        raise HTTPException(404, 'Invoice not found')
    source_items = record.get('items', [])
    if not isinstance(source_items, list) or len(source_items) > MAX_ITEMS:
        raise HTTPException(422, 'This invoice cannot be reused in the draft editor. Open the original invoice instead.')
    def text(value, limit=1000):
        result = '' if value is None else str(value)
        if len(result) > limit:
            raise HTTPException(422, 'This invoice contains text too long for the draft editor. Open the original invoice instead.')
        return result
    fields = {key: text(record.get(key)) for key in META if key != 'source_reference'}
    fields['invoice_date'] = date.today().isoformat()
    fields['source_reference'] = ''
    items = []
    for item in source_items:
        if not isinstance(item, dict):
            raise HTTPException(422, 'This invoice contains an unreadable item. Open the original invoice instead.')
        # Same description + " / " + specification limit as import review.
        items.append({key: text(item.get(key), 2003 if key == 'name' else 1000)
                      for key in ('name', 'quantity', 'unit', 'unit_price', 'hs_code', 'origin')})
    # Only supported editable fields travel to the new document. Old document,
    # shipment, payment, PDF and packing identifiers must never be inherited.
    lines = ['Invoice: ' + invoice_no, 'Invoice date: ' + text(record.get('invoice_date'))]
    lines += [key.replace('_', ' ').title() + ': ' + value for key, value in fields.items()
              if key not in ('invoice_date', 'source_reference') and value]
    lines.append('Description\tQty\tUnit\tUnit price\tHS code\tOrigin')
    lines += ['\t'.join(item.values()) for item in items]
    source_text = '\n'.join(lines)
    if len(source_text) > MAX_TEXT:
        raise HTTPException(422, 'This invoice is too large for the draft editor. Open the original invoice instead.')
    return {'fields': fields, 'items': items, 'source_text': source_text,
            'warnings': ['repeat_review'], 'unmatched_lines': [],
            'source_label': invoice_no, 'restored': True}


@router.post('/import-document/extract')
async def extract(request: Request):
    account = _account(request)
    # Stream before multipart parsing to bound both memory and temporary storage.
    content = bytearray()
    async for part in request.stream():
        content.extend(part)
        if len(content) > MAX_FILE + 65536:
            raise HTTPException(413, 'too_large')
    request._body = bytes(content)
    try:
        if request.headers.get('content-type', '').startswith('application/json'):
            body = json.loads(content)
            text = body.get('text')
            if not isinstance(text, str) or len(text) > MAX_TEXT:
                raise ValueError('too_large')
            if body.get('mode') == 'ai_order':
                from app import order_ai
                result = await order_ai.extract(request, account, body)
            elif body.get('mode') == 'order_note':
                from app.order_notes import parse_order_note
                result = parse_order_note(text)
            else:
                result = parse_rows(text_rows(text))
        else:
            async with request.form(max_files=1, max_fields=1) as form:
                upload = form.get('file')
                if not hasattr(upload, 'read'):
                    raise ValueError('invalid_file')
                data = await upload.read(MAX_FILE + 1)
                if len(data) > MAX_FILE:
                    raise ValueError('too_large')
                rows, sheets, warnings = spreadsheet_rows(data, upload.filename or '', int(form.get('sheet', 0)))
                result = parse_rows(rows)
                result['sheets'] = sheets
                result['warnings'] = sorted(set(result['warnings'] + warnings))
        return JSONResponse(result, headers={'Cache-Control': 'no-store'})
    except (ValueError, TypeError, csv.Error, AttributeError) as exc:
        code = str(exc) if str(exc) in {'too_large', 'too_many_items', 'unsupported', 'encoding', 'encrypted', 'invalid_sheet', 'empty_note', 'note_too_large'} else 'invalid_file'
        raise HTTPException(422, code) from exc
