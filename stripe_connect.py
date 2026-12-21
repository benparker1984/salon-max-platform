"""Owner-authorised, tenant-scoped links to existing independent Stripe merchants."""
import hashlib
import hmac
import json
import os
import re
import secrets
from urllib.parse import urlencode

import stripe
from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for
from werkzeug.exceptions import Forbidden

import provider as p
import salon_web as web
from storage import postgres

bp=Blueprint('stripe_connect',__name__)
ORIGIN='https://www.salonmax.co.uk'
CALLBACK=ORIGIN+'/salon/stripe-connect/callback'
# Explicit owner requirement: this existing merchant may serve Ultra Violet ONLY.
ULTRA_VIOLET_MERCHANT='acct_1UpA28DXnxK2wbH1'
ULTRA_VIOLET_TENANT='biz_ultra_violet_2'


def init_schema():
    db=p.get_platform_db()
    db.executescript('''
        create table if not exists stripe_business_connections (
            tenant text not null, mode text not null, account_id text not null,
            platform_id text not null, display_name text not null, status text not null,
            enabled integer not null default 0, connected_by text not null, updated_at text not null,
            primary key(tenant,mode), unique(mode,account_id)
        );
        create table if not exists stripe_connect_attempts (
            state_hash text primary key,tenant text not null,actor text not null,
            browser_hash text not null,platform_id text not null,mode text not null,
            expires_at text not null,used_at text
        );
        create table if not exists stripe_owner_links (
            token_hash text primary key,tenant text not null,staff_key text not null,
            staff_proof text not null,device text not null,expires_at text not null,used_at text
        );
        create table if not exists stripe_owner_grants (
            grant_hash text primary key,tenant text not null,staff_key text not null,
            staff_proof text not null,device text not null,expires_at text not null
        );
        create table if not exists stripe_checkout_activation_audit (
            tenant text not null, mode text not null, account_id text not null,
            actor text not null, enabled integer not null, changed_at text not null
        );
    ''');db.commit()


def digest(value):return hashlib.sha256(value.encode()).hexdigest()


def configuration():
    mode=os.environ.get('SALONMAX_STRIPE_MODE','test')
    platform=os.environ.get('SALONMAX_STRIPE_PLATFORM_ACCOUNT_ID','')
    key=os.environ.get('SALONMAX_STRIPE_SECRET_KEY','')
    client_id=os.environ.get('SALONMAX_STRIPE_CONNECT_CLIENT_ID','')
    if (mode not in {'test','live'} or not re.fullmatch(r'acct_[A-Za-z0-9]+',platform)
            or platform==ULTRA_VIOLET_MERCHANT or not re.fullmatch(r'ca_[A-Za-z0-9]+',client_id)
            or not key.startswith(('rk_'+mode+'_','sk_'+mode+'_'))):return None
    # A merchant already assigned to a business must never become the platform.
    if p.platform_query_one('select 1 from stripe_business_connections where account_id=?',(platform,)):
        return None
    return dict(mode=mode,platform_id=platform,key=key,client_id=client_id)


def sdk(config=None):
    config=config or configuration()
    if not config:raise ValueError('Platform payment setup is incomplete.')
    return stripe.StripeClient(config['key'],stripe_version='2026-12-16.endive',max_network_retries=1,
                               http_client=stripe.RequestsClient(timeout=8))


def as_dict(value):return value if isinstance(value,dict) else value.to_dict()


def check_platform(config):
    account=as_dict(sdk(config).v1.accounts.retrieve(config['platform_id']))
    if account.get('id')!=config['platform_id'] or account.get('id')==ULTRA_VIOLET_MERCHANT:
        raise ValueError('Platform identity could not be verified.')


def merchant(account_id,config):
    if account_id==config['platform_id']:raise ValueError('A platform cannot be its own salon merchant.')
    data=as_dict(sdk(config).v2.core.accounts.retrieve(account_id,params={'include':['configuration.merchant']}))
    if data.get('id')!=account_id:raise ValueError('Merchant identity could not be verified.')
    capability=(((data.get('configuration') or {}).get('merchant') or {}).get('capabilities') or {}).get('card_payments') or {}
    return dict(display_name=str(data.get('display_name') or 'Stripe account')[:160],
                status='ready' if capability.get('status')=='active' else 'needs_attention')


