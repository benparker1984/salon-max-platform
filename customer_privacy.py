"""Customer erasure journal, replica acknowledgements and financial-only redaction.

No erasure is run merely by installing this module. Requests are authenticated,
password-confirmed actions. IDs retained here prevent old copies resurrecting PII.
"""
import json
import re
import secrets
from datetime import datetime, timezone
from flask import Blueprint, abort, g, jsonify, request, session, url_for, redirect
from werkzeug.exceptions import Forbidden
import provider as p
from privacy_redaction import financial_payload

bp = Blueprint('privacy', __name__)
def ensure_schema(db):
    db.executescript('''
        create table if not exists customer_erasures (
            request_id text primary key,tenant text not null,customer_id text not null,
            customer_number text not null,receipt_hash text not null unique,
            requested_at text not null,cloud_erased_at text not null,
            completed_at text,external_reviewed_at text,journal_saved_at text,
            unique(tenant,customer_id));
        create table if not exists customer_erasure_acks (
            request_id text not null,device_id text not null,acknowledged_at text not null,
            primary key(request_id,device_id));
        create table if not exists salon_privacy_settings (
            tenant text primary key,controller_name text not null,controller_address text not null,
            controller_email text not null,reviewed_at text not null);
    ''')
    cols={r['name'] for r in db.execute("select * from pragma_table_info('customer_erasures')")}
    if 'journal_saved_at' not in cols:
        db.execute('alter table customer_erasures add column journal_saved_at text')


def init_schema():
    db=p.get_platform_db()
    ensure_schema(db)
    db.commit()


def now():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def salon_record(tenant):
    # Privacy notices and outstanding requests remain accessible after trading is
    # suspended; suspension must not hide an existing erasure status page.
    row=p.platform_query_one("select * from cloud_business_accounts where business_account_public_id=? and product_type='salon'",(tenant,))
    if not row:abort(404)
    return row


def owner_gate(salon,endpoint):
    import salon_web as web
    if session.get('platform_admin_authenticated') or session.get('salonmax_platform_authed'):return None
    tenant=salon['business_account_public_id']
    try:web.member(tenant,{'owner'})
    except Forbidden:
        if request.method!='GET':abort(403)
        session['privacy_return']=[tenant,endpoint]
        return web.page(salon=salon,mode='privacy-owner-login')
    return None


def lock(db,tenant):
    if p.postgres():
        db.raw.execute('select pg_advisory_xact_lock(hashtextextended(%s, 0))',(tenant,))


def erased(db,tenant,customer_id='',number=''):
    return db.execute('''select * from customer_erasures where tenant=? and
        ((customer_id=? and ?!='') or (customer_number=? and ?!=''))''',
        (tenant,customer_id,customer_id,number,number)).fetchone()


def event_customer(db,tenant,payload):
    if not isinstance(payload,dict):return None
    match=erased(db,tenant,str(payload.get('customer_public_id') or ''),str(payload.get('customer_number') or ''))
    if not match and payload.get('customer_id') is not None:
        match=erased(db,tenant,p.make_cloud_customer_public_id(tenant,payload['customer_id']))
    return match


def filter_incoming(db,tenant,payload):
    match=event_customer(db,tenant,payload)
    return financial_payload(payload,match['customer_id']) if match else payload


