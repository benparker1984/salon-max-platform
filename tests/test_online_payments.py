import hashlib
import hmac
import io
import json
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.error import URLError
from urllib.parse import parse_qs

import pytest
from test_salon_isolation import platform,tenant,other_tenant,salons


@pytest.fixture
def payments(platform,salons,monkeypatch):
    import checkout,stripe_connect
    app,p=platform;a,b=salons
    monkeypatch.setenv('SALONMAX_STRIPE_SECRET_KEY','sk_test_fixture')
    monkeypatch.setenv('SALONMAX_STRIPE_WEBHOOK_SECRET','whsec_fixture')
    monkeypatch.setenv('SALONMAX_STRIPE_ACCOUNTS',json.dumps({a['business']:'acct_salonA',b['business']:'acct_salonB'}))
    monkeypatch.setenv('SALONMAX_STRIPE_TEST_TENANTS',json.dumps([a['business'],b['business']]))
    monkeypatch.setenv('SALONMAX_STRIPE_MODE','test')
    monkeypatch.setenv('SALONMAX_STRIPE_PLATFORM_ACCOUNT_ID','acct_paymentPlatform')
    monkeypatch.setenv('SALONMAX_STRIPE_CONNECT_CLIENT_ID','ca_paymentFixture')
    with app.app_context():
        for current,account in ((a,'acct_salonA'+a['business'].removeprefix('biz_check_')),(b,'acct_salonB'+b['business'].removeprefix('biz_check_'))):
            p.platform_execute('''insert into stripe_business_connections
                values (?,?,?,?,?,'ready',1,'fixture',?)''',
                (current['business'],'test',account,'acct_paymentPlatform','Test salon',p.now_utc_text()))
    calls=[]
    def transport(request,timeout):
        assert request.full_url=='https://api.stripe.com/v1/checkout/sessions'
        values=parse_qs(request.data.decode());calls.append((request,values))
        order=values['metadata[order_id]'][0]
        return io.BytesIO(json.dumps({'id':'cs_test_'+order,'url':'https://checkout.stripe.com/c/pay/'+order}).encode())
    monkeypatch.setattr(checkout,'urlopen',transport)
    yield app,p,a,b,calls,transport
    with app.app_context():
        for current in (a,b):p.platform_execute('delete from stripe_business_connections where tenant=?',(current['business'],))


def start(payments,key='a'*48):
    app,p,a,b,calls,transport=payments
    response=a['customer'].post('/salon/'+a['business']+'/buy',data={
        'csrf':'isolation-test','offer_id':'same-course','purchase_key':key,'amount':'1','minutes':'9999'})
    assert response.status_code==303
    with app.app_context():
        order=p.platform_query_one('''select o.*,s.session_id from web_orders o
            join web_payment_sessions s on s.order_id=o.order_id where o.tenant=? and s.attempt_key=?''',(a['business'],key))
    return response,dict(order)


def event(order,**changes):
    body={'id':order['session_id'],'mode':'payment','payment_status':'paid','currency':'gbp',
          'amount_total':order['amount'],'payment_intent':'pi_fixture', 'metadata':{'order_id':order['order_id']}}
    body.update(changes)
    return {'id':'evt_fixture','type':'checkout.session.completed','account':order['stripe_account'],
            'livemode':False,'data':{'object':body}}


def send(app,value,*,signed=True):
    raw=json.dumps(value).encode();timestamp=str(int(time.time()))
    signature=hmac.new(b'whsec_fixture',timestamp.encode()+b'.'+raw,hashlib.sha256).hexdigest()
    return app.test_client().post('/salon/payments/webhook',data=raw,content_type='application/json',
        headers={'Stripe-Signature':f't={timestamp},v1={signature}'} if signed else {})


def minutes(app,p,a):
    with app.app_context():return p.platform_query_one('''select minutes_available from cloud_customer_minute_summary
        where business_account_public_id=? and customer_public_id=?''',(a['business'],a['ids'][0]))['minutes_available']


def test_purchase_uses_server_price_and_reuses_checkout_on_double_tap(payments):
    app,p,a,b,calls,_=payments
    first,order=start(payments);second,again=start(payments)
    assert first.location==second.location and order['order_id']==again['order_id'] and len(calls)==1
    assert calls[0][1]['line_items[0][price_data][unit_amount]']==['3000']
    assert calls[0][0].get_header('Stripe-account').startswith('acct_salonA')
    assert minutes(app,p,a)==123
    page=a['customer'].get('/salon/'+a['business']+'/customer/top-up')
    assert b'Awaiting online payment' in page.data
    assert b'Awaiting online payment' not in b['customer'].get('/salon/'+b['business']+'/customer/top-up').data


def test_confirmed_payment_credits_once_on_concurrent_webhook_retries_and_syncs(payments):
    app,p,a,b,calls,_=payments;_,order=start(payments)
    payload=event(order)
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(lambda _:send(app,payload).status_code,range(4)))==[204]*4
    assert minutes(app,p,a)==153 and minutes(app,p,b)==124
    feed=app.test_client().get('/v1/sync/customer-state',headers=a['headers'])
    assert feed.status_code==200
    assert any(row['customer_public_id']==a['ids'][0] and row['minutes_available']==153 for row in feed.json['data']['customers'])
    with app.app_context():
        assert p.platform_query_one('select count(*) n from cloud_customer_minute_ledger where source_reference=?',(order['order_id'],))['n']==1
        assert p.platform_query_one('select state from web_payment_sessions where order_id=?',(order['order_id'],))['state']=='paid'
    owner=a['owner'].get('/'+a['slug']+'/cloud/course-orders')
    assert owner.status_code==200 and b'Online payment' in owner.data and b'Confirm payment received' not in owner.data


