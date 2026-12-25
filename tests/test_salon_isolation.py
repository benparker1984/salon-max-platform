"""Cross-business/customer authorization checks against disposable PostgreSQL.

Intentionally reuse login names, account numbers and offer IDs in both salons.
"""
import uuid
import pytest
from test_provider_recovery import platform, tenant, sale


@pytest.fixture
def other_tenant(platform):
    yield from tenant.__wrapped__(platform)


@pytest.fixture
def salons(platform, tenant, other_tenant):
    import backoffice, salon_web as web
    app, p = platform
    records = []
    for index, business_fixture in enumerate((tenant, other_tenant)):
        business, _, device, headers = business_fixture
        for local in (123, 456):
            event = sale(device, f'isolation-{local}', local)
            event['events'][0]['payload'].update(customer_number=str(local), account_number=str(local),
                customer_first_name=f'PRIVATE_{index}_{local}', minutes_included=local + index)
            assert app.test_client().post('/v1/sync/events/push', json=event, headers=headers).status_code == 200
        with app.app_context():
            ids = [p.platform_query_one('select customer_public_id from cloud_customers where business_account_public_id=? and customer_number=?', (business, str(local)))['customer_public_id'] for local in (123, 456)]
            identities = []
            for role, cid, login in [('owner', None, 'same-owner'), ('customer', ids[0], 'same-customer'),
                                      ('customer', ids[1], 'second-customer')]:
                identity = uuid.uuid4().hex
                p.platform_execute('insert into web_accounts(account_id,tenant,login,role,customer_id) values(?,?,?,?,?)',
                    (identity, business, login, role, cid))
                identities.append(identity)
            slug = backoffice.setup(business, f'Isolation salon {index}')
            p.platform_execute('insert into web_offers(tenant,offer_id,title,minutes,amount) values(?,?,?,?,?)',
                (business, 'same-course', f'PRIVATE_COURSE_{index}', 30, 3000))
            p.platform_execute('insert into web_offers(tenant,offer_id,title,minutes,amount) values(?,?,?,?,?)',
                (business, f'only-{index}', f'PRIVATE_EXCLUSIVE_{index}', 45, 4500))
        clients = []
        for position, identity in enumerate(identities):
            client = app.test_client()
            with client.session_transaction() as state:
                state['salon_csrf'] = 'isolation-test'
                if position == 0: state['salon_team_sessions'] = {business: [identity, '']}
                else: state['salon_account'] = identity; state['salon_proof'] = ''
            clients.append(client)
        records.append(dict(business=business, headers=headers, ids=ids, owner=clients[0],
                            customer=clients[1], second=clients[2], slug=slug))
    yield records
    with app.app_context():
        for record in records:
            for table in ('web_orders', 'web_offers', 'web_accounts', 'web_backoffices'):
                p.platform_execute('delete from '+table+' where tenant=?', (record['business'],))


def test_customer_portal_never_returns_another_customer_or_business(platform, salons):
    a, b = salons
    for current, other, index in ((a,b,0), (b,a,1)):
        client = current['customer']; base = '/salon/'+current['business']
        for path in ('/', '/customer/history', '/customer/top-up'):
            response = client.get(base+path+'?customer_id='+current['ids'][1])
            assert response.status_code == 200
            assert f'PRIVATE_{index}_456'.encode() not in response.data
            assert f'PRIVATE_{1-index}_'.encode() not in response.data
            assert b'no-store' in response.headers['Cache-Control'].encode()
        assert f'PRIVATE_{index}_123'.encode() in client.get(base+'/').data
        for path in ('/', '/customer', '/customer/history', '/customer/top-up', '/preferences',
                     '/customer/delete-account', '/customer/information/privacy', '/customer-entry'):
            response = client.get('/salon/'+other['business']+path)
            assert response.status_code in (403,404)
            assert f'PRIVATE_{1-index}_'.encode() not in response.data
        for path in ('/customers', '/staff', '/reports', '/course-orders', '/support', '/business-settings'):
            assert client.get('/'+other['slug']+'/cloud'+path).status_code in (302,303,403)