def remove_online_data(db,tenant,customer_id):
    if db.execute("select * from pragma_table_info('course_push_settings')").fetchone():
        db.execute('delete from course_push_deliveries where job_id in (select job_id from course_push_jobs where tenant=? and customer_id=?)',(tenant,customer_id))
        for table in ('course_push_devices','course_push_jobs','course_push_settings','course_push_tests'):
            db.execute('delete from '+table+' where tenant=? and customer_id=?',(tenant,customer_id))

    if db.execute("select * from pragma_table_info('staff_customer_links')").fetchone():
        db.execute('delete from staff_customer_links where tenant=? and customer_id=?', (tenant, customer_id))
    if db.execute("select * from pragma_table_info('backoffice_relay_jobs')").fetchone():
        db.execute('delete from backoffice_relay_jobs where tenant=?',(tenant,))
    if db.execute("select * from pragma_table_info('cloud_office_operations')").fetchone():
        for record in db.execute('select operation_id,details from cloud_office_operations where tenant=?',(tenant,)).fetchall():
            details=json.loads(record['details'])
            for field in ('reason','cash_up_notes'):details.pop(field,None)
            db.execute('update cloud_office_operations set details=? where tenant=? and operation_id=?',(json.dumps(details),tenant,record['operation_id']))
    ids=db.execute("select account_id,login from web_accounts where tenant=? and customer_id=? and role='customer'",(tenant,customer_id)).fetchall()
    for item in ids:
        from salon_web import digest
        for key in (item['login'],'customer-access:'+item['login'],'delete:'+item['account_id']):
            db.execute('delete from web_login_attempts where attempt_key=?',(digest(tenant+':'+key),))
        for table in ('web_customer_pairings','web_customer_profiles'):
            db.execute('delete from '+table+' where tenant=? and account_id=?',(tenant,item['account_id']))
        db.execute('delete from web_account_recovery where account_id=?',(item['account_id'],))
    db.execute("delete from web_accounts where tenant=? and customer_id=? and role='customer'",(tenant,customer_id))
    for table in ('web_marketing_consent','web_marketing_outbox','customer_qr_scans'):
        db.execute('delete from '+table+' where tenant=? and customer_id=?',(tenant,customer_id))
    # Unpaid pay-at-salon requests are not financial transactions.
    db.execute("delete from web_orders where tenant=? and customer_id=? and paid_at is null and stripe_account=''",(tenant,customer_id))


def scrub_cloud(db,tenant,customer_id):
    """Idempotent scrub. Keeps sums, IDs and idempotency keys, never contact data."""
    job=erased(db,tenant,customer_id)
    if not job:raise ValueError('An authenticated erasure journal entry is required.')
    remove_online_data(db,tenant,customer_id)
    db.execute('''update cloud_customers set first_name='Deleted',last_name='customer',
        email='',phone='',birthday='',postal_address='',notes='',marketing_opt_in=0,
        account_number='',status='archived',profile_synced_at=?,updated_at=current_timestamp
        where business_account_public_id=? and customer_public_id=?''',(job['cloud_erased_at'],tenant,customer_id))
    for table in ('cloud_customer_minute_ledger','cloud_customer_balance_ledger'):
        db.execute('update '+table+" set notes='',source_reference='' where business_account_public_id=? and customer_public_id=?",(tenant,customer_id))
    db.execute('delete from cloud_support_notes where business_account_public_id=? and customer_public_id=?',(tenant,customer_id))
    for event in db.execute('select id,payload_json from cloud_sync_events where business_account_public_id=?',(tenant,)).fetchall():
        payload=json.loads(event['payload_json'])
        match=event_customer(db,tenant,payload)
        if match and match['customer_id']==customer_id:
            safe=financial_payload(payload,customer_id)
            db.execute('update cloud_sync_events set payload_json=? where id=?',(json.dumps(safe),event['id']))


def start(db,tenant,account):
    import salon_web as web
    lock(db,tenant)
    if erased(db,tenant,account['customer_id']):raise ValueError('This account already has an erasure request.')
    customer=db.execute('select customer_number from cloud_customers where business_account_public_id=? and customer_public_id=?',(tenant,account['customer_id'])).fetchone()
    # Unlinked signups have no cloud customer record yet.
    number=customer['customer_number'] if customer else ''
    receipt=secrets.token_urlsafe(32)
    identifier=secrets.token_hex(16)
    stamp=now()
    db.execute('''insert into customer_erasures(request_id,tenant,customer_id,customer_number,
        receipt_hash,requested_at,cloud_erased_at) values(?,?,?,?,?,?,?)''',
        (identifier,tenant,account['customer_id'],number,web.digest(receipt),stamp,stamp))
    scrub_cloud(db,tenant,account['customer_id'])
    return receipt


def missing_devices(db,job):
    # Retired devices are still outstanding until they have acknowledged erasure:
    # retiring a terminal does not prove its disk was erased.
    return db.execute('''select t.terminal_device_public_id,t.terminal_name,t.management_status
        from cloud_terminal_registry t where t.business_account_public_id=? and not exists
        (select 1 from customer_erasure_acks a where a.request_id=? and a.device_id=t.terminal_device_public_id)''',
        (job['tenant'],job['request_id'])).fetchall()


