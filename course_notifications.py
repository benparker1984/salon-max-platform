"""Account-service push alerts. Separate consent, no financial writes, test-only by default."""
import base64
import hashlib
import json
import os
import re
import secrets
import time
from datetime import datetime,timezone,timedelta
from zoneinfo import ZoneInfo
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import ec,utils
from flask import Blueprint,abort,g,jsonify,request,session,redirect,url_for
import provider as p
import salon_web as web

bp=Blueprint('course_notifications',__name__)
TOPIC='uk.co.salonmax.portal'

def stamp(offset=0):
    return (datetime.now(timezone.utc)+timedelta(seconds=offset)).isoformat(timespec='microseconds')



def init_schema():
    db=p.get_platform_db()
    db.executescript('''create table if not exists course_push_settings(
        tenant text not null,customer_id text not null,enabled integer not null,updated_at text not null,
        primary key(tenant,customer_id));
        create table if not exists course_push_devices(
        installation text primary key,tenant text not null,customer_id text not null,account_id text not null,
        proof text not null,token_cipher text not null,environment text not null,updated_at text not null,token_hash text not null unique,bound_at text not null);
        create table if not exists course_push_tests(tenant text not null,customer_id text not null,
        primary key(tenant,customer_id));
        create table if not exists course_push_jobs(
        job_id text primary key,tenant text not null,customer_id text not null,source_id text not null,
        body text not null,is_test integer not null,created_at text not null,unique(tenant,customer_id,source_id));
        create table if not exists course_push_deliveries(
        job_id text not null,installation text not null,status text not null,attempted_at text not null,
        primary key(job_id,installation));
        create table if not exists course_push_state(name text primary key,value text not null);''')
    maximum=db.execute('select coalesce(max(id),0) as n from cloud_customer_minute_ledger').fetchone()['n']
    db.execute("insert into course_push_state values('ledger_baseline',?) on conflict(name) do nothing",(str(maximum),))
    db.commit()


def cipher():
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(('course-device:'+str(p.app.secret_key)).encode()).digest()))


def configured():
    return all(os.environ.get(k) for k in ('SALONMAX_APNS_PRIVATE_KEY','SALONMAX_APNS_KEY_ID','SALONMAX_APNS_TEAM_ID'))


def permitted(tenant,customer):
    return os.environ.get('SALONMAX_COURSE_PUSH_MODE','test')=='live' or bool(p.platform_query_one('select 1 from course_push_tests where tenant=? and customer_id=?',(tenant,customer)))


@bp.route('/salon/<tenant>/customer/notifications',methods=['GET','POST'])
def preferences(tenant):
    salon=web.tenant_record(tenant);account=web.member(tenant,{'customer'})
    customer=account['customer_id']
    if request.method=='POST':
        web.verify_csrf()
        if request.form.get('action')!='disable':abort(400)
        db=p.get_platform_db()
        db.execute('insert into course_push_settings values(?,?,0,?) on conflict(tenant,customer_id) do update set enabled=0,updated_at=excluded.updated_at',(tenant,customer,stamp()))
        db.execute('delete from course_push_devices where tenant=? and customer_id=?',(tenant,customer));db.commit()
        return redirect(url_for('course_notifications.preferences',tenant=tenant),303)
    saved=p.platform_query_one('select * from course_push_settings where tenant=? and customer_id=?',(tenant,customer))
    devices=p.platform_query_one('select count(*) as n from course_push_devices where tenant=? and customer_id=?',(tenant,customer))['n']
    return web.page(salon=salon,mode='course-notifications',push_enabled=bool(saved and saved['enabled']),push_devices=devices,push_test_mode=os.environ.get('SALONMAX_COURSE_PUSH_MODE','test')!='live')


