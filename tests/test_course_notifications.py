import json
import uuid
from datetime import datetime,timezone,timedelta
from test_salon_isolation import platform,tenant,other_tenant,salons


def enroll(salon,*,installation=None,token=None,enable=True):
    installation=installation or str(uuid.uuid4());token=token or 'ab'*32
    response=salon['customer'].post('/salon/'+salon['business']+'/customer/notifications/device',json=dict(
        csrf='isolation-test',installation=installation,token=token,environment='production',enable=enable))
    return response,installation


def allow(p,salon):
    p.platform_execute('insert into course_push_tests values(?,?) on conflict do nothing',(salon['business'],salon['ids'][0]))


def queue(p,salon,source='synthetic'):
    import course_notifications as push
    allow(p,salon)
    return push.enqueue(salon['business'],salon['ids'][0],source,9,datetime.now(timezone.utc).isoformat(),True)


def test_push_enrollment_needs_customer_csrf_and_explicit_separate_consent(platform,salons):
    import course_notifications as push
    app,p=platform;a,b=salons
    path='/salon/'+a['business']+'/customer/notifications/device'
    body=dict(csrf='wrong',installation=str(uuid.uuid4()),token='ab'*32,environment='production',enable=True)
    assert a['customer'].post(path,json=body).status_code==400
    assert b['customer'].post(path,json={**body,'csrf':'isolation-test'}).status_code in (403,404)
    assert app.test_client().post(path,json=body).status_code==403
    response,install=enroll(a,enable=False);assert response.json['enabled'] is False
    response,install=enroll(a,installation=install);assert response.status_code==200 and response.json['enabled']
    with app.app_context():
        device=p.platform_query_one('select * from course_push_devices where installation=?',(install,))
        assert 'ab'*32 not in device['token_cipher'] and push.cipher().decrypt(device['token_cipher'].encode()).decode()=='ab'*32
        assert not p.platform_query_one('select 1 from web_marketing_consent where tenant=? and customer_id=?',(a['business'],a['ids'][0]))
    page=a['customer'].get('/salon/'+a['business']+'/customer/notifications')
    assert page.status_code==200 and b'separate from marketing' in page.data


def test_device_rebinding_never_keeps_another_account_token(platform,salons):
    app,p=platform;a,b=salons
    _,installation=enroll(a)
    assert enroll(b,installation=installation)[0].status_code==200
    with app.app_context():
        row=p.platform_query_one('select tenant,customer_id from course_push_devices where installation=?',(installation,))
        assert row['tenant']==b['business'] and row['customer_id']==b['ids'][0]
    _,second=enroll(a,token='ab'*32)
    with app.app_context():
        assert p.platform_query_one('select installation from course_push_devices where token_hash=(select token_hash from course_push_devices where installation=?)',(second,))['installation']==second
        assert not p.platform_query_one('select 1 from course_push_devices where installation=?',(installation,))


def test_test_alert_deduplicates_without_altering_minutes_and_marketing_opt_out_does_not_stop_it(platform,salons,monkeypatch):
    import course_notifications as push
    app,p=platform;a,_=salons;enroll(a);sent=[]
    monkeypatch.setattr(push,'configured',lambda:True);monkeypatch.setattr(push,'send',lambda device,job:sent.append(dict(job)) or 'accepted')
    with app.app_context():
        before=[dict(r) for r in p.platform_query_all('select * from cloud_customer_minute_summary where business_account_public_id=?',(a['business'],))]
        p.platform_execute("insert into web_marketing_consent values(?,?,'email','fixture@example.invalid',0,?)",(a['business'],a['ids'][0],push.stamp()))
        assert queue(p,a) and not queue(p,a)
        push.dispatch();push.dispatch()
        assert len(sent)==1 and sent[0]['is_test']==1 and 'TEST' in sent[0]['body'] and '9 course minutes' in sent[0]['body']
        assert before==[dict(r) for r in p.platform_query_all('select * from cloud_customer_minute_summary where business_account_public_id=?',(a['business'],))]


def test_opt_out_suppresses_queued_push_without_touching_marketing(platform,salons,monkeypatch):
    import course_notifications as push
    app,p=platform;a,_=salons;enroll(a);sent=[]
    monkeypatch.setattr(push,'configured',lambda:True);monkeypatch.setattr(push,'send',lambda *args:sent.append(True) or 'accepted')
    with app.app_context():assert queue(p,a)
    result=a['customer'].post('/salon/'+a['business']+'/customer/notifications',data=dict(csrf='isolation-test',action='disable'))
    assert result.status_code==303
    with app.app_context():
        push.dispatch();assert not sent
        assert not p.platform_query_one('select 1 from course_push_devices where tenant=?',(a['business'],))


