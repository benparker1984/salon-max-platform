"""Integration checks. Run only against a disposable PostgreSQL database."""
import io
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse
import pytest


@pytest.fixture(scope='module')
def platform():
    url = os.environ.get('SALONMAX_DATABASE_URL') or os.environ.get('DATABASE_URL','')
    if urlparse(url).hostname not in {'127.0.0.1','localhost'}:
        pytest.skip('Integration tests require an explicitly configured local PostgreSQL instance')
    from app import app
    import provider
    app.config.update(TESTING=True)
    yield app,provider


@pytest.fixture
def tenant(platform):
    app,p = platform
    suffix=uuid.uuid4().hex[:12]
    business,site,device='biz_check_'+suffix,'site_check_'+suffix,'term_check_'+suffix
    token='sm-lease:check-'+uuid.uuid4().hex
    with app.app_context():
        p.ensure_cloud_business_account(business,'Recovery verification')
        p.ensure_cloud_site_record(business,site,'Verification','VERIFY')
        p.ensure_cloud_terminal_record(business,site,device,'Verification Till')
        p.upsert_cloud_device_licence(business_account_public_id=business,terminal_device_public_id=device,licence_status='active',signed_token=token,issued_at=p.now_utc_text(),expires_at='2099-01-01T00:00:00Z',last_check_in_at=p.now_utc_text())
    headers={'Authorization':'Bearer '+token,'X-SalonMax-Business-Id':business,'X-SalonMax-Device-Id':device}
    yield business,site,device,headers
    with app.app_context():
        p.platform_execute('delete from web_pi_backoffices where tenant=?',(business,))
        p.platform_execute('delete from customer_erasure_acks where request_id in (select request_id from customer_erasures where tenant=?)',(business,))
        p.platform_execute('delete from customer_erasures where tenant=?',(business,))
        p.platform_execute('delete from salon_privacy_settings where tenant=?',(business,))
        for table in ['shared_records','shared_receipts','shared_enrolment','cloud_redemptions','shared_assets','backoffice_relay_jobs','backoffice_relay_devices']:
            p.platform_execute(f'delete from {table} where tenant=?',(business,))
        for table in ['cloud_customer_balance_ledger','cloud_customer_minute_ledger','cloud_customer_balance_summary','cloud_customer_minute_summary','cloud_customers','cloud_support_notes','cloud_sync_events','cloud_device_licences','cloud_terminal_registry','cloud_business_sites','platform_media']:
            p.platform_execute(f'delete from {table} where business_account_public_id=?',(business,))
        p.platform_execute('delete from cloud_business_accounts where business_account_public_id=?',(business,))
        import commissioning as m
        m.execute('delete from terminals where business_public_id=?',(business,))
        m.execute('delete from sites where business_public_id=?',(business,))
        m.execute('delete from businesses where public_id=?',(business,))


def owner_client(app):
    c=app.test_client()
    with c.session_transaction() as session:
        session['platform_admin_authenticated']=True
        session['salonmax_platform_authed']=True
    return c


def test_complete_database_backup_is_manager_only_and_includes_all_app_tables(platform):
    app, p = platform
    response = owner_client(app).get('/platform/backups/database.json')
    assert response.status_code == 200
    assert response.headers['Cache-Control'] == 'no-store, private'
    data = response.json
    assert data['format'] == 'salonmax-application-database'
    tables = {(t['schema'], t['name']): t for t in data['tables']}
    for name in ['web_accounts', 'web_orders', 'web_offers', 'cloud_customers',
                 'cloud_customer_minute_ledger', 'cloud_customer_minute_summary']:
        assert ('public', name) in tables
    assert ('salon_config', 'customers') in tables
    assert all(t['row_count'] == len(t['rows']) for t in data['tables'])
    assert app.test_client().get('/platform/backups/database.json').status_code in (302, 403)
    customer = app.test_client()
    with customer.session_transaction() as session:
        session['salon_web_account_id'] = 'customer-cannot-export'
    assert customer.get('/platform/backups/database.json').status_code in (302, 403)


def test_complete_database_backup_restores_into_empty_database(platform, tenant):
    import psycopg
    from psycopg import sql
    from restore_database_backup import restore
    app, p = platform
    business, site, device, headers = tenant
    assert app.test_client().post('/v1/sync/events/push', json=sale(device), headers=headers).status_code == 200
    snapshot = owner_client(app).get('/platform/backups/database.json').json
    erasure_journal=owner_client(app).get('/platform/privacy/erasure-journal.json').json
    url = os.environ['SALONMAX_DATABASE_URL']
    name = 'salonmax_backup_check_' + uuid.uuid4().hex[:12]
    base = urlparse(url)
    target = base._replace(path='/' + name).geturl()
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(sql.SQL('create database {}').format(sql.Identifier(name)))
    try:
        with pytest.raises(ValueError,match='CURRENT independent'):
            restore(snapshot,target)
        result = restore(snapshot, target, erasure_journal)
        assert result['tables'] == len(snapshot['tables'])
        with psycopg.connect(target) as restored:
            assert restored.execute('select minutes_available from cloud_customer_minute_summary where business_account_public_id=%s', (business,)).fetchone()[0] == 30
            assert restored.execute('select count(*) from cloud_customer_minute_ledger where business_account_public_id=%s', (business,)).fetchone()[0] == 1
        with pytest.raises(ValueError, match='not empty'):
            restore(snapshot, target, erasure_journal)
    finally:
        with psycopg.connect(url, autocommit=True) as admin:
            admin.execute(sql.SQL('drop database {}').format(sql.Identifier(name)))


def sale(device,event_id='sale-1',customer_id=123):
    return {'terminal_device_id':device,'events':[{'local_event_id':event_id,'event_type':'transaction.completed','created_at':'2026-11-10T12:00:00Z',
             'payload':{'customer_id':customer_id,'customer_first_name':'Verification','transaction_type':'package_sale','minutes_included':30,'transaction_number':event_id}}]}


def test_shared_customer_identity_ignores_local_row_ids(platform,tenant):
    app,p = platform
    business,site,device,headers = tenant
    client = app.test_client()
    for event_id,local_id,number in [('identity-a',11,'1001'),('identity-b',999,'1001'),('identity-c',11,'1002')]:
        event = sale(device,event_id,local_id)
        event['events'][0]['payload']['customer_number'] = number
        assert client.post('/v1/sync/events/push',json=event,headers=headers).status_code == 200
    response = client.get('/v1/sync/customer-state',headers=headers)
    assert response.status_code == 200
    assert 'no-store' in response.headers['Cache-Control']
    amounts = {r['customer_number']:r['minutes_available'] for r in response.json['data']['customers']}
    assert amounts == {'1001':60,'1002':30}
    assert client.get('/v1/sync/customer-state').status_code == 403


def test_customer_registration_allocates_sequentially_and_is_idempotent(platform,tenant):
    app,p = platform
    _,_,_,headers = tenant
    client = app.test_client()
    profile = {'first_name':'New','last_name':'Customer','email':'new@example.test','birthday':'1990-01-01'}
    body = {'creation_id':'pending_'+uuid.uuid4().hex,'profile':profile}
    first = client.post('/v1/sync/register-customer',json=body,headers=headers)
    assert first.status_code == 200
    assert client.post('/v1/sync/register-customer',json=body,headers=headers).json == first.json
    second = client.post('/v1/sync/register-customer',json={**body,'creation_id':'pending_'+uuid.uuid4().hex},headers=headers)
    assert int(second.json['customer_number']) == int(first.json['customer_number'])+1
    assert second.json['customer_public_id'] != first.json['customer_public_id']


def test_course_reservations_prevent_double_spend_and_double_debit(platform,tenant):
    app,p=platform
    business,site,device,headers=tenant
    client=app.test_client()
    assert client.post('/v1/sync/events/push',json=sale(device,'fund-course',123),headers=headers).status_code==200
    customer=client.get('/v1/sync/customer-state',headers=headers).json['data']['customers'][0]['customer_public_id']
    first={'operation_id':uuid.uuid4().hex,'customer_public_id':customer,'minutes':20}
    path='/v1/sync/reserve-minutes'
    assert client.post(path,json=first,headers=headers).json['state']=='reserved'
    assert client.post(path,json=first,headers=headers).json['state']=='reserved'
    other={**first,'operation_id':uuid.uuid4().hex}
    rejected=client.post(path,json=other,headers=headers)
    assert rejected.status_code==409 and rejected.json['definitive'] is True
    event=sale(device,'reserved-session',123)
    event['events'][0]['payload'].update(transaction_type='tanning_sale',account_minutes_used=20,
        customer_public_id=customer,redemption_id=first['operation_id'])
    for _ in range(2):
        assert client.post('/v1/sync/events/push',json=event,headers=headers).status_code==200
    assert client.get('/v1/sync/customer-state',headers=headers).json['data']['customers'][0]['minutes_available']==10
    assert client.post(path,json={**first,'cancel':True},headers=headers).status_code==409
    cancelled={**other,'minutes':5,'cancel':True}
    assert client.post(path,json=cancelled,headers=headers).json['state']=='cancelled'
    assert client.post(path,json={**cancelled,'cancel':False},headers=headers).json['state']=='cancelled'


