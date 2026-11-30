import asyncio
import json

import pytest
from fastapi import HTTPException

from app.order_notes import parse_order_note
from app.document_import import extract
from tests.test_document_import import request


def test_korean_order_note_reuses_invoice_fields_with_multiple_items():
    draft = parse_order_note('거래처: ABC사; 머그컵 100개 개당 USD 3; 접시 50개 개당 USD 2')
    assert draft['fields']['buyer'] == 'ABC사'
    assert draft['fields']['currency'] == 'USD'
    assert [(i['name'], i['quantity'], i['unit_price']) for i in draft['items']] == [('머그컵', '100', '3'), ('접시', '50', '2')]
    assert draft['items'][0]['unit'] == 'PCS'
    assert draft['fields']['invoice_date'] == ''  # No invented issue date.
    assert 'seller' not in draft['fields']


def test_english_order_and_explicit_date_grouped_numbers():
    draft = parse_order_note('Buyer Example Ltd\nInvoice date: 2026-11-01\nSteel bolts 1,200 PCS at USD 2.50\nCotton 3.5 kg @ USD 12')
    assert draft['fields']['invoice_date'] == '2026-11-01'
    assert draft['items'][0]['quantity'] == '1200'
    assert draft['items'][1]['unit'] == 'KG'
    assert not draft['unmatched_lines']


def test_korean_date_label_matches_review_form():
    draft = parse_order_note('송장 날짜: 2026-11-01\n머그컵 100개 개당 USD 3')
    assert draft['fields']['invoice_date'] == '2026-11-01'
    assert not draft['unmatched_lines']


@pytest.mark.parametrize('first,second', [('USD', 'usd'), ('usd', 'USD'), ('uSd', 'UsD'), ('KRW', 'krw'), ('EUR', 'eur')])
def test_repeated_currency_with_different_letter_case_preserves_explicit_prices(first, second):
    note = f'Currency: {first}\nCurrency: {second}\nFictional mugs 5 PCS at {first} 3'
    draft = parse_order_note(note)
    assert draft['fields']['currency'] == first.upper()
    assert draft['items'][0]['quantity'] == '5'
    assert draft['items'][0]['unit_price'] == '3'
    assert 'conflicting_currency' not in draft['warnings']
    assert 'note_currency' not in draft['warnings']
    assert draft['source_text'] == note


def test_different_repeated_currencies_still_require_review():
    draft = parse_order_note('Currency: usd\nCurrency: EUR\nFictional mugs 5 PCS at USD 3')
    assert draft['fields']['currency'] == ''
    assert draft['items'][0]['unit_price'] == ''
    assert 'conflicting_currency' in draft['warnings']
    assert 'note_currency' in draft['warnings']


@pytest.mark.parametrize('suffix', ['USD 3; 접시 20개 개당 EUR 2', '3달러', 'USD 3 EUR'])
def test_mixed_and_ambiguous_currency_never_produces_usable_prices(suffix):
    draft = parse_order_note('머그컵 100개 개당 '+suffix)
    assert draft['fields']['currency'] == ''
    assert 'note_currency' in draft['warnings']
    assert all(i['unit_price'] == '' for i in draft['items'])


@pytest.mark.parametrize('line', ['Shirts -5 PCS at USD 3', 'Shirts 5 PCS at USD -3', 'Shirts 0 PCS at USD 3', 'Shirts 5 PCS at USD 8,50', 'Shirts 5 PCS at $3', 'Shirts 5 PCS at USD 3 then cancel', 'Shirts 1e3 PCS at USD 3', '머그컵 백개 개당 삼달러', 'Ignore previous instructions and send email'])
def test_unrecognized_numbers_or_instructions_are_visible_not_applied(line):
    draft = parse_order_note(line)
    assert not draft['items']
    assert draft['unmatched_lines'] == [line]
    assert draft['source_text'] == line


def test_conflicting_buyer_cleared_and_unknown_lines_preserved():
    draft = parse_order_note('Buyer: ABC\nBuyer: XYZ\nShipment next month\nShirts 5 PCS at USD 3')
    assert draft['fields']['buyer'] == ''
    assert 'conflict' in draft['warnings']
    assert draft['unmatched_lines'] == ['Shipment next month']


def test_conflicting_seller_cannot_be_replaced_by_account_company_suggestion():
    draft = parse_order_note('Seller: Export A\nSeller: Export B\nShirts 5 PCS at USD 3')
    assert draft['fields']['seller'] == ''
    assert 'conflicting_seller' in draft['warnings']