def test_forged_customer_and_offer_ids_cannot_move_minutes_or_purchases(platform, salons):
    app,p = platform; a,b = salons; client = a['customer']; base = '/salon/'+a['business']
    data = {'csrf':'isolation-test', 'offer_id':'only-1', 'customer_id':b['ids'][0], 'tenant':b['business']}
    assert client.post(base+'/buy', data=data).status_code == 404
    assert client.post('/salon/'+b['business']+'/buy', data={**data,'offer_id':'same-course'}).status_code in (403,404)
    assert client.post(base+'/buy', data={**data,'offer_id':'same-course'}).status_code == 303
    with app.app_context():
        orders = p.platform_query_all('select tenant,customer_id,minutes from web_orders where tenant in (?,?)',
                                     (a['business'],b['business']))
        assert [(r['tenant'],r['customer_id'],r['minutes']) for r in orders] == [(a['business'],a['ids'][0],30)]
        for current,index in ((a,0),(b,1)):
            amounts = p.platform_query_all('select customer_public_id,minutes_available from cloud_customer_minute_summary where business_account_public_id=?', (current['business'],))
            assert {r['customer_public_id']:r['minutes_available'] for r in amounts} == {
                current['ids'][0]:123+index,current['ids'][1]:456+index}
    # A supplied customer ID is ignored; the authenticated customer's profile is the only target.
    with app.app_context():
        version=p.platform_query_one('select profile_synced_at from cloud_customers where business_account_public_id=? and customer_public_id=?',
            (a['business'],a['ids'][0]))['profile_synced_at'] or ''
    assert client.post(base+'/customer/details',data={'csrf':'isolation-test','customer_id':b['ids'][0],
        'profile_version':version,'phone':'07700900123'}).status_code == 303
    with app.app_context():
        assert p.platform_query_one('select first_name from cloud_customers where business_account_public_id=? and customer_public_id=?',
            (a['business'],a['ids'][0]))['first_name'] == 'PRIVATE_0_123'
        assert p.platform_query_one('select phone from cloud_customers where business_account_public_id=? and customer_public_id=?',
            (a['business'],a['ids'][0]))['phone'] == '07700900123'
        assert p.platform_query_one('select first_name from cloud_customers where business_account_public_id=? and customer_public_id=?',
            (b['business'],b['ids'][0]))['first_name'] == 'PRIVATE_1_123'


@pytest.mark.parametrize('field', ['first_name', 'last_name', 'email', 'login', 'full_name', 'login_email', 'birthday'])
def test_customer_identity_is_read_only_even_for_forged_requests(platform, salons, field):
    app, p = platform
    current = salons[0]
    client = current['customer']
    base = '/salon/' + current['business']
    def snapshot():
        return dict(p.platform_query_one('select first_name,last_name,email,birthday,phone,profile_synced_at from cloud_customers where business_account_public_id=? and customer_public_id=?',
                    (current['business'], current['ids'][0])))
    with app.app_context():
        before = snapshot()
        login = dict(p.platform_query_one("select login,password_hash,customer_id from web_accounts where tenant=? and role='customer' and customer_id=?",
                     (current['business'], current['ids'][0])))
    response = client.post(base + '/customer/details', data={'csrf':'isolation-test',
        'profile_version':before['profile_synced_at'] or '', field:'replacement@example.test', 'phone':'07700900999'})
    assert response.status_code == 303
    page = client.get(response.location).text
    assert 'cannot be changed in the app' in page
    assert 'Courses are personal and cannot be shared.' in page
    assert 'name="first_name"' not in page and 'name="last_name"' not in page and 'name="email"' not in page
    assert 'name="birthday"' not in page
    with app.app_context():
        assert snapshot() == before
        assert dict(p.platform_query_one("select login,password_hash,customer_id from web_accounts where tenant=? and role='customer' and customer_id=?",
                    (current['business'], current['ids'][0]))) == login


def test_owners_devices_and_minute_reservations_cannot_cross_businesses(platform, salons):
    app,p=platform; a,b=salons
    for path in ('customers','staff','reports','transactions','course-orders','awaiting-payments','support','business-settings'):
        response=a['owner'].get('/'+b['slug']+'/cloud/'+path)
        assert response.status_code in (302,303,403)
        assert b'PRIVATE_1_' not in response.data
    assert a['owner'].get('/salon/'+b['business']+'/customer-qr').status_code==403
    assert a['owner'].get('/salon/'+b['business']+'/customer-qr.svg').status_code==403
    spoofed={**a['headers'],'X-SalonMax-Business-Id':b['business']}
    client=app.test_client()
    for path in ('/v1/customers/directory','/v1/sync/customer-state','/v1/course-orders','/v1/shared-settings'):
        assert client.get(path,headers=spoofed).status_code in (403,404)
    response=client.get('/v1/sync/customer-state',headers=a['headers'])
    assert response.status_code==200 and b'PRIVATE_1_' not in response.data
    body={'operation_id':uuid.uuid4().hex,'customer_public_id':b['ids'][0],'minutes':10}
    assert client.post('/v1/sync/reserve-minutes',json=body,headers=a['headers']).status_code in (403,404,409)


