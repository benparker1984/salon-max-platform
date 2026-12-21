import json
import hashlib
import hmac
import time
import re
import uuid
from types import SimpleNamespace
from urllib.parse import parse_qs,urlsplit

import pytest
from test_salon_isolation import platform,tenant,other_tenant,salons


@pytest.fixture
def setup(platform,salons,monkeypatch):
    import stripe_connect as connect
    app,p=platform;a,b=salons
    monkeypatch.setenv('SALONMAX_STRIPE_MODE','test')
    monkeypatch.setenv('SALONMAX_STRIPE_PLATFORM_ACCOUNT_ID','acct_platform')
    monkeypatch.setenv('SALONMAX_STRIPE_SECRET_KEY','rk_test_fixture')
    monkeypatch.setenv('SALONMAX_STRIPE_CONNECT_CLIENT_ID','ca_fixture')
    result={'stripe_user_id':'acct_merchant'+uuid.uuid4().hex,'scope':'read_write','livemode':False,'access_token':'NEVER_STORE_THIS'}
    calls=[]
    def token(params):calls.append(('token',params));return dict(result)
    def retrieve(account,params=None):
        calls.append(('retrieve',account))
        return {'id':account,'display_name':'My salon','configuration':{'merchant':{'capabilities':{'card_payments':{'status':'active'}}}}}
    client=SimpleNamespace(v1=SimpleNamespace(accounts=SimpleNamespace(retrieve=lambda id:{'id':id})),
        v2=SimpleNamespace(core=SimpleNamespace(accounts=SimpleNamespace(retrieve=retrieve))),
        oauth=SimpleNamespace(token=token,deauthorize=lambda params:calls.append(('deauthorize',params))))
    monkeypatch.setattr(connect,'sdk',lambda config=None:client)
    yield app,p,a,b,connect,result,calls,client
    with app.app_context():
        for current in (a,b):
            for table in ('stripe_business_connections','stripe_connect_attempts','stripe_owner_links','stripe_owner_grants','stripe_checkout_activation_audit'):
                p.platform_execute('delete from '+table+' where tenant=?',(current['business'],))


def begin(setup,who=None):
    app,p,a,b,connect,*_=setup;salon=who or a
    response=salon['owner'].post('/salon/'+salon['business']+'/payments/connect',data={'csrf':'isolation-test'})
    assert response.status_code==303,response.get_data(as_text=True)
    assert response.location.startswith('https://connect.stripe.com/oauth/authorize?')
    values=parse_qs(urlsplit(response.location).query)
    assert values['client_id']==['ca_fixture'] and values['scope']==['read_write']
    assert values['redirect_uri']==['https://www.salonmax.co.uk/salon/stripe-connect/callback']
    return values['state'][0]


def finish(setup,state,who=None):
    salon=who or setup[2]
    return salon['owner'].get('/salon/stripe-connect/callback?'+ 'state='+state+'&code=fixture-code')


def test_owner_connect_is_tenant_scoped_and_never_stores_oauth_credentials(setup):
    app,p,a,b,connect,result,calls,_=setup
    state=begin(setup)
    assert finish(setup,state).status_code==303
    with app.app_context():
        row=connect.connection(a['business']);assert row['account_id']==result['stripe_user_id'] and row['enabled']==0
        assert connect.connection(b['business']) is None
        assert 'NEVER_STORE_THIS' not in str(dict(row)) and 'fixture-code' not in str(dict(row))
        assert connect.checkout_account(a['business']) is None
    assert finish(setup,state).status_code==400
    assert len([x for x in calls if x[0]=='token'])==1


def test_state_is_bound_to_business_browser_owner_and_platform(setup,monkeypatch):
    app,p,a,b,connect,*_=setup;state=begin(setup)
    assert finish(setup,state,who=b).status_code==403
    stranger=app.test_client()
    assert stranger.get('/salon/stripe-connect/callback?state='+state+'&code=anything').status_code==403
    monkeypatch.setenv('SALONMAX_STRIPE_PLATFORM_ACCOUNT_ID','acct_otherPlatform')
    assert finish(setup,state).status_code==403
    assert a['customer'].post('/salon/'+a['business']+'/payments/connect',data={'csrf':'isolation-test'}).status_code==403