def connection(tenant):
    return p.platform_query_one('select * from stripe_business_connections where tenant=? and mode=?',
                               (tenant,os.environ.get('SALONMAX_STRIPE_MODE','test')))


def status(tenant):
    from checkout import release_ready
    config=configuration();row=connection(tenant)
    return dict(platform_ready=bool(config),mode=os.environ.get('SALONMAX_STRIPE_MODE','test'),
                connected=bool(row and row['status'] not in {'disconnected','revoked'}),
                display_name=row['display_name'] if row else '',
                account_id=row['account_id'] if row else '',state=row['status'] if row else 'not_connected',
                enabled=bool(row and row['enabled'] and release_ready(tenant)),
                checkout_ready=release_ready(tenant),updated_at=row['updated_at'] if row else '')


def staff_owner(tenant,key,proof=None):
    row=p.platform_query_one("select payload from shared_records where tenant=? and kind='staff_users' and record_key=?",(tenant,key))
    fields=json.loads(row['payload']) if row else {}
    actual=digest(json.dumps(fields,sort_keys=True))
    if (not fields.get('is_active') or fields.get('role')!='owner'
            or (proof is not None and not hmac.compare_digest(proof,actual))):abort(403)
    return fields,actual


def owner(tenant):
    try:return 'web:'+web.member(tenant,{'owner'})['account_id']
    except Forbidden:pass
    token=session.get('stripe_owner_grants',{}).get(tenant,'')
    if not isinstance(token,str):abort(403)
    grant=p.platform_query_one('select * from stripe_owner_grants where grant_hash=? and tenant=? and expires_at>?',
                              (digest(token),tenant,web.stamp()))
    if not grant:abort(403)
    staff_owner(tenant,grant['staff_key'],grant['staff_proof'])
    licence=p.platform_query_one('''select licence_status from cloud_device_licences
        where business_account_public_id=? and terminal_device_public_id=?''',(tenant,grant['device']))
    if not licence or licence['licence_status']!='active':abort(403)
    return 'till-owner:'+grant['staff_key']


def clear_grant(tenant):
    grants=dict(session.get('stripe_owner_grants',{}));token=grants.pop(tenant,None)
    session['stripe_owner_grants']=grants
    session.pop('stripe_connect_browser',None)
    if isinstance(token,str):
        p.platform_execute('delete from stripe_owner_grants where tenant=? and grant_hash=?',(tenant,digest(token)))


def office_url(tenant):
    row=p.platform_query_one('select slug from web_backoffices where tenant=?',(tenant,))
    return url_for('cloud_office.page',slug=row['slug'],path='payments') if row else url_for('stripe_connect.page',tenant=tenant)


def render_page(tenant,*,base='stripe_payments_shell.html'):
    owner(tenant)
    context={}
    if g.get('cloud_office_scope'):
        from cloud_office import office_url as scoped_url
        scope=g.cloud_office_scope
        context.update(url_for=scoped_url,cloud_office=scope,salon_tenant=tenant,notice='',privacy_revision=scope['privacy_revision'])
    return p.app.make_response(render_template('stripe_payments.html',payments=status(tenant),**context,
        payments_tenant=tenant,payments_salon=web.tenant_record(tenant),payments_base=base,
        payments_csrf=session.setdefault('salon_csrf',secrets.token_urlsafe(32))))


@bp.get('/salon/<tenant>/payments')
def page(tenant):
    actor=owner(tenant)
    target=office_url(tenant)
    if actor.startswith('web:') and target!=url_for('stripe_connect.page',tenant=tenant):
        return redirect(target,303)
    return render_page(tenant)


@bp.post('/salon/<tenant>/payments/connect')
def start(tenant):
    actor=owner(tenant);web.verify_csrf();web.throttle(tenant,'stripe-connect:'+actor)
    config=configuration()
    if not config:abort(503,'Online payment setup is not available yet. Contact Salon Max support.')
    current=connection(tenant)
    if current and current['status'] not in {'disconnected','revoked'}:
        abort(409,'This business already has a Stripe connection. Review it before connecting another account.')
    try:check_platform(config)
    except (stripe.StripeError,ValueError):abort(503,'The payment platform could not be verified. Contact Salon Max support.')
    browser=session.setdefault('stripe_connect_browser',secrets.token_urlsafe(32))
    state=secrets.token_urlsafe(32)
    p.platform_execute('''insert into stripe_connect_attempts
        (state_hash,tenant,actor,browser_hash,platform_id,mode,expires_at) values (?,?,?,?,?,?,?)''',
        (digest(state),tenant,actor,digest(browser),config['platform_id'],config['mode'],web.stamp(600)))
    return redirect('https://connect.stripe.com/oauth/authorize?'+urlencode(dict(
        response_type='code',client_id=config['client_id'],scope='read_write',redirect_uri=CALLBACK,state=state)),303)


