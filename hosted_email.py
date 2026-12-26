"""Tenant-scoped report deliveries and automatic email work."""
import hashlib
import json
import threading
import time
from datetime import datetime,timedelta,timezone
from zoneinfo import ZoneInfo
from flask import Blueprint,g,jsonify,request,abort,redirect
import provider as p
import email_delivery

bp=Blueprint('hosted_email',__name__)


@bp.get('/salon/<tenant>/email-settings')
def email_settings(tenant):
    import salon_web,backoffice
    salon_web.tenant_record(tenant);salon_web.member(tenant,{'owner'})
    address=backoffice.office_url(tenant)
    if not address:abort(404)
    return redirect(address+'/cloud/business-settings',303)


def init_schema():
    db=p.get_platform_db()
    db.executescript('''create table if not exists office_email_deliveries(
        tenant text not null,job_id text not null,recipient text not null,subject text not null,
        status text not null,provider_id text not null,created_at text not null,
        primary key(tenant,job_id,recipient));
        create table if not exists approved_email_campaigns(message_id text primary key,tenant text not null);
        create table if not exists email_worker_state(name text primary key,value text not null);''')
    db.execute("insert into email_worker_state values('activated',?) on conflict(name) do nothing",(p.now_utc_text(),))
    db.commit()


def settings(tenant):
    row=p.platform_query_one("select payload from shared_records where tenant=? and kind='business_settings' and record_key='salon'",(tenant,))
    return json.loads(row['payload']) if row else {}


def management(tenant,subject,body,job_id):
    config=settings(tenant)
    if not config.get('email_reports_enabled'):return False,'Report emails are disabled.'
    try:recipients=email_delivery.addresses(config.get('management_report_emails',''))
    except ValueError as error:return False,str(error)
    if not recipients:return False,'Add management email addresses in Business Settings.'
    if not email_delivery.enabled():return False,'Hosted email delivery is not configured.'
    successful=0
    for recipient in recipients:
        db=p.get_platform_db()
        claimed=db.execute("insert into office_email_deliveries values(?,?,?,?, 'sending','',?) on conflict(tenant,job_id,recipient) do nothing",
                           (tenant,job_id,recipient,subject,p.now_utc_text()));db.commit()
        if claimed.rowcount!=1:
            prior=db.execute('select status from office_email_deliveries where tenant=? and job_id=? and recipient=?',(tenant,job_id,recipient)).fetchone()
            successful+=int(prior['status']=='accepted');continue
        try:
            key=hashlib.sha256((tenant+':'+job_id+':'+recipient).encode()).hexdigest()
            provider_id=email_delivery.send([recipient],subject,body,key=key)
            state='accepted';successful+=1
        except Exception:
            provider_id='';state='needs_review'
            p.app.logger.warning('Management email delivery needs review; no automatic resend')
        db.execute('update office_email_deliveries set status=?,provider_id=? where tenant=? and job_id=? and recipient=?',
                   (state,provider_id,tenant,job_id,recipient));db.commit()
    if successful==len(recipients):return True,'Email accepted for delivery to management.'
    return False,'One or more deliveries need review. Check Email delivery history before sending again.'


def scoped_management(subject,body):
    scope=g.cloud_office_scope
    return management(scope['tenant'],subject,body,'office:'+request.form.get('operation_id',''))


@bp.post('/v1/email/management')
def till_report():
    terminal=g.device_terminal;tenant=terminal['business_account_public_id']
    body=request.get_json(silent=True) or {}
    subject=body.get('subject','');text=body.get('body','');operation=body.get('operation_id','')
    if not isinstance(subject,str) or not isinstance(text,str) or not isinstance(operation,str):abort(400)
    if not 1<=len(operation)<=100 or not 1<=len(subject)<=200 or len(text)>60000 or '\n' in subject or '\r' in subject:abort(400)
    from salon_web import throttle
    throttle(tenant,'management-email:'+terminal['terminal_device_public_id'])
    ok,message=management(tenant,subject,text,'till:'+terminal['terminal_device_public_id']+':'+operation)
    return jsonify(ok=ok,message=message),200 if ok else 409


def daily(tenant,day):
    # Report-only projection: no UI rendering, request context, logos or local settings writes.
    import sqlite3
    import turnover_reports
    memory=sqlite3.connect(':memory:');memory.row_factory=sqlite3.Row
    memory.executescript('create table sites(id text,name text);create table transactions(created_at text,site_id text,customer_id text,status text,total_amount real,payment_method text,transaction_type text,notes text);')
    customers=p.platform_query_all('select customer_public_id,customer_number from cloud_customers where business_account_public_id=?',(tenant,))
    known={r['customer_public_id'] for r in customers};numbers={}
    for row in customers:numbers.setdefault(row['customer_number'],[]).append(row['customer_public_id'])
    try:
        for event in p.platform_query_all("select payload_json,occurred_at from cloud_sync_events where business_account_public_id=? and event_type='transaction.completed'",(tenant,)):
            payload=json.loads(event['payload_json']);customer=payload.get('customer_public_id')
            if not customer and payload.get('customer_number'):
                matches=numbers.get(str(payload['customer_number']),[]);customer=matches[0] if len(matches)==1 else None
            elif not customer:customer=p.make_cloud_customer_public_id(tenant,payload.get('customer_id'))
            memory.execute("insert into transactions values(?,?,?,'completed',?,?,?,?)",
                (event['occurred_at'],'',customer if customer in known else None,float(payload.get('total_amount') or 0),payload.get('payment_method','unknown'),payload.get('transaction_type','sale'),payload.get('notes','')))
        totals=next((r for r in turnover_reports.series(memory)['daily'] if r['day']==day.isoformat() and r['site']=='*'),{})
        body='\n'.join(['Daily management summary for '+day.isoformat(),
            'Revenue: GBP %.2f'%(totals.get('sales',0)/100),'Cash: GBP %.2f'%(totals.get('cash',0)/100),
            'Card: GBP %.2f'%(totals.get('card',0)/100),'Customers served: '+str(totals.get('customers',0)),
            'Existing-course visits: '+str(totals.get('course_visits',0)),'Completed transactions: '+str(totals.get('transactions',0)),
            '', 'Cloud report: activity received through the last successful till sync.'])
    finally:memory.close()
    return management(tenant,'Daily Summary - '+day.isoformat(),body,'daily:'+day.isoformat())