def test_default_rollout_never_queues_for_other_customers(platform,salons,monkeypatch):
    import course_notifications as push
    app,p=platform;a,b=salons;enroll(a);enroll(b,token='cd'*32)
    monkeypatch.delenv('SALONMAX_COURSE_PUSH_MODE',raising=False)
    with app.app_context():
        allow(p,a)
        assert push.enqueue(a['business'],a['ids'][0],'rollout',9,push.stamp(),True)
        assert not push.enqueue(b['business'],b['ids'][0],'rollout',9,push.stamp(),True)


def test_password_change_and_disabled_account_prevent_delivery(platform,salons,monkeypatch):
    import course_notifications as push
    app,p=platform;a,b=salons;enroll(a);enroll(b,token='cd'*32);sent=[]
    monkeypatch.setattr(push,'configured',lambda:True);monkeypatch.setattr(push,'send',lambda *args:sent.append(True) or 'accepted')
    with app.app_context():
        queue(p,a);queue(p,b)
        p.platform_execute("update web_accounts set password_hash='changed-test-proof' where tenant=? and customer_id=?",(a['business'],a['ids'][0]))
        p.platform_execute('update web_accounts set disabled=1 where tenant=? and customer_id=?',(b['business'],b['ids'][0]))
        push.dispatch();assert not sent
        rows=p.platform_query_all("select d.status from course_push_deliveries d join course_push_jobs j on j.job_id=d.job_id where j.tenant in (?,?)",(a['business'],b['business']))
        assert len(rows)==2 and all(r['status']=='suppressed' for r in rows)


def test_sign_out_revokes_device_and_old_jobs_do_not_follow_new_login(platform,salons,monkeypatch):
    import course_notifications as push
    app,p=platform;a,_=salons;_,install=enroll(a);sent=[]
    monkeypatch.setattr(push,'configured',lambda:True);monkeypatch.setattr(push,'send',lambda *args:sent.append(True) or 'accepted')
    with app.app_context():assert queue(p,a)
    assert a['customer'].post('/salon/'+a['business']+'/logout',data=dict(csrf='isolation-test')).status_code==303
    with app.app_context():
        assert not p.platform_query_one('select 1 from course_push_devices where installation=?',(install,))
        push.dispatch();assert not sent


def test_only_committed_negative_usage_creates_an_alert(platform,salons):
    import course_notifications as push
    app,p=platform;a,_=salons;enroll(a)
    with app.app_context():
        allow(p,a)
        for kind,delta in [('minutes_reserved',-9),('management_adjustment',-9),('minutes_purchased',9),('minutes_redeemed',-9)]:
            p.platform_execute('insert into cloud_customer_minute_ledger(business_account_public_id,customer_public_id,entry_type,delta_minutes,minutes_after,source_event_id,created_at) values(?,?,?,?,?,?,?)',
                (a['business'],a['ids'][0],kind,delta,123,uuid.uuid4().hex,push.stamp()))
        push.capture();push.capture()
        rows=p.platform_query_all('select * from course_push_jobs where tenant=?',(a['business'],))
        assert len(rows)==1 and rows[0]['is_test']==0


def test_no_historical_notification_after_new_opt_in(platform,salons):
    import course_notifications as push
    app,p=platform;a,_=salons;enroll(a)
    with app.app_context():
        allow(p,a)
        assert not push.enqueue(a['business'],a['ids'][0],'old',9,(datetime.now(timezone.utc)-timedelta(days=1)).isoformat())


def test_apns_payload_uses_correct_environment_and_invalid_token_is_removed(platform,salons,monkeypatch):
    import course_notifications as push
    import httpx
    app,p=platform;a,_=salons;_,install=enroll(a);requests=[]
    class Response:
        status_code=410
        def json(self):return {'reason':'Unregistered'}
    class Client:
        def __init__(self,**kwargs):assert kwargs['http2']
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def post(self,url,**kwargs):requests.append((url,kwargs));return Response()
    monkeypatch.setattr(httpx,'Client',Client);monkeypatch.setattr(push,'provider_token',lambda:'synthetic-provider-token')
    with app.app_context():
        queue(p,a)
        job=p.platform_query_one('select * from course_push_jobs where tenant=?',(a['business'],))
        device=p.platform_query_one('select * from course_push_devices where installation=?',(install,))
        assert push.send(device,job)=='invalid_device'
        assert not p.platform_query_one('select 1 from course_push_devices where installation=?',(install,))
    url,request=requests[0]
    assert url.startswith('https://api.push.apple.com/3/device/')
    assert request['headers']['apns-topic']=='uk.co.salonmax.portal'
    assert request['json']['salonmax']['path']=='/salon/'+a['business']+'/customer/history'
    assert 'staff' not in json.dumps(request['json']).lower()