@bp.post('/salon/<tenant>/payments/end-access')
def end_access(tenant):
    owner(tenant);web.verify_csrf();web.clear_team_session(tenant)
    return p.app.make_response(render_template('stripe_payments_closed.html'))


@bp.get('/salon/stripe-connect/callback')
def callback():
    state=request.args.get('state','')
    if not re.fullmatch(r'[A-Za-z0-9_-]{43}',state):abort(400)
    db=p.get_platform_db()
    attempt=db.execute('select * from stripe_connect_attempts where state_hash=?',(digest(state),)).fetchone()
    if not attempt:abort(400)
    tenant=attempt['tenant'];actor=owner(tenant);config=configuration()
    if (not config or actor!=attempt['actor'] or config['platform_id']!=attempt['platform_id']
            or config['mode']!=attempt['mode']
            or not hmac.compare_digest(digest(session.get('stripe_connect_browser','')),attempt['browser_hash'])):abort(403)
    claimed=db.execute('update stripe_connect_attempts set used_at=? where state_hash=? and used_at is null and expires_at>?',
                       (web.stamp(),digest(state),web.stamp()))
    if claimed.rowcount!=1:abort(400,'This connection link has expired or was already used. Start again.')
    db.commit()
    target=office_url(tenant) if actor.startswith('web:') else url_for('stripe_connect.page',tenant=tenant)
    if request.args.get('error'):
        flash('Stripe connection cancelled. Your existing payment setup has not changed.','stripe-connect')
        return redirect(target,303)
    code=request.args.get('code','')
    if not code or len(code)>2048:abort(400)
    try:
        check_platform(config)
        result=as_dict(sdk(config).oauth.token({'grant_type':'authorization_code','code':code}))
        account_id=result.get('stripe_user_id','')
        if (not isinstance(account_id,str) or not re.fullmatch(r'acct_[A-Za-z0-9]+',account_id)
                or result.get('scope')!='read_write' or type(result.get('livemode')) is not bool
                or result['livemode']!=(config['mode']=='live') or account_id==config['platform_id']
                or (account_id==ULTRA_VIOLET_MERCHANT and tenant!=ULTRA_VIOLET_TENANT)):
            raise ValueError('Merchant account does not match this business.')
        details=merchant(account_id,config)
        if postgres():db.raw.execute('select pg_advisory_xact_lock(hashtextextended(%s,0))',('stripe-account-links',))
        other=db.execute('select tenant from stripe_business_connections where mode=? and account_id=?',
                         (config['mode'],account_id)).fetchone()
        current=db.execute('select * from stripe_business_connections where tenant=? and mode=?',(tenant,config['mode'])).fetchone()
        if other and other['tenant']!=tenant:raise ValueError('This Stripe account already belongs to another business.')
        if current and current['status'] not in {'disconnected','revoked'} and current['account_id']!=account_id:
            raise ValueError('This business already has a different connection.')
        db.execute('''insert into stripe_business_connections
            (tenant,mode,account_id,platform_id,display_name,status,enabled,connected_by,updated_at)
            values (?,?,?,?,?,?,0,?,?) on conflict(tenant,mode) do update set
            account_id=excluded.account_id,platform_id=excluded.platform_id,display_name=excluded.display_name,
            status=excluded.status,enabled=0,connected_by=excluded.connected_by,updated_at=excluded.updated_at''',
            (tenant,config['mode'],account_id,config['platform_id'],details['display_name'],details['status'],actor,web.stamp()))
        db.commit()
        flash('Stripe connected to this business. Online checkout remains disabled until payment testing is complete.','stripe-connect')
    except (stripe.StripeError,ValueError):
        db.rollback()
        flash('The Stripe connection could not be confirmed for this business. Check the account and try again, or contact Salon Max support.','stripe-connect')
    return redirect(target,303)


