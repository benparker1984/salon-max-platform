import json
import base64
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
        p.platform_execute("insert into web_customer_profiles(tenant,account_id,full_name,address_line,town,postcode,phone,birthday) values(?,?,'New Customer','1 Test St','Town','TE1 1ST','07700900123','1990-02-03')", (salon['business'], account))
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
    assert base64.b64decode(response.json['qr_png']).startswith(b'\x89PNG\r\n\x1a\n')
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
    assert status['birth_date_matches'] is True
    assert api(h, 'approve', link_id=identity, verified=False).status_code == 400
    assert api(h, 'approve', link_id=identity, verified=True).json['state'] == 'linked'
    assert api(h, 'approve', link_id=identity, verified=True).json['state'] == 'linked'
    assert '30 available' in h['client'].get('/salon/' + h['salon']['business'] + '/').text
    with app.app_context():
        assert [dict(r) for r in p.platform_query_all('select * from cloud_customer_minute_ledger where business_account_public_id=?', (h['salon']['business'],))] == before
        assert p.platform_query_one('select customer_id from web_accounts where account_id=?', (h['account'],))['customer_id'] == h['cid']
        assert p.platform_query_one('select birthday from cloud_customers where customer_public_id=?', (h['cid'],))['birthday'] == '1990-02-03'
        audits=p.platform_query_all("select actor,action from customer_link_audit where account_id=?", (h['account'],))
        assert [r['action'] for r in audits]==['account_link_approved']
        assert audits[0]['actor'].endswith(':linking-staff')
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
    assert response.status_code == 303 and response.location.endswith('/customer/join')
    with client.session_transaction() as state:
        assert state['salon_pending_link'][0] == h['salon']['business']
        state.update(salon_account=h['account'],salon_proof=__import__('salon_web').digest('test-hash'))
    response = client.get('/salon/' + h['salon']['business'] + '/')
    assert response.status_code == 303 and response.location.endswith(path)


def test_missing_saved_birth_date_blocks_qr_and_mismatch_blocks_customer_claim(platform,handover):
    h=handover;app,p=platform
    with app.app_context():p.platform_execute("update cloud_customers set birthday='' where customer_public_id=?",(h['cid'],))
    assert api(h,'create').status_code==409
    with app.app_context():
        p.platform_execute("update cloud_customers set birthday='1990-02-03' where customer_public_id=?",(h['cid'],))
        p.platform_execute("update web_customer_profiles set birthday='1991-04-05' where account_id=?",(h['account'],))
    identity,path=create(h)
    for method in ('get','post'):
        response=getattr(h['client'],method)(path,**({'data':{'csrf':'link-test','confirm':'yes'}} if method=='post' else {}))
        assert response.status_code==409
        assert '1990-02-03' not in response.text
    with app.app_context():
        assert p.platform_query_one('select claimed_account from staff_customer_links where link_id=?',(identity,))['claimed_account'] is None
        assert p.platform_query_one('select customer_id from web_accounts where account_id=?',(h['account'],))['customer_id'].startswith('pending:')


def test_approval_rechecks_birth_date_and_staff_correction_is_audited(platform,handover):
    h=handover;app,p=platform
    identity,path=create(h)
    assert h['client'].post(path,data={'csrf':'link-test','confirm':'yes'}).status_code==303
    with app.app_context():p.platform_execute("update web_customer_profiles set birthday='1991-04-05' where account_id=?",(h['account'],))
    assert api(h,'status',link_id=identity).json['birth_date_matches'] is False
    assert api(h,'approve',link_id=identity,verified=True).status_code==409
    staff_path='/salon/'+h['salon']['business']+'/access'
    response=h['salon']['owner'].post(staff_path,data={'csrf':'isolation-test','action':'link-customer','account_id':h['account'],'customer_id':h['cid'],'verified':'yes'})
    assert response.status_code==303
    with app.app_context():assert p.platform_query_one('select customer_id from web_accounts where account_id=?',(h['account'],))['customer_id'].startswith('pending:')
    correction={'csrf':'isolation-test','action':'correct-registration-birthday','account_id':h['account'],'birthday':'1990-02-03','reason':'Identification checked: registration typo','verified':'yes'}
    assert h['salon']['owner'].post(staff_path,data={**correction,'verified':'no'}).status_code==400
    assert h['client'].post(staff_path,data=correction).status_code==403
    assert h['salon']['owner'].post(staff_path,data=correction).status_code==303
    assert api(h,'approve',link_id=identity,verified=True).json['state']=='linked'
    with app.app_context():
        events=p.platform_query_all('select action,actor from customer_link_audit where account_id=? order by created_at,audit_id',(h['account'],))
        assert {r['action'] for r in events}=={'registration_birth_date_corrected','account_link_approved'}
        assert all(r['actor'] for r in events)


