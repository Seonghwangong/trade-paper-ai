"""Explicit HTTP integration using a fresh fake-data server, never production."""
import json

import pytest
from playwright.sync_api import sync_playwright

from app.auth import _password_hash
from tests.test_auth_browser import auth_server


@pytest.mark.browser
def test_account_owned_pi_invoice_packing_chain_and_cross_account_denials(auth_server):
    base, data = auth_server
    accounts = ['fictional-chain-a@example.invalid', 'fictional-chain-b@example.invalid']
    password = 'fictional-chain-only-7638'
    (data / 'users.json').write_text(json.dumps([
        dict(account_id=a, email=a, company=f'Seller {i}', password=_password_hash(password),
             role='Owner', plan='Free', subscription_status='Trial')
        for i, a in enumerate(accounts)
    ]))
    for filename, rows in {
        'account_companies.json': [dict(account_id=a, name=f'Seller {i}', setup_complete=True) for i, a in enumerate(accounts)],
        'buyers.json': [dict(account_id=a, name=f'Buyer {i}', address='', email='') for i, a in enumerate(accounts)],
        'products.json': [dict(account_id=a, name=f'Product {i}', hs_code='', unit_price='3') for i, a in enumerate(accounts)],
    }.items():
        (data / filename).write_text(json.dumps(rows))

    def snapshots():
        return {f: (data / f).read_bytes() for f in ['proformas.json', 'invoices.json', 'packing_lists.json']}

    with sync_playwright() as p:
        clients = [p.request.new_context(base_url=base) for _ in accounts]
        try:
            records = []
            for i, client in enumerate(clients):
                assert client.post('/login', form={'email': accounts[i], 'password': password}).status == 200
                response = client.post('/proforma', form=dict(seller=f'Seller {i}', buyer=f'Buyer {i}',
                    currency='USD', item_name=f'Product {i}', hs_code='', qty='2', unit_price='3', amount='6', total_amount='6'), max_redirects=0)
                assert response.status == 303, response.text()
                pi = next(r for r in json.loads((data / 'proformas.json').read_text()) if r['account_id'] == accounts[i])
                invoice_payload = dict(account_id=accounts[1-i], pi_no=pi['pi_no'], seller=f'Seller {i}', buyer=f'Buyer {i}', currency='USD',
                    items=[dict(name=f'Product {i}', quantity=2, unit_price=3, unit='PCS')])
                response = client.post('/invoice', data=invoice_payload)
                assert response.status == 200, response.text()
                inv = response.json()
                packing_payload = dict(account_id=accounts[1-i], invoice_no=inv['invoice_no'], seller=f'Seller {i}', buyer=f'Buyer {i}',
                    items=[dict(name=f'Product {i}', quantity=2, unit='PCS', carton=1, net_weight=1, gross_weight=2)])
                response = client.post('/packing-list', data=packing_payload)
                assert response.status == 200, response.text()
                packing = response.json()
                for path in [f"/proforma-pdf/{pi['pi_no']}", f"/invoice-pdf/{inv['invoice_no']}", f"/packing-list-pdf/{packing['packing_no']}"]:
                    pdf = client.get(path)
                    assert pdf.status == 200 and pdf.body().startswith(b'%PDF'), path
                records.append((pi, inv, packing, invoice_payload, packing_payload))

            for filename in ['invoices.json', 'packing_lists.json']:
                saved = json.loads((data / filename).read_text())
                assert [r['account_id'] for r in saved] == accounts  # Forged payload owner ignored.
            before = snapshots()
            for i, client in enumerate(clients):
                pi, inv, packing, _, _ = records[1-i]
                for path in [f"/proforma-data/{pi['pi_no']}", f"/proforma-pdf/{pi['pi_no']}",
                             f"/edit-invoice/{inv['invoice_no']}", f"/invoice-pdf/{inv['invoice_no']}",
                             f"/packing-data/{packing['packing_no']}", f"/packing-list-pdf/{packing['packing_no']}"]:
                    assert client.get(path).status == 404, path
                own_payload = records[i][3]
                denied = client.post('/invoice', data={**own_payload, 'pi_no': pi['pi_no']})
                assert denied.status == 409, denied.text()
                assert 'Proforma Invoice' in denied.text()
                assert client.post('/packing-list', data={**records[i][4], 'invoice_no': inv['invoice_no']}).status == 404
                visible = client.get('/invoice-data').json()
                assert [r['invoice_no'] for r in visible] == [records[i][1]['invoice_no']]
                assert all('account_id' not in r for r in visible)
            assert snapshots() == before  # Denials do not partially save or alter either account's documents.
        finally:
            for client in clients:
                client.dispose()