def test_shared_course_editor_projects_to_customer_catalogue_and_checks_versions(platform,tenant):
    import hashlib
    import json
    app,p=platform
    business,_,device,headers=tenant
    client=app.test_client()
    manager=owner_client(app)
    path=f'/platform/business/{business}/shared-sync'
    csrf=manager.get(path).json['csrf']
    assert manager.post(path,json={'csrf':csrf,'seed_device':device,'reconciled':True}).status_code==200
    course={'name':'Shared course','code':'SHARED30','minutes_included':30,'price':30.0,'validity_days':365,'is_active':1}
    body={'operation_id':uuid.uuid4().hex,'edits':[{'kind':'package_products','key':'SHARED30','before':None,'after':course}]}
    assert client.post('/v1/sync/shared-state',json=body,headers=headers).status_code==200
    assert client.post('/v1/courses',json={'courses':[]},headers=headers).status_code==409
    account=uuid.uuid4().hex
    with app.app_context():
        p.platform_execute("insert into web_accounts(account_id,tenant,login,role) values(?,?,'editor','owner')",(account,business))
        row=p.platform_query_one("select payload from shared_records where tenant=? and kind='package_products'",(business,))
    browser=app.test_client()
    with browser.session_transaction() as state:
        state['salon_account']=account
        state['salon_csrf']='shared-editor-test'
    editor=f'/salon/{business}/shared-settings?kind=package_products'
    try:
        assert browser.get(editor).status_code==200
        assert app.test_client().get(editor).status_code==403
        form={'csrf':'shared-editor-test','kind':'package_products','key':'SHARED30',
              'revision':hashlib.sha256(row['payload'].encode()).hexdigest(),'price':'35.00'}
        assert browser.post(editor,data=form).status_code==303
        assert browser.post(editor,data=form).status_code==409
        with app.app_context():
            offer=p.platform_query_one("select amount from web_offers where tenant=? and offer_id='till:SHARED30'",(business,))
            assert offer['amount']==3500
        response=client.post('/v1/sync/shared-state',json={'operation_id':uuid.uuid4().hex,'edits':[]},headers=headers)
        assert response.json['records'][0]['payload']['price']==35.0
    finally:
        with app.app_context():
            p.platform_execute('delete from web_accounts where account_id=?',(account,))


def test_shared_image_upload_is_verified_and_only_published_when_referenced(platform,tenant):
    import base64,hashlib
    app,p=platform
    business,_,_,headers=tenant
    client=app.test_client()
    png=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aS9sAAAAASUVORK5CYII=')
    digest=hashlib.sha256(png).hexdigest()
    path='/v1/sync/assets/'+digest
    public=f'/salon/{business}/shared-images/{digest}'
    assert client.post(path,json={'content':base64.b64encode(png).decode()},headers=headers).status_code==200
    assert client.get(public).status_code==404
    assert client.get(path).status_code==403
    assert client.post('/v1/sync/assets/'+'0'*64,json={'content':base64.b64encode(png).decode()},headers=headers).status_code==400
    with app.app_context():
        import replication,json
        replication.exchange(p.get_platform_db(),business,'image-test',{'operation_id':uuid.uuid4().hex,'edits':[
            {'kind':'business_settings','key':'salon','before':None,'after':{'business_name':'Shared logo','logo_asset':digest}}]})
        p.get_platform_db().commit()
    response=client.get(public)
    assert response.status_code==200 and response.data==png
    assert response.content_type=='image/png'
    assert response.headers['X-Content-Type-Options']=='nosniff'


def test_two_devices_cannot_reserve_the_same_course_minutes(platform,tenant):
    app,p=platform
    business,site,device,headers=tenant
    second=device+'-second'
    token='sm-lease:parallel-'+uuid.uuid4().hex
    with app.app_context():
        p.ensure_cloud_terminal_record(business,site,second,'Second test till')
        p.upsert_cloud_device_licence(business_account_public_id=business,terminal_device_public_id=second,
            licence_status='active',signed_token=token,issued_at=p.now_utc_text(),expires_at='2099-01-01T00:00:00Z',last_check_in_at=p.now_utc_text())
    other={**headers,'X-SalonMax-Device-Id':second,'Authorization':'Bearer '+token}
    client=app.test_client()
    assert client.post('/v1/sync/events/push',json=sale(device,'parallel-fund'),headers=headers).status_code==200
    customer=client.get('/v1/sync/customer-state',headers=headers).json['data']['customers'][0]['customer_public_id']
    def reserve(auth):
        return app.test_client().post('/v1/sync/reserve-minutes',headers=auth,json={
            'operation_id':uuid.uuid4().hex,'customer_public_id':customer,'minutes':20}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(reserve,[headers,other]))==[200,409]
    assert client.get('/v1/sync/customer-state',headers=headers).json['data']['customers'][0]['minutes_available']==10


def test_restoration_is_repeatable_without_overwriting(platform):
    app,p=platform
    import recovery
    with app.app_context():
        before={r['customer_public_id']:dict(r) for r in p.platform_query_all('select * from cloud_customer_minute_summary')}
        recovery.restore(p)
        assert before=={r['customer_public_id']:dict(r) for r in p.platform_query_all('select * from cloud_customer_minute_summary')}


def test_authenticated_provider_pages_and_export(platform):
    app,p=platform
    c=owner_client(app)
    for route in ['/platform','/platform/queries','/platform/analytics','/platform/customer-insights','/platform/licences','/platform/diagnostics','/platform/updates','/platform/estate-health','/commissioning/platform']:
        assert c.get(route).status_code==200,route
    for route in ['/platform/stats', '/commissioning/platform/stats']:
        retired = c.get(route)
        assert retired.status_code == 301
        assert retired.location == '/platform/estate-health'
    for route in ['/kado', '/gym/test/join', '/platform/gyms', '/platform/business/test/gym-access']:
        assert c.get(route).status_code == 404
    assert c.post('/stripe/webhook').status_code == 404
    response=c.get('/platform/export.json')
    assert response.status_code==200
    assert response.json['database']=='postgres'
    assert 'cloud_customer_minute_ledger' in response.json['provider']
    assert app.test_client().get('/platform/export.json').status_code==302


def test_sync_retry_and_parallel_retry_credit_once(platform,tenant):
    app,p=platform
    business,site,device,headers=tenant
    def push():
        return app.test_client().post('/v1/sync/events/push',json=sale(device),headers=headers)
    with ThreadPoolExecutor(max_workers=3) as executor:
        results=list(executor.map(lambda _:push(),range(3)))
    assert all(r.status_code==200 for r in results)
    with app.app_context():
        assert len(p.platform_query_all('select * from cloud_sync_events where business_account_public_id=?',(business,)))==1
        assert p.platform_query_one('select minutes_available from cloud_customer_minute_summary where business_account_public_id=?',(business,))['minutes_available']==30
        assert len(p.platform_query_all('select * from cloud_customer_minute_ledger where business_account_public_id=?',(business,)))==1


def test_sync_batch_rolls_back_on_projection_error(platform,tenant):
    app,p=platform
    business,site,device,headers=tenant
    payload=sale(device)
    bad=sale(device,'bad-2',456)['events'][0]
    bad['payload']['minutes_included']='invalid'
    payload['events'].append(bad)
    response=app.test_client().post('/v1/sync/events/push',json=payload,headers=headers)
    assert response.status_code==400
    with app.app_context():
        assert not p.platform_query_one('select id from cloud_sync_events where business_account_public_id=?',(business,))
        assert not p.platform_query_one('select id from cloud_customer_minute_ledger where business_account_public_id=?',(business,))


def test_device_auth_and_tenant_boundaries(platform,tenant):
    app,p=platform
    business,site,device,headers=tenant
    c=app.test_client()
    assert c.post('/v1/sync/events/push',json=sale(device)).status_code==403
    assert c.post('/v1/sync/events/push',json=[],headers=headers).status_code==400
    bad_headers={**headers,'Authorization':'Bearer sm-lease:forged'}
    assert c.get('/v1/customers/directory',headers=bad_headers).status_code==403
    payload=sale(device)
    payload['events'][0]['business_account_id']='biz_another_business'
    assert c.post('/v1/sync/events/push',json=payload,headers=headers).status_code==403
    with app.app_context():
        p.platform_execute("update cloud_business_accounts set status='suspended' where business_account_public_id=?",(business,))
    for route in ['/v1/customers/corrections','/v1/customers/directory',f'/v1/devices/{device}/config']:
        assert c.get(route,headers=headers).status_code==403


def test_checkin_preserves_name_and_concurrent_token(platform,tenant):
    app,p=platform
    business,site,device,headers=tenant
    c=app.test_client()
    response=c.post('/v1/licence/check-in',json={'terminal_device_id':device,'app_version':'verification'},headers=headers)
    assert response.status_code==200
    assert 'Bearer '+response.json['data']['signed_token']==headers['Authorization']
    assert c.get('/v1/customers/directory',headers=headers).status_code==200
    assert c.get('/v1/customers/corrections',headers=headers).status_code==200
    assert c.get(f'/v1/devices/{device}/config',headers=headers).status_code==200
    with app.app_context():
        assert p.platform_query_one('select business_name from cloud_business_accounts where business_account_public_id=?',(business,))['business_name']=='Recovery verification'


def test_customer_import_adjustment_and_directory(platform,tenant):
    app,p=platform
    business,site,device,headers=tenant
    c=owner_client(app)
    response=c.post(f'/platform/business/{business}/customers/import',data={'csv_text':'customer_number,first_name,last_name,balance,minutes\n9001,Check,Recovery,5.00,15','author_name':'Verification'})
    assert response.status_code==302
    with app.app_context():
        customer=p.platform_query_one('select * from cloud_customers where business_account_public_id=?',(business,))
        assert customer
    customer_id=customer['customer_public_id']
    assert c.get(f'/platform/business/{business}/customers/{customer_id}').status_code==200
    assert c.post(f'/platform/business/{business}/customers/{customer_id}/adjust',data={'ledger_kind':'minutes','delta_minutes':'5','reason':'Verification correction','author_name':'Verification'}).status_code==302
    directory=app.test_client().get('/v1/customers/directory',headers=headers)
    corrections=app.test_client().get('/v1/customers/corrections',headers=headers)
    assert directory.status_code==200 and corrections.status_code==200