@bp.post('/salon/<tenant>/payments/refresh')
def refresh(tenant):
    actor=owner(tenant);web.verify_csrf();config=configuration();row=connection(tenant)
    if not config or not row or row['status'] in {'disconnected','revoked'} or row['platform_id']!=config['platform_id']:abort(409)
    try:
        check_platform(config);details=merchant(row['account_id'],config)
        p.platform_execute('''update stripe_business_connections set display_name=?,status=?,updated_at=?
            where tenant=? and mode=? and account_id=?''',
            (details['display_name'],details['status'],web.stamp(),tenant,config['mode'],row['account_id']))
        flash('Stripe account status refreshed.','stripe-connect')
    except (stripe.StripeError,ValueError):
        p.platform_execute('update stripe_business_connections set status=?,enabled=0,updated_at=? where tenant=? and mode=?',
                           ('unavailable',web.stamp(),tenant,config['mode']))
        flash('Stripe could not verify this account. New online payments are disabled until it is checked.','stripe-connect')
    return redirect(office_url(tenant) if actor.startswith('web:') else url_for('stripe_connect.page',tenant=tenant),303)


@bp.post('/salon/<tenant>/payments/disconnect')
def disconnect(tenant):
    actor=owner(tenant);web.verify_csrf()
    if request.form.get('confirm')!='disconnect':abort(400)
    # Locally stop new payments first. Preserve the account/order audit for reconciliation.
    config=configuration();row=connection(tenant)
    if row:
        p.platform_execute("update stripe_business_connections set enabled=0,status='disconnected',updated_at=? where tenant=? and mode=?",
                           (web.stamp(),tenant,os.environ.get('SALONMAX_STRIPE_MODE','test')))
        if config:
            try:sdk(config).oauth.deauthorize({'client_id':config['client_id'],'stripe_user_id':row['account_id']})
            except stripe.StripeError:
                flash('New online payments are disabled. Also remove Salon Max access in Stripe if Stripe could not confirm disconnection.','stripe-connect')
    flash('This business is disconnected from online checkout. Existing orders and minute records are retained.','stripe-connect')
    return redirect(office_url(tenant) if actor.startswith('web:') else url_for('stripe_connect.page',tenant=tenant),303)


@bp.post('/salon/<tenant>/payments/checkout')
def toggle_checkout(tenant):
    actor=owner(tenant);web.verify_csrf();config=configuration();row=connection(tenant)
    action=request.form.get('action')
    if action not in {'enable','disable'}:abort(400)
    if not config or not row or row['platform_id']!=config['platform_id']:abort(409)
    if action=='enable':
        from checkout import release_ready
        if not release_ready(tenant):abort(409,'Payment launch checks are not complete yet.')
        if request.form.get('confirm')!='enable':abort(400,'Confirm online payments for this business.')
        if row['status'] in {'revoked','disconnected'}:abort(409)
        try:
            check_platform(config)
            if merchant(row['account_id'],config)['status']!='ready':abort(409,'Complete the Stripe account requirements first.')
        except (stripe.StripeError,ValueError):abort(503,'Stripe could not verify this business.')
    db=p.get_platform_db()
    if postgres():db.raw.execute('select pg_advisory_xact_lock(hashtextextended(%s,0))',(tenant,))
    changed=db.execute('''update stripe_business_connections set enabled=?,updated_at=?
        where tenant=? and mode=? and account_id=? and platform_id=?
        and status not in ('revoked','disconnected')''',
        (int(action=='enable'),web.stamp(),tenant,config['mode'],row['account_id'],config['platform_id']))
    if changed.rowcount!=1:abort(409)
    db.execute('insert into stripe_checkout_activation_audit values (?,?,?,?,?,?)',
        (tenant,config['mode'],row['account_id'],actor,int(action=='enable'),web.stamp()))
    db.commit();flash('Online payments enabled for this business.' if action=='enable' else 'New online payments paused. Existing purchases are retained.','stripe-connect')
    return redirect(office_url(tenant) if actor.startswith('web:') else url_for('stripe_connect.page',tenant=tenant),303)


@bp.get('/v1/stripe-connect/status')
def device_status():
    tenant=g.device_terminal['business_account_public_id']
    return dict(ok=True,tenant=tenant,payments=status(tenant))