def complete_if_ready(db,job):
    if job['external_reviewed_at'] and job['journal_saved_at'] and not missing_devices(db,job):
        db.execute('update customer_erasures set completed_at=coalesce(completed_at,?) where request_id=?',(now(),job['request_id']))


@bp.route('/v1/privacy/erasures',methods=['GET','POST'])
def device_erasures():
    terminal=g.device_terminal
    tenant,device=terminal['business_account_public_id'],terminal['terminal_device_public_id']
    db=p.get_platform_db();lock(db,tenant)
    if request.method=='POST':
        body=request.get_json(silent=True) or {}
        job=erased(db,tenant,str(body.get('customer_id') or ''))
        if not job or body.get('request_id')!=job['request_id'] or body.get('version')!=job['cloud_erased_at']:
            abort(400)
        db.execute('''insert into customer_erasure_acks values(?,?,?) on conflict(request_id,device_id)
            do update set acknowledged_at=excluded.acknowledged_at''',(job['request_id'],device,now()))
        complete_if_ready(db,job)
    jobs=db.execute('select request_id,customer_id,customer_number,cloud_erased_at from customer_erasures where tenant=?',(tenant,)).fetchall()
    db.commit()
    response=jsonify(ok=True,erasures=[dict(row) for row in jobs]);response.headers['Cache-Control']='no-store, private'
    return response


@bp.get('/salon/<tenant>/customer/deletion-status/<receipt>')
def deletion_status(tenant,receipt):
    import salon_web as web
    if not re.fullmatch(r'[A-Za-z0-9_-]{43}',receipt):abort(404)
    job=p.platform_query_one('select * from customer_erasures where tenant=? and receipt_hash=?',(tenant,web.digest(receipt)))
    if not job:abort(404)
    job=dict(job)
    if missing_devices(p.get_platform_db(),job):job['completed_at']=None
    return web.page(salon=salon_record(tenant),mode='erasure-status',job=job)


@bp.route('/salon/<tenant>/privacy-requests',methods=['GET','POST'])
def manage_requests(tenant):
    import salon_web as web
    salon=salon_record(tenant)
    gate=owner_gate(salon,'manage_requests')
    if gate is not None:return gate
    db=p.get_platform_db()
    if request.method=='POST':
        web.verify_csrf();lock(db,tenant)
        job=db.execute('select * from customer_erasures where tenant=? and request_id=?',(tenant,request.form.get('request_id',''))).fetchone()
        if not job or request.form.get('external_reviewed')!='yes':abort(400)
        db.execute('update customer_erasures set external_reviewed_at=? where request_id=?',(now(),job['request_id']))
        job=db.execute('select * from customer_erasures where request_id=?',(job['request_id'],)).fetchone()
        complete_if_ready(db,job);db.commit()
        return redirect(url_for('privacy.manage_requests',tenant=tenant),code=303)
    jobs=[]
    for job in db.execute('select * from customer_erasures where tenant=? order by requested_at desc',(tenant,)).fetchall():
        missing=missing_devices(db,job)
        jobs.append({**dict(job),'completed_at':None if missing else job['completed_at'],'missing':missing})
    return web.page(salon=salon,mode='erasure-requests',jobs=jobs)


@bp.route('/salon/<tenant>/privacy-settings',methods=['GET','POST'])
def privacy_settings(tenant):
    import salon_web as web
    salon=salon_record(tenant)
    gate=owner_gate(salon,'privacy_settings')
    if gate is not None:return gate
    error=None
    if request.method=='POST':
        web.verify_csrf()
        values={key:request.form.get(key,'').strip() for key in ('controller_name','controller_address','controller_email')}
        if (not all(values.values()) or len(values['controller_name'])>150 or len(values['controller_address'])>500 or
            len(values['controller_email'])>254 or not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',values['controller_email']) or
            request.form.get('reviewed')!='yes'):
            error='Enter the legal controller name, postal address and email, and confirm these contact details.'
        else:
            p.platform_execute('''insert into salon_privacy_settings values(?,?,?,?,?) on conflict(tenant)
                do update set controller_name=excluded.controller_name,controller_address=excluded.controller_address,
                controller_email=excluded.controller_email,reviewed_at=excluded.reviewed_at''',
                (tenant,values['controller_name'],values['controller_address'],values['controller_email'],now()))
            return redirect(url_for('privacy.privacy_settings',tenant=tenant),code=303)
    settings=p.platform_query_one('select * from salon_privacy_settings where tenant=?',(tenant,))
    return web.page(salon=salon,mode='privacy-settings',settings=settings or {},error=error)


