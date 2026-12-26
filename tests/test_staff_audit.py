import uuid
import pytest
from test_customer_linking import platform, tenant, other_tenant, salons, handover, api
from test_cloud_office import office, fields
from test_replication import till


def test_native_creation_and_transaction_capture_the_serving_staff(till):
    from importlib import import_module
    audit=import_module('pi.till-source.native_till_app.staff_audit')
    till.ensure_shared_customer_identity()
    with till.connection() as db:audit.install(db)
    customer=till.create_customer('Audit','Disposable',birthday='1990-02-03',staff_user_id=1)
    event=till.fetch_one('select * from local_customer_staff_audit where customer_local_id=?',(customer,))
    assert event['staff_name']=='Owner' and event['action']=='Customer created'
    till.execute("insert into transactions(transaction_number,customer_id,staff_user_id,transaction_type,payment_method) values('staff-history-test',?,1,'sale','cash')",(customer,))
    till.execute("update staff_users set name='Renamed later' where id=1")
    assert till.recent_transactions(customer)[0]['staff_name']=='Owner'
    assert till.fetch_one('select package_minutes from customers where id=?',(customer,))[0]==0
    before=till.fetch_one('select count(*) from customers')[0]
    with pytest.raises(ValueError):till.create_customer('No','Actor',staff_user_id=9999)
    assert till.fetch_one('select count(*) from customers')[0]==before


def test_private_audit_is_tenant_scoped_and_absent_from_customer_app(platform,handover):
    h=handover;app,p=platform
    marker='INTERNAL_STAFF_'+uuid.uuid4().hex
    with app.app_context():
        import json
        p.platform_execute("update shared_records set payload=? where tenant=? and kind='staff_users' and record_key='linking-staff'",
            (json.dumps(dict(name=marker,pin_code='9876',role='staff',is_active=1)),h['salon']['business']))
    result=api(h,'create',verified=True)
    path='/salon/'+h['salon']['business']+'/customer/link-account/'+h['tokens'][-1]
    assert h['client'].post(path,data=dict(csrf='link-test',confirm='yes')).status_code==303
    response=h['device'].get('/v1/sync/customer-state',headers=h['salon']['headers'])
    assert response.status_code==200
    events=[r for r in response.json['data']['staff_audit'] if r['customer_id']==h['cid']]
    assert {r['action'] for r in events}=={'QR issued','App account linked'}
    assert all(r['staff_name']==marker for r in events)
    for route in ['', 'customer/history', 'customer/top-up', 'customer/information/support', 'customer/information/privacy']:
        page=h['client'].get('/salon/'+h['salon']['business']+'/'+route)
        assert page.status_code==200 and marker not in page.text
        assert all(private not in page.text for private in ('Staff activity', 'Served by', 'QR issued', 'App account linked', 'staff_audit', 'actor_id', 'staff_name_snapshot'))
    assert h['client'].get('/v1/sync/customer-state').status_code==403
    with app.app_context():
        import staff_audit
        assert not any(r['customer_id']==h['cid'] for r in staff_audit.rows(p.get_platform_db(),'another-salon'))
        p.platform_execute("update shared_records set payload=? where tenant=? and kind='staff_users' and record_key='linking-staff'",
            (json.dumps(dict(name='Renamed later',pin_code='9876',role='staff',is_active=1)),h['salon']['business']))
        rows=staff_audit.rows(p.get_platform_db(),h['salon']['business'],h['cid'])
        assert all(r['staff_name']==marker for r in rows)


def test_office_creation_and_adjustment_capture_owner_and_display_privately(platform,tenant,office):
    app,p=platform;client,base,actor=office
    response=client.post(base+'customers/create',data={**fields(client.get(base+'customers')),'first_name':'Audit','last_name':'Disposable'})
    assert response.status_code==303
    path=response.location.split('?')[0]
    with app.app_context():
        import staff_audit
        customer=p.platform_query_one('select customer_public_id from cloud_customers where business_account_public_id=?',(tenant[0],))['customer_public_id']
        events=staff_audit.rows(p.get_platform_db(),tenant[0],customer)
        assert len(events)==1 and events[0]['action']=='Customer created'
        assert events[0]['actor_id']==actor and events[0]['staff_name']=='independent-owner'
    assert client.post(path+'/topup-minutes',data={**fields(client.get(path)),'minutes':'120'}).status_code==303
    page=client.get(path)
    assert page.status_code==200 and 'Staff activity' in page.text and 'independent-owner' in page.text and 'Minutes adjusted' in page.text


def test_private_audit_import_is_idempotent_and_does_not_touch_balances(till):
    from importlib import import_module
    from test_replication import snapshot
    till.apply_customer_state(snapshot(120),0)
    data=snapshot(120)
    data['staff_audit']=[dict(audit_id='private-test',customer_id='shared-customer',action='QR issued',actor_id='staff-1',staff_name='Internal name',source='Till',occurred_at='2026-12-25T19:00:00Z')]
    till.apply_customer_state(data,0);till.apply_customer_state(data,0)
    assert till.fetch_one('select count(*) from local_customer_staff_audit')[0]==1
    assert till.get_customer(1)['package_minutes']==120
    assert till.fetch_one('select count(*) from local_sync_outbox')[0]==0


@pytest.mark.parametrize('kind',['retail_sale','package_sale'])
def test_serving_staff_on_sale_is_private_to_backoffice(platform,salons,kind):
    from test_provider_recovery import sale
    app,p=platform;salon=salons[0]
    marker='PRIVATE_SERVING_STAFF_'+uuid.uuid4().hex
    event=sale(salon['headers']['X-SalonMax-Device-Id'],'staff-retail-'+uuid.uuid4().hex,123)
    event['events'][0]['payload'].update(transaction_type=kind,staff_name=marker,
        customer_public_id=salon['ids'][0],customer_number='123',
        total_amount=0,payment_method='cash',product_name='Disposable zero value test',quantity=1,notes='Internal test '+marker)
    if kind=='package_sale':
        event['events'][0]['payload'].update(minutes_included=1,package_name='Disposable free minute test')
    else:
        event['events'][0]['payload'].pop('minutes_included')
    with app.app_context():
        before=p.platform_query_one('select minutes_available from cloud_customer_minute_summary where customer_public_id=?',(salon['ids'][0],))['minutes_available']
    assert app.test_client().post('/v1/sync/events/push',json=event,headers=salon['headers']).status_code==200
    office=salon['owner'].get('/'+salon['slug']+'/cloud/transactions')
    assert office.status_code==200 and marker in office.text
    for route in ['/', '/customer/history', '/customer/top-up']:
        page=salon['customer'].get('/salon/'+salon['business']+route)
        assert page.status_code==200 and marker not in page.text and 'Served by' not in page.text
        if route=='/':
            assert str(before+(1 if kind=='package_sale' else 0))+' available' in page.text
    with app.app_context():
        assert p.platform_query_one('select minutes_available from cloud_customer_minute_summary where customer_public_id=?',(salon['ids'][0],))['minutes_available']==before+(1 if kind=='package_sale' else 0)
