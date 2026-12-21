import hashlib
import hmac
import io
import json
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import copy
import uuid

import pytest
from test_salon_isolation import platform,tenant,other_tenant,salons


@pytest.fixture
def payments(platform,salons,monkeypatch):
    import checkout,stripe_connect
    app,p=platform;a,b=salons
    monkeypatch.setenv('SALONMAX_STRIPE_SECRET_KEY','sk_test_fixture')
    monkeypatch.setenv('SALONMAX_STRIPE_WEBHOOK_SECRET','whsec_fixture')
    monkeypatch.setenv('SALONMAX_STRIPE_CONNECT_WEBHOOK_SECRET','whsec_connectFixture')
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
    objects={}
    def transport(params,options):
        calls.append((dict(options),copy.deepcopy(params)))
        order=params['metadata']['order_id']
        return {'id':'cs_test_'+order,'url':'https://checkout.stripe.com/c/pay/'+order}
    def retrieve(session,params,options):
        return copy.deepcopy(objects[(options['stripe_account'],session)])
    client=SimpleNamespace(v1=SimpleNamespace(checkout=SimpleNamespace(sessions=SimpleNamespace(
        create=transport,retrieve=retrieve)),charges=SimpleNamespace(retrieve=lambda id,options:
            copy.deepcopy(objects[(options['stripe_account'],id)]))))
    monkeypatch.setattr(checkout,'stripe_client',lambda:client)
    monkeypatch.setattr(stripe_connect,'merchant',lambda account,config:{'status':'ready'})
    app.stripe_test_objects=objects
    app.stripe_test_client=client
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
    return {'id':'evt_'+uuid.uuid4().hex,'type':'checkout.session.completed','account':order['stripe_account'],
            'livemode':False,'data':{'object':body}}


def send(app,value,*,signed=True,current=None):
    body=value['data']['object']
    if current is None:
        current=copy.deepcopy(body)
        current['livemode']=value['livemode']
        current['status']='expired' if value['type']=='checkout.session.expired' else 'complete'
        if value['type']=='charge.refunded':
            current['amount_refunded']=100
        else:
            current['payment_intent']={'id':body.get('payment_intent'),'status':
                'succeeded' if body.get('payment_status')=='paid' else
                'requires_payment_method' if value['type']=='checkout.session.async_payment_failed' else 'processing',
                'currency':body.get('currency'),'amount_received':body.get('amount_total'),
                'livemode':value['livemode'],'metadata':body.get('metadata',{}),'latest_charge':{'amount_refunded':0}}
    app.stripe_test_objects[(value['account'],body['id'])]=current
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
    assert calls[0][1]['line_items'][0]['price_data']['unit_amount']==3000
    assert calls[0][0]['stripe_account'].startswith('acct_salonA')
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
    def uncertain(params,options):
        transport(params,options)
        raise TimeoutError('timeout after request sent')
    monkeypatch.setattr(app.stripe_test_client.v1.checkout.sessions,'create',uncertain)
    path='/salon/'+a['business']+'/buy';form={'csrf':'isolation-test','offer_id':'same-course','purchase_key':'c'*48}
    assert a['customer'].post(path,data=form).status_code==502
    with app.app_context():p.platform_execute('update web_offers set amount=4000,title=? where tenant=? and offer_id=?',('Changed',a['business'],'same-course'))
    monkeypatch.setattr(app.stripe_test_client.v1.checkout.sessions,'create',transport)
    assert a['customer'].post(path,data=form).status_code==303
    assert calls[0][0]['idempotency_key']==calls[1][0]['idempotency_key']
    assert calls[0][1]==calls[1][1]
    assert minutes(app,p,a)==123


def test_refund_is_visible_for_review_without_silent_minute_deduction(payments):
    app,p,a,*_=payments;_,order=start(payments)
    assert send(app,event(order)).status_code==204
    refund=event(order,id='ch_fixture',payment_intent='pi_fixture',metadata={});refund['type']='charge.refunded'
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