@bp.post('/salon/<tenant>/customer/notifications/device')
def register(tenant):
    web.tenant_record(tenant);account=web.member(tenant,{'customer'})
    body=request.get_json(silent=True) or {}
    if not isinstance(body,dict):abort(400)
    csrf=session.get('salon_csrf','')
    import hmac
    if not csrf or not hmac.compare_digest(csrf,str(body.get('csrf',''))):abort(400)
    installation=body.get('installation','')
    if not isinstance(installation,str) or not re.fullmatch(r'[A-Za-z0-9-]{32,64}',installation):abort(400)
    db=p.get_platform_db();customer=account['customer_id']
    if body.get('revoke') is True:
        db.execute('delete from course_push_devices where installation=? and tenant=? and customer_id=?',(installation,tenant,customer));db.commit()
        return jsonify(ok=True,enabled=False)
    token=body.get('token','');environment=body.get('environment','')
    if not isinstance(token,str) or not re.fullmatch(r'[a-fA-F0-9]{64,256}',token) or environment not in {'sandbox','production'}:abort(400)
    customer_row=db.execute("select 1 from cloud_customers where business_account_public_id=? and customer_public_id=? and status='active'",(tenant,customer)).fetchone()
    if not customer_row:abort(403)
    saved=db.execute('select enabled from course_push_settings where tenant=? and customer_id=?',(tenant,customer)).fetchone()
    if body.get('enable') is True:
        db.execute('insert into course_push_settings values(?,?,1,?) on conflict(tenant,customer_id) do update set enabled=1,updated_at=excluded.updated_at',(tenant,customer,stamp()))
    elif not saved or not saved['enabled']:
        db.execute('delete from course_push_devices where installation=? and tenant=? and customer_id=?',(installation,tenant,customer));db.commit()
        return jsonify(ok=True,enabled=False)
    # One installation belongs to one authenticated account at a time.
    encrypted=cipher().encrypt(token.lower().encode()).decode()
    token_hash=hashlib.sha256((environment+':'+token.lower()).encode()).hexdigest()
    db.execute('delete from course_push_devices where token_hash=? and installation<>?',(token_hash,installation))
    db.execute('insert into course_push_devices values(?,?,?,?,?,?,?,?,?,?) on conflict(installation) do update set tenant=excluded.tenant,customer_id=excluded.customer_id,account_id=excluded.account_id,proof=excluded.proof,token_cipher=excluded.token_cipher,environment=excluded.environment,updated_at=excluded.updated_at,token_hash=excluded.token_hash,bound_at=case when course_push_devices.tenant=excluded.tenant and course_push_devices.account_id=excluded.account_id and course_push_devices.proof=excluded.proof then course_push_devices.bound_at else excluded.bound_at end',
        (installation,tenant,customer,account['account_id'],web.digest(account['password_hash'] or ''),encrypted,environment,stamp(),token_hash,stamp()))
    db.commit()
    response=jsonify(ok=True,enabled=True)
    response.set_cookie('salonmax_push_install',installation,secure=True,httponly=True,samesite='Lax',path='/salon/',max_age=365*86400)
    return response


def logout_current(tenant):
    installation=request.cookies.get('salonmax_push_install','')
    identity=session.get('salon_account')
    if installation and identity:
        p.platform_execute('delete from course_push_devices where installation=? and tenant=? and account_id=?',(installation,tenant,identity))


def usage_text(minutes,occurred_at,is_test=False):
    moment=datetime.fromisoformat(occurred_at.replace('Z','+00:00'))
    if moment.tzinfo is None:moment=moment.replace(tzinfo=timezone.utc)
    local=moment.astimezone(ZoneInfo('Europe/London'))
    today=datetime.now(timezone.utc).astimezone(ZoneInfo('Europe/London')).date()
    date_label='today' if local.date()==today else local.strftime('%d %b %Y')
    clock=local.strftime('%I:%M%p').lstrip('0').lower()
    text=f'{minutes} course minute'+('s' if minutes!=1 else '')+f' used {date_label} at {clock}.'
    return ('TEST · '+text+' No minutes deducted.') if is_test else text


def enqueue(tenant,customer,source,minutes,occurred_at,is_test=False):
    if not permitted(tenant,customer):return False
    saved=p.platform_query_one('select * from course_push_settings where tenant=? and customer_id=?',(tenant,customer))
    if not saved or not saved['enabled']:return False
    if not is_test:
        occurred=datetime.fromisoformat(occurred_at.replace('Z','+00:00'))
        if occurred.tzinfo is None:occurred=occurred.replace(tzinfo=timezone.utc)
        if occurred<datetime.fromisoformat(saved['updated_at'].replace('Z','+00:00')).replace(microsecond=0):return False
    changed=p.get_platform_db().execute('insert into course_push_jobs values(?,?,?,?,?,?,?) on conflict(tenant,customer_id,source_id) do nothing',
        (secrets.token_hex(20),tenant,customer,source,usage_text(minutes,occurred_at,is_test),int(is_test),stamp()))
    p.get_platform_db().commit();return changed.rowcount==1