def test_owner_test_button_creates_no_sale_or_minute_change_and_rejects_other_accounts(platform,salons,monkeypatch):
    import course_notifications as push,cloud_office
    from test_cloud_office import fields
    app,p=platform;a,_=salons;enroll(a)
    monkeypatch.setattr(push,'configured',lambda:True)
    with app.app_context():
        p.platform_execute("update cloud_customers set account_number='1004',first_name='TILLQR',last_name='DISPOSABLE' where business_account_public_id=? and customer_public_id=?",(a['business'],a['ids'][0]))
        local=cloud_office.local_id(p.get_platform_db(),a['business'],'customers',a['ids'][0]);p.get_platform_db().commit()
        before=[dict(r) for r in p.platform_query_all('select * from cloud_customer_minute_summary where business_account_public_id=?',(a['business'],))]
        events=len(p.platform_query_all('select * from cloud_sync_events where business_account_public_id=?',(a['business'],)))
    path='/'+a['slug']+'/cloud/customers/'+str(local)
    data={**fields(a['owner'].get(path)),'confirm_disposable':'yes'}
    assert a['owner'].post(path+'/course-notification-test',data=data).status_code==303
    assert a['owner'].post(path+'/course-notification-test',data=data).status_code==303
    with app.app_context():
        jobs=p.platform_query_all('select * from course_push_jobs where tenant=?',(a['business'],))
        assert len(jobs)==1 and jobs[0]['is_test']==1 and '9 course minutes' in jobs[0]['body']
        assert before==[dict(r) for r in p.platform_query_all('select * from cloud_customer_minute_summary where business_account_public_id=?',(a['business'],))]
        assert events==len(p.platform_query_all('select * from cloud_sync_events where business_account_public_id=?',(a['business'],)))
        other=cloud_office.local_id(p.get_platform_db(),a['business'],'customers',a['ids'][1]);p.get_platform_db().commit()
    other_path='/'+a['slug']+'/cloud/customers/'+str(other)
    assert a['owner'].post(other_path+'/course-notification-test',data={**fields(a['owner'].get(other_path)),'confirm_disposable':'yes'}).status_code==403


def test_reenable_does_not_replay_an_old_alert_and_deletion_removes_token(platform,salons,monkeypatch):
    import course_notifications as push,customer_privacy
    app,p=platform;a,_=salons;_,installation=enroll(a);sent=[]
    monkeypatch.setattr(push,'configured',lambda:True);monkeypatch.setattr(push,'send',lambda *args:sent.append(True) or 'accepted')
    with app.app_context():assert queue(p,a)
    assert a['customer'].post('/salon/'+a['business']+'/customer/notifications',data=dict(csrf='isolation-test',action='disable')).status_code==303
    assert enroll(a,installation=installation)[0].status_code==200
    with app.app_context():
        push.dispatch();assert not sent
        customer_privacy.remove_online_data(p.get_platform_db(),a['business'],a['ids'][0]);p.get_platform_db().commit()
        assert not p.platform_query_one('select 1 from course_push_devices where installation=?',(installation,))
        assert not p.platform_query_one('select 1 from course_push_settings where tenant=? and customer_id=?',(a['business'],a['ids'][0]))
        assert not p.platform_query_one('select 1 from course_push_jobs where tenant=? and customer_id=?',(a['business'],a['ids'][0]))


def test_apns_provider_token_is_valid_es256_with_expected_team_and_key(monkeypatch):
    import course_notifications as push,base64
    from cryptography.hazmat.primitives import serialization,hashes
    from cryptography.hazmat.primitives.asymmetric import ec,utils
    key=ec.generate_private_key(ec.SECP256R1())
    pem=key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()).decode()
    monkeypatch.setenv('SALONMAX_APNS_PRIVATE_KEY',pem);monkeypatch.setenv('SALONMAX_APNS_KEY_ID','SYNTHETIC');monkeypatch.setenv('SALONMAX_APNS_TEAM_ID','TESTTEAM')
    token=push.provider_token();header,claims,signature=token.split('.')
    decode=lambda value:base64.urlsafe_b64decode(value+'='*(-len(value)%4))
    assert json.loads(decode(header))=={'alg':'ES256','kid':'SYNTHETIC'}
    assert json.loads(decode(claims))['iss']=='TESTTEAM'
    raw=decode(signature);assert len(raw)==64
    der=utils.encode_dss_signature(int.from_bytes(raw[:32],'big'),int.from_bytes(raw[32:],'big'))
    key.public_key().verify(der,(header+'.'+claims).encode(),ec.ECDSA(hashes.SHA256()))