def provider_session(order,**changes):
    result=event(order)['data']['object']
    result.update(livemode=False,status='complete',payment_intent={'id':'pi_fixture','status':'succeeded',
        'amount_received':order['amount'],'currency':'gbp','livemode':False,
        'metadata':{'order_id':order['order_id']},'latest_charge':{'amount_refunded':0}})
    result.update(changes)
    return result


def test_old_paid_snapshot_does_not_credit_when_current_provider_payment_is_unpaid(payments):
    app,p,a,*_=payments;_,order=start(payments)
    current=provider_session(order,payment_status='unpaid',payment_intent={'status':'processing'})
    assert send(app,event(order),current=current).status_code==204
    assert minutes(app,p,a)==123


def test_old_unpaid_snapshot_uses_current_success_and_refunded_payment_never_credits(payments):
    app,p,a,*_=payments;_,order=start(payments)
    assert send(app,event(order,payment_status='unpaid'),current=provider_session(order)).status_code==204
    assert minutes(app,p,a)==153
    _,second=start(payments,key='b'*48)
    current=provider_session(second)
    current['payment_intent']['latest_charge']['amount_refunded']=100
    assert send(app,event(second),current=current).status_code==204
    assert minutes(app,p,a)==153
    with app.app_context():
        assert p.platform_query_one('select state from web_payment_sessions where order_id=?',(second['order_id'],))['state']=='refund_review'


@pytest.mark.parametrize('field,value',[('currency','usd'),('amount_received',1),('status','processing'),
    ('metadata',{'order_id':'another-order'}),('livemode',True)])
def test_current_payment_intent_must_match_the_original_order(payments,field,value):
    app,p,a,*_=payments;_,order=start(payments);current=provider_session(order)
    current['payment_intent'][field]=value
    assert send(app,event(order),current=current).status_code==400
    assert minutes(app,p,a)==123


def test_webhook_before_create_response_recovers_missing_session_binding(payments,monkeypatch):
    app,p,a,b,calls,transport=payments
    def interrupted(params,options):
        result=transport(params,options)
        with app.app_context():
            order=dict(p.platform_query_one('select * from web_orders where order_id=?',(params['metadata']['order_id'],)))
        order['session_id']=result['id']
        assert send(app,event(order),current=provider_session(order)).status_code==204
        raise TimeoutError('Provider accepted payment before the create response arrived')
    monkeypatch.setattr(app.stripe_test_client.v1.checkout.sessions,'create',interrupted)
    form={'csrf':'isolation-test','offer_id':'same-course','purchase_key':'d'*48}
    assert a['customer'].post('/salon/'+a['business']+'/buy',data=form).status_code==502
    assert minutes(app,p,a)==153
    response=a['customer'].post('/salon/'+a['business']+'/buy',data=form)
    assert response.status_code==303 and not response.location.startswith('https://checkout.stripe.com')
    assert len(calls)==1


def test_provider_outage_retries_without_claiming_event_or_adding_minutes(payments,monkeypatch):
    import stripe
    app,p,a,*_=payments;_,order=start(payments);payload=event(order)
    retrieve=app.stripe_test_client.v1.checkout.sessions.retrieve
    def unavailable(*args,**kwargs):raise stripe.APIConnectionError('network unavailable')
    monkeypatch.setattr(app.stripe_test_client.v1.checkout.sessions,'retrieve',unavailable)
    assert send(app,payload).status_code==503
    assert minutes(app,p,a)==123
    monkeypatch.setattr(app.stripe_test_client.v1.checkout.sessions,'retrieve',retrieve)
    assert send(app,payload).status_code==204 and minutes(app,p,a)==153
    with app.app_context():
        assert p.platform_query_one('select count(*) n from web_payment_events where order_id=?',(order['order_id'],))['n']==1


def test_new_checkout_rechecks_merchant_readiness_before_contacting_checkout(payments,monkeypatch):
    import stripe_connect
    app,p,a,b,calls,_=payments
    monkeypatch.setattr(stripe_connect,'merchant',lambda account,config:{'status':'needs_attention'})
    response=a['customer'].post('/salon/'+a['business']+'/buy',data={
        'csrf':'isolation-test','offer_id':'same-course','purchase_key':'e'*48})
    assert response.status_code==409 and not calls
    assert minutes(app,p,a)==123