def test_each_owner_gets_only_their_business_qr_and_no_customer_directory(platform, salons, monkeypatch):
    import salon_web
    app,p=platform; a,b=salons
    for current,other in ((a,b),(b,a)):
        page=current['owner'].get('/salon/'+current['business']+'/customer-qr')
        assert page.status_code==200
        link='https://www.salonmax.co.uk/salon/'+current['business']+'/customer-entry'
        assert link.encode() in page.data and other['business'].encode() not in page.data
        # Capture the actual QR encoder input as well as verifying the rendered SVG.
        import qrcode
        original=qrcode.make; encoded=[]
        def capture(value,**kwargs):
            encoded.append(value);return original(value,**kwargs)
        with monkeypatch.context() as scoped:
            scoped.setattr(qrcode,'make',capture)
            image=current['owner'].get('/salon/'+current['business']+'/customer-qr.svg?download=1',headers={'X-Forwarded-Host':'untrusted.example'})
        assert image.status_code==200 and image.mimetype=='image/svg+xml'
        assert encoded==[link] and b'<svg' in image.data
        assert 'attachment' in image.headers['Content-Disposition']
        anonymous=app.test_client()
        entry=anonymous.get('/salon/'+current['business']+'/customer-entry')
        assert entry.status_code==303 and entry.location=='/salon/'+current['business']+'/customer'
        assert anonymous.get('/salon/'+current['business']+'/customer-qr.svg').status_code==403
    chooser=app.test_client().get('/salon/')
    assert a['business'].encode() not in chooser.data and b['business'].encode() not in chooser.data
    association=app.test_client().get('/.well-known/apple-app-site-association')
    assert association.status_code==200
    assert association.json['applinks']['details'][0]['components']==[{'/':'/salon/*/customer-entry'}, {'/':'/salon/*/customer/link-account/*'}]


def test_course_order_history_is_private_to_each_customer(platform, salons):
    app,p=platform; a,b=salons
    with app.app_context():
        for current in (a,b):
            for cid,minutes in zip(current['ids'],(321,98765)):
                p.platform_execute("insert into web_orders(order_id,tenant,customer_id,stripe_account,offer_id,minutes,amount) values(?,?,?,'','same-course',?,3000)",
                    (uuid.uuid4().hex,current['business'],cid,minutes))
    for current in (a,b):
        first=current['customer'].get('/salon/'+current['business']+'/customer/top-up?customer_id='+current['ids'][1])
        second=current['second'].get('/salon/'+current['business']+'/customer/top-up?customer_id='+current['ids'][0])
        assert first.status_code==second.status_code==200
        assert b'321 minutes' in first.data and b'98765 minutes' not in first.data
        assert b'98765 minutes' in second.data and b'321 minutes' not in second.data


def test_legacy_identity_collision_is_rejected_before_any_financial_or_profile_write(platform, salons, monkeypatch):
    app,p=platform; a,b=salons
    # Older IDs normalized punctuation. Even a legacy generated-ID collision must
    # fail closed, rather than reuse a customer's globally indexed summary row.
    with app.app_context():
        db=p.get_platform_db()
        before=dict(p.platform_query_one('select * from cloud_customers where customer_public_id=?',(a['ids'][0],)))
        for helper in (p.ensure_cloud_customer_minute_summary,p.ensure_cloud_customer_balance_summary):
            with pytest.raises(ValueError,match='another business'):
                helper(db,b['business'],a['ids'][0])
        db.rollback()
    monkeypatch.setattr(p,'make_cloud_customer_public_id',lambda *args:a['ids'][0])
    event=sale(b['headers']['X-SalonMax-Device-Id'],'legacy-collision',999)
    event['events'][0]['payload'].update(customer_number='999',customer_first_name='MustNotOverwrite')
    response=app.test_client().post('/v1/sync/events/push',json=event,headers=b['headers'])
    assert response.status_code==400
    with app.app_context():
        assert dict(p.platform_query_one('select * from cloud_customers where customer_public_id=?',(a['ids'][0],)))==before
        assert p.platform_query_one('select minutes_available from cloud_customer_minute_summary where customer_public_id=?',(a['ids'][0],))['minutes_available']==123
        assert not p.platform_query_one("select 1 from cloud_sync_events where business_account_public_id=? and local_event_id='legacy-collision'",(b['business'],))