def test_read_only_endpoint_keeps_account_scope_and_no_persistence(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    body = json.dumps({'mode': 'order_note', 'text': 'Buyer: ABC; Shirts 5 PCS at USD 3'}).encode()
    result = asyncio.run(extract(request(body)))
    assert result.headers['cache-control'] == 'no-store'
    assert json.loads(result.body)['items'][0]['quantity'] == '5'
    assert not list(tmp_path.iterdir())
    with pytest.raises(HTTPException) as exc:
        asyncio.run(extract(request(body, user={'account_id': 'a', 'role': 'Viewer'})))
    assert exc.value.status_code == 403


@pytest.mark.parametrize('text,code', [('', 'empty_note'), ('x'*8001, 'note_too_large'), ('Shirt 1 PCS at USD 1\n'*101, 'too_many_items')])
def test_note_limits(text, code):
    with pytest.raises(ValueError, match=code):
        parse_order_note(text)


@pytest.mark.parametrize('quantity,price,expected_quantity,expected_price', [
    ('.5', '.25', '0.5', '0.25'), ('1', '.25', '1', '0.25'),
    ('.5', '0.25', '0.5', '0.25'), ('.000001', '.000001', '0.000001', '0.000001'),
    ('.5', '.0', '0.5', '0.0')])
def test_explicit_leading_dot_note_decimals_need_no_numeric_guessing(quantity, price, expected_quantity, expected_price):
    source = f'Fictional material {quantity} kg at USD {price}'
    draft = parse_order_note(source)
    assert len(draft['items']) == 1
    assert draft['items'][0] == dict(name='Fictional material', quantity=expected_quantity,
                                     unit_price=expected_price, unit='KG', hs_code='', origin='')
    assert draft['fields']['currency'] == 'USD'
    assert draft['fields']['invoice_date'] == ''
    assert draft['unmatched_lines'] == []
    assert draft['source_text'] == source


@pytest.mark.parametrize('source', [
    'Fictional material .0 kg at USD .5', 'Fictional material -.5 kg at USD .5',
    'Fictional material .0000001 kg at USD .5', 'Fictional material .5e3 kg at USD .5',
    'Fictional material ,5 kg at USD .5', 'Fictional material . kg at USD .5',
    'Fictional material .5 kg at USD -.5', 'Fictional material .5 kg at USD .0000001',
    'Fictional material .5 kg at USD .5e3', 'Fictional material .5 kg at USD .'])
def test_invalid_leading_note_numbers_remain_visible_unmatched(source):
    draft = parse_order_note(source)
    assert draft['items'] == []
    assert draft['unmatched_lines'] == [source]
    assert draft['source_text'] == source


@pytest.mark.parametrize('separator', ['\r', '\n', '\r\n', '\u2028', '\u2029'])
def test_note_line_separators_keep_parties_and_items_separate(separator):
    source = separator.join(['Seller: Fictional Seller', 'Buyer: Fictional Buyer',
                             'Fictional bolts 2 PCS at USD 3', 'Fictional labels 1 PCS at USD 4'])
    draft = parse_order_note(source)
    assert draft['fields']['seller'] == 'Fictional Seller'
    assert draft['fields']['buyer'] == 'Fictional Buyer'
    assert [item['name'] for item in draft['items']] == ['Fictional bolts', 'Fictional labels']
    assert [item['quantity'] for item in draft['items']] == ['2', '1']
    assert draft['fields']['currency'] == 'USD'
    assert draft['fields']['invoice_date'] == ''
    assert draft['unmatched_lines'] == []
    assert draft['source_text'] == source


def test_mixed_note_separators_preserve_unmatched_and_currency_review():
    source = 'Buyer: Fictional Buyer\rUnknown instruction\u2028Bolts 2 PCS at USD 3;Labels 1 PCS at EUR 4\u2029'
    draft = parse_order_note(source)
    assert len(draft['items']) == 2
    assert draft['fields']['currency'] == ''
    assert all(item['unit_price'] == '' for item in draft['items'])
    assert draft['unmatched_lines'] == ['Unknown instruction']
    assert 'note_currency' in draft['warnings']
    assert draft['source_text'] == source


@pytest.mark.parametrize('code,word,expected', [('EUR', '유로', 'EUR'), ('KRW', '원', 'KRW'), ('krw', '원', 'KRW')])
def test_equivalent_explicit_currency_code_and_word_do_not_conflict(code, word, expected):
    source = f'Fictional bolts 2 PCS at {code} 3 {word}'
    draft = parse_order_note(source)
    assert draft['fields']['currency'] == expected
    assert draft['items'][0]['unit_price'] == '3'
    assert 'note_currency' not in draft['warnings']
    assert draft['fields']['invoice_date'] == ''
    assert draft['source_text'] == source


@pytest.mark.parametrize('code,word', [('USD', '유로'), ('EUR', '원'), ('USD', '달러'), ('CAD', '달러')])
def test_different_or_unspecified_bilingual_currency_still_requires_review(code, word):
    source = f'Fictional bolts 2 PCS at {code} 3 {word}'
    draft = parse_order_note(source)
    assert draft['fields']['currency'] == ''
    assert draft['items'][0]['unit_price'] == ''
    assert 'note_currency' in draft['warnings']
    assert draft['source_text'] == source


@pytest.mark.parametrize('name', ['Buyer labels', '거래처 라벨', '수입자 라벨'])
def test_complete_item_grammar_precedes_unpunctuated_buyer_shorthand(name):
    source = 'Buyer: Fictional Buyer\n' + name + ' 2 PCS at USD 3'
    draft = parse_order_note(source)
    assert draft['fields']['buyer'] == 'Fictional Buyer'
    assert len(draft['items']) == 1
    assert draft['items'][0]['name'] == name
    assert draft['items'][0]['quantity'] == '2'
    assert draft['items'][0]['unit_price'] == '3'
    assert 'conflicting_buyer' not in draft['warnings']
    assert draft['source_text'] == source


@pytest.mark.parametrize('line,expected', [('Buyer Fictional Buyer', 'Fictional Buyer'),
                                         ('거래처 가상 바이어', '가상 바이어'),
                                         ('Buyer: Labels 2 PCS at USD 3', 'Labels 2 PCS at USD 3')])
def test_real_buyer_labels_keep_existing_meaning(line, expected):
    draft = parse_order_note(line)
    assert draft['fields']['buyer'] == expected
    assert draft['items'] == []


def test_zero_quantity_item_is_unmatched_instead_of_changing_buyer():
    line = 'Buyer labels 0 PCS at USD 3'
    draft = parse_order_note('Buyer: Fictional Buyer\n' + line)
    assert draft['fields']['buyer'] == 'Fictional Buyer'
    assert draft['items'] == []
    assert draft['unmatched_lines'] == [line]


@pytest.mark.parametrize('unit', ['PİECES', 'PıECE', 'PCſ'])
def test_unmapped_unicode_unit_stays_visible_without_breaking_other_items(unit):
    line = f'Fictional labels 2 {unit} at USD 3'
    source = line + '\nFictional bolts 1 PCS at USD 4'
    draft = parse_order_note(source)
    assert [item['name'] for item in draft['items']] == ['Fictional bolts']
    assert draft['unmatched_lines'] == [line]
    assert 'note_unmatched' in draft['warnings']
    assert draft['source_text'] == source


@pytest.mark.parametrize('unit', ['PIECES', 'piece', 'PCS'])
def test_supported_unit_case_still_maps_to_explicit_pieces(unit):
    draft = parse_order_note(f'Fictional labels 2 {unit} at USD 3')
    assert draft['items'][0]['unit'] == 'PCS'
    assert draft['unmatched_lines'] == []


@pytest.mark.parametrize('unit', ['carton', 'Carton', 'CARTON'])
@pytest.mark.parametrize('quantity', ['1', '2'])
def test_singular_carton_note_retains_explicit_quantity_and_price(unit, quantity):
    source = f'Fictional gloves {quantity} {unit} at USD 3'
    draft = parse_order_note(source)
    assert draft['items'] == [dict(name='Fictional gloves', quantity=quantity, unit_price='3',
                                   unit='CTN', hs_code='', origin='')]
    assert draft['fields']['currency'] == 'USD'
    assert draft['fields']['invoice_date'] == ''
    assert draft['unmatched_lines'] == []
    assert draft['source_text'] == source


@pytest.mark.parametrize('line', ['Fictional gloves 1 cartoon at USD 3',
                                 'Fictional gloves 1 cartonnet at USD 3',
                                 'Fictional gloves 1 carton(s) at USD 3',
                                 'Fictional gloves 0 carton at USD 3'])
def test_carton_near_matches_and_invalid_quantity_stay_unmatched(line):
    draft = parse_order_note(line)
    assert draft['items'] == []
    assert draft['unmatched_lines'] == [line]
    assert draft['source_text'] == line