def test_media_is_authenticated_and_exported(platform,tenant):
    app,p=platform
    business,site,device,headers=tenant
    c=owner_client(app)
    response=c.post(f'/platform/business/{business}/media',data={'image':(io.BytesIO(b'\x89PNG\r\n\x1a\nverification'),'logo.png')})
    assert response.status_code==200
    media_path=urlparse(response.json['url']).path
    assert c.get(media_path).status_code==200
    assert app.test_client().get(media_path).status_code==302
    assert c.get('/platform/export.json').json['provider']['platform_media']


def test_pairing_issues_unpredictable_single_use_token(platform,tenant):
    app,p=platform
    business,site,device,headers=tenant
    with app.app_context():
        code=p.platform_query_one('select pairing_code from cloud_terminal_registry where terminal_device_public_id=?',(device,))['pairing_code']
    c=app.test_client()
    response=c.post('/v1/devices/pair',json={'pairing_code':code,'device_serial':'verification'})
    assert response.status_code==200
    assert len(response.json['data']['signed_token'])>60
    assert response.json['data']['signed_token']!=headers['Authorization'][7:]
    assert c.post('/v1/devices/pair',json={'pairing_code':code}).status_code==404


def test_newer_commissioning_profile_is_retained(platform,tenant):
    app,p=platform
    business,site,device,headers=tenant
    c=owner_client(app)
    assert c.get(f'/commissioning/platform/business/{business}').status_code==200
    response=c.post(f'/commissioning/platform/business/{business}/remote-setup',data={
        'remote_setup_status':'ready_to_apply','salon_display_name':'Commissioned Salon','backoffice_display_name':'Commissioned Office',
        'opening_hours_setup':'Monday 09:00-18:00','pricing_setup':'Peak 0.65','staff_setup':'','sunbed_setup':'Bed 1'})
    assert response.status_code==302
    profile=app.test_client().get(f'/v1/devices/{device}/setup-profile',headers=headers)
    assert profile.status_code==200
    assert profile.json['data']['salon_display_name']=='Commissioned Salon'
    config=app.test_client().get(f'/v1/devices/{device}/config',headers=headers)
    assert config.json['data']['setup_profile']['opening_hours_setup']=='Monday 09:00-18:00'


def test_history_does_not_overwrite_newer_device_metadata(platform,tenant):
    app,p=platform
    business,site,device,headers=tenant
    with app.app_context():
        p.platform_execute("update cloud_terminal_registry set terminal_name='Newer Till', install_mode='replacement', app_version_reported='newer-2.0', last_seen_at='2026-11-10T21:00:00Z' where terminal_device_public_id=?",(device,))
        p.platform_execute("update cloud_device_licences set last_check_in_at='2026-11-10T20:00:00Z' where terminal_device_public_id=?",(device,))
        p.platform_execute('insert into cloud_sync_events (business_account_public_id,terminal_device_public_id,local_event_id,event_type,occurred_at,payload_json,received_at) values (?,?,?,?,?,?,?)',
            (business,device,'historical','transaction.completed','2026-05-01T10:00:00Z','{}','2026-11-10T20:00:00Z'))
        p.reconcile_runtime_terminals_for_business(business)
        row=p.platform_query_one('select * from cloud_terminal_registry where terminal_device_public_id=?',(device,))
        assert row['terminal_name']=='Newer Till'
        assert row['install_mode']=='replacement'
        assert row['app_version_reported']=='newer-2.0'
        assert row['last_seen_at']=='2026-11-10T21:00:00Z'


def test_newer_business_pairing_code_still_works(platform,tenant):
    app,p=platform
    business,site,device,headers=tenant
    c=owner_client(app)
    assert c.get(f'/commissioning/platform/business/{business}').status_code==200
    with app.app_context():
        import commissioning as m
        m.execute('update businesses set pairing_code=? where public_id=?',('VERIFYNEWCODE',business))
    response=app.test_client().post('/v1/pairing/claim',json={'pairing_code':'VERIFYNEWCODE','device_serial':'verify-new-pair','terminal_name':'Second Till'})
    assert response.status_code==200
    data=response.json['data']
    assert data['business_account_public_id']==business
    assert data['site_public_id']==site
    new_headers={'Authorization':'Bearer '+data['signed_token'],'X-SalonMax-Business-Id':business,'X-SalonMax-Device-Id':data['terminal_device_public_id']}
    assert app.test_client().get('/v1/customers/directory',headers=new_headers).status_code==200


def test_salon_login_invite_and_tenant_isolation(platform, tenant):
    import re
    app, p = platform
    business, *_ = tenant
    other = "biz_other_" + uuid.uuid4().hex[:12]
    with app.app_context():
        p.ensure_cloud_business_account(other, "Other salon")
    admin = owner_client(app)
    path = f"/platform/business/{business}/web-access"
    assert admin.get(path).status_code == 200
    with admin.session_transaction() as state:
        csrf = state["salon_csrf"]
    assert admin.post(path, data={"role": "owner", "login": "owner"}).status_code == 400
    result = admin.post(path, data={"role": "owner", "login": "owner@example.invalid", "csrf": csrf})
    link = re.search(rb'/salon/[^/]+/activate/[A-Za-z0-9_-]+', result.data)[0].decode()
    browser = app.test_client()
    assert browser.get(link).status_code == 200
    with browser.session_transaction() as state:
        csrf = state["salon_csrf"]
    password = "unique fixture password"
    assert browser.post(link, data={"csrf": csrf, "password": password}).status_code == 303
    assert browser.get(link).status_code == 404
    assert browser.post(f"/salon/{business}/login", data={
        "csrf": csrf, "login": "owner@example.invalid", "role": "owner", "password": password
    }).status_code == 303
    assert browser.get(f"/salon/{business}/offers").status_code == 200
    assert browser.get(f"/salon/{other}/offers").status_code == 403
    assert browser.get(f"/salon/{other}/access").status_code == 403
    assert browser.get("/platform").status_code == 302
    with app.app_context():
        p.platform_execute("update web_accounts set disabled=1 where tenant=?", (business,))
    assert browser.get(f"/salon/{business}/offers").status_code == 403
    assert browser.get("/salon/").status_code == 200
    assert browser.get("/salon/service-worker.js").status_code == 200
    assert browser.get("/static/salon.webmanifest").json["scope"] == "/salon/"


def test_course_orders_require_owner_and_return_after_owner_login(platform, tenant, monkeypatch):
    import salon_web
    app, _ = platform
    business, *_ = tenant
    browser = app.test_client()
    path = f"/salon/{business}/offers"
    response = browser.get(path)
    assert response.status_code == 403
    assert b"Sign in as salon owner" in response.data
    assert b"Confirm payment received" not in response.data
    assert browser.post(path, data={"confirm_paid": "anything"}).status_code == 403
    assert browser.get(f"/salon/{business}/login?continue=course-orders").status_code == 200
    with browser.session_transaction() as state:
        csrf = state["salon_csrf"]
    monkeypatch.setattr(salon_web, "authenticate", lambda *args: True)
    response = browser.post(f"/salon/{business}/login", data={
        "csrf": csrf, "role": "customer", "login": "fixture@example.invalid", "password": "fixture"
    })
    assert response.status_code == 303
    assert response.location != path
    response = browser.post(f"/salon/{business}/login", data={
        "csrf": csrf, "role": "owner", "login": "fixture@example.invalid", "password": "fixture"
    })
    assert response.status_code == 303
    assert response.location == path