def tick():
    import marketing
    cutoff=(datetime.now(timezone.utc)-timedelta(minutes=15)).isoformat()
    db=p.get_platform_db()
    db.execute("update office_email_deliveries set status='needs_review' where status='sending' and created_at<?",(cutoff,))
    db.execute("update web_marketing_outbox set status='needs_review' where status='sending' and attempted_at<?",(cutoff,))
    db.commit()
    import course_notifications
    course_notifications.dispatch()
    if not email_delivery.enabled():return
    marketing.dispatch(25,approved_only=True)
    now=datetime.now(timezone.utc).astimezone(ZoneInfo('Europe/London'))
    day=now.date()-timedelta(days=1)
    for row in p.platform_query_all("select tenant,payload from shared_records where kind='business_settings' and record_key='salon'"):
        config=json.loads(row['payload'])
        if not config.get('email_reports_enabled'):continue
        try:
            if not email_delivery.addresses(config.get('management_report_emails','')):continue
        except ValueError:continue
        salon=p.platform_query_one('select * from cloud_business_accounts where business_account_public_id=?',(row['tenant'],))
        if not salon or not p.business_access_state(salon)[0]:continue
        if config.get('auto_email_shift_reports'):shifts(row['tenant'])
        if not config.get('auto_email_daily_reports') or (now.hour==0 and now.minute<10):continue
        if p.platform_query_one('select 1 from office_email_deliveries where tenant=? and job_id=?',(row['tenant'],'daily:'+day.isoformat())):continue
        daily(row['tenant'],day)


def shifts(tenant):
    activated=p.platform_query_one("select value from email_worker_state where name='activated'")['value']
    for row in p.platform_query_all('select * from remote_cash_sessions where tenant=?',(tenant,)):
        record=json.loads(row['record'])
        closed=record.get('closed_at')
        if record.get('status')!='closed' or not closed:continue
        try:
            closed_date=datetime.fromisoformat(closed.replace('Z','+00:00')).replace(tzinfo=timezone.utc)
            if closed_date<datetime.fromisoformat(activated.replace('Z','+00:00')).replace(tzinfo=timezone.utc):continue
        except ValueError:continue
        job='shift:'+row['device']+':'+str(row['local_id'])+':'+row['opened_at']
        if p.platform_query_one('select 1 from office_email_deliveries where tenant=? and job_id=?',(tenant,job)):continue
        terminal=p.platform_query_one('select terminal_name from cloud_terminal_registry where business_account_public_id=? and terminal_device_public_id=?',(tenant,row['device']))
        body='\n'.join(['Cash-up report', 'Till: '+(terminal['terminal_name'] if terminal else row['device']),
            'Opened: '+row['opened_at'],'Closed: '+closed]+[label+': GBP %.2f'%float(record.get(key) or 0) for key,label in
            [('opening_float','Opening float'),('expected_cash','Expected cash'),('counted_cash','Counted cash'),('variance','Variance')]])
        management(tenant,'Cash-up report - '+closed[:10],body,job)


def install(app):
    original=p.send_management_email
    def send(subject,body):
        if g.get('cloud_office_scope'):return scoped_management(subject,body)
        return original(subject,body)
    p.send_management_email=send
    guard=threading.Lock();started=False
    @app.before_request
    def start_worker():
        nonlocal started
        if started or app.testing:return
        import course_notifications
        if not email_delivery.enabled() and not course_notifications.configured():return
        with guard:
            if started:return
            started=True
            def run():
                while True:
                    try:
                        with app.app_context():
                            tick()
                            p.platform_execute("insert into email_worker_state values('last_check',?) on conflict(name) do update set value=excluded.value",(p.now_utc_text(),))
                            p.platform_execute("insert into email_worker_state values('last_error','') on conflict(name) do update set value=excluded.value")
                    except Exception as error:
                        app.logger.warning('Email worker paused after %s; will check again',type(error).__name__)
                        try:
                            with app.app_context():
                                p.platform_execute("insert into email_worker_state values('last_error',?) on conflict(name) do update set value=excluded.value",(type(error).__name__,))
                        except Exception:pass
                    time.sleep(60)
            threading.Thread(target=run,daemon=True,name='salonmax-email').start()
