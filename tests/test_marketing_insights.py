from datetime import datetime,timedelta,timezone
import uuid
import pytest
from test_provider_recovery import platform,tenant
from test_salon_isolation import other_tenant


@pytest.fixture
def insight_data(platform,tenant,other_tenant):
    import backoffice
    app,p=platform;business=tenant[0];now=datetime.now(timezone.utc)
    ids={};counter=1000
    def add(name,minutes=0,status='active',other=False):
        nonlocal counter
        counter+=1;cid=uuid.uuid4().hex;owner=other_tenant[0] if other else business
        p.platform_execute("insert into cloud_customers(business_account_public_id,customer_public_id,customer_number,account_number,first_name,last_name,email,phone,status) values(?,?,?,?,?,'Customer',?,'07712345678',?)",
            (owner,cid,str(counter),str(counter),name,name+'@example.test',status))
        p.platform_execute('insert into cloud_customer_minute_summary(customer_public_id,business_account_public_id,minutes_available) values(?,?,?)',(cid,owner,minutes))
        ids[name]=cid;return cid
    def ledger(name,age,kind,delta,after):
        p.platform_execute('insert into cloud_customer_minute_ledger(business_account_public_id,customer_public_id,entry_type,delta_minutes,minutes_after,created_at) values(?,?,?,?,?,?)',
            (business,ids[name],kind,delta,after,(now-timedelta(days=age)).isoformat()))
    with app.app_context():
        for name in ('Lapsed','NoConsent','ChangedContact','Reservation','StaffRemoval','Unknown','RecentRebuy'):
            add(name)
        add('Unused',60);add('Low',5);add('Repeat',20);add('Archived',0,'archived');add('ForeignCanary',0,other=True)
        add('NoSnapshot');p.platform_execute('delete from cloud_customer_minute_summary where customer_public_id=?',(ids['NoSnapshot'],))
        for name in ('Lapsed','NoConsent','ChangedContact','Reservation','StaffRemoval','RecentRebuy'):
            ledger(name,70,'minutes_purchased',30,30)
        for name in ('Lapsed','NoConsent','ChangedContact','RecentRebuy'):ledger(name,40,'minutes_redeemed',-30,0)
        ledger('Reservation',40,'minutes_reserved',-30,0)
        ledger('StaffRemoval',40,'management_adjustment',-30,0)
        ledger('RecentRebuy',10,'web_purchase',30,30);ledger('RecentRebuy',5,'minutes_redeemed',-30,0)
        ledger('Unused',100,'minutes_purchased',90,90);ledger('Unused',50,'minutes_redeemed',-30,60)
        ledger('Low',20,'minutes_purchased',30,30);ledger('Low',3,'minutes_redeemed',-25,5)
        import json
        for index,age in enumerate((1,2)):
            p.platform_execute('insert into cloud_sync_events(business_account_public_id,terminal_device_public_id,local_event_id,event_type,occurred_at,payload_json) values(?,?,?,\'transaction.completed\',?,?)',
                (business,tenant[2],'insights-'+str(index),(now-timedelta(days=age)).isoformat(),json.dumps({'transaction_type':'tanning_sale','customer_public_id':ids['Repeat'],'customer_id':1})))
        for name,address in [('Lapsed','Lapsed@example.test'),('ChangedContact','old@example.test')]:
            p.platform_execute("insert into web_marketing_consent values(?,?,'email',?,1,?)",(business,ids[name],address.lower(),now.isoformat()))
        account=uuid.uuid4().hex
        p.platform_execute("insert into web_accounts(account_id,tenant,login,role) values(?,?,'insights-owner','owner')",(account,business))
        backoffice.setup(business,'Insights test')
    owner=app.test_client()
    with owner.session_transaction() as state:state['salon_team_sessions']={business:[account,'']};state['salon_csrf']='insights-test'
    yield dict(owner=owner,business=business,other=other_tenant[0],ids=ids,now=now,account=account)
    with app.app_context():
        for table in ('web_marketing_outbox','web_marketing_consent','web_orders','web_accounts','web_backoffices'):
            p.platform_execute('delete from '+table+' where tenant=?',(business,))