def test_signed_payment_and_consent_withdrawal(platform, tenant, monkeypatch):
    import hashlib
    import hmac
    import json
    import time
    import marketing

    app, p = platform
    business, *_ = tenant
    order = uuid.uuid4().hex
    staff = uuid.uuid4().hex
    customer = uuid.uuid4().hex
    token = uuid.uuid4().hex
    monkeypatch.setenv("SALONMAX_STRIPE_WEBHOOK_SECRET", "test-secret")
    with app.app_context():
        p.platform_execute("""
            insert into cloud_customers (business_account_public_id,customer_public_id,email,status)
            values (?,?,?,'active')
        """, (business, customer, "fixture@example.invalid"))
        p.platform_execute("""
            insert into web_orders (order_id,tenant,customer_id,stripe_account,offer_id,minutes,amount)
            values (?,?,?,'acct_test','fixture',30,1000)
        """, (order, business, customer))
        p.platform_execute("""
            insert into web_accounts (account_id,tenant,login,role) values (?,?,'staff','staff')
        """, (staff, business))
        p.platform_execute("insert into web_marketing_consent values (?,?, 'email', 'fixture@example.invalid',1,?)",
                           (business, customer, p.now_utc_text()))
        p.platform_execute("""
            insert into web_marketing_outbox values (?,?,?,'email','fixture@example.invalid','Test','Test',?,'queued',?,null)
        """, (uuid.uuid4().hex, business, customer, hashlib.sha256(token.encode()).hexdigest(), p.now_utc_text()))
    browser = app.test_client()
    with browser.session_transaction() as state:
        state["salon_account"] = staff
    assert browser.get(f"/salon/{business}/access").status_code == 200
    assert browser.get(f"/salon/{business}/offers").status_code == 403
    assert browser.get(f"/salon/{business}/marketing").status_code == 403
    event = {"account": "acct_test", "type": "checkout.session.completed", "data": {"object": {
        "amount_total": 1000, "currency": "gbp", "payment_status": "paid", "metadata": {"order_id": order}
    }}}
    raw = json.dumps(event).encode()
    timestamp = str(int(time.time()))
    signature = hmac.new(b"test-secret", timestamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
    url = "/salon/payments/webhook"
    assert browser.post(url, data=raw, content_type="application/json").status_code == 400
    for _ in range(2):
        assert browser.post(url, data=raw, content_type="application/json",
                            headers={"Stripe-Signature": f"t={timestamp},v1={signature}"}).status_code == 204
    unsubscribe = f"/salon/unsubscribe/{token}"
    assert browser.get(unsubscribe).status_code == 200
    with browser.session_transaction() as state:
        csrf = state["salon_csrf"]
    assert browser.post(unsubscribe, data={"csrf": csrf}).status_code == 200
    deliveries = []
    monkeypatch.setattr(marketing, "deliver", deliveries.append)
    with app.app_context():
        marketing.dispatch(25)
        assert deliveries == []
        assert p.platform_query_one("select status from web_marketing_outbox where tenant=?", (business,))["status"] == "suppressed"
        assert p.platform_query_one("select count(*) as count from cloud_customer_minute_ledger where source_reference=?", (order,))["count"] == 1
        assert p.platform_query_one("select minutes_available from cloud_customer_minute_summary where customer_public_id=?", (customer,))["minutes_available"] == 30


def test_customer_portals_keep_same_email_separate(platform, tenant):
    from werkzeug.security import generate_password_hash

    app, p = platform
    first, *_ = tenant
    second = "biz_other_" + uuid.uuid4().hex[:12]
    email = "same@example.invalid"
    with app.app_context():
        p.ensure_cloud_business_account(second, "Other salon")
        for business, balance, password in [(first, 19, "First salon password"), (second, 73, "Second salon password")]:
            customer = uuid.uuid4().hex
            p.platform_execute(
                "insert into cloud_customers (business_account_public_id,customer_public_id,email,status) values (?,?,?,'active')",
                (business, customer, email),
            )
            p.platform_execute(
                "insert into cloud_customer_minute_summary (business_account_public_id,customer_public_id,minutes_available) values (?,?,?)",
                (business, customer, balance),
            )
            p.platform_execute(
                "insert into web_accounts (account_id,tenant,login,role,customer_id,password_hash) values (?,?,?,'customer',?,?)",
                (uuid.uuid4().hex, business, email, customer, generate_password_hash(password)),
            )
    client = app.test_client()
    for business, wrong_password, correct_password, balance in [
        (first, "Second salon password", "First salon password", 19),
        (second, "First salon password", "Second salon password", 73),
    ]:
        base = f"/salon/{business}/"
        manifest = client.get(base + "manifest.webmanifest").json
        assert manifest["id"] == manifest["start_url"] == manifest["scope"] == base
        response = client.get(base + "customer")
        assert b"Email address" in response.data and b"Account type" not in response.data
        with client.session_transaction() as state:
            csrf = state["salon_csrf"]
        assert b"did not match" in client.post(base + "customer", data={
            "csrf": csrf, "login": email, "password": wrong_password
        }).data
        assert client.post(base + "customer", data={
            "csrf": csrf, "login": email, "password": correct_password
        }).status_code == 303
        assert f"{balance} available".encode() in client.get(base).data
        other = second if business == first else first
        assert client.get(f"/salon/{other}/").status_code == 403


def test_onboarding_provisions_hosted_backoffice(platform, monkeypatch):
    import json
    import re
    from contextlib import nullcontext

    import backoffice

    app, p = platform
    suffix = uuid.uuid4().hex[:8]
    name = f"Ultra Violet {suffix}"
    email = f"{suffix}@example.invalid"
    admin = owner_client(app)
    response = admin.post("/platform/onboard/create", data={
        "business_name": name, "site_name": "Main", "terminal_name": "Till 1", "contact_email": email,
    })
    assert response.status_code == 302
    path = urlparse(response.location).path
    tenant = path.rsplit("/", 1)[-1]
    address = f"/salonmax-ultraviolet{suffix}-backoffice"
    assert (address + "/sign-in").encode() in admin.get(path).data
    with admin.session_transaction() as state:
        state["salon_account"] = "stale-salon-session"
    assert admin.get(address).location == address + "/sign-in"
    commissioning_page = admin.get(f"/commissioning/platform/business/{tenant}")
    assert commissioning_page.status_code == 200
    assert address.encode() in commissioning_page.data
    assert b"Salon owner web access" in commissioning_page.data
    with app.app_context():
        assert p.platform_query_one("select login from web_accounts where tenant=? and role='owner'", (tenant,))["login"] == email
        other = "biz_other_" + suffix
        p.ensure_cloud_business_account(other, "Other Business " + suffix)
        other_address = "/" + backoffice.setup(other, "Other Business " + suffix)
    management = f"/platform/business/{tenant}/web-access"
    assert b"Awaiting setup" in admin.get(management).data
    with admin.session_transaction() as state:
        csrf = state["salon_csrf"]
    result = admin.post(management, data={"csrf": csrf, "role": "owner", "login": email})
    link = re.search(rb'/salon/[^/]+/activate/[A-Za-z0-9_-]+', result.data)[0].decode()
    browser = app.test_client()
    assert browser.get(address).location == address + "/register"
    assert b"Forgot your password?" in browser.get(address + "/sign-in").data
    assert b"Register your back office account" in browser.get(link).data
    with browser.session_transaction() as state:
        csrf = state["salon_csrf"]
    assert browser.post(link, data={
        "csrf": csrf, "email": "wrong@example.invalid", "password": "First valid password"
    }).status_code == 400
    registration = {"csrf": csrf, "email": email, "password": "First valid password",
                    "setup_code": "https://www.salonmax.co.uk" + link}
    registered = browser.post(address + "/register", data=registration)
    code = re.search(rb'Recovery code<input readonly value="([A-Za-z0-9_-]{32})"', registered.data)[1].decode()
    replay = browser.post(address + "/register", data=registration)
    assert replay.status_code == 200 and b"already used" in replay.data
    assert browser.post(address + "/sign-in", data={
        "csrf": csrf, "email": email, "role": "owner", "password": "First valid password"
    }).status_code == 303
    assert browser.get(address).status_code == 200
    assert browser.get(f"/salon/{tenant}/").location == address
    for section in ("access", "offers", "marketing"):
        management_page = browser.get(f"/salon/{tenant}/{section}")
        assert management_page.status_code == 200
        assert b"/static/backoffice.css" in management_page.data
        assert b'aria-label="Back office"' in management_page.data
    for section in ("settings", "sunbeds", "customers", "pricing", "store", "transactions", "tills", "reports"):
        assert browser.get(f"{address}/{section}").status_code == 200, section
    assert browser.get(other_address + "/customers").status_code == 302
    assert browser.post(other_address + "/settings", data={"phone": "unauthorised"}).status_code == 403

    from werkzeug.security import generate_password_hash
    with app.app_context():
        p.platform_execute("""
            insert into web_accounts (account_id,tenant,login,role,password_hash)
            values (?,?,?,'owner',?)
        """, (uuid.uuid4().hex, other, email, generate_password_hash("Other salon password")))
    with browser.session_transaction() as state:
        csrf = state["salon_csrf"]
    assert browser.post(other_address + "/sign-in", data={
        "csrf": csrf, "email": email, "role": "owner", "password": "Other salon password",
    }).status_code == 303
    assert browser.get(other_address).status_code == 200
    assert browser.get(address).status_code == 200
    assert browser.get("/platform").status_code == 302
    with browser.session_transaction() as state:
        state["platform_admin_authenticated"] = True
    assert browser.post(other_address + "/sign-out", data={"csrf": csrf}).status_code == 303
    assert browser.get(other_address).location == other_address + "/sign-in"
    assert browser.get(address).status_code == 200
    assert browser.get("/platform").status_code == 200
    assert browser.get("/platform-logout").status_code == 302
    assert browser.get("/platform").status_code == 302
    assert browser.get(address).status_code == 200

    reset_path = address + "/forgot-password"
    resetter = app.test_client()
    assert b"Reset with a recovery code" in resetter.get(reset_path).data
    with resetter.session_transaction() as state:
        csrf = state["salon_csrf"]
    recovered = resetter.post(reset_path, data={
        "csrf": csrf, "email": email, "method": "recovery-code", "code": code,
        "password": "Recovered fixture password",
    })
    assert b"Password saved" in recovered.data
    assert b"did not match" in resetter.post(reset_path, data={
        "csrf": csrf, "email": email, "method": "recovery-code", "code": code,
        "password": "Cannot reuse the code",
    }).data
    assert browser.get(address).location == address + "/sign-in"
    assert resetter.post(address + "/sign-in", data={
        "csrf": csrf, "email": email, "role": "owner", "password": "Recovered fixture password"
    }).status_code == 303

    sent = []
    monkeypatch.setenv("SALONMAX_TRANSACTIONAL_EMAIL_KEY", "fixture-key")
    monkeypatch.setenv("SALONMAX_TRANSACTIONAL_EMAIL_FROM", "fixture@example.invalid")
    def deliver(message, **kwargs):
        sent.append(json.loads(message.data))
        return nullcontext()
    monkeypatch.setattr(backoffice, "urlopen", deliver)
    signed_in = resetter
    resetter = app.test_client()
    reset_path = address + "/forgot-password"
    assert resetter.get(reset_path).status_code == 200
    with resetter.session_transaction() as state:
        csrf = state["salon_csrf"]
    assert resetter.post(reset_path, data={"csrf": csrf, "email": email}).status_code == 200
    assert sent[0]["to"] == [email]
    reset_link = re.search(r'/salon/[^/]+/activate/[A-Za-z0-9_-]+', sent[0]["text"])[0]
    assert b"Password saved" in resetter.post(reset_link, data={
        "csrf": csrf, "email": email, "password": "Second valid password"
    }).data
    assert resetter.get(reset_link).status_code == 404
    assert signed_in.get(address).location == address + "/sign-in"
    assert b"did not match" in resetter.post(address + "/sign-in", data={
        "csrf": csrf, "email": email, "role": "owner", "password": "First valid password"
    }).data
    assert resetter.post(address + "/sign-in", data={
        "csrf": csrf, "email": email, "role": "owner", "password": "Second valid password"
    }).status_code == 303


def test_pi_backoffice_links_stay_with_paired_terminal(platform, tenant):
    import backoffice

    app, p = platform
    business, _, terminal, device_headers = tenant
    octets = uuid.uuid4().bytes
    origin = f"http://10.{octets[0]}.{octets[1]}.{octets[2]}:5001"
    with app.app_context():
        slug = backoffice.setup(business, "Linked salon")
        account = uuid.uuid4().hex
        p.platform_execute("insert into web_accounts (account_id,tenant,login,role) values (?,?,?,'owner')",
                           (account, business, "link@example.invalid"))
    path = f"/platform/business/{business}/pi-back-office"
    browser = app.test_client()
    with browser.session_transaction() as state:
        state["salon_account"] = account
    assert browser.get(path).status_code == 302
    admin = owner_client(app)
    assert terminal.encode() in admin.get(path).data
    with admin.session_transaction() as state:
        csrf = state["salon_csrf"]
    assert admin.post(path, data={"csrf": csrf, "terminal_id": "another-tenant",
                                  "origin": origin}).status_code == 404
    assert admin.post(path, data={"csrf": csrf, "terminal_id": terminal,
                                  "origin": "https://example.invalid:5001"}).status_code == 400
    assert admin.post(path, data={"csrf": csrf, "terminal_id": terminal,
                                  "origin": origin}).status_code == 303
    result = browser.get(f"/{slug}")
    assert result.status_code == 200
    assert result.data.count(f'href="{origin}/"'.encode()) == 1
    assert b'<nav' not in result.data
    assert browser.get(f"/{slug}/store").location == f"/{slug}"
    payload = sale(terminal, event_id="backoffice-sale")
    payload["events"][0]["payload"].update(transaction_number="TX-VERIFY", total_amount="12.50")
    assert app.test_client().post("/v1/sync/events/push", json=payload, headers=device_headers).status_code == 200
    with app.app_context():
        p.platform_execute("update cloud_terminal_registry set management_status='suspended' where terminal_device_public_id=?",
                           (terminal,))
    assert f"{origin}/".encode() not in browser.get(f"/{slug}").data
    transactions = browser.get(f"/{slug}/transactions").data
    assert b"TX-VERIFY" in transactions and b"GBP 12.50" in transactions
    assert b"Verification" in browser.get(f"/{slug}/customers?q=verification").data
    assert b"No records yet." in browser.get(f"/{slug}/customers?q=not-a-customer").data


def test_customer_claim_and_tanning_history(platform, tenant, monkeypatch):
    import contextlib
    import json
    import re
    import salon_web

    app, p = platform
    business, _, terminal, headers = tenant
    email = "customer@example.invalid"
    for customer_id, minutes in ((123, 17), (456, 29)):
        payload = sale(terminal, event_id=f"visit-{customer_id}", customer_id=customer_id)
        payload["events"][0]["payload"].update(
            transaction_type="tanning_sale", minutes=minutes,
            customer_email=email if customer_id == 123 else "other@example.invalid",
        )
        assert app.test_client().post("/v1/sync/events/push", json=payload, headers=headers).status_code == 200

    emails = []
    def record_email(request, timeout):
        emails.append(json.loads(request.data))
        return contextlib.nullcontext()

    monkeypatch.setenv("SALONMAX_TRANSACTIONAL_EMAIL_KEY", "test-key")
    monkeypatch.setenv("SALONMAX_TRANSACTIONAL_EMAIL_FROM", "salon@example.invalid")
    monkeypatch.setattr(salon_web, "urlopen", record_email)
    browser = app.test_client()
    login = f"/salon/{business}/customer"
    browser.get(login)
    with browser.session_transaction() as state:
        csrf = state["salon_csrf"]
    assert browser.post(login + "/register", data={"csrf": csrf, "email": email}).status_code == 200
    assert len(emails) == 1 and emails[0]["to"] == [email]
    link = re.search(r"/salon/[^/]+/activate/[A-Za-z0-9_-]+", emails[0]["text"]).group()
    password = "Customer test password"
    assert browser.post(link, data={"csrf": csrf, "password": password}).status_code == 303
    assert browser.post(link, data={"csrf": csrf, "password": password}).status_code == 404
    result = browser.post(login, data={"csrf": csrf, "login": email, "password": password}, follow_redirects=True)
    assert b"Top up now" in result.data
    with app.app_context():
        p.platform_execute("insert into web_offers (tenant,offer_id,title,minutes,amount) values (?,?,?,?,?)",
                           (business, "course", "Salon course", 30, 1250))
        p.platform_execute("insert into web_offers (tenant,offer_id,title,minutes,amount) values (?,?,?,?,?)",
                           ("other-" + business, "course", "Other salon course", 30, 2000))
    catalogue = browser.get(login + "/top-up")
    assert b"Salon course" in catalogue.data and b"12.50" in catalogue.data
    assert b"Other salon course" not in catalogue.data
    history = browser.get(login + "/history")
    assert b"17 minutes" in history.data
    assert b"29 minutes" not in history.data


def test_salon_issues_customer_code_for_existing_account(platform, tenant):
    import re

    app, p = platform
    business, _, terminal, headers = tenant
    assert app.test_client().post("/v1/sync/events/push", json=sale(terminal), headers=headers).status_code == 200
    customer_id = p.make_cloud_customer_public_id(business, 123)
    with app.app_context():
        p.platform_execute("update cloud_customers set email='' where customer_public_id=?", (customer_id,))
    admin = owner_client(app)
    manage = f"/platform/business/{business}/customer-access"
    assert admin.get(manage).status_code == 200
    with admin.session_transaction() as state:
        csrf = state["salon_csrf"]
    email = "linked@example.invalid"
    response = admin.post(manage, data={"csrf": csrf, "role": "customer", "customer_id": customer_id, "login": email})
    assert response.status_code == 200
    code = re.search(rb'One-time setup code<input readonly value="([^"]+)"', response.data)[1].decode()
    browser = app.test_client()
    register = f"/salon/{business}/customer/register"
    browser.get(register)
    with browser.session_transaction() as state:
        csrf = state["salon_csrf"]
    response = browser.post(register, data={"csrf": csrf, "setup_code": code})
    assert response.status_code == 303
    assert browser.post(response.location, data={"csrf": csrf, "password": "New linked password"}).status_code == 303
    assert browser.post(register, data={"csrf": csrf, "setup_code": code}).status_code == 404
    result = browser.post(register.rsplit("/", 1)[0], data={
        "csrf": csrf, "login": email, "password": "New linked password",
    }, follow_redirects=True)
    assert b"30 available" in result.data


def test_customer_can_request_link_and_keep_existing_minutes(platform, tenant):
    app, p = platform
    business, _, terminal, headers = tenant
    assert app.test_client().post("/v1/sync/events/push", json=sale(terminal), headers=headers).status_code == 200
    customer_id = p.make_cloud_customer_public_id(business, 123)
    path = f"/salon/{business}/customer"
    browser = app.test_client()
    browser.get(path + "/join")
    with browser.session_transaction() as state:
        csrf = state["salon_csrf"]
    result = browser.post(path + "/join", data={
        "csrf": csrf, "full_name": "Link Test", "address_line": "1 Test Street", "town": "Test Town",
        "postcode": "AB1 2CD", "phone": "01234567890", "email": "link-test@example.invalid",
        "password": "New customer password",
    }, follow_redirects=True)
    assert b"Link my old salon account" in result.data
    assert b"30 available" not in result.data
    with browser.session_transaction() as state:
        csrf, account_id = state["salon_csrf"], state["salon_account"]
    assert browser.post(path + "/link", data={"csrf": csrf, "account_number": "123"}).status_code == 303
    admin = owner_client(app)
    manage = f"/platform/business/{business}/customer-access"
    assert b"1 Test Street" in admin.get(manage).data
    with admin.session_transaction() as state:
        csrf = state["salon_csrf"]
    form = {"csrf": csrf, "action": "link-customer", "account_id": account_id, "customer_id": customer_id}
    assert admin.post(manage, data=form).status_code == 400
    form["verified"] = "yes"
    assert admin.post(manage, data=form).status_code == 303
    assert admin.post(manage, data=form).status_code == 303
    overview = browser.get(f"/salon/{business}/").data
    for value in (b"30 available", b"Verification", b"1 Test Street", b"01234567890", b"link-test@example.invalid"):
        assert value in overview


def test_till_course_import_updates_by_package_code(platform, tenant):
    app, p = platform
    business, *_ = tenant
    owner = uuid.uuid4().hex
    with app.app_context():
        p.platform_execute("insert into web_accounts (account_id,tenant,login,role) values (?,?,'owner','owner')",
                           (owner, business))
    client = app.test_client()
    with client.session_transaction() as state:
        state["salon_account"] = owner
        state["salon_csrf"] = "course-test"
    path = f"/salon/{business}/offers"
    form = {"csrf": "course-test", "action": "import-till-courses",
            "courses": "30 Minute Package,PKG30,30,30.00,365"}
    assert client.post(path, data=form).status_code == 303
    form["courses"] = "30 Minute Package,PKG30,30,32.50,365"
    assert client.post(path, data=form).status_code == 303
    with app.app_context():
        rows = p.platform_query_all("select amount from web_offers where tenant=?", (business,))
        assert [row["amount"] for row in rows] == [3250]


def test_backoffice_minutes_are_credited_once_for_new_and_saved_events(platform, tenant):
    import json

    app, p = platform
    business, _, terminal, headers = tenant
    body = sale(terminal, event_id="new-topup")
    payload = body["events"][0]["payload"]
    payload.update(transaction_type="minutes_topup", minutes=15, minutes_included=0)
    for _ in range(2):
        assert app.test_client().post("/v1/sync/events/push", json=body, headers=headers).status_code == 200
    body["events"][0]["local_event_id"] = "deduct-four"
    payload["minutes"] = -4
    for _ in range(2):
        assert app.test_client().post("/v1/sync/events/push", json=body, headers=headers).status_code == 200
    saved = {"transaction_type": "minutes_topup", "customer_id": 123,
             "notes": "Back office minutes top-up: 20 mins"}
    with app.app_context():
        p.platform_execute(
            "insert into cloud_sync_events (business_account_public_id,terminal_device_public_id,local_event_id,event_type,occurred_at,payload_json) values (?,?,?,'transaction.completed',?,?)",
            (business, terminal, "old-topup", p.now_utc_text(), json.dumps(saved)),
        )
        for _ in range(2):
            p.restore_synced_topups()
        customer = p.make_cloud_customer_public_id(business, 123)
        summary = p.platform_query_one("select minutes_available from cloud_customer_minute_summary where customer_public_id=?", (customer,))
        assert summary["minutes_available"] == 31
        ledger = p.platform_query_all("select delta_minutes from cloud_customer_minute_ledger where customer_public_id=? and entry_type='backoffice_topup' order by id", (customer,))
        assert [row["delta_minutes"] for row in ledger] == [15, -4, 20]

def test_shared_profile_edit_and_till_sync(platform, tenant):
    app, p = platform
    business, _, terminal, headers = tenant
    customer_id = p.make_cloud_customer_public_id(business, 123)
    till = app.test_client()
    assert till.post("/v1/sync/events/push", json=sale(terminal), headers=headers).status_code == 200
    path = "/v1/customers/profiles"
    assert till.get(path).status_code == 403
    account_id = uuid.uuid4().hex
    with app.app_context():
        p.platform_execute("""insert into web_accounts (account_id,tenant,login,role,customer_id)
                              values (?,?,'signin@example.invalid','customer',?)""",
                           (account_id, business, customer_id))
    browser = app.test_client()
    with browser.session_transaction() as state:
        state["salon_account"] = account_id
        state["salon_csrf"] = "profile-test"
    try:
        update = {"event_id": "profile_" + uuid.uuid4().hex, "customer_number": "123",
                  "changes": {"first_name": "Till name", "last_name": "Customer", "birthday": "2000-05-12",
                              "email": "contact@example.invalid", "postal_address": "2 Test Street"}}
        assert till.post(path, json=update, headers=headers).status_code == 200
        page = browser.get(f"/salon/{business}/").data
        for value in (b"Till name Customer", b"2000-05-12", b"contact@example.invalid", b"30 available"):
            assert value in page
        version = till.get(path, headers=headers).json["profiles"][0]["profile_synced_at"]
        form = {"csrf": "profile-test", "profile_version": version, "first_name": "Portal name", "email": ""}
        assert browser.post(f"/salon/{business}/customer/details", data=form).status_code == 303
        assert till.post(path, json=update, headers=headers).status_code == 200
        assert till.post("/v1/sync/events/push", json=sale(terminal, "later-sale"), headers=headers).status_code == 200
        row = till.get(path, headers=headers).json["profiles"][0]
        assert row["first_name"] == "Portal name" and row["email"] == ""
        assert row["birthday"] == "2000-05-12"
        assert b"60 available" in browser.get(f"/salon/{business}/").data
        for status, expected_code in (("archived", 403), ("active", 200)):
            change = {"event_id": "profile_" + uuid.uuid4().hex, "customer_number": "123",
                      "changes": {"status": status}}
            assert till.post(path, json=change, headers=headers).status_code == 200
            assert till.get(path, headers=headers).json["profiles"][0]["status"] == status
            assert browser.get(f"/salon/{business}/").status_code == expected_code
        assert b"60 available" in browser.get(f"/salon/{business}/").data
    finally:
        with app.app_context():
            p.platform_execute("delete from web_accounts where account_id=?", (account_id,))

def test_course_sync_replaces_test_catalogue_and_propagates_owner_edits(platform, tenant):
    app, p = platform
    business, _, _, headers = tenant
    owner = uuid.uuid4().hex
    with app.app_context():
        p.platform_execute("insert into web_accounts (account_id,tenant,login,role) values (?,?,'owner','owner')",
                           (owner, business))
        p.platform_execute("insert into web_offers (tenant,offer_id,title,minutes,amount) values (?,'old','Test',30,32)",
                           (business,))
    till = app.test_client()
    course = dict(code="PKG30", title="30 Minute Package", minutes=30, amount=3000, validity_days=365, active=1)
    assert till.get("/v1/courses").status_code == 403
    assert till.post("/v1/courses", headers=headers, json={"initial": True, "courses": [course]}).json["courses"] == [course]
    with app.app_context():
        from checkout import offers
        assert [row["title"] for row in offers(business)] == [course["title"]]
    with till.session_transaction() as state:
        state["salon_account"] = owner
        state["salon_csrf"] = "course-sync"
    path = f"/salon/{business}/offers"
    response = till.post(path, data={"csrf": "course-sync", "edit": "till:PKG30", "title": "Updated package",
                                    "minutes": "30", "amount": "3250", "validity_days": "90"})
    assert response.status_code == 303
    current = till.get("/v1/courses", headers=headers).json["courses"][0]
    assert (current["title"], current["amount"], current["validity_days"]) == ("Updated package", 3250, 90)
    assert till.post(path, data={"csrf": "course-sync", "retire": "till:PKG30"}).status_code == 303
    assert till.get("/v1/courses", headers=headers).json["courses"][0]["active"] == 0

def test_pay_at_salon_credits_once_and_reaches_till(platform, tenant, monkeypatch):
    app, p = platform
    business, _, terminal, headers = tenant
    monkeypatch.delenv("SALONMAX_STRIPE_ACCOUNTS", raising=False)
    assert app.test_client().post("/v1/sync/events/push", json=sale(terminal), headers=headers).status_code == 200
    customer_id = p.make_cloud_customer_public_id(business, 123)
    customer, owner = uuid.uuid4().hex, uuid.uuid4().hex
    with app.app_context():
        p.platform_execute("insert into web_offers (tenant,offer_id,title,minutes,amount) values (?,'test','45 minute course',45,4500)", (business,))
        p.platform_execute("insert into web_accounts (account_id,tenant,login,role,customer_id) values (?,?,'customer','customer',?)", (customer,business,customer_id))
        p.platform_execute("insert into web_accounts (account_id,tenant,login,role) values (?,?,'owner','owner')", (owner,business))
    def signed_in(account):
        browser = app.test_client()
        with browser.session_transaction() as state:
            state["salon_account"], state["salon_csrf"] = account, "order-test"
        return browser
    buyer, manager = signed_in(customer), signed_in(owner)
    for _ in range(2):
        assert buyer.post(f"/salon/{business}/buy", data={"csrf":"order-test","offer_id":"test"}).status_code == 303
    portal = f"/salon/{business}/customer/top-up"
    assert b"30 available" in buyer.get(portal).data
    with app.app_context():
        orders = p.platform_query_all("select order_id from web_orders where tenant=?", (business,))
    assert len(orders) == 1
    form = {"csrf":"order-test","confirm_paid":orders[0]["order_id"]}
    assert buyer.post(f"/salon/{business}/offers", data=form).status_code == 403
    for _ in range(2):
        assert manager.post(f"/salon/{business}/offers", data=form).status_code == 303
    assert b"75 available" in buyer.get(portal).data
    entries = app.test_client().get("/v1/customers/corrections", headers=headers).json["data"]["minute_entries"]
    assert [(entry["customer_number"],entry["delta_minutes"],entry["entry_type"]) for entry in entries] == [("123",45,"web_purchase")]


def test_pi_course_orders_are_tenant_scoped_and_manager_confirmation_credits_once(platform, tenant):
    import json
    app,p=platform
    business,_,terminal,headers=tenant
    device=app.test_client()
    assert device.post('/v1/sync/events/push',json=sale(terminal),headers=headers).status_code==200
    customer=p.make_cloud_customer_public_id(business,123)
    order=uuid.uuid4().hex+uuid.uuid4().hex[:16]
    foreign=uuid.uuid4().hex
    with app.app_context():
        for key,role,pin in [('owner','owner','8765'),('manager','manager','7654'),('staff','staff','6543'),('old','manager','5432')]:
            p.platform_execute("insert into shared_records values (?,'staff_users',?,?)",(business,key,json.dumps(
                {'name':key,'role':role,'pin_code':pin,'is_active':int(key!='old')})))
        p.platform_execute("insert into web_offers (tenant,offer_id,title,minutes,amount) values (?,'course','Test Course',45,4500)",(business,))
        p.platform_execute("insert into web_orders values (?,?,?,'','course',45,4500,null)",(order,business,customer))
        p.platform_execute("insert into web_orders values (?,?,?,'','course',99,9900,null)",(foreign,'other_tenant',customer))
    assert device.get('/v1/course-orders').status_code==403
    rows=device.get('/v1/course-orders?status=awaiting',headers=headers).json['orders']
    assert [row['order_id'] for row in rows]==[order]
    for pin in ['6543','5432','1111']:
        assert device.post('/v1/course-orders/confirm',headers=headers,json={'order_id':order,'pin_code':pin,'payment_method':'cash'}).status_code==403
    assert device.post('/v1/course-orders/confirm',headers=headers,json={'order_id':foreign,'pin_code':'7654','payment_method':'cash'}).status_code==404
    def confirm(_):
        return app.test_client().post('/v1/course-orders/confirm',headers=headers,json={'order_id':order,'pin_code':'7654','payment_method':'cash'}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(confirm,range(2)))==[200,200]
    assert device.get('/v1/course-orders?status=awaiting',headers=headers).json['orders']==[]
    rows=device.get('/v1/course-orders?status=paid',headers=headers).json['orders']
    assert rows[0]['payment_method']=='cash'
    with app.app_context():
        assert p.platform_query_one('select minutes_available from cloud_customer_minute_summary where business_account_public_id=? and customer_public_id=?',(business,customer))['minutes_available']==75
        assert len(p.platform_query_all('select * from cloud_customer_minute_ledger where source_reference=?',(order,)))==1
        assert len(p.platform_query_all('select * from web_order_payment_audit where tenant=? and order_id=?',(business,order)))==1
        p.platform_execute('delete from web_orders where order_id=?',(foreign,))


def test_hosted_course_orders_navigation_and_empty_awaiting_view(platform,tenant):
    app,p=platform
    business,*_=tenant
    owner=uuid.uuid4().hex
    with app.app_context():
        p.platform_execute("insert into web_accounts(account_id,tenant,login,role) values (?,?,'orders-owner','owner')",(owner,business))
        import backoffice
        slug=backoffice.setup(business,'Course orders navigation')
    browser=app.test_client()
    with browser.session_transaction() as state:state['salon_team_sessions']={business:[owner,'']}
    response=browser.get('/'+slug+'/awaiting-payments',follow_redirects=True)
    assert response.status_code==200
    assert b'Awaiting Payments' in response.data and b'No orders awaiting payment.' in response.data
    assert b'Course Orders' in response.data and b'Business Settings' in response.data
    assert app.test_client().post(f'/salon/{business}/course-orders',data={}).status_code==403


def test_relay_serves_original_pi_controls_with_isolated_sessions_and_csrf(platform,tenant):
    import base64,json
    import backoffice
    app,p=platform;business,_,device_id,headers=tenant
    account=uuid.uuid4().hex
    with app.app_context():
        p.platform_execute("insert into web_accounts(account_id,tenant,login,role) values (?,?,'relay-owner','owner')",(account,business))
        slug=backoffice.setup(business,'Relay test')
    browser=app.test_client();device=app.test_client()
    with browser.session_transaction() as state:
        state['salon_team_sessions']={business:[account,'']};state['salon_csrf']='relay-csrf'
    assert device.get('/v1/backoffice/relay').status_code==403
    assert device.get('/v1/backoffice/relay',headers=headers).json['job'] is None
    response=browser.get('/'+slug+'/settings')
    assert response.location.endswith('/office/business-settings')
    response=browser.get(response.location)
    result_url=response.location
    assert '/office-result/' in result_url
    assert b'Opening your salon' in browser.get(result_url).data
    assert app.test_client().get(result_url).status_code==403
    job=device.get('/v1/backoffice/relay',headers=headers).json
    assert job['job']['path']=='/business-settings'
    assert device.get('/v1/backoffice/relay',headers=headers).json['job'] is None
    wrong=device.post('/v1/backoffice/relay',headers=headers,json={'job_id':job['job']['job_id'],'claim':'wrong','response':{}})
    assert wrong.status_code==404
    original='<html><nav><a href="/reports">Reports</a><a href="/staff">Staff</a></nav><img src="/static/uploads/bed.png"><form method="post" action="/business-settings/update"><input name="business_name"></form></html>'
    assert device.post('/v1/backoffice/relay',headers=headers,json={'job_id':job['job']['job_id'],'claim':job['claim'],
        'response':{'status':200,'content_type':'text/html; charset=utf-8','body':base64.b64encode(original.encode()).decode()}}).status_code==200
    response=browser.get(result_url)
    assert response.status_code==200 and response.headers['Cache-Control']=='no-store, private'
    assert ('/'+slug+'/office/reports').encode() in response.data
    assert ('/'+slug+'/office/static/uploads/bed.png').encode() in response.data
    assert b'name="_office_csrf" value="relay-csrf"' in response.data
    assert browser.get(result_url).status_code==410
    path='/'+slug+'/office/business-settings/update'
    assert browser.post(path,data={'business_name':'No token'}).status_code==400
    response=browser.post(path,data={'_office_csrf':'relay-csrf','business_name':'Preserved post body'})
    job=device.get('/v1/backoffice/relay',headers=headers).json
    assert b'business_name=Preserved+post+body' in base64.b64decode(job['job']['body'])
    assert job['job']['method']=='POST'
    # An unacknowledged request is never automatically executed a second time.
    assert device.get('/v1/backoffice/relay',headers=headers).json['job'] is None
    with app.app_context():
        p.platform_execute('update web_accounts set disabled=1 where account_id=?',(account,))
    assert browser.get(response.location).status_code==403


def test_relay_rejects_platform_paths_and_revoked_jobs_and_omits_backup_bodies(platform,tenant):
    import backoffice,json
    app,p=platform;business,_,_,headers=tenant;account=uuid.uuid4().hex
    with app.app_context():
        p.platform_execute("insert into web_accounts(account_id,tenant,login,role) values (?,?,'relay-owner-2','owner')",(account,business))
        slug=backoffice.setup(business,'Relay boundaries')
    browser=app.test_client();device=app.test_client()
    with browser.session_transaction() as state:state['salon_team_sessions']={business:[account,'']}
    device.get('/v1/backoffice/relay',headers=headers)
    for path in ['platform','v1/devices/pair','gpio-test','%252e%252e/platform']:
        assert browser.get('/'+slug+'/office/'+path).status_code==404
    response=browser.get('/'+slug+'/office/customers')
    snapshot=owner_client(app).get('/platform/backups/database.json').json
    transient=[t for t in snapshot['tables'] if t['name']=='backoffice_relay_jobs'][0]
    assert transient['row_count']==0 and transient['rows']==[]
    with app.app_context():p.platform_execute('update web_accounts set disabled=1 where account_id=?',(account,))
    assert device.get('/v1/backoffice/relay',headers=headers).json['job'] is None


def test_shared_settings_has_no_duplicate_global_settings_row(platform,tenant):
    import backoffice
    app,p=platform;business,*_=tenant;account=uuid.uuid4().hex
    with app.app_context():
        p.platform_execute("insert into web_accounts(account_id,tenant,login,role) values (?,?,'navigation-owner','owner')",(account,business))
        backoffice.setup(business,'Settings navigation')
        p.platform_execute('insert into shared_enrolment values (?,?,1)',(business,'fixture'))
    browser=app.test_client()
    with browser.session_transaction() as state:state['salon_team_sessions']={business:[account,'']}
    response=browser.get(f'/salon/{business}/shared-settings?kind=business_settings')
    assert response.status_code==200
    assert b'Staff Users</a>' not in response.data and b'Package Products</a>' not in response.data
    assert b'Manage sites' in response.data and b'Manage bed devices' in response.data

def test_customer_invite_requires_staff_and_updates_status(platform, tenant, monkeypatch):
    app, p = platform
    business, _, terminal, headers = tenant
    browser = app.test_client()
    assert browser.post("/v1/sync/events/push", json=sale(terminal), headers=headers).status_code == 200
    customer_id = p.make_cloud_customer_public_id(business, 123)
    staff = uuid.uuid4().hex
    with app.app_context():
        p.platform_execute("update cloud_customers set email='invite@example.test' where customer_public_id=?", (customer_id,))
        p.platform_execute("insert into web_accounts (account_id,tenant,login,role) values (?,?,'staff@example.test','staff')", (staff,business))
    path = f"/salon/{business}/customer-invite/123"
    assert browser.get(path).status_code == 302
    with browser.session_transaction() as state:
        state["salon_team_sessions"] = {business: [staff, ""]}
        state["salon_csrf"] = "invite-test"
    monkeypatch.delenv("SALONMAX_TRANSACTIONAL_EMAIL_KEY", raising=False)
    assert browser.post(path).status_code == 400
    response = browser.post(path, data={"csrf": "invite-test"})
    assert response.status_code == 200 and b"mailto:invite@example.test" in response.data
    result = browser.get("/v1/customers/online-status", headers=headers)
    assert result.json["statuses"]["123"]["status"] == "Awaiting setup"
    assert browser.get("/v1/customers/online-status").status_code == 403

def test_managed_update_device_auth_and_owner_action(platform, tenant):
    import updates
    app, p = platform
    business, _, device, headers = tenant
    client = app.test_client()
    assert client.get("/v1/updates/manifest").status_code == 403
    manifest = client.get("/v1/updates/manifest", headers=headers)
    assert manifest.status_code == 200
    version = manifest.json["release"]["version"]
    assert client.get("/v1/updates/artifact/" + version, headers=headers).status_code == 200
    assert client.get("/v1/updates/artifact/9999", headers=headers).status_code == 404
    report = {"installed": version, "available": version, "state": "current", "message": ""}
    assert client.post("/v1/updates/report", headers=headers, json=report).status_code == 200
    assert client.post("/platform/updates/managed/" + device).status_code in (302, 403)
    owner = owner_client(app)
    assert owner.get("/platform/updates").status_code == 200
    with owner.session_transaction() as state:
        csrf = state["managed_updates_csrf"]
    assert owner.post("/platform/updates/managed/" + device, data={"csrf": csrf}).status_code == 303
    assert client.get("/v1/updates/manifest", headers=headers).json["request_id"]
    with app.app_context():
        p.platform_execute("delete from managed_till_updates where terminal_id=?", (device,))


def test_customer_deletes_online_access_without_losing_salon_minutes(platform, tenant):
    from werkzeug.security import generate_password_hash
    import salon_web as web
    app, p = platform
    business, _, terminal, headers = tenant
    assert app.test_client().post('/v1/sync/events/push', json=sale(terminal), headers=headers).status_code == 200
    customer_id = p.make_cloud_customer_public_id(business, 123)
    account = uuid.uuid4().hex
    password_hash = generate_password_hash('Delete test password')
    with app.app_context():
        p.platform_execute("insert into web_accounts(account_id,tenant,login,role,customer_id,password_hash) values(?,?,'delete@example.test','customer',?,?)", (account,business,customer_id,password_hash))
        p.platform_execute("insert into web_marketing_consent values(?,?,'email','delete@example.test',1,?)", (business,customer_id,web.stamp()))
        before = dict(p.platform_query_one('select * from cloud_customer_minute_summary where business_account_public_id=? and customer_public_id=?',(business,customer_id)))
    def browser():
        client = app.test_client()
        with client.session_transaction() as state:
            state['salon_account'],state['salon_proof'],state['salon_csrf'] = account,web.digest(password_hash),'delete-test'
        return client
    client, other_session = browser(), browser()
    path = f'/salon/{business}/customer/delete-account'
    assert client.get(path).status_code == 200
    assert client.post(path,data={'password':'Delete test password','confirm':'delete'}).status_code == 400
    assert b'did not match' in client.post(path,data={'csrf':'delete-test','password':'wrong','confirm':'delete'}).data
    assert b'Confirm that' in client.post(path,data={'csrf':'delete-test','password':'Delete test password'}).data
    response = client.post(path,data={'csrf':'delete-test','password':'Delete test password','confirm':'delete'})
    assert response.status_code == 303
    assert b'has been deleted' in client.get(response.location).data
    assert other_session.get(path).status_code == 403
    with app.app_context():
        assert p.platform_query_one('select 1 from web_accounts where account_id=?',(account,)) is None
        assert p.platform_query_one('select granted from web_marketing_consent where tenant=? and customer_id=?',(business,customer_id)) is None
        after = dict(p.platform_query_one('select * from cloud_customer_minute_summary where business_account_public_id=? and customer_public_id=?',(business,customer_id)))
        assert after == before
        p.platform_execute('delete from web_marketing_consent where tenant=?',(business,))


def test_customer_information_is_public_but_deletion_requires_customer(platform, tenant):
    app, p = platform
    business = tenant[0]
    client = app.test_client()
    for topic in ('privacy','support'):
        response = client.get(f'/salon/{business}/customer/information/{topic}')
        assert response.status_code == 200
        assert response.headers['Cache-Control'] == 'no-store'
    assert client.get(f'/salon/{business}/customer/delete-account').status_code == 403
    account = uuid.uuid4().hex
    with app.app_context():
        p.platform_execute("insert into web_accounts(account_id,tenant,login,role) values(?,?,'deletion-owner','owner')",(account,business))
    try:
        with client.session_transaction() as state:
            state['salon_account'] = account
        assert client.get(f'/salon/{business}/customer/delete-account').status_code == 403
    finally:
        with app.app_context():
            p.platform_execute('delete from web_accounts where account_id=?',(account,))


def test_full_erasure_scrubs_events_rejects_resurrection_and_tracks_all_copies(platform,tenant):
    import json
    import salon_web as web
    from werkzeug.security import generate_password_hash
    app,p=platform
    business,_,device,headers=tenant
    client=app.test_client()
    event=sale(device,'privacy-sale')
    event['events'][0]['payload'].update(customer_first_name='PrivateCanary',customer_last_name='Erase',customer_email='privatecanary@example.test',notes='PrivateCanary private notes',extension={'address':'PrivateCanary'})
    assert client.post('/v1/sync/events/push',json=event,headers=headers).status_code==200
    cid=p.make_cloud_customer_public_id(business,123)
    account=uuid.uuid4().hex;hashed=generate_password_hash('Full deletion password')
    with app.app_context():
        p.platform_execute("update cloud_customers set email='privatecanary@example.test',birthday='1980-01-01',postal_address='PrivateCanary address' where customer_public_id=?",(cid,))
        p.platform_execute("insert into web_accounts(account_id,tenant,login,role,customer_id,password_hash) values(?,?,'privatecanary@example.test','customer',?,?)",(account,business,cid,hashed))
    for browser in (client,):
        with browser.session_transaction() as state:state.update(salon_account=account,salon_proof=web.digest(hashed),salon_csrf='privacy-test')
    response=client.post(f'/salon/{business}/customer/delete-account',data={'csrf':'privacy-test','password':'Full deletion password','confirm':'delete','scope':'full'})
    assert response.status_code==303
    status_path=response.location
    assert b'Deletion request received' in client.get(status_path).data
    assert app.test_client().get(status_path.replace(business,'another-salon')).status_code==404
    with app.app_context():
        customer=p.platform_query_one('select * from cloud_customers where customer_public_id=?',(cid,))
        assert (customer['first_name'],customer['last_name'],customer['status'])==('Deleted','customer','archived')
        assert all(not customer[k] for k in ('email','phone','birthday','postal_address','notes','account_number'))
        assert p.platform_query_one('select minutes_available from cloud_customer_minute_summary where customer_public_id=?',(cid,))['minutes_available']==30
        assert not p.platform_query_one('select 1 from web_accounts where account_id=?',(account,))
        assert 'PrivateCanary' not in json.dumps(p.platform_query_all('select payload_json from cloud_sync_events where business_account_public_id=?',(business,)))
    # Even an authenticated old till cannot re-send names or reactivate a profile.
    assert client.post('/v1/customers/profiles',json={'event_id':'profile_'+uuid.uuid4().hex,'customer_number':'123','customer_public_id':cid,'changes':{'status':'active'}},headers=headers).status_code==409
    assert client.post('/v1/sync/events/push',json=event,headers=headers).status_code==200
    event['events'][0]['local_event_id']='privacy-late-sale'
    assert client.post('/v1/sync/events/push',json=event,headers=headers).status_code==200
    with app.app_context():
        assert 'PrivateCanary' not in json.dumps(p.platform_query_all('select payload_json from cloud_sync_events where business_account_public_id=?',(business,)))
        assert p.platform_query_one('select first_name from cloud_customers where customer_public_id=?',(cid,))['first_name']=='Deleted'
    jobs=client.get('/v1/privacy/erasures',headers=headers).json['erasures'];assert len(jobs)==1
    job=jobs[0]
    admin=owner_client(app)
    path=f'/salon/{business}/privacy-requests'
    assert admin.get(path).status_code==200
    with admin.session_transaction() as state:csrf=state['salon_csrf']
    assert admin.post(path,data={'csrf':csrf,'request_id':job['request_id'],'external_reviewed':'yes'}).status_code==303
    assert b'Deletion request received' in client.get(status_path).data
    assert client.post('/platform/privacy/journal-ack',data={'request_ids':'[]'}).status_code in (302,403)
    token=admin.get('/platform/privacy/journal-ack').json['csrf']
    assert admin.post('/platform/privacy/journal-ack',data={'csrf':token,'request_ids':json.dumps([job['request_id']])}).status_code==200
    assert b'Deletion request received' in client.get(status_path).data
    ack={'request_id':job['request_id'],'customer_id':cid,'version':job['cloud_erased_at']}
    assert client.post('/v1/privacy/erasures',headers=headers,json={**ack,'version':'old'}).status_code==400
    assert client.post('/v1/privacy/erasures',headers=headers,json=ack).status_code==200
    assert b'Live-system deletion completed' in client.get(status_path).data
    assert app.test_client().get('/platform/privacy/erasure-journal.json').status_code in (302,403)


def test_restore_old_backup_reapplies_current_erasure_journal(platform,tenant):
    import psycopg
    from psycopg import sql
    import customer_privacy
    from restore_database_backup import restore
    from werkzeug.security import generate_password_hash
    app,p=platform
    business,_,device,headers=tenant
    assert app.test_client().post('/v1/sync/events/push',json=sale(device,'restore-erasure'),headers=headers).status_code==200
    cid=p.make_cloud_customer_public_id(business,123);account=uuid.uuid4().hex
    with app.app_context():
        p.platform_execute("insert into web_accounts(account_id,tenant,login,role,customer_id,password_hash) values(?,?,'restore-private@example.test','customer',?,?)",(account,business,cid,generate_password_hash('Restore password')))
    snapshot=owner_client(app).get('/platform/backups/database.json').json
    with app.app_context():
        db=p.get_platform_db();row=p.platform_query_one('select * from web_accounts where account_id=?',(account,))
        customer_privacy.start(db,business,row);db.commit()
        journal=customer_privacy.journal(db)
    url=os.environ['SALONMAX_DATABASE_URL'];name='salonmax_erasure_restore_'+uuid.uuid4().hex[:12]
    target=urlparse(url)._replace(path='/'+name).geturl()
    with psycopg.connect(url,autocommit=True) as admin:admin.execute(sql.SQL('create database {}').format(sql.Identifier(name)))
    try:
        restore(snapshot,target,journal)
        with psycopg.connect(target) as db:
            assert db.execute('select first_name,email,status from cloud_customers where customer_public_id=%s',(cid,)).fetchone()==('Deleted','','archived')
            assert db.execute('select minutes_available from cloud_customer_minute_summary where customer_public_id=%s',(cid,)).fetchone()==(30,)
            assert db.execute('select 1 from web_accounts where account_id=%s',(account,)).fetchone() is None
    finally:
        with psycopg.connect(url,autocommit=True) as admin:admin.execute(sql.SQL('drop database {}').format(sql.Identifier(name)))


def test_global_privacy_and_owner_contact_settings(platform,tenant):
    app,p=platform;business=tenant[0]
    client=app.test_client()
    for path in ('/salon/privacy','/salon/support','/salon/'):
        response=client.get(path)
        assert response.status_code==200
        assert b'/salon/privacy' in response.data
    path=f'/salon/{business}/privacy-settings'
    assert b'Salon owner sign-in required' in client.get(path).data
    assert client.post(path,data={'reviewed':'yes'}).status_code==403
    admin=owner_client(app);assert admin.get(path).status_code==200
    with admin.session_transaction() as state:csrf=state['salon_csrf']
    data={'csrf':csrf,'controller_name':'Legal Salon','controller_address':'1 Test Road',
          'controller_email':'privacy@example.test','reviewed':'yes'}
    assert admin.post(path,data={**data,'csrf':'bad'}).status_code==400
    assert admin.post(path,data=data).status_code==303
    notice=client.get(f'/salon/{business}/customer/information/privacy')
    assert b'Legal Salon' in notice.data and b'90 days' in notice.data
    assert b'privacy@example.test' in notice.data