def test_csrf_expired_cancelled_and_malformed_links_do_not_connect(setup):
    app,p,a,b,connect,result,*_=setup
    assert a['owner'].post('/salon/'+a['business']+'/payments/connect',data={'csrf':'wrong'}).status_code==400
    state=begin(setup)
    with app.app_context():p.platform_execute("update stripe_connect_attempts set expires_at='2000' where state_hash=?",(connect.digest(state),))
    assert finish(setup,state).status_code==400
    state=begin(setup)
    assert a['owner'].get('/salon/stripe-connect/callback?state='+state+'&error=access_denied').status_code==303
    assert finish(setup,state).status_code==400
    with app.app_context():assert connect.connection(a['business']) is None


def test_one_merchant_cannot_be_claimed_by_two_businesses(setup):
    app,p,a,b,connect,result,*_=setup
    assert finish(setup,begin(setup)).status_code==303
    assert finish(setup,begin(setup,who=b),who=b).status_code==303
    with app.app_context():
        assert connect.connection(a['business'])['account_id']==result['stripe_user_id']
        assert connect.connection(b['business']) is None


def test_ultra_violet_merchant_is_reserved_and_cannot_be_platform(setup,monkeypatch):
    app,p,a,b,connect,result,*_=setup
    result['stripe_user_id']=connect.ULTRA_VIOLET_MERCHANT
    assert finish(setup,begin(setup)).status_code==303
    with app.app_context():assert connect.connection(a['business']) is None
    monkeypatch.setenv('SALONMAX_STRIPE_PLATFORM_ACCOUNT_ID',connect.ULTRA_VIOLET_MERCHANT)
    with app.app_context():assert connect.configuration() is None
    assert a['owner'].post('/salon/'+a['business']+'/payments/connect',data={'csrf':'isolation-test'}).status_code==503


@pytest.mark.parametrize('changes',[{'stripe_user_id':'acct_platform'},{'livemode':True},{'scope':'read_only'}])
def test_platform_account_wrong_mode_or_scope_never_connects(setup,changes):
    app,p,a,b,connect,result,*_=setup;result.update(changes)
    assert finish(setup,begin(setup)).status_code==303
    with app.app_context():assert connect.connection(a['business']) is None


def test_capability_readiness_and_disconnect_disable_new_checkout(setup):
    app,p,a,b,connect,result,calls,client=setup
    assert finish(setup,begin(setup)).status_code==303
    with app.app_context():
        p.platform_execute('update stripe_business_connections set enabled=1 where tenant=?',(a['business'],))
        assert connect.checkout_account(a['business'])==result['stripe_user_id']
    client.v2.core.accounts.retrieve=lambda account,params:{'id':account,'display_name':'My salon','configuration':{'merchant':{'capabilities':{'card_payments':{'status':'pending'}}}}}
    assert a['owner'].post('/salon/'+a['business']+'/payments/refresh',data={'csrf':'isolation-test'}).status_code==303
    with app.app_context():assert connect.checkout_account(a['business']) is None
    assert a['owner'].post('/salon/'+a['business']+'/payments/disconnect',data={'csrf':'isolation-test','confirm':'disconnect'}).status_code==303
    with app.app_context():assert connect.connection(a['business'])['status']=='disconnected'
    assert any(x[0]=='deauthorize' for x in calls)


def owner_records(p,a):
    for key,role,pin in [('owner','owner','1234'),('manager','manager','4321'),('staff','staff','9876')]:
        p.platform_execute('insert into shared_records(tenant,kind,record_key,payload) values(?,?,?,?)',
            (a['business'],'staff_users',key,json.dumps({'name':key,'role':role,'pin_code':pin,'is_active':1})))


def test_pi_link_requires_owner_not_manager_and_is_single_use_scoped_and_revocable(setup):
    app,p,a,b,connect,*_=setup;device=app.test_client()
    with app.app_context():owner_records(p,a)
    path='/v1/stripe-connect/owner-link'
    for pin in ('4321','9876','0000'):
        assert device.post(path,json={'pin_code':pin},headers=a['headers']).status_code==403
    response=device.post(path,json={'pin_code':'1234'},headers=a['headers'])
    assert response.status_code==200 and response.json['tenant']==a['business']
    link=urlsplit(response.json['url']);url=link.path+'?'+link.query
    browser=app.test_client()
    assert browser.get(url).status_code==303
    assert browser.get('/salon/'+a['business']+'/payments').status_code==200
    assert browser.get('/salon/'+b['business']+'/payments').status_code==403
    assert browser.get(url).status_code==403
    with app.app_context():p.platform_execute("update shared_records set payload=? where tenant=? and record_key='owner'",
        (json.dumps({'role':'manager','pin_code':'1234','is_active':1}),a['business']))
    assert browser.get('/salon/'+a['business']+'/payments').status_code==403
    assert '1234' not in browser.get('/salon/'+a['business']+'/payments').get_data(as_text=True)