@bp.post('/salon/stripe-connect/webhook')
def account_webhook():
    secret=os.environ.get('SALONMAX_STRIPE_CONNECT_WEBHOOK_SECRET','')
    if not secret:abort(503)
    try:event=as_dict(stripe.Webhook.construct_event(request.get_data(),request.headers.get('Stripe-Signature',''),secret))
    except (ValueError,stripe.SignatureVerificationError):abort(400)
    if event.get('type') not in {'account.application.deauthorized','account.updated'}:return '',204
    account=event.get('account');live=event.get('livemode')
    if not isinstance(account,str) or type(live) is not bool:abort(400)
    mode='live' if live else 'test'
    row=p.platform_query_one('select * from stripe_business_connections where mode=? and account_id=?',(mode,account))
    if not row:return '',204
    if event['type']=='account.application.deauthorized':
        p.platform_execute("update stripe_business_connections set status='revoked',enabled=0,updated_at=? where tenant=? and mode=?",
                           (web.stamp(),row['tenant'],mode))
    elif row['status'] not in {'revoked','disconnected'}:
        config=configuration()
        if not config or config['mode']!=mode or config['platform_id']!=row['platform_id']:abort(503)
        try:details=merchant(account,config)
        except (stripe.StripeError,ValueError):abort(503)
        p.platform_execute('''update stripe_business_connections set status=?,display_name=?,
            enabled=case when ?='ready' then enabled else 0 end,updated_at=?
            where tenant=? and mode=? and status not in ('revoked','disconnected')''',
            (details['status'],details['display_name'],details['status'],web.stamp(),row['tenant'],mode))
    return '',204


@bp.post('/v1/stripe-connect/owner-link')
def device_owner_link():
    tenant=g.device_terminal['business_account_public_id'];device=g.device_terminal['terminal_device_public_id']
    body=request.get_json(silent=True) or {};pin=body.get('pin_code','')
    if not isinstance(pin,str) or not re.fullmatch(r'[0-9]{4,12}',pin):abort(400)
    web.throttle(tenant,'stripe-connect-pin:'+device)
    for row in p.platform_query_all("select record_key,payload from shared_records where tenant=? and kind='staff_users'",(tenant,)):
        fields=json.loads(row['payload'])
        if (fields.get('role')=='owner' and fields.get('is_active')
                and hmac.compare_digest(str(fields.get('pin_code','')),pin)):
            token=secrets.token_urlsafe(32)
            p.platform_execute('''insert into stripe_owner_links
                (token_hash,tenant,staff_key,staff_proof,device,expires_at) values (?,?,?,?,?,?)''',
                (digest(token),tenant,row['record_key'],digest(json.dumps(fields,sort_keys=True)),device,web.stamp(300)))
            return dict(ok=True,tenant=tenant,url=ORIGIN+url_for('stripe_connect.device_entry',tenant=tenant,token=token))
    abort(403,'An active owner PIN is required.')


@bp.get('/salon/<tenant>/payments/device-entry')
def device_entry(tenant):
    token=request.args.get('token','')
    if not re.fullmatch(r'[A-Za-z0-9_-]{43}',token):abort(400)
    db=p.get_platform_db()
    row=db.execute('select * from stripe_owner_links where tenant=? and token_hash=?',(tenant,digest(token))).fetchone()
    if not row:abort(403)
    staff_owner(tenant,row['staff_key'],row['staff_proof'])
    if db.execute('update stripe_owner_links set used_at=? where token_hash=? and used_at is null and expires_at>?',
                  (web.stamp(),digest(token),web.stamp())).rowcount!=1:abort(403)
    grant=secrets.token_urlsafe(32)
    db.execute('insert into stripe_owner_grants values (?,?,?,?,?,?)',
               (digest(grant),tenant,row['staff_key'],row['staff_proof'],row['device'],web.stamp(900)))
    db.commit();grants=dict(session.get('stripe_owner_grants',{}));grants[tenant]=grant;session['stripe_owner_grants']=grants
    return redirect(url_for('stripe_connect.page',tenant=tenant),303)


@bp.after_request
def private(response):
    response.headers.update({'Cache-Control':'no-store, private','Referrer-Policy':'no-referrer','X-Content-Type-Options':'nosniff'})
    return response


def checkout_account(tenant):
    """Only a verified, explicitly enabled merchant link can receive a new sale."""
    config=configuration();row=connection(tenant)
    if (not config or not row or not row['enabled'] or row['status']!='ready'
            or row['platform_id']!=config['platform_id'] or row['account_id']==config['platform_id']
            or (row['account_id']==ULTRA_VIOLET_MERCHANT and tenant!=ULTRA_VIOLET_TENANT)):
        return None
    return row['account_id']