def test_used_up_segment_requires_confirmed_zero_and_no_later_purchase(platform,insight_data):
    import marketing_insights as insights
    app,p=platform;d=insight_data
    with app.app_context():data=insights.snapshot(d['business'],30,10,now=d['now'])
    groups={row['first_name']:row for row in data['rows']}
    assert {name for name,row in groups.items() if 'runout' in row['groups']}=={'Lapsed','NoConsent','ChangedContact'}
    assert 'runout' not in groups['Reservation']['groups'] and 'runout' not in groups['StaffRemoval']['groups']
    assert groups['RecentRebuy']['zero_days']==5 and 'runout' not in groups['RecentRebuy']['groups']
    assert groups['Lapsed']['zero_days']==40
    assert groups['Lapsed']['email_eligible'] and not groups['ChangedContact']['email_eligible'] and not groups['NoConsent']['email_eligible']
    assert 'unused' in groups['Unused']['groups'] and 'inactive' in groups['Unused']['groups']
    assert 'low' in groups['Low']['groups'] and 'repeat' in groups['Repeat']['groups']
    assert 'unknown' in groups['Unknown']['groups']
    assert groups['NoSnapshot']['balance_known'] is None and 'unknown' not in groups['NoSnapshot']['groups']
    assert 'ForeignCanary' not in groups and 'Archived' not in groups
    with app.app_context():
        later=insights.snapshot(d['business'],60,4,now=d['now'])
        assert later['counts']['runout']==0 and later['counts']['low']==0


def test_owner_only_insights_customer_links_and_read_only_behavior(platform,insight_data):
    app,p=platform;d=insight_data;path='/salon/'+d['business']+'/marketing-insights'
    with app.app_context():before=p.platform_query_one('select count(*) as n from cloud_customer_minute_ledger where business_account_public_id=?',(d['business'],))['n']
    page=d['owner'].get(path)
    assert page.status_code==200 and page.headers['Cache-Control']=='no-store, private'
    with app.app_context():
        from customer_privacy import revision
        assert ('data-privacy-revision="'+revision(d['business'])+'"').encode() in page.data
    assert b'Lapsed' in page.data and b'ForeignCanary' not in page.data
    assert b'Management deductions and temporary minute reservations do not qualify' in page.data
    assert app.test_client().get(path).status_code==403
    customer=app.test_client()
    with customer.session_transaction() as state:state['salon_account']='fake-customer'
    assert customer.get(path).status_code==403
    assert d['owner'].get(path.replace(d['business'],d['other'])).status_code==403
    assert d['owner'].get(path+'/customer/'+d['ids']['Lapsed']).status_code==303
    assert d['owner'].get(path+'/customer/'+d['ids']['ForeignCanary']).status_code==404
    assert d['owner'].get(path+'?audience=forged').status_code==400
    with app.app_context():p.platform_execute("update web_accounts set role='staff' where account_id=?",(d['account'],))
    assert d['owner'].get(path).status_code==403
    with app.app_context():p.platform_execute("update web_accounts set role='owner' where account_id=?",(d['account'],))
    with app.app_context():
        assert p.platform_query_one('select count(*) as n from cloud_customer_minute_ledger where business_account_public_id=?',(d['business'],))['n']==before
        assert not p.platform_query_one('select 1 from web_marketing_outbox where tenant=?',(d['business'],))


def test_targeted_campaign_only_queues_current_opted_in_members_and_rechecks_at_send(platform,insight_data,monkeypatch):
    import marketing
    app,p=platform;d=insight_data;path='/salon/'+d['business']+'/marketing'
    preview=d['owner'].get(path+'?audience=runout&days=30&low=10')
    assert preview.status_code==200 and b'1 eligible email' in preview.data
    payload=dict(csrf='insights-test',audience='runout',days='30',low='10',channel='email',subject='Synthetic test',body='Synthetic message only')
    assert d['owner'].post(path,data={**payload,'audience':'forged'}).status_code==400
    assert d['owner'].post(path,data={**payload,'csrf':'wrong'}).status_code==400
    assert d['owner'].post(path,data=payload).status_code==303
    with app.app_context():
        messages=p.platform_query_all('select * from web_marketing_outbox where tenant=?',(d['business'],))
        assert len(messages)==1 and messages[0]['customer_id']==d['ids']['Lapsed']
        p.platform_execute('update cloud_customer_minute_summary set minutes_available=30 where business_account_public_id=? and customer_public_id=?',(d['business'],d['ids']['Lapsed']))
        sent=[];monkeypatch.setattr(marketing,'deliver',lambda row:sent.append(row['message_id']))
        marketing.dispatch(100)
        assert sent==[]
        assert p.platform_query_one('select status from web_marketing_outbox where message_id=?',(messages[0]['message_id'],))['status']=='suppressed'


def test_paid_app_order_prevents_old_runout_classification_without_guessing_a_date(platform,insight_data):
    import marketing_insights as insights
    app,p=platform;d=insight_data
    with app.app_context():
        p.platform_execute("insert into web_orders(order_id,tenant,customer_id,stripe_account,offer_id,minutes,amount,paid_at) values(?,?,?,'','fixture',30,3000,?)",
            (uuid.uuid4().hex,d['business'],d['ids']['Lapsed'],(d['now']-timedelta(days=2)).isoformat()))
        data=insights.snapshot(d['business'],now=d['now'])
        row=next(row for row in data['rows'] if row['customer_public_id']==d['ids']['Lapsed'])
        assert 'runout' not in row['groups'] and row['zero_since'] is None


