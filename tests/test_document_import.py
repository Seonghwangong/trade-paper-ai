import asyncio
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app import document_import as subject


CSV = b'Seller,Demo Export Ltd\nBuyer,Example Buyer Ltd\nInvoice Date,2026-10-25\nCurrency,USD\nDescription,Qty,Unit,Unit Price,Amount\nCotton shirts,100,PCS,8.50,850\nSteel bolts,50,PCS,2,100\n'


def test_csv_and_positioned_text_preserve_values_without_inventing_fields():
    rows, sheets, warnings = subject.spreadsheet_rows(CSV, 'source.csv')
    draft = subject.parse_rows(rows)
    assert draft['fields']['buyer'] == 'Example Buyer Ltd'
    assert draft['fields']['invoice_date'] == '2026-10-25'
    assert draft['items'][0]['quantity'] == '100'
    assert draft['items'][0]['unit_price'] == '8.50'
    assert 'buyer_address' not in draft['fields']
    assert draft['warnings'] == []
    assert draft == subject.parse_rows(subject.text_rows(draft['source_text']))


def test_korean_headers_missing_prices_and_conflicting_parties_are_visible():
    result = subject.parse_rows([['수출자: 수출회사'], ['수입자: ABC'], ['수입자: XYZ'], ['작성일', '06/04/2026'], ['통화', '$'], ['품명', '수량', '단가'], ['면 티셔츠', '1,000', '8,50']])
    assert result['fields']['buyer'] == 'ABC'
    assert result['fields']['invoice_date'] == ''
    assert result['fields']['currency'] == ''
    assert result['items'][0]['quantity'] == '1000'
    assert result['items'][0]['unit_price'] == ''
    assert 'conflicting_buyer' in result['warnings']


@pytest.mark.parametrize('value', ['NaN', 'Infinity', '-1', '8,50', '1e3', '1000000000001', '=SUM(A1:A5)', '<script>', '12.00USD'])
def test_unreadable_numbers_never_become_zero_or_formulas(value):
    assert subject.number(value) == ''


def test_total_mismatch_and_duplicate_columns_require_review():
    result = subject.parse_rows([['Description','Qty','Unit Price','Amount'], ['T-shirt','10','5','500']])
    assert result['items'][0]['check_amount'] is True
    duplicate = subject.parse_rows([['Description','Qty','Qty'], ['A','1','2']])
    assert not duplicate['items']
    assert 'duplicate_headers' in duplicate['warnings']


def test_text_pdf_empty_columns_currency_prefix_and_footer_are_not_shifted_into_items():
    result = subject.parse_rows([
        ['SELLER','BUYER'],['Demo Export','Demo Import'],
        ['Item','HS Code','Qty','Unit Price','Total'],
        ['Shirts','','100','USD 8.50','USD 850.00'],
        ['TOTAL: USD 850.00'],['Authorized Signature:'],
    ])
    assert result['fields']['seller']=='Demo Export'
    assert result['fields']['buyer']=='Demo Import'
    assert result['fields']['currency']=='USD'
    assert len(result['items'])==1
    assert result['items'][0]['hs_code']==''
    assert result['items'][0]['quantity']=='100'
    assert result['items'][0]['unit_price']=='8.50'


def test_flat_spreadsheet_can_repeat_buyer_and_currency_columns():
    result=subject.parse_rows([['Buyer','Currency','Description','Qty','Unit Price'],['ABC','USD','Bolts','50','2']])
    assert result['fields']['buyer']=='ABC'
    assert result['fields']['currency']=='USD'
    assert result['items'][0]['name']=='Bolts'


