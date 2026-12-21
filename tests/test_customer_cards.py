import json
import re
import pytest
from test_salon_isolation import platform,tenant,other_tenant,salons


def card(platform,salon,index=0):
    app,p=platform
    with app.app_context():return p.platform_query_one('select * from customer_account_cards where tenant=? and customer_id=?',
        (salon['business'],salon['ids'][index]))


def test_personal_account_card_and_private_qr_never_show_another_customers_identity(platform,salons,monkeypatch):
    import qrcode,customer_cards
    a,b=salons;path='/salon/'+a['business']+'/customer/account-card.svg'
    page=a['customer'].get('/salon/'+a['business']+'/')
    assert page.status_code==200 and b'My account card' in page.data and b'Account 123' in page.data
    assert b'Account 456' not in page.data
    first=card(platform,a);assert first
    assert a['second'].get('/salon/'+a['business']+'/').status_code==200
    assert b['customer'].get('/salon/'+b['business']+'/').status_code==200
    assert first['code']!=card(platform,a,1)['code']!=card(platform,b)['code']
    encoded=[];original=qrcode.make
    def capture(value,**kwargs):encoded.append(value);return original(value,**kwargs)
    monkeypatch.setattr(qrcode,'make',capture)
    response=a['customer'].get(path+'?customer_id='+a['ids'][1])
    assert response.status_code==200 and response.mimetype=='image/svg+xml'
    assert response.headers['Cache-Control']=='no-store, private' and response.headers['Referrer-Policy']=='no-referrer'
    value=json.loads(encoded[-1]);assert value==json.loads(customer_cards.payload(a['business'],first['code']))
    assert set(value)=={'type','version','business','code'}
    assert a['ids'][0] not in encoded[-1] and 'PRIVATE_' not in encoded[-1] and '@' not in encoded[-1]
    assert a['owner'].get(path).status_code==403
    assert platform[0].test_client().get(path).status_code==403
    assert a['customer'].get(path.replace(a['business'],b['business'])).status_code in (403,404)
    assert card(platform,a)['code']==first['code']


def test_only_a_paired_same_business_device_can_resolve_identification_without_changing_minutes(platform,salons):
    import customer_cards
    app,p=platform;a,b=salons
    a['customer'].get('/salon/'+a['business']+'/')
    qr=customer_cards.payload(a['business'],card(platform,a)['code'])
    path='/v1/customers/account-card/resolve';client=app.test_client()
    assert client.post(path,json={'qr':qr}).status_code==403
    assert a['customer'].post(path,json={'qr':qr}).status_code==403
    assert client.post(path,json={'qr':qr},headers=b['headers']).status_code==403
    forged=json.loads(qr);forged['business']=b['business']
    assert client.post(path,json={'qr':json.dumps(forged)},headers=b['headers']).status_code==404
    response=client.post(path,json={'qr':qr},headers=a['headers'])
    assert response.status_code==200 and response.json['identification_only'] is True
    assert response.json['data']=={'customer_public_id':a['ids'][0],'account_number':'123'}
    with app.app_context():
        assert p.platform_query_one('select minutes_available from cloud_customer_minute_summary where business_account_public_id=? and customer_public_id=?',
            (a['business'],a['ids'][0]))['minutes_available']==123
        assert not p.platform_query_one('select 1 from cloud_redemptions where tenant=?',(a['business'],))


def test_native_scanner_resolves_actual_customer_card_with_paired_device(platform,salons,tmp_path,monkeypatch):
    import io,sys
    from pathlib import Path
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pi/till-source'))
    import customer_cards
    from native_till_app import customer_scan
    from native_till_app.database import TillRepository
    app,p=platform;a,b=salons
    a['customer'].get('/salon/'+a['business']+'/')
    qr=customer_cards.payload(a['business'],card(platform,a)['code'])
    repo=TillRepository.__new__(TillRepository);repo.database_path=tmp_path/'scanner.db'
    with repo.connection() as db:
        db.execute('create table customers(id integer,cloud_public_id text,is_active integer)')
        db.execute('insert into customers values(72,?,1)',(a['ids'][0],))
    headers=a['headers']
    repo.local_device_identity=lambda:{'business_account_public_id':a['business'],
        'terminal_device_public_id':headers['X-SalonMax-Device-Id']}
    repo.current_licence_lease=lambda:{'signed_token':headers['Authorization'].removeprefix('Bearer ')}
    repo.sync_settings=lambda:{'sync_api_base_url':'https://www.salonmax.co.uk/v1'}
    class Bridge:
        def open(self,request,timeout):
            response=app.test_client().post('/v1/customers/account-card/resolve',
                data=request.data,headers=dict(request.header_items()))
            assert response.status_code==200
            return io.BytesIO(response.data)
    monkeypatch.setattr(customer_scan,'build_opener',lambda *args:Bridge())
    public_id=customer_scan.resolve_card(repo,qr)
    assert public_id==a['ids'][0] and customer_scan.local_customer(repo,public_id)==72