def test_current_audience_can_deliver_and_unpaid_orders_are_not_paid_courses(platform,insight_data,monkeypatch):
    import marketing,marketing_insights as insights
    app,p=platform;d=insight_data
    with app.app_context():
        p.platform_execute("insert into web_orders(order_id,tenant,customer_id,stripe_account,offer_id,minutes,amount) values(?,?,?,'','fixture',30,3000)",
            (uuid.uuid4().hex,d['business'],d['ids']['Lapsed']))
        assert d['ids']['Lapsed'] in insights.audience_ids(d['business'],'runout',30,10)
    data=dict(csrf='insights-test',audience='runout',days='30',low='10',channel='email',subject='Synthetic test',body='Synthetic message only')
    assert d['owner'].post('/salon/'+d['business']+'/marketing',data=data).status_code==303
    with app.app_context():
        message=p.platform_query_one('select message_id from web_marketing_outbox where tenant=?',(d['business'],))
        sent=[];monkeypatch.setattr(marketing,'deliver',lambda row:sent.append(row['message_id']))
        marketing.dispatch(100)
        assert message['message_id'] in sent
        assert p.platform_query_one('select status from web_marketing_outbox where message_id=?',(message['message_id'],))['status']=='sent'


def test_ambiguous_legacy_numbers_never_assign_another_customers_visit(platform,insight_data,tenant):
    import json,marketing_insights as insights
    app,p=platform;d=insight_data
    with app.app_context():
        number=p.platform_query_one('select customer_number from cloud_customers where customer_public_id=?',(d['ids']['Repeat'],))['customer_number']
        p.platform_execute('update cloud_customers set account_number=? where customer_public_id=?',(number,d['ids']['Archived']))
        p.platform_execute("insert into cloud_sync_events(business_account_public_id,terminal_device_public_id,local_event_id,event_type,occurred_at,payload_json) values(?,?,?,'transaction.completed',?,?)",
            (d['business'],tenant[2],'ambiguous-legacy',d['now'].isoformat(),json.dumps({'transaction_type':'tanning_sale','customer_number':number,'customer_id':999})))
        for selected in (None,d['ids']['Repeat']):
            data=insights.snapshot(d['business'],now=d['now'],customer_id=selected)
            row=next(row for row in data['rows'] if row['customer_public_id']==d['ids']['Repeat'])
            assert row['visits']==2 and data['unresolved']==1


def test_automatic_email_worker_holds_older_queue_and_sends_new_approved_once(platform,insight_data,monkeypatch):
    import marketing
    app,p=platform;d=insight_data
    data=dict(csrf='insights-test',audience='runout',days='30',low='10',channel='email',subject='Synthetic worker test',body='Synthetic message only')
    assert d['owner'].post('/salon/'+d['business']+'/marketing',data=data).status_code==303
    with app.app_context():
        new=p.platform_query_one('select * from web_marketing_outbox where tenant=?',(d['business'],))
        old=dict(new);old['message_id']=uuid.uuid4().hex;old['unsubscribe_hash']=uuid.uuid4().hex
        db=p.get_platform_db();columns=list(old)
        db.execute('insert into web_marketing_outbox('+','.join(columns)+') values('+','.join('?' for _ in columns)+')',list(old.values()));db.commit()
        sent=[];monkeypatch.setattr(marketing,'deliver',lambda row:sent.append(row['message_id']))
        marketing.dispatch(100,approved_only=True);marketing.dispatch(100,approved_only=True)
        assert sent==[new['message_id']]
        assert p.platform_query_one('select status from web_marketing_outbox where message_id=?',(old['message_id'],))['status']=='queued'


def test_campaign_can_be_restricted_to_one_customer_without_cross_tenant_access(platform,insight_data):
    app,p=platform;d=insight_data;path='/salon/'+d['business']+'/marketing'
    with app.app_context():
        p.platform_execute("insert into web_marketing_consent values(?,?,'email','low@example.test',1,?)",(d['business'],d['ids']['Low'],p.now_utc_text()))
    target=d['ids']['Lapsed']
    preview=d['owner'].get(path+'?customer_id='+target)
    assert preview.status_code==200 and b'Restricted to account' in preview.data
    assert b'1 eligible email recipients' in preview.data
    assert d['owner'].get(path+'?customer_id='+d['ids']['ForeignCanary']).status_code==404
    data=dict(csrf='insights-test',audience='all',channel='email',subject='Single disposable test',body='Synthetic only',customer_id=target)
    result=d['owner'].post(path,data=data)
    assert result.status_code==303 and ('customer_id='+target) in result.location
    with app.app_context():
        rows=p.platform_query_all('select customer_id,destination from web_marketing_outbox where tenant=?',(d['business'],))
        assert len(rows)==1 and rows[0]['customer_id']==target and rows[0]['destination']=='lapsed@example.test'
