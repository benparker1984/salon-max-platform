import json
import uuid
from datetime import date
from test_cloud_office import platform,tenant,office,fields


def configure(p,tenant):
    row=p.platform_query_one("select payload from shared_records where tenant=? and kind='business_settings' and record_key='salon'",(tenant,))
    config=json.loads(row['payload']);config.update(email_reports_enabled=1,management_report_emails='manager@example.invalid',auto_email_daily_reports=1)
    p.platform_execute("update shared_records set payload=? where tenant=? and kind='business_settings' and record_key='salon'",(json.dumps(config),tenant))


def test_management_delivery_idempotency_failure_and_tenant_recipients(platform,tenant,office,monkeypatch):
    import hosted_email,email_delivery
    app,p=platform;business=tenant[0]
    monkeypatch.setattr(email_delivery,'enabled',lambda:True)
    sent=[];monkeypatch.setattr(email_delivery,'send',lambda to,subject,body,**kw:sent.append(to) or 'synthetic-provider-id')
    with app.app_context():
        configure(p,business)
        job=uuid.uuid4().hex
        assert hosted_email.management(business,'Synthetic report','Synthetic body',job)[0]
        assert hosted_email.management(business,'Synthetic report','Synthetic body',job)[0]
        assert sent==[['manager@example.invalid']]
        assert not hosted_email.management('another-salon','Synthetic','Body',job)[0]
        def failed(*a,**kw):raise TimeoutError()
        monkeypatch.setattr(email_delivery,'send',failed)
        failure=uuid.uuid4().hex
        assert not hosted_email.management(business,'Synthetic','Body',failure)[0]
        assert p.platform_query_one('select status from office_email_deliveries where tenant=? and job_id=?',(business,failure))['status']=='needs_review'
        monkeypatch.setattr(email_delivery,'send',lambda *a,**kw:sent.append('must-not-retry'))
        assert not hosted_email.management(business,'Synthetic','Body',failure)[0]
        assert len(sent)==1


def test_office_email_test_and_report_use_hosted_sender_with_csrf(platform,tenant,office,monkeypatch):
    import email_delivery
    app,p=platform;client,base,_=office;sent=[]
    monkeypatch.setattr(email_delivery,'enabled',lambda:True)
    monkeypatch.setattr(email_delivery,'send',lambda to,subject,body,**kw:sent.append((to,subject,body)) or 'fixture')
    with app.app_context():configure(p,tenant[0])
    page=client.get(base+'business-settings');assert b'No SMTP password is needed' in page.data
    data={**fields(page),'kind':'customer'}
    assert client.post(base+'emails/test',data={**data,'_office_csrf':'wrong'}).status_code==400
    assert client.post(base+'emails/test',data=data).status_code==303
    assert client.post(base+'emails/test',data=data).status_code==303
    assert len(sent)==1 and sent[0][0]==['manager@example.invalid']
    assert app.test_client().post(base+'emails/test',data=data).status_code in (302,303,403)
    assert client.post(base+'reports/email-selected-day',data={**fields(client.get(base+'reports')),'selected_day':'2026-12-26'}).status_code==303
    assert len(sent)==2 and 'Daily Summary' in sent[1][1]


def test_device_email_cannot_choose_recipients(platform,tenant,office,monkeypatch):
    import email_delivery
    app,p=platform;business,_,_,headers=tenant;sent=[]
    monkeypatch.setattr(email_delivery,'enabled',lambda:True)
    monkeypatch.setattr(email_delivery,'send',lambda to,*a,**kw:sent.append(to) or 'fixture')
    with app.app_context():configure(p,business)
    data=dict(subject='Synthetic',body='Synthetic body',operation_id=uuid.uuid4().hex,to='intruder@example.invalid')
    assert app.test_client().post('/v1/email/management',json=data).status_code==403
    response=app.test_client().post('/v1/email/management',json=data,headers=headers)
    assert response.status_code==200,response.text
    assert sent==[['manager@example.invalid']]


def test_daily_worker_projection_has_no_global_database_override(platform,tenant,office,monkeypatch):
    import hosted_email,email_delivery
    import cloud_office
    monkeypatch.setattr(cloud_office,'projection',lambda *a: (_ for _ in ()).throw(RuntimeError('UI requires request')))
    app,p=platform;sent=[];original=p.get_db
    monkeypatch.setattr(email_delivery,'enabled',lambda:True)
    monkeypatch.setattr(email_delivery,'send',lambda to,subject,body,**kw:sent.append(body) or 'fixture')
    with app.app_context():
        configure(p,tenant[0])
        assert hosted_email.daily(tenant[0],date(2026,12,26))[0]
        assert p.get_db is original and 'Customers served:' in sent[0]


def test_email_addresses_reject_headers_and_transport_keeps_secret_out_of_payload(monkeypatch):
    import email_delivery,io
    import pytest
    for invalid in ['bad','user@example.invalid\r\nBcc: other@example.invalid']:
        with pytest.raises(ValueError):email_delivery.addresses(invalid)
    monkeypatch.setenv('SALONMAX_TRANSACTIONAL_EMAIL_KEY','private-test-key')
    monkeypatch.setenv('SALONMAX_TRANSACTIONAL_EMAIL_FROM','Salon Max <accounts@example.invalid>')
    requests=[]
    monkeypatch.setattr(email_delivery,'urlopen',lambda req,timeout:requests.append(req) or io.BytesIO(b'{"id":"test"}'))
    assert email_delivery.send(['test@example.invalid'],'Test','Synthetic',key='fixed')=='test'
    assert b'private-test-key' not in requests[0].data
    assert requests[0].get_header('Idempotency-key')=='fixed'


def test_new_cash_up_report_sends_once_and_old_shifts_are_held(platform,tenant,office,monkeypatch):
    import hosted_email,email_delivery
    app,p=platform;business,_,device,_=tenant;sent=[]
    monkeypatch.setattr(email_delivery,'enabled',lambda:True)
    monkeypatch.setattr(email_delivery,'send',lambda to,subject,body,**kw:sent.append((subject,body)) or 'fixture')
    with app.app_context():
        configure(p,business)
        for i,closed in [(1,'2000-01-01 20:00:00'),(2,'2090-01-01 20:00:00')]:
            record=dict(status='closed',closed_at=closed,opening_float=10,expected_cash=20,counted_cash=19,variance=-1)
            p.platform_execute('insert into remote_cash_sessions values(?,?,?,?,?,?)',(business,device,i,closed[:10]+' 08:00:00',json.dumps(record),p.now_utc_text()))
        hosted_email.shifts(business);hosted_email.shifts(business)
        assert len(sent)==1 and 'Variance: GBP -1.00' in sent[0][1]


def test_worker_tick_dispatches_and_schedules_daily_once(platform,tenant,office,monkeypatch):
    import hosted_email,email_delivery,marketing
    app,p=platform;sent=[]
    monkeypatch.setattr(email_delivery,'enabled',lambda:True)
    monkeypatch.setattr(email_delivery,'send',lambda to,subject,body,**kw:sent.append(subject) or 'fixture')
    monkeypatch.setattr(marketing,'dispatch',lambda *a,**kw:None)
    with app.app_context():
        configure(p,tenant[0]);hosted_email.tick();hosted_email.tick()
        assert len(sent)==1 and sent[0].startswith('Daily Summary')