def test_older_pending_registration_can_set_missing_birth_date_only_once(platform,handover):
    h=handover;app,p=platform
    with app.app_context():p.platform_execute("update web_customer_profiles set birthday='' where account_id=?",(h['account'],))
    _,path=create(h)
    response=h['client'].get(path)
    assert response.status_code==303 and response.location.endswith('/customer/complete-registration')
    setup=response.location
    for value in ('','future','2999-01-01','1990-02-30'):
        assert h['client'].post(setup,data={'csrf':'link-test','birthday':value}).status_code==200
    assert h['client'].post(setup,data={'csrf':'link-test','birthday':'1990-02-03'}).status_code==303
    assert h['client'].post(setup,data={'csrf':'link-test','birthday':'1991-01-01'}).status_code==409
    assert h['client'].post('/salon/'+h['salon']['business']+'/customer/details',data={'csrf':'link-test','birthday':'1991-01-01'}).status_code==303
    with app.app_context():assert p.platform_query_one('select birthday from web_customer_profiles where account_id=?',(h['account'],))['birthday']=='1990-02-03'


def test_new_registration_requires_valid_birth_date(platform,handover):
    h=handover;app,p=platform;client=app.test_client()
    path='/salon/'+h['salon']['business']+'/customer/join'
    client.get(path)
    with client.session_transaction() as state:csrf=state['salon_csrf']
    form=dict(csrf=csrf,full_name='Disposable New Registration',address_line='1 Test Street',town='Test Town',postcode='TE1 1ST',phone='07700900123',email='birth-date-required@example.invalid',password='Disposable password for test')
    for birthday in ('','2999-01-01','bad-date'):
        response=client.post(path,data={**form,'birthday':birthday})
        assert response.status_code==200 and 'Check your contact details and date of birth' in response.text
    with app.app_context():assert not p.platform_query_one('select account_id from web_accounts where tenant=? and login=?',(h['salon']['business'],form['email']))


def test_two_simultaneous_scans_cannot_claim_one_code_for_two_people(platform,handover):
    from concurrent.futures import ThreadPoolExecutor
    import salon_web
    h=handover;app,p=platform;second_id=uuid.uuid4().hex
    with app.app_context():
        p.platform_execute("insert into web_accounts(account_id,tenant,login,role,customer_id,password_hash) values(?,?,'second-claim@example.invalid','customer',?,'test-hash')",(second_id,h['salon']['business'],'pending:'+second_id))
        p.platform_execute("insert into web_customer_profiles(tenant,account_id,full_name,address_line,town,postcode,phone,birthday) values(?,?,'Second Customer','','','','','1990-02-03')",(h['salon']['business'],second_id))
    second=app.test_client()
    with second.session_transaction() as state:state.update(salon_account=second_id,salon_proof=salon_web.digest('test-hash'),salon_csrf='link-test')
    try:
        identity,path=create(h)
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses=list(pool.map(lambda client:client.post(path,data={'csrf':'link-test','confirm':'yes'}).status_code,[h['client'],second]))
        assert sorted(responses)==[303,410]
        with app.app_context():
            assert p.platform_query_one('select claimed_account from staff_customer_links where link_id=?',(identity,))['claimed_account'] in (h['account'],second_id)
            assert p.platform_query_one("select count(*) as n from web_accounts where tenant=? and customer_id=?",(h['salon']['business'],h['cid']))['n']==0
    finally:
        with app.app_context():
            p.platform_execute('delete from staff_customer_links where claimed_account=?',(second_id,))
            p.platform_execute('delete from web_customer_profiles where account_id=?',(second_id,))
            p.platform_execute('delete from web_accounts where account_id=?',(second_id,))