def capture():
    baseline=int(p.platform_query_one("select value from course_push_state where name='ledger_baseline'")['value'])
    # Never debit balances here. Only committed deductions can create a job.
    for row in p.platform_query_all("select * from cloud_customer_minute_ledger where id>? and entry_type='minutes_redeemed' and delta_minutes<0 order by id",(baseline,)):
        enqueue(row['business_account_public_id'],row['customer_public_id'],'ledger:'+str(row['id']),-int(row['delta_minutes']),row['created_at'])


def provider_token():
    def encode(data):return base64.urlsafe_b64encode(data).rstrip(b'=').decode()
    header=encode(json.dumps(dict(alg='ES256',kid=os.environ['SALONMAX_APNS_KEY_ID']),separators=(',',':')).encode())
    claims=encode(json.dumps(dict(iss=os.environ['SALONMAX_APNS_TEAM_ID'],iat=int(time.time())),separators=(',',':')).encode())
    message=(header+'.'+claims).encode()
    key=serialization.load_pem_private_key(os.environ['SALONMAX_APNS_PRIVATE_KEY'].replace('\\n','\n').encode(),password=None)
    r,s=utils.decode_dss_signature(key.sign(message,ec.ECDSA(hashes.SHA256())))
    return header+'.'+claims+'.'+encode(r.to_bytes(32,'big')+s.to_bytes(32,'big'))


def send(device,job):
    import httpx
    token=cipher().decrypt(device['token_cipher'].encode()).decode()
    host='api.sandbox.push.apple.com' if device['environment']=='sandbox' else 'api.push.apple.com'
    salon=p.platform_query_one('select business_name from cloud_business_accounts where business_account_public_id=?',(job['tenant'],))
    payload={'aps':{'alert':{'title':(salon['business_name'] if salon else 'Salon Max')+' · Course used','body':job['body']},'sound':'default'},
        'salonmax':{'tenant':job['tenant'],'path':'/salon/'+job['tenant']+'/customer/history'}}
    headers={'authorization':'bearer '+provider_token(),'apns-topic':TOPIC,'apns-push-type':'alert','apns-priority':'10',
        'apns-expiration':str(int(time.time())+3600),'apns-collapse-id':job['job_id']}
    with httpx.Client(http2=True,timeout=12) as client:
        response=client.post('https://'+host+'/3/device/'+token,json=payload,headers=headers)
    if response.status_code==200:return 'accepted'
    reason=response.json().get('reason','')
    if response.status_code==410 or reason in {'BadDeviceToken','DeviceTokenNotForTopic','Unregistered'}:
        p.platform_execute('delete from course_push_devices where installation=? and token_cipher=?',(device['installation'],device['token_cipher']))
        return 'invalid_device'
    return 'needs_review'


def dispatch():
    if not configured():return
    capture()
    cutoff=stamp(-3600)
    for job in p.platform_query_all('''select j.* from course_push_jobs j where j.created_at>=? and exists(select 1 from course_push_devices d where d.tenant=j.tenant and d.customer_id=j.customer_id and d.bound_at<=j.created_at and not exists(select 1 from course_push_deliveries sent where sent.job_id=j.job_id and sent.installation=d.installation)) order by j.created_at limit 100''',(cutoff,)):
        if not permitted(job['tenant'],job['customer_id']):continue
        saved=p.platform_query_one('select enabled,updated_at from course_push_settings where tenant=? and customer_id=?',(job['tenant'],job['customer_id']))
        for device in p.platform_query_all('select * from course_push_devices where tenant=? and customer_id=? and bound_at<=?',(job['tenant'],job['customer_id'],job['created_at'])):
            db=p.get_platform_db()
            claimed=db.execute("insert into course_push_deliveries values(?,?,'sending',?) on conflict(job_id,installation) do nothing",(job['job_id'],device['installation'],stamp()));db.commit()
            if claimed.rowcount!=1:continue
            account=p.platform_query_one("select * from web_accounts where tenant=? and customer_id=? and account_id=? and role='customer' and disabled=0",(job['tenant'],job['customer_id'],device['account_id']))
            active=p.platform_query_one("select 1 from cloud_customers where business_account_public_id=? and customer_public_id=? and status='active'",(job['tenant'],job['customer_id']))
            from customer_privacy import erased
            if not saved or not saved['enabled'] or saved['updated_at']>job['created_at'] or not account or not active or erased(db,job['tenant'],job['customer_id']) or web.digest(account['password_hash'] or '')!=device['proof']:
                status='suppressed'
            else:
                try:status=send(device,job)
                except Exception:status='needs_review'
            db.execute('update course_push_deliveries set status=? where job_id=? and installation=?',(status,job['job_id'],device['installation']));db.commit()
