import json
import secrets
import uuid
from types import SimpleNamespace

import pytest
from test_salon_isolation import platform, tenant, other_tenant, salons
from test_provider_recovery import sale


@pytest.fixture
def handover(platform, salons, monkeypatch):
    import customer_linking as links
    app, p = platform
    salon = salons[0]
    device = salon['headers']['X-SalonMax-Device-Id']
    assert app.test_client().post('/v1/sync/events/push', json=sale(device, 'legacy-link-fixture', 789), headers=salon['headers']).status_code == 200
    account = uuid.uuid4().hex
    tokens = []
    def token(_):
        value = secrets.token_urlsafe(32)
        tokens.append(value)
        return value
    monkeypatch.setattr(links, 'secrets', SimpleNamespace(token_urlsafe=token))
    with app.app_context():
        cid = p.make_cloud_customer_public_id(salon['business'], 789)
        p.platform_execute("update cloud_customers set account_number='789',customer_number='789',birthday='1990-02-03' where customer_public_id=?", (cid,))
        p.platform_execute("insert into web_accounts(account_id,tenant,login,role,customer_id,password_hash) values(?,?,'new-customer@example.test','customer',?, 'test-hash')", (account, salon['business'], 'pending:' + account))
        p.platform_execute("insert into web_customer_profiles(tenant,account_id,full_name,address_line,town,postcode,phone) values(?,?,'New Customer','1 Test St','Town','TE1 1ST','07700900123')", (salon['business'], account))
        p.platform_execute("insert into shared_records(tenant,kind,record_key,payload) values(?,'staff_users','linking-staff',?) on conflict(tenant,kind,record_key) do update set payload=excluded.payload",
            (salon['business'], json.dumps(dict(name='Linking Staff',pin_code='9876',role='staff',is_active=1))))
    client = app.test_client()
    with client.session_transaction() as state:
        state.update(salon_account=account, salon_csrf='link-test', salon_proof=links.web.digest('test-hash'))
    data = dict(salon=salon, client=client, cid=cid, account=account, tokens=tokens, device=app.test_client())
    yield data
    with app.app_context():
        p.platform_execute('delete from staff_customer_links where tenant=?', (salon['business'],))
        p.platform_execute('delete from web_customer_pairings where tenant=? and account_id=?', (salon['business'], account))
        p.platform_execute('delete from web_customer_profiles where tenant=? and account_id=?', (salon['business'], account))
        p.platform_execute('delete from web_accounts where account_id=?', (account,))


def api(h, action, **fields):
    return h['device'].post('/v1/customers/app-link', headers=h['salon']['headers'],
        json=dict(action=action, pin_code='9876', customer_public_id=h['cid'], **fields))


def create(h):
    response = api(h, 'create')
    assert response.status_code == 200, response.text
    assert response.json['qr_png']
    assert h['tokens'][-1] not in response.text
    return response.json['link_id'], '/salon/' + h['salon']['business'] + '/customer/link-account/' + h['tokens'][-1]


def test_staff_confirmed_link_exposes_existing_balance_without_moving_minutes(platform, handover):
    h = handover; app, p = platform
    identity, path = create(h)
    with app.app_context():
        before = [dict(r) for r in p.platform_query_all('select * from cloud_customer_minute_ledger where business_account_public_id=?', (h['salon']['business'],))]
    assert api(h, 'approve', link_id=identity, verified=True).status_code == 400
    page = h['client'].get(path)
    assert page.status_code == 200 and '789 available' not in page.text and '1990-02-03' not in page.text
    assert h['client'].post(path, data={'csrf':'wrong','confirm':'yes'}).status_code == 400
    assert h['client'].post(path, data={'csrf':'link-test','confirm':'yes'}).status_code == 303
    assert '789 available' not in h['client'].get('/salon/' + h['salon']['business'] + '/').text
    status = api(h, 'status', link_id=identity).json
    assert status['state'] == 'awaiting_staff'
    assert status['registration']['login'] == 'new-customer@example.test'
    assert api(h, 'approve', link_id=identity, verified=False).status_code == 400
    assert api(h, 'approve', link_id=identity, verified=True).json['state'] == 'linked'
    assert api(h, 'approve', link_id=identity, verified=True).json['state'] == 'linked'
    assert '30 available' in h['client'].get('/salon/' + h['salon']['business'] + '/').text
    with app.app_context():
        assert [dict(r) for r in p.platform_query_all('select * from cloud_customer_minute_ledger where business_account_public_id=?', (h['salon']['business'],))] == before
        assert p.platform_query_one('select customer_id from web_accounts where account_id=?', (h['account'],))['customer_id'] == h['cid']
        assert p.platform_query_one('select birthday from cloud_customers where customer_public_id=?', (h['cid'],))['birthday'] == '1990-02-03'
    assert h['client'].post(path, data={'csrf':'link-test','confirm':'yes'}).status_code == 409
    assert api(h, 'create').status_code == 409