def test_two_simultaneous_staff_approvals_cannot_allocate_one_salon_record_twice(platform,handover):
    from concurrent.futures import ThreadPoolExecutor
    import salon_web
    h=handover;app,p=platform;second_id=uuid.uuid4().hex;tenant=h['salon']['business']
    with app.app_context():
        p.platform_execute("insert into web_accounts(account_id,tenant,login,role,customer_id,password_hash) values(?,?,'second-approval@example.invalid','customer',?,'test-hash')",(second_id,tenant,'pending:'+second_id))
        p.platform_execute("insert into web_customer_profiles(tenant,account_id,full_name,address_line,town,postcode,phone,birthday,old_account_number,requested_at) values(?,?,'Second Customer','','','','','1990-02-03','789',?)",(tenant,second_id,salon_web.stamp()))
        p.platform_execute("update web_customer_profiles set old_account_number='789',requested_at=? where account_id=?",(salon_web.stamp(),h['account']))
    with h['salon']['owner'].session_transaction() as state:credentials=dict(state)
    try:
        def approve_one(account):
            client=app.test_client()
            with client.session_transaction() as state:state.update(credentials)
            return client.post('/salon/'+tenant+'/access',data={'csrf':'isolation-test','action':'link-customer','account_id':account,'customer_id':h['cid'],'verified':'yes'}).status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert list(pool.map(approve_one,[h['account'],second_id]))==[303,303]
        with app.app_context():
            assert p.platform_query_one('select count(*) as n from web_accounts where tenant=? and customer_id=?',(tenant,h['cid']))['n']==1
            assert p.platform_query_one("select count(*) as n from web_customer_pairings where tenant=? and account_number='789'",(tenant,))['n']==1
            assert p.platform_query_one("select count(*) as n from customer_link_audit where tenant=? and customer_id=? and action='account_link_approved'",(tenant,h['cid']))['n']==1
            assert p.platform_query_one('select minutes_available from cloud_customer_minute_summary where customer_public_id=?',(h['cid'],))['minutes_available']==30
    finally:
        with app.app_context():
            p.platform_execute('delete from web_customer_pairings where account_id=?',(second_id,))
            p.platform_execute('delete from web_customer_profiles where account_id=?',(second_id,))
            p.platform_execute('delete from web_accounts where account_id=?',(second_id,))


def test_unlinked_home_has_direct_scanner_without_account_number_form(platform, handover):
    h = handover
    response = h['client'].get('/salon/' + h['salon']['business'] + '/')
    assert response.status_code == 200
    assert 'Link my existing account · Scan QR' in response.text
    assert '/customer/scan-qr' in response.text
    assert 'name="account_number"' not in response.text
    assert h['client'].get('/salon/' + h['salon']['business'] + '/customer/scan-qr').status_code == 200
    assert h['client'].get('/salon/' + h['salon']['business'] + '/customer/download-app-qr.svg').status_code == 403


def test_scanned_link_survives_new_registration_without_salon_code(platform, handover):
    h = handover
    _, path = create(h)
    client = h['device']
    response = client.get(path)
    assert response.status_code == 303 and response.location.endswith('/customer/join')
    signup = client.get(response.location)
    assert signup.status_code == 200
    with client.session_transaction() as state:
        csrf = state['salon_csrf']
    response = client.post('/salon/' + h['salon']['business'] + '/customer/join', data=dict(
        csrf=csrf, full_name='QRTEST DISPOSABLE', birthday='1990-02-03',
        address_line='1 Test Street', town='Test Town', postcode='TE1 1ST', phone='07700900123',
        email='qr-' + uuid.uuid4().hex + '@example.invalid', password='disposable-test-password'))
    assert response.status_code == 303
    response = client.get(response.location)
    assert response.status_code == 303 and response.location.endswith(path)
    assert client.get(response.location).status_code == 200
    assert api(h, 'status', link_id=__import__('salon_web').digest(h['tokens'][-1])).json['state'] == 'awaiting_scan'