def journal(db):
    return {'format':'salonmax-erasure-journal','version':1,'created_at':now(),
            'erasures':[dict(row) for row in db.execute('''select request_id,tenant,customer_id,receipt_hash,
                customer_number,requested_at,cloud_erased_at from customer_erasures order by tenant,request_id''').fetchall()]}


@bp.get('/platform/privacy/erasure-journal.json')
def export_journal():
    if not (session.get('platform_admin_authenticated') or session.get('salonmax_platform_authed')):abort(403)
    db=p.get_platform_db()
    db.execute('delete from web_login_attempts where expires<?',(now(),));db.commit()
    response=jsonify(journal(db))
    response.headers['Cache-Control']='no-store, private'
    return response


@bp.route('/platform/privacy/journal-ack',methods=['GET','POST'])
def journal_ack():
    import salon_web as web
    if not (session.get('platform_admin_authenticated') or session.get('salonmax_platform_authed')):abort(403)
    if request.method=='GET':
        response=jsonify(csrf=session.setdefault('salon_csrf',secrets.token_urlsafe(32)))
        response.headers['Cache-Control']='no-store, private'
        return response
    web.verify_csrf()
    try:ids=json.loads(request.form.get('request_ids',''))
    except ValueError:abort(400)
    if not isinstance(ids,list) or len(ids)>100000 or any(not isinstance(v,str) for v in ids):abort(400)
    db=p.get_platform_db()
    jobs=[db.execute('select * from customer_erasures where request_id=?',(identifier,)).fetchone() for identifier in sorted(set(ids))]
    for tenant in sorted({job['tenant'] for job in jobs if job}):lock(db,tenant)
    for job in jobs:
        if not job:continue
        identifier=job['request_id']
        db.execute('update customer_erasures set journal_saved_at=? where request_id=?',(now(),identifier))
        job=db.execute('select * from customer_erasures where request_id=?',(identifier,)).fetchone()
        complete_if_ready(db,job)
    db.commit()
    return jsonify(ok=True)


def replay_journal(db,packet):
    """Use only on a quarantined restore, before services resume. Never commits."""
    if packet.get('format')!='salonmax-erasure-journal' or packet.get('version')!=1 or not isinstance(packet.get('erasures'),list):
        raise ValueError('A current, independent deletion journal is required.')
    ensure_schema(db)
    for item in packet['erasures']:
        required=('request_id','tenant','customer_id','customer_number','requested_at','cloud_erased_at','receipt_hash')
        if not isinstance(item,dict) or any(not isinstance(item.get(k),str) for k in required):
            raise ValueError('Invalid deletion journal record')
        db.execute('''insert into customer_erasures(request_id,tenant,customer_id,customer_number,
            receipt_hash,requested_at,cloud_erased_at) values(?,?,?,?,?,?,?) on conflict(request_id) do nothing''',
            (item['request_id'],item['tenant'],item['customer_id'],item['customer_number'],
             item['receipt_hash'],item['requested_at'],item['cloud_erased_at']))
        saved=erased(db,item['tenant'],item['customer_id'])
        if not saved or any(saved[k]!=item[k] for k in required):raise ValueError('Deletion journal conflicts with this backup')
        scrub_cloud(db,item['tenant'],item['customer_id'])


def revision(tenant):
    import hashlib
    row=p.platform_query_one('select max(cloud_erased_at) as value from customer_erasures where tenant=?',(tenant,))
    return hashlib.sha256((tenant+':'+row['value']).encode()).hexdigest() if row and row['value'] else ''