def test_imported_other_seller_does_not_inherit_account_address(tmp_path,monkeypatch):
    from app import invoice, buyer, product
    file=tmp_path/'invoices.json';file.write_text('[]')
    monkeypatch.setattr(invoice,'INVOICE_FILE',file)
    monkeypatch.setattr(invoice,'load_account_company',lambda *a:{'name':'Own Company','address':'Private address','email':'own@example.com'})
    monkeypatch.setattr(buyer,'load_buyers',lambda *a:[])
    monkeypatch.setattr(product,'enrich_items_from_products',lambda *a:None)
    monkeypatch.setattr(invoice,'load_proformas',lambda *a:[])
    monkeypatch.setattr(invoice,'link_direct_document',lambda *a:None)
    monkeypatch.setattr(invoice,'record_request_audit',lambda *a,**k:None)
    result=invoice.create_invoice(request(b''),{'seller':'Other Seller','buyer':'Buyer','items':[{'name':'A','quantity':1,'unit_price':2}]})
    assert result['seller_address']==''
    assert result['seller_email']==''


def workbook(sheet='<row r="1"><c r="A1" t="inlineStr"><is><t>Description</t></is></c><c r="B1" t="inlineStr"><is><t>Qty</t></is></c><c r="C1" t="inlineStr"><is><t>Unit Price</t></is></c></row><row r="2"><c r="A2" t="inlineStr"><is><t>Bolts</t></is></c><c r="B2"><v>100</v></c><c r="C2"><f>1+1</f><v>2</v></c></row>', target='worksheets/sheet1.xml', shared_strings=None):
    stream=BytesIO()
    with ZipFile(stream,'w',ZIP_DEFLATED) as z:
        z.writestr('xl/workbook.xml','<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Order" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr('xl/_rels/workbook.xml.rels',f'<Relationships><Relationship Id="rId1" Target="{target}"/></Relationships>')
        z.writestr('xl/worksheets/sheet1.xml',f'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>{sheet}</sheetData></worksheet>')
        if shared_strings is not None:
            z.writestr('xl/sharedStrings.xml', f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">{shared_strings}</sst>')
    return stream.getvalue()


@pytest.mark.parametrize('field', ['quantity', 'unit_price'])
@pytest.mark.parametrize('index', ['-1', '-2', '2', 'not-a-reference', '0'])
def test_xlsx_shared_string_reference_never_uses_an_unrelated_number(field, index, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    quantity = f'<c r="B2" t="s"><v>{index}</v></c>' if field == 'quantity' else '<c r="B2"><v>12</v></c>'
    price = f'<c r="C2" t="s"><v>{index}</v></c>' if field == 'unit_price' else '<c r="C2"><v>6</v></c>'
    sheet = (
        '<row r="1"><c r="A1" t="inlineStr"><is><t>Description</t></is></c>'
        '<c r="B1" t="inlineStr"><is><t>Qty</t></is></c>'
        '<c r="C1" t="inlineStr"><is><t>Unit Price</t></is></c></row>'
        '<row r="2"><c r="A2" t="inlineStr"><is><t>Fictional Bolts</t></is></c>'
        + quantity + price + '</row>'
    )
    data = workbook(sheet, shared_strings='<si><t>120</t></si><si><t>6</t></si>')
    body = (b'--boundary\r\nContent-Disposition: form-data; name="file"; filename="order.xlsx"\r\n'
            b'Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet\r\n\r\n'
            + data + b'\r\n--boundary--\r\n')
    incoming = request(body, 'multipart/form-data; boundary=boundary')
    if index == '0':
        response = asyncio.run(subject.extract(incoming))
        assert json.loads(response.body)['items'][0][field] == '120'
    else:
        with pytest.raises(HTTPException) as error:
            asyncio.run(subject.extract(incoming))
        assert error.value.status_code == 422
        assert error.value.detail == 'invalid_file'
    assert not list(tmp_path.iterdir())


def test_xlsx_formula_is_not_executed_or_replaced_by_stale_cached_value():
    rows,sheets,warnings=subject.spreadsheet_rows(workbook(),'source.xlsx')
    result=subject.parse_rows(rows)
    assert sheets==['Order']
    assert warnings==['formulas_skipped']
    assert result['items'][0]['quantity']=='100'
    assert result['items'][0]['unit_price']==''


@pytest.mark.parametrize('column,field', [('B', 'quantity'), ('C', 'unit_price')])
@pytest.mark.parametrize('stored,display', [('1', 'TRUE'), ('0', 'FALSE')])
def test_xlsx_boolean_is_reviewable_but_never_a_quantity_or_price(column, field, stored, display):
    sheet = (
        '<row r="1"><c r="A1" t="inlineStr"><is><t>Description</t></is></c>'
        '<c r="B1" t="inlineStr"><is><t>Qty</t></is></c>'
        '<c r="C1" t="inlineStr"><is><t>Unit Price</t></is></c></row>'
        '<row r="2"><c r="A2" t="inlineStr"><is><t>Fictional Mug</t></is></c>'
        + (f'<c r="B2" t="b"><v>{stored}</v></c><c r="C2"><v>6</v></c>'
           if column == 'B' else f'<c r="B2"><v>12</v></c><c r="C2" t="b"><v>{stored}</v></c>')
        + '</row>'
    )
    data = workbook(sheet)
    body = (b'--boundary\r\nContent-Disposition: form-data; name="file"; filename="order.xlsx"\r\n'
            b'Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet\r\n\r\n'
            + data + b'\r\n--boundary--\r\n')
    response = asyncio.run(subject.extract(request(body, 'multipart/form-data; boundary=boundary')))
    draft = json.loads(response.body)
    assert response.headers['cache-control'] == 'no-store'
    assert draft['items'][0][field] == ''
    assert display in draft['source_text']
    assert draft['items'][0]['unit_price' if field == 'quantity' else 'quantity'] == ('6' if field == 'quantity' else '12')


def test_xlsx_refuses_traversal_oversized_archives_and_entities():
    with pytest.raises(ValueError): subject.spreadsheet_rows(workbook(target='../outside.xml'),'a.xlsx')
    with pytest.raises(ValueError): subject.spreadsheet_rows(workbook(sheet='<!DOCTYPE x>'),'a.xlsx')
    stream=BytesIO()
    with ZipFile(stream,'w',ZIP_DEFLATED) as z: z.writestr('large',b'0'*(21*1024*1024))
    with pytest.raises(ValueError,match='too_large'): subject.spreadsheet_rows(stream.getvalue(),'a.xlsx')


def request(body, content_type='application/json', user=None):
    async def receive(): return {'type':'http.request','body':body,'more_body':False}
    return Request({'type':'http','method':'POST','path':'/import-document/extract','headers':[(b'content-type',content_type.encode())],'query_string':b'','trade_paper_user':user or {'account_id':'a','role':'Owner'}},receive)


def test_extraction_is_read_only_and_account_guarded(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    response=asyncio.run(subject.extract(request(json.dumps({'text':'Buyer: Demo\nDescription\tQty\tUnit Price\nShirt\t2\t4'}).encode())))
    assert json.loads(response.body)['items'][0]['quantity']=='2'
    assert response.headers['cache-control']=='no-store'
    assert not list(tmp_path.iterdir())
    for user in ({'account_id':''},{'account_id':'a','role':'Viewer'}):
        with pytest.raises(HTTPException) as error: asyncio.run(subject.extract(request(b'{}',user=user)))
        assert error.value.status_code in (401,403)


def test_multipart_csv_is_bounded_and_parsed_after_reading_stream():
    body=b'--boundary\r\nContent-Disposition: form-data; name="file"; filename="source.csv"\r\nContent-Type: text/csv\r\n\r\n'+CSV+b'\r\n--boundary\r\nContent-Disposition: form-data; name="sheet"\r\n\r\n0\r\n--boundary--\r\n'
    response=asyncio.run(subject.extract(request(body,'multipart/form-data; boundary=boundary')))
    assert len(json.loads(response.body)['items'])==2
    with pytest.raises(HTTPException) as error: asyncio.run(subject.extract(request(b'x'*(subject.MAX_FILE+65537))))
    assert error.value.status_code==413


def test_preview_escapes_company_bootstrap_and_is_not_public(tmp_path,monkeypatch):
    file=tmp_path/'companies.json';file.write_text(json.dumps([{'account_id':'a','name':'</script><script>alert(1)</script>'}]))
    monkeypatch.setattr(subject,'ACCOUNT_COMPANIES_FILE',file)
    page=subject.import_page(request(b'')).body.decode()
    assert '\\u003c/script>' in page
    assert '</script><script>alert' not in page
    from app.auth import PUBLIC_PATHS
    assert '/import-document' not in PUBLIC_PATHS
    assert '/import-document/extract' not in PUBLIC_PATHS


def test_draft_recovery_scope_isolated_by_account_and_user(monkeypatch):
    import re
    monkeypatch.setattr(subject, 'load_account_company', lambda *args: {})
    def scope(account, email):
        page = subject.import_page(request(b'', user={'account_id': account, 'email': email, 'role': 'Owner'})).body.decode()
        config = json.loads(re.search(r'<script id="import-config" type="application/json">(.*?)</script>', page).group(1))
        return config['draft_scope']
    a = scope('a', 'first@example.com')
    assert len(a) == 64
    assert a == scope('a', 'FIRST@example.com')
    assert a != scope('b', 'first@example.com')
    assert a != scope('a', 'second@example.com')


def test_import_uses_existing_document_creation_and_never_sends_email():
    from app.subscription import DOCUMENT_CREATION_PATHS
    assert '/invoice' in DOCUMENT_CREATION_PATHS
    js=Path(subject.__file__).with_name('static').joinpath('document_import.js').read_text()
    assert "fetch('/invoice'" in js
    assert '.innerHTML' not in js
    assert "'/document-email" not in js
    assert 'isEvalSupported:false' in js
    assert "workerPath:'/static/vendor/" in js


@pytest.mark.parametrize('source,expected', [('.5', '0.5'), ('.500000', '0.500000'),
                                            ('.000001', '0.000001'), ('.0', '0.0')])
def test_explicit_leading_dot_decimals_preserve_source_value(source, expected):
    assert subject.number(source) == expected


@pytest.mark.parametrize('source', ['.', '.0000001', '-.5', '+.5', ',5', '.5USD', '.5e2'])
def test_ambiguous_or_out_of_range_leading_decimals_need_review(source):
    assert subject.number(source) == ''


@pytest.mark.parametrize('kind', ['csv', 'xlsx'])
def test_leading_dot_source_values_survive_import_review(kind):
    if kind == 'csv':
        data = b'Description,Qty,Unit Price,Amount\nFictional fractional material,.5,.25,.125\n'
    else:
        data = workbook('<row><c r="A1" t="inlineStr"><is><t>Description</t></is></c>'
                        '<c r="B1" t="inlineStr"><is><t>Qty</t></is></c>'
                        '<c r="C1" t="inlineStr"><is><t>Unit Price</t></is></c>'
                        '<c r="D1" t="inlineStr"><is><t>Amount</t></is></c></row>'
                        '<row><c r="A2" t="inlineStr"><is><t>Fictional fractional material</t></is></c>'
                        '<c r="B2"><v>.5</v></c><c r="C2"><v>.25</v></c>'
                        '<c r="D2"><v>.125</v></c></row>')
    rows, _, _ = subject.spreadsheet_rows(data, 'fictional.' + kind)
    draft = subject.parse_rows(rows)
    assert draft['items'] == [dict(name='Fictional fractional material', quantity='0.5',
                                   unit_price='0.25', amount='0.125')]
    assert '.5' in draft['source_text']
    assert draft['fields']['invoice_date'] == ''


@pytest.mark.parametrize('code', ['usd', 'Usd', 'uSd'])
def test_file_currency_prefix_case_does_not_discard_explicit_prices(code):
    result = subject.parse_rows([['Description', 'Qty', 'Unit Price', 'Amount'],
                                 ['Fictional bolts', '2', code + ' 8.50', code + ' 17.00']])
    assert result['fields']['currency'] == 'USD'
    assert result['items'] == [dict(name='Fictional bolts', quantity='2', unit_price='8.50', amount='17.00')]
    assert code + ' 8.50' in result['source_text']


def test_lowercase_currency_conflict_stays_unconfirmed_with_values_preserved():
    rows, _, _ = subject.spreadsheet_rows(
        b'Currency,USD\nDescription,Qty,Unit Price\nFictional bolts,2,eur 8.50\n', 'fictional.csv')
    result = subject.parse_rows(rows)
    assert result['fields']['currency'] == ''
    assert 'conflicting_currency' in result['warnings']
    assert result['items'][0]['unit_price'] == '8.50'
    assert 'eur 8.50' in result['source_text']


@pytest.mark.parametrize('source', ['usd8.50', 'us 8.50', 'usdd 8.50', 'uſd 8.50'])
def test_invalid_currency_prefix_is_not_inferred(source):
    result = subject.parse_rows([['Description', 'Qty', 'Unit Price'], ['Fictional bolts', '2', source]])
    assert result['fields']['currency'] == ''
    assert result['items'][0]['unit_price'] == ''


@pytest.mark.parametrize('header', ['HS 코드', 'HS코드', 'hs 코드'])
@pytest.mark.parametrize('kind', ['csv', 'xlsx'])
def test_explicit_korean_hs_header_preserves_source_code_without_classification(header, kind):
    if kind == 'csv':
        data = ('품명,수량,단가,' + header + '\n가상 품목,2,3,001234\n').encode('utf-8')
    else:
        data = workbook('<row><c r="A1" t="inlineStr"><is><t>품명</t></is></c>'
                        '<c r="B1" t="inlineStr"><is><t>수량</t></is></c>'
                        '<c r="C1" t="inlineStr"><is><t>단가</t></is></c>'
                        '<c r="D1" t="inlineStr"><is><t>' + header + '</t></is></c></row>'
                        '<row><c r="A2" t="inlineStr"><is><t>가상 품목</t></is></c>'
                        '<c r="B2"><v>2</v></c><c r="C2"><v>3</v></c>'
                        '<c r="D2" t="inlineStr"><is><t>001234</t></is></c></row>')
    rows, _, _ = subject.spreadsheet_rows(data, 'fictional.' + kind)
    draft = subject.parse_rows(rows)
    assert draft['items'][0]['hs_code'] == '001234'
    assert '001234' in draft['source_text']
    assert draft['fields']['invoice_date'] == ''
    assert draft['items'][0].get('origin', '') == ''


def test_unlabelled_hs_like_digits_are_not_inferred_as_customs_code():
    result = subject.parse_rows([['품명', '수량', '단가'], ['가상 001234 품목', '2', '3']])
    assert result['items'][0].get('hs_code', '') == ''


@pytest.mark.parametrize('name', ['Date', 'Seller', 'Currency'])
def test_priced_table_item_is_not_consumed_as_metadata_label(name):
    result = subject.parse_rows([['Seller', 'Fictional Exporter'],
                                 ['Buyer', 'Fictional Buyer'],
                                 ['Description', 'Qty', 'Unit Price'],
                                 [name, '2', '3'], ['Fictional free sample', '1', '0']])
    assert [item['name'] for item in result['items']] == [name, 'Fictional free sample']
    assert result['items'][0]['quantity'] == '2'
    assert result['items'][0]['unit_price'] == '3'
    assert result['fields']['seller'] == 'Fictional Exporter'
    assert result['fields']['buyer'] == 'Fictional Buyer'
    assert result['fields']['invoice_date'] == ''
    assert result['fields']['currency'] == ''


def test_actual_metadata_after_table_is_still_read_without_numeric_item_values():
    result = subject.parse_rows([['Description', 'Qty', 'Unit Price'], ['Date', '2', '3'],
                                 ['Buyer', 'Fictional Buyer'], ['Currency', 'USD']])
    assert result['items'] == [dict(name='Date', quantity='2', unit_price='3')]
    assert result['fields']['buyer'] == 'Fictional Buyer'
    assert result['fields']['currency'] == 'USD'


@pytest.mark.parametrize('price', ['', 'pending', '=A1*2', 'usd 3'])
@pytest.mark.parametrize('quantity', ['2', '0'])
def test_full_width_named_item_with_explicit_quantity_survives_price_review(price, quantity):
    result = subject.parse_rows([['Seller', 'Fictional Seller'],
                                 ['Description', 'Qty', 'Unit Price'], ['Date', quantity, price]])
    assert len(result['items']) == 1
    assert result['items'][0]['name'] == 'Date'
    assert result['items'][0]['quantity'] == quantity
    assert result['items'][0]['unit_price'] == ('3' if price == 'usd 3' else '')
    assert result['fields']['seller'] == 'Fictional Seller'
    assert result['fields']['invoice_date'] == ''
    if price:
        assert price in result['source_text']


def test_short_numeric_buyer_metadata_is_not_assumed_to_be_unpriced_item():
    result = subject.parse_rows([['Description', 'Qty', 'Unit Price'],
                                 ['Buyer', '123'], ['Fictional bolts', '2', '3']])
    assert result['fields']['buyer'] == '123'
    assert [item['name'] for item in result['items']] == ['Fictional bolts']


@pytest.mark.parametrize('quantity', ['', 'pending', '=SUM(A1:A2)'])
@pytest.mark.parametrize('price', ['3', '0', 'usd 3'])
def test_explicit_price_keeps_unknown_quantity_item_and_following_row(quantity, price):
    result = subject.parse_rows([['Description', 'Qty', 'Unit Price'],
                                 ['Date', quantity, price], ['Fictional bolts', '2', '3']])
    assert [item['name'] for item in result['items']] == ['Date', 'Fictional bolts']
    assert result['items'][0]['quantity'] == ''
    assert result['items'][0]['unit_price'] == ('3' if price == 'usd 3' else price)
    assert result['fields']['invoice_date'] == ''
    assert result['fields']['currency'] == ('USD' if price == 'usd 3' else '')
    if quantity:
        assert quantity in result['source_text']


@pytest.mark.parametrize('ending', ['\r', '\n', '\r\n'])
@pytest.mark.parametrize('delimiter', [',', ';'])
@pytest.mark.parametrize('metadata', [False, True])
def test_csv_record_newlines_preserve_quoted_content(ending, delimiter, metadata):
    lines = []
    if metadata:
        lines.append(delimiter.join(['Seller', 'Fictional Exporter']))
    lines.extend([delimiter.join(['Description', 'Qty', 'Unit Price']),
                  delimiter.join(['"Fictional\rwrapped material"', '2', '3']),
                  delimiter.join(['Fictional bolts', '1', '4'])])
    data = (ending.join(lines) + ending).encode('utf-8')
    rows, sheets, warnings = subject.spreadsheet_rows(data, 'fictional.csv')
    assert sheets == ['CSV'] and warnings == []
    assert rows[-2] == ['Fictional\rwrapped material', '2', '3']
    draft = subject.parse_rows(rows)
    assert [item['name'] for item in draft['items']] == ['Fictional\rwrapped material', 'Fictional bolts']
    assert [item['quantity'] for item in draft['items']] == ['2', '1']
    if metadata:
        assert draft['fields']['seller'] == 'Fictional Exporter'
    assert draft['fields']['invoice_date'] == ''


@pytest.mark.parametrize('label', ['Unit Price', '단가'])
@pytest.mark.parametrize('code', ['USD', 'usd'])
def test_parenthesized_header_currency_preserves_price_and_explicit_code(label, code):
    result = subject.parse_rows([['Description', 'Qty', label + ' (' + code + ')', 'Amount (' + code + ')'],
                                 ['Fictional bolts', '2', '3', '6']])
    assert result['fields']['currency'] == 'USD'
    assert result['items'] == [dict(name='Fictional bolts', quantity='2', unit_price='3', amount='6')]
    assert label + ' (' + code + ')' in result['source_text']


@pytest.mark.parametrize('metadata', [True, False])
def test_header_currency_conflicts_require_review(metadata):
    rows = [['Currency', 'EUR']] if metadata else []
    rows += [['Description', 'Qty', 'Unit Price (USD)', 'Amount (' + ('USD' if metadata else 'EUR') + ')'],
             ['Fictional bolts', '2', '3', '6']]
    result = subject.parse_rows(rows)
    assert result['fields']['currency'] == ''
    assert 'conflicting_currency' in result['warnings']
    assert result['items'][0]['unit_price'] == '3'


@pytest.mark.parametrize('suffix', ['($)', '(US)', '(USDD)', '(UſD)'])
def test_ambiguous_header_currency_is_not_inferred(suffix):
    result = subject.parse_rows([['Description', 'Qty', 'Unit Price ' + suffix], ['Fictional bolts', '2', '3']])
    assert result['fields']['currency'] == ''
    assert result['items'][0]['quantity'] == '2'


def test_duplicate_header_prices_stay_ambiguous_and_product_currency_is_not_inferred():
    result = subject.parse_rows([['Description', 'Qty', 'Unit Price', 'Unit Price (USD)'],
                                 ['Fictional bolts', '2', '3', '4']])
    assert result['items'] == [] and 'duplicate_headers' in result['warnings']
    result = subject.parse_rows([['Description', 'Qty', 'Unit Price'], ['Unit Price (USD)', '2', '3']])
    assert result['fields']['currency'] == ''
    assert result['items'][0]['name'] == 'Unit Price (USD)'


def test_unquoted_csv_group_separator_cannot_shift_quantity_into_price():
    source = b'Description,Qty,Unit Price\nGood item,2,3\nGloves,1,000,8.50\n'
    rows, _, _ = subject.spreadsheet_rows(source, 'source.csv')
    draft = subject.parse_rows(rows)
    assert [item['name'] for item in draft['items']] == ['Good item']
    assert draft['items'][0]['quantity'] == '2'
    assert 'unrecognized_rows' in draft['warnings']
    assert 'Gloves\t1\t000\t8.50' in draft['source_text']
    assert 'column_mismatch' in draft['warnings']


def test_quoted_groups_and_explicit_extra_columns_remain_reviewable():
    source = b'Description,Qty,Unit Price\nGloves,"1,000",8.50\n'
    rows, _, _ = subject.spreadsheet_rows(source, 'source.csv')
    draft = subject.parse_rows(rows)
    assert draft['items'][0]['quantity'] == '1000'
    assert draft['items'][0]['unit_price'] == '8.50'
    assert 'unrecognized_rows' not in draft['warnings']
    declared = subject.parse_rows([['Description', 'Qty', 'Unit Price', 'Note'], ['Gloves', '2', '3', 'Original note']])
    assert declared['items'][0]['quantity'] == '2'
    assert 'unrecognized_rows' not in declared['warnings']
    trailing = subject.parse_rows([['Description', 'Qty', 'Unit Price'], ['Gloves', '2', '3', '']])
    assert trailing['items'][0]['quantity'] == '2'
    assert 'unrecognized_rows' not in trailing['warnings']