def test_reception_has_two_qrs_and_download_is_owner_only(platform, handover):
    h = handover
    business = h['salon']['business']
    response = h['salon']['owner'].get('/salon/' + business + '/customer-qr')
    assert response.status_code == 200
    assert '1. Download Salon Max' in response.text and '2. Connect to' in response.text
    response = h['salon']['owner'].get('/salon/' + business + '/customer/download-app-qr.svg?download=1')
    assert response.status_code == 200 and response.mimetype == 'image/svg+xml'
    assert 'attachment' in response.headers['Content-Disposition']


def register_before_salon(h, birthday='1990-02-03'):
    client=h['device']
    assert client.get('/salon/create-account').status_code==200
    with client.session_transaction() as state:csrf=state['salon_csrf']
    result=client.post('/salon/create-account',data=dict(csrf=csrf,full_name='QRTEST DISPOSABLE',birthday=birthday,
        email='pre-salon-'+uuid.uuid4().hex+'@example.invalid',password='disposable-test-password'))
    assert result.status_code==303
    page=client.get(result.location)
    assert 'Link my existing account' in page.text and 'New customer' in page.text
    with client.session_transaction() as state:
        assert 'salon_account' not in state
        draft=state['customer_registration_draft']
    return client,csrf,draft


def test_account_first_then_scan_assigns_only_scanned_salon_and_waits_for_staff(platform,handover):
    h=handover;app,p=platform
    identity,path=create(h)
    client,csrf,draft=register_before_salon(h)
    with app.app_context():
        stored=p.platform_query_one('select * from customer_registration_drafts where draft_id=?',(draft,))
        assert stored['password_hash']!='disposable-test-password'
        assert 'password' not in stored['details_json']
    response=client.get(path)
    assert response.status_code==200 and 'Link your existing salon account' in response.text
    assert client.post(path,data=dict(csrf='wrong',confirm='yes')).status_code==400
    assert client.post(path,data=dict(csrf=csrf,confirm='yes')).status_code==303
    with client.session_transaction() as state:account=state['salon_account']
    with app.app_context():
        row=p.platform_query_one('select * from web_accounts where account_id=?',(account,))
        assert row['tenant']==h['salon']['business'] and row['customer_id'].startswith('pending:')
        assert p.platform_query_one('select * from customer_registration_drafts where draft_id=?',(draft,)) is None
    assert api(h,'status',link_id=identity).json['state']=='awaiting_staff'
    assert api(h,'approve',link_id=identity,verified=True).status_code==200
    assert '30 available' in client.get('/salon/'+h['salon']['business']+'/').text


def test_account_first_wrong_birth_date_does_not_consume_registration_or_link(platform,handover):
    h=handover
    identity,path=create(h)
    client,csrf,draft=register_before_salon(h,birthday='1990-02-04')
    assert client.get(path).status_code==409
    assert client.post(path,data=dict(csrf=csrf,confirm='yes')).status_code==409
    with client.session_transaction() as state:
        assert 'salon_account' not in state and state['customer_registration_draft']==draft
    assert api(h,'status',link_id=identity).json['state']=='awaiting_scan'


def test_account_first_reception_qr_finishes_in_one_salon_and_expired_draft_denied(platform,handover):
    h=handover;app,p=platform
    client,csrf,draft=register_before_salon(h)
    tenant=h['salon']['business']
    response=client.get('/salon/'+tenant+'/customer-entry')
    assert response.status_code==303 and response.location.endswith('/customer/finish-registration')
    assert client.post(response.location,data=dict(csrf=csrf)).status_code==303
    with client.session_transaction() as state:account=state['salon_account']
    with app.app_context():
        assert p.platform_query_one('select tenant from web_accounts where account_id=?',(account,))['tenant']==tenant
    client.post('/salon/'+tenant+'/logout',data=dict(csrf=csrf))
    client,csrf,draft=register_before_salon(h)
    with app.app_context():p.platform_execute("update customer_registration_drafts set expires_at='2000-01-01' where draft_id=?",(draft,))
    assert client.post('/salon/'+tenant+'/customer/finish-registration',data=dict(csrf=csrf)).status_code==303
    with client.session_transaction() as state:assert 'salon_account' not in state