def test_replacing_qr_revokes_previous_copy_and_keeps_account_and_balance(platform,salons):
    import customer_cards
    app,p=platform;a,b=salons;base='/salon/'+a['business']
    a['customer'].get(base+'/');old=card(platform,a)['code']
    path=base+'/customer/account-card/replace'
    assert a['customer'].get(path).status_code==405
    assert a['customer'].post(path,data={'csrf':'bad','confirm':'replace'}).status_code==400
    assert a['customer'].post(path,data={'csrf':'isolation-test'}).status_code==400
    response=a['customer'].post(path,data={'csrf':'isolation-test','confirm':'replace'})
    assert response.status_code==303
    current=card(platform,a)['code'];assert current!=old
    client=app.test_client();resolve='/v1/customers/account-card/resolve'
    assert client.post(resolve,json={'qr':customer_cards.payload(a['business'],old)},headers=a['headers']).status_code==404
    assert client.post(resolve,json={'qr':customer_cards.payload(a['business'],current)},headers=a['headers']).json['data']['account_number']=='123'
    with app.app_context():assert p.platform_query_one('select minutes_available from cloud_customer_minute_summary where customer_public_id=?',(a['ids'][0],))['minutes_available']==123


@pytest.mark.parametrize('change',['disabled','archived','deleted','unlinked'])
def test_disabled_archived_and_deleted_accounts_cannot_display_or_resolve_cards(platform,salons,change):
    import customer_cards
    app,p=platform;a,b=salons;base='/salon/'+a['business']
    a['customer'].get(base+'/');stored=card(platform,a);qr=customer_cards.payload(a['business'],stored['code'])
    with app.app_context():
        if change=='disabled':p.platform_execute('update web_accounts set disabled=1 where account_id=?',(stored['account_id'],))
        elif change=='archived':p.platform_execute("update cloud_customers set status='archived' where business_account_public_id=? and customer_public_id=?",(a['business'],a['ids'][0]))
        elif change=='deleted':p.platform_execute('delete from web_accounts where account_id=?',(stored['account_id'],))
        else:p.platform_execute("insert into web_customer_profiles(tenant,account_id,full_name,address_line,town,postcode,phone,linked_at) values(?,?,'Pending','','','','','')",(a['business'],stored['account_id']))
    assert a['customer'].get(base+'/customer/account-card.svg').status_code==403
    assert app.test_client().post('/v1/customers/account-card/resolve',json={'qr':qr},headers=a['headers']).status_code==404
    if change=='deleted':assert card(platform,a) is None


def test_malformed_qr_is_not_accepted_and_card_images_stop_after_logout(platform,salons):
    app,p=platform;a,b=salons;base='/salon/'+a['business'];a['customer'].get(base+'/')
    client=app.test_client();path='/v1/customers/account-card/resolve'
    for value in (None,{},'not-json','x'*1001,'[]',json.dumps({'type':'salonmax-account','version':True,'business':a['business'],'code':'x'*43})):
        assert client.post(path,json={'qr':value},headers=a['headers']).status_code==400
    assert a['customer'].post(base+'/logout',data={'csrf':'isolation-test'}).status_code==303
    assert a['customer'].get(base+'/customer/account-card.svg').status_code==403


def test_full_customer_erasure_removes_card_but_preserves_anonymous_minutes(platform,salons):
    import customer_cards,customer_privacy
    app,p=platform;a,b=salons;base='/salon/'+a['business'];a['customer'].get(base+'/')
    stored=card(platform,a);qr=customer_cards.payload(a['business'],stored['code'])
    with app.app_context():
        db=p.get_platform_db()
        account=db.execute('select * from web_accounts where account_id=?',(stored['account_id'],)).fetchone()
        customer_privacy.start(db,a['business'],account);db.commit()
        assert not db.execute('select 1 from customer_account_cards where tenant=? and customer_id=?',(a['business'],a['ids'][0])).fetchone()
        assert db.execute('select minutes_available from cloud_customer_minute_summary where customer_public_id=?',(a['ids'][0],)).fetchone()['minutes_available']==123
    assert app.test_client().post('/v1/customers/account-card/resolve',json={'qr':qr},headers=a['headers']).status_code==404


def test_existing_card_follows_current_account_number_without_encoding_balance(platform,salons):
    import customer_cards
    app,p=platform;a,b=salons;base='/salon/'+a['business'];a['customer'].get(base+'/')
    previous=card(platform,a);qr=customer_cards.payload(a['business'],previous['code'])
    with app.app_context():p.platform_execute('update cloud_customers set account_number=? where business_account_public_id=? and customer_public_id=?',('2001',a['business'],a['ids'][0]))
    page=a['customer'].get(base+'/')
    assert b'Account 2001' in page.data
    assert card(platform,a)['code']==previous['code']
    response=app.test_client().post('/v1/customers/account-card/resolve',json={'qr':qr},headers=a['headers'])
    assert response.json['data']['account_number']=='2001' and 'minutes' not in response.json['data']