@pytest.mark.parametrize('changes',[{'amount_total':1},{'currency':'usd'},{'id':'cs_wrong'},{'mode':'subscription'}])
def test_mismatched_payment_never_credits(payments,changes):
    app,p,a,*_=payments;_,order=start(payments)
    assert send(app,event(order,**changes)).status_code==400
    assert minutes(app,p,a)==123


def test_foreign_account_test_live_mismatch_unsigned_and_return_url_cannot_credit(payments):
    app,p,a,b,*_=payments;_,order=start(payments)
    for changes in ({'account':'acct_salonB'},{'livemode':True}):
        value=event(order);value.update(changes)
        assert send(app,value).status_code==400
    assert send(app,event(order),signed=False).status_code==400
    assert a['customer'].get('/salon/'+a['business']+'/customer/top-up?checkout=returned').status_code==200
    assert minutes(app,p,a)==123
    assert a['owner'].post('/salon/'+a['business']+'/course-orders',data={
        'csrf':'isolation-test','order_id':order['order_id'],'received':'yes','payment_method':'card'}).status_code==404


def test_processing_failed_expired_and_out_of_order_notifications(payments):
    app,p,a,*_=payments;_,order=start(payments)
    assert send(app,event(order,payment_status='unpaid')).status_code==204
    assert minutes(app,p,a)==123
    value=event(order,payment_status='unpaid');value['type']='checkout.session.expired'
    assert send(app,value).status_code==204
    assert b'Checkout expired' in a['customer'].get('/salon/'+a['business']+'/customer/top-up').data
    value['type']='checkout.session.async_payment_failed';assert send(app,value).status_code==204
    assert minutes(app,p,a)==123
    value=event(order);value['type']='checkout.session.async_payment_succeeded'
    assert send(app,value).status_code==204 and minutes(app,p,a)==153
    value['type']='checkout.session.expired';assert send(app,value).status_code==204
    with app.app_context():assert p.platform_query_one('select state from web_payment_sessions where order_id=?',(order['order_id'],))['state']=='paid'


def test_uncertain_checkout_timeout_retries_same_order_and_snapshot(payments,monkeypatch):
    import checkout
    app,p,a,b,calls,transport=payments
    def uncertain(request,timeout):
        transport(request,timeout)
        raise URLError('timeout after request sent')
    monkeypatch.setattr(checkout,'urlopen',uncertain)
    path='/salon/'+a['business']+'/buy';form={'csrf':'isolation-test','offer_id':'same-course','purchase_key':'c'*48}
    assert a['customer'].post(path,data=form).status_code==502
    with app.app_context():p.platform_execute('update web_offers set amount=4000,title=? where tenant=? and offer_id=?',('Changed',a['business'],'same-course'))
    monkeypatch.setattr(checkout,'urlopen',transport)
    assert a['customer'].post(path,data=form).status_code==303
    assert calls[0][0].get_header('Idempotency-key')==calls[1][0].get_header('Idempotency-key')
    assert calls[0][1]==calls[1][1]
    assert minutes(app,p,a)==123


def test_refund_is_visible_for_review_without_silent_minute_deduction(payments):
    app,p,a,*_=payments;_,order=start(payments)
    assert send(app,event(order)).status_code==204
    refund=event(order,payment_intent='pi_fixture',metadata={});refund['type']='charge.refunded'
    assert send(app,refund).status_code==204
    assert send(app,event(order)).status_code==204
    assert minutes(app,p,a)==153
    assert b'Refund' in a['customer'].get('/salon/'+a['business']+'/customer/top-up').data
    with app.app_context():
        import checkout
        assert checkout.order_rows(a['business'])[0]['payment_status']=='Refund — salon review required'


def test_test_payments_are_not_enabled_for_normal_salon_by_adding_keys(payments,monkeypatch):
    import checkout
    app,p,a,*_=payments
    monkeypatch.delenv('SALONMAX_STRIPE_TEST_TENANTS',raising=False)
    assert not checkout.configured(a['business'])
    monkeypatch.setenv('SALONMAX_STRIPE_SECRET_KEY','sk_live_fixture')
    assert not checkout.configured(a['business'])
    monkeypatch.setenv('SALONMAX_STRIPE_LIVE_ENABLED','1')
    with app.app_context():
        assert not checkout.configured(a['business'])  # Test/live merchant links are separate.
        monkeypatch.setenv('SALONMAX_STRIPE_MODE','live')
        assert not checkout.configured(a['business'])
        p.platform_execute('''insert into stripe_business_connections
            values (?,'live',?,'acct_paymentPlatform','Live fixture','ready',1,'fixture',?)''',
            (a['business'],'acct_liveFixture',p.now_utc_text()))
        assert checkout.configured(a['business'])
    monkeypatch.setenv('SALONMAX_STRIPE_ACCOUNTS','broken')
    with app.app_context():assert checkout.configured(a['business'])  # Legacy maps cannot override verified links.