def test_cloud_payments_preserves_layout_without_pi_and_is_owner_only(setup):
    app,p,a,b,connect,*_=setup
    page=a['owner'].get('/'+a['slug']+'/cloud/payments')
    assert page.status_code==200
    assert b'Connect Stripe' in page.data and b'Salon Max Back Office' in page.data
    assert ('/'+a['slug']+'/cloud/customers').encode() in page.data
    assert a['customer'].get('/'+a['slug']+'/cloud/payments').status_code in (303,403)
    assert a['owner'].get('/'+b['slug']+'/cloud/payments').status_code in (303,403)


def test_done_revokes_temporary_pi_owner_access(setup):
    app,p,a,b,connect,*_=setup
    with app.app_context():owner_records(p,a)
    device=app.test_client()
    link=device.post('/v1/stripe-connect/owner-link',json={'pin_code':'1234'},headers=a['headers']).json['url']
    browser=app.test_client();part=urlsplit(link);browser.get(part.path+'?'+part.query)
    browser.get('/salon/'+a['business']+'/payments')
    with browser.session_transaction() as state:csrf=state['salon_csrf']
    assert browser.post('/salon/'+a['business']+'/payments/end-access',data={'csrf':csrf}).status_code==200
    assert browser.get('/salon/'+a['business']+'/payments').status_code==403
    with app.app_context():assert not p.platform_query_one('select 1 from stripe_owner_grants where tenant=?',(a['business'],))


def test_deauthorisation_disables_only_matching_merchant_and_old_updates_cannot_restore_it(setup,monkeypatch):
    app,p,a,b,connect,result,*_=setup
    finish(setup,begin(setup))
    monkeypatch.setenv('SALONMAX_STRIPE_CONNECT_WEBHOOK_SECRET','connect-secret')
    payload={'type':'account.application.deauthorized','livemode':False,'account':result['stripe_user_id'],'data':{'object':{'id':'ca_fixture'}}}
    def notify(body,signed=True):
        raw=json.dumps(body).encode();stamp=str(int(time.time()))
        signature=hmac.new(b'connect-secret',stamp.encode()+b'.'+raw,hashlib.sha256).hexdigest()
        return app.test_client().post('/salon/stripe-connect/webhook',data=raw,
            headers={'Stripe-Signature':f't={stamp},v1={signature}'} if signed else {})
    assert notify(payload,signed=False).status_code==400
    assert notify(payload).status_code==204
    payload['type']='account.updated'
    assert notify(payload).status_code==204
    with app.app_context():
        assert connect.connection(a['business'])['status']=='revoked'
        assert connect.connection(b['business']) is None
        assert connect.checkout_account(a['business']) is None


def test_checkout_activation_requires_owner_release_gate_readiness_and_confirmation(setup,monkeypatch):
    app,p,a,b,connect,result,calls,client=setup
    finish(setup,begin(setup))
    path='/salon/'+a['business']+'/payments/checkout'
    form={'csrf':'isolation-test','action':'enable','confirm':'enable'}
    assert a['customer'].post(path,data=form).status_code==403
    assert b['owner'].post(path,data=form).status_code==403
    assert a['owner'].post(path,data=form).status_code==409
    monkeypatch.setenv('SALONMAX_STRIPE_TEST_TENANTS',json.dumps([a['business']]))
    monkeypatch.setenv('SALONMAX_STRIPE_WEBHOOK_SECRET','fixture-payment')
    monkeypatch.setenv('SALONMAX_STRIPE_CONNECT_WEBHOOK_SECRET','fixture-connect')
    assert a['owner'].post(path,data={**form,'csrf':'wrong'}).status_code==400
    assert a['owner'].post(path,data={**form,'confirm':''}).status_code==400
    assert a['owner'].post(path,data=form).status_code==303
    with app.app_context():
        assert connect.checkout_account(a['business'])==result['stripe_user_id']
        assert connect.connection(b['business']) is None
        assert p.platform_query_one('select enabled from stripe_checkout_activation_audit where tenant=?',(a['business'],))['enabled']==1
    assert a['owner'].post(path,data={**form,'action':'disable'}).status_code==303
    with app.app_context():assert connect.checkout_account(a['business']) is None
    assert a['owner'].post('/salon/'+a['business']+'/payments/disconnect',data={'csrf':'isolation-test','confirm':'disconnect'}).status_code==303
    assert a['owner'].post(path,data=form).status_code==409