def test_verified_qr_signup_links_immediately_without_second_staff_approval(platform,handover):
    h=handover;app,p=platform
    response=api(h,'create',verified=True)
    assert response.status_code==200
    identity=response.json['link_id']
    path='/salon/'+h['salon']['business']+'/customer/link-account/'+h['tokens'][-1]
    with app.app_context():before=[dict(r) for r in p.platform_query_all('select * from cloud_customer_minute_ledger where business_account_public_id=?',(h['salon']['business'],))]
    client=h['device'];response=client.get(path)
    assert response.status_code==303 and response.location.endswith('/customer/join')
    form=client.get(response.location)
    assert 'Create your login' in form.text
    with client.session_transaction() as state:csrf=state['salon_csrf']
    result=client.post(response.location,data=dict(csrf=csrf,full_name='QRTEST DISPOSABLE',birthday='1990-02-03',
        email='scanfirst-'+uuid.uuid4().hex+'@example.invalid',password='disposable-test-password'))
    assert result.status_code==303
    page=client.get(result.location)
    assert page.status_code==200 and '30 available' in page.text and 'checking the match' not in page.text
    assert api(h,'status',link_id=identity).json['state']=='linked'
    assert api(h,'create',verified=True).status_code==409
    with app.app_context():
        assert [dict(r) for r in p.platform_query_all('select * from cloud_customer_minute_ledger where business_account_public_id=?',(h['salon']['business'],))]==before
        row=p.platform_query_one('select verified_by,approved_at from staff_customer_links where link_id=?',(identity,))
        assert row['verified_by'].endswith(':linking-staff') and row['approved_at']


def test_fresh_verified_qr_resolves_old_waiting_request_without_moving_minutes(platform,handover):
    h=handover
    old,old_path=create(h)
    assert h['client'].post(old_path,data=dict(csrf='link-test',confirm='yes')).status_code==303
    assert api(h,'status',link_id=old).json['state']=='awaiting_staff'
    result=api(h,'create',verified=True)
    current=result.json['link_id']
    path='/salon/'+h['salon']['business']+'/customer/link-account/'+h['tokens'][-1]
    assert h['client'].post(path,data=dict(csrf='link-test',confirm='yes')).status_code==303
    assert api(h,'status',link_id=current).json['state']=='linked'
    assert '30 available' in h['client'].get('/salon/'+h['salon']['business']+'/').text
    assert h['client'].post(path,data=dict(csrf='link-test',confirm='yes')).status_code==409


def test_verified_qr_still_blocks_wrong_dob_and_second_customer(platform,handover):
    h=handover;app,p=platform
    result=api(h,'create',verified=True)
    identity=result.json['link_id'];path='/salon/'+h['salon']['business']+'/customer/link-account/'+h['tokens'][-1]
    with app.app_context():p.platform_execute("update web_customer_profiles set birthday='1990-02-04' where account_id=?",(h['account'],))
    assert h['client'].post(path,data=dict(csrf='link-test',confirm='yes')).status_code==409
    assert api(h,'status',link_id=identity).json['state']=='awaiting_scan'
    client=h['device'];response=client.get(path);client.get(response.location)
    with client.session_transaction() as state:csrf=state['salon_csrf']
    response=client.post('/salon/'+h['salon']['business']+'/customer/join',data=dict(csrf=csrf,
        full_name='Wrong Person',birthday='1990-02-04',email='wrong-'+uuid.uuid4().hex+'@example.invalid',password='disposable-test-password'))
    assert response.status_code==200 and 'does not match' in response.text
    with client.session_transaction() as state:assert 'salon_account' not in state


def test_staff_live_status_distinguishes_unopened_scanned_and_expired(platform,handover):
    h=handover;app,p=platform
    result=api(h,'create',verified=True);identity=result.json['link_id']
    base='/salon/'+h['salon']['business']+'/customer-link/'+h['cid']+'/status?link_id='+identity
    owner=h['salon']['owner']
    assert owner.get(base).json['opened_at'] is None
    assert owner.get(base).json['verified'] is True
    assert h['client'].get(base).status_code==403
    assert app.test_client().get(base).status_code==403
    path='/salon/'+h['salon']['business']+'/customer/link-account/'+h['tokens'][-1]
    assert h['device'].get(path).status_code==303
    status=owner.get(base).json
    assert status['opened_at'] and status['state']=='awaiting_scan'
    with app.app_context():p.platform_execute("update staff_customer_links set expires_at='2000-01-01' where link_id=?",(identity,))
    assert owner.get(base).status_code==410