def test_linking_requires_staff_pin_and_same_business_customer(platform, salons, handover):
    h = handover; app, p = platform
    assert app.test_client().post('/v1/customers/app-link', json={}).status_code == 403
    assert h['device'].post('/v1/customers/app-link', headers=h['salon']['headers'], json=dict(action='create',pin_code='0000',customer_public_id=h['cid'])).status_code == 403
    assert api(h, 'create', **{}).status_code == 200
    identity, path = create(h)
    assert salons[1]['customer'].get(path).status_code in (403,404)
    assert salons[0]['customer'].get(path).status_code == 409
    assert h['device'].post('/v1/customers/app-link', headers=salons[1]['headers'],json=dict(action='status',pin_code='9876',link_id=identity)).status_code in (403,404)
    assert h['client'].get('/salon/' + salons[1]['business'] + '/customer/link-account/' + h['tokens'][-1]).status_code in (403,404)
    with app.app_context():
        p.platform_execute('update staff_customer_links set expires_at=? where link_id=?', ('2000-01-01T00:00:00Z',identity))
    assert h['client'].get(path).status_code == 410
    assert api(h, 'approve', link_id=identity, verified=True).status_code == 410


def test_replacing_and_cancelling_codes_revokes_old_handover(platform, handover):
    h = handover
    old, path = create(h)
    current, _ = create(h)
    assert h['client'].get(path).status_code == 410
    assert api(h, 'status', link_id=old).status_code == 410
    assert api(h, 'cancel', link_id=current).json['state'] == 'cancelled'
    assert api(h, 'status', link_id=current).status_code == 410


def test_web_staff_can_show_and_confirm_qr_but_customers_cannot(platform, handover):
    h = handover
    staff_path = '/salon/' + h['salon']['business'] + '/customer-link/' + h['cid']
    assert h['client'].get(staff_path).status_code == 403
    assert h['salon']['owner'].get(staff_path).status_code == 200
    response = h['salon']['owner'].post(staff_path, data={'csrf':'isolation-test','action':'create'})
    assert response.status_code == 200 and 'data:image/png;base64,' in response.text
    token = h['tokens'][-1]
    path = '/salon/' + h['salon']['business'] + '/customer/link-account/' + token
    assert h['client'].post(path,data={'csrf':'link-test','confirm':'yes'}).status_code == 303
    import salon_web
    identity = salon_web.digest(token)
    response = h['salon']['owner'].get(staff_path+'?link_id='+identity)
    assert 'new-customer@example.test' in response.text
    assert h['salon']['owner'].post(staff_path,data={'csrf':'wrong','action':'approve','link_id':identity,'verified':'yes'}).status_code == 400
    response = h['salon']['owner'].post(staff_path,data={'csrf':'isolation-test','action':'approve','link_id':identity,'verified':'yes'})
    assert response.status_code == 200 and 'Account linked.' in response.text


def test_signed_out_scan_resumes_after_registration_login(platform, handover):
    h = handover
    _, path = create(h)
    client = h['device']
    response = client.get(path)
    assert response.status_code == 303 and response.location.endswith('/customer')
    with client.session_transaction() as state:
        assert state['salon_pending_link'][0] == h['salon']['business']
        state.update(salon_account=h['account'],salon_proof=__import__('salon_web').digest('test-hash'))
    response = client.get('/salon/' + h['salon']['business'] + '/')
    assert response.status_code == 303 and response.location.endswith(path)
