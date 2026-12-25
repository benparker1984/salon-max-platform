"""Private, one-use staff-verified account handovers; legacy approvals stay supported."""
import base64
import hmac
import io
import json
import re
import secrets

from flask import Blueprint, abort, flash, g, jsonify, redirect, request, session, url_for
import provider as p
import salon_web as web
import storage

bp = Blueprint('customer_linking', __name__)


def init_schema():
    p.platform_execute('''create table if not exists staff_customer_links (
        link_id text primary key, tenant text not null, customer_id text not null,
        source text not null, created_at text not null, expires_at text not null,
        claimed_account text references web_accounts(account_id) on delete cascade,
        claimed_at text, approved_at text, revoked_at text)''')
    db=p.get_platform_db()
    columns={row['name'] for row in db.execute("select * from pragma_table_info('staff_customer_links')")}
    for name in ('verified_at','verified_by','opened_at'):
        if name not in columns:db.execute('alter table staff_customer_links add column '+name+' text')
    db.commit()


def customer(db, tenant, cid, *, lock=False):
    row = db.execute('''select * from cloud_customers c where business_account_public_id=?
        and customer_public_id=? and status='active'
        and not exists(select 1 from customer_erasures e where e.tenant=c.business_account_public_id
                       and e.customer_id=c.customer_public_id)''' + (' for update' if lock and storage.postgres() else ''), (tenant, cid)).fetchone()
    if not row:
        abort(404)
    return row


def mint(db, tenant, cid, source, *, verified=False, actor=None):
    record = customer(db, tenant, cid)
    if not web.valid_birth_date(record['birthday']):
        abort(409, 'A valid saved date of birth is required. Staff must verify and correct the salon record in back office first.')
    if db.execute('select 1 from web_accounts where tenant=? and customer_id=?', (tenant, cid)).fetchone():
        abort(409, 'This salon account already has online access. Use sign-in or password reset instead.')
    token = secrets.token_urlsafe(32)
    identity = web.digest(token)
    db.execute('''update staff_customer_links set revoked_at=? where tenant=? and customer_id=?
                  and approved_at is null and revoked_at is null''', (web.stamp(), tenant, cid))
    db.execute('''insert into staff_customer_links(link_id,tenant,customer_id,source,created_at,expires_at)
                  values(?,?,?,?,?,?)''', (identity, tenant, cid, source, web.stamp(), web.stamp(600)))
    if verified is True:
        if not actor:raise ValueError('A verified staff actor is required.')
        db.execute('update staff_customer_links set verified_at=?,verified_by=? where link_id=?',
                   (web.stamp(),actor,identity))
    address = 'https://www.salonmax.co.uk/salon/' + tenant + '/customer/link-account/' + token
    import qrcode
    from qrcode.image.pure import PyPNGImage
    output = io.BytesIO()
    # Use the declared pure-Python PNG backend, regardless of local Pillow installs.
    qrcode.make(address, border=4, image_factory=PyPNGImage).save(output)
    import staff_audit
    staff_audit.record(db,tenant,'qr-issued:'+identity,cid,'QR issued',actor or source,
                       'Till' if source.startswith('term_') else 'Back office')
    db.commit()
    return dict(link_id=identity, qr_png=base64.b64encode(output.getvalue()).decode(), expires_at=web.stamp(600))


def read_link(db, tenant, identity, *, source=None, cid=None, lock=False):
    if not isinstance(identity, str) or not re.fullmatch('[a-f0-9]{64}', identity):
        abort(404)
    row = db.execute('select * from staff_customer_links where tenant=? and link_id=?' +
                     (' for update' if lock and storage.postgres() else ''), (tenant, identity)).fetchone()
    if not row or (source is not None and row['source'] != source) or (cid is not None and row['customer_id'] != cid):
        abort(404)
    if row['revoked_at'] or row['expires_at'] <= web.stamp():
        abort(410, 'This linking code has expired. Ask staff for a new code.')
    customer(db, tenant, row['customer_id'])
    return row


def status(db, tenant, row):
    account = db.execute('''select a.login,w.full_name,w.birthday from web_accounts a join web_customer_profiles w
        on w.tenant=a.tenant and w.account_id=a.account_id
        where a.tenant=? and a.account_id=? and a.role='customer' and a.disabled=0''',
        (tenant, row['claimed_account'])).fetchone() if row['claimed_account'] else None
    return dict(link_id=row['link_id'], expires_at=row['expires_at'],
                state='linked' if row['approved_at'] else 'awaiting_staff' if account else 'awaiting_scan',
                opened_at=row['opened_at'], verified=bool(row['verified_at']),
                birth_date_matches=bool(account and web.matching_registration_birth_date(db, tenant, row['claimed_account'], row['customer_id'])),
                registration=dict(account) if account else None)


def approve(db, tenant, row, verified, actor):
    if verified is not True or not row['claimed_account']:
        abort(400, 'Verify the customer and their registered email before confirming the match.')
    if row['approved_at']:
        return
    customer(db, tenant, row['customer_id'], lock=True)
    if not web.matching_registration_birth_date(db, tenant, row['claimed_account'], row['customer_id'], lock=True):
        abort(409, 'The registered date of birth must exactly match the saved salon record. Staff must verify any correction in the back office.')
    db.execute('update staff_customer_links set approved_at=? where link_id=?', (web.stamp(), row['link_id']))
    import staff_audit
    staff_audit.record(db,tenant,'qr-linked:'+row['link_id'],row['customer_id'],'App account linked',actor,
                       'Till' if row['source'].startswith('term_') else 'Back office')
    if not web.link_customer_record(tenant, account_id=row['claimed_account'], customer_id=row['customer_id'], verified=True, actor=actor):
        abort(409, 'The account could not be linked. Check the pending request in the back office.')


def staff_pin(tenant, device, pin):
    web.throttle(tenant, 'customer-link:' + device)
    if not isinstance(pin, str) or not re.fullmatch('[0-9]{4,12}', pin):
        abort(403, 'Enter an active staff PIN.')
    for row in p.platform_query_all("select record_key,payload from shared_records where tenant=? and kind='staff_users'", (tenant,)):
        fields = json.loads(row['payload'])
        if fields.get('is_active') and fields.get('role') in {'staff', 'manager', 'owner'} and hmac.compare_digest(str(fields.get('pin_code', '')), pin):
            # Reset only the successful PIN attempt counter.
            p.platform_execute('delete from web_login_attempts where attempt_key=?', (web.digest(tenant + ':customer-link:' + device),))
            return row['record_key']
    abort(403, 'Enter an active staff PIN.')


@bp.post('/v1/customers/app-link')
def device_link():
    tenant = g.device_terminal['business_account_public_id']
    source = g.device_terminal['terminal_device_public_id']
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        abort(400)
    actor = source + ':' + staff_pin(tenant, source, body.get('pin_code'))
    db = p.get_platform_db()
    if body.get('action') == 'create':
        cid = body.get('customer_public_id')
        if not isinstance(cid, str) or not cid or len(cid) > 200:
            abort(400)
        return jsonify(ok=True, **mint(db, tenant, cid, source, verified=body.get('verified') is True, actor=actor))
    row = read_link(db, tenant, body.get('link_id'), source=source, lock=True)
    if body.get('action') == 'approve':
        approve(db, tenant, row, body.get('verified'), actor)
        row = read_link(db, tenant, row['link_id'], source=source)
    elif body.get('action') == 'cancel':
        db.execute('update staff_customer_links set revoked_at=? where link_id=?', (web.stamp(), row['link_id']))
        db.commit()
        return jsonify(ok=True, state='cancelled')
    elif body.get('action') != 'status':
        abort(400)
    result = status(db, tenant, row)
    db.commit()
    return jsonify(ok=True, **result)


@bp.get('/salon/<tenant>/customer-link/<cid>/status')
def staff_status(tenant,cid):
    web.tenant_record(tenant)
    web.member(tenant,web.TEAM)
    db=p.get_platform_db()
    row=read_link(db,tenant,request.args.get('link_id'),cid=cid)
    return jsonify(ok=True,**status(db,tenant,row))


@bp.route('/salon/<tenant>/customer-link/<cid>', methods=['GET', 'POST'])
def staff_page(tenant, cid):
    salon = web.tenant_record(tenant)
    account = web.member(tenant, web.TEAM)
    db = p.get_platform_db()
    record = customer(db, tenant, cid)
    qr = None
    result = None
    identity = request.values.get('link_id', '')
    if not identity and request.method=='GET':
        latest=db.execute('select link_id from staff_customer_links where tenant=? and customer_id=? and revoked_at is null and expires_at>? order by created_at desc limit 1',
                          (tenant,cid,web.stamp())).fetchone()
        if latest:identity=latest['link_id']
    if request.method == 'POST':
        web.verify_csrf()
        if request.form.get('action') == 'create':
            qr = mint(db, tenant, cid, 'web:' + account['account_id'],
                      verified=request.form.get('verified') == 'yes', actor=account['account_id'])
            identity = qr['link_id']
        else:
            row = read_link(db, tenant, identity, cid=cid, lock=True)
            if request.form.get('action') == 'approve':
                approve(db, tenant, row, request.form.get('verified') == 'yes', account['account_id'])
            elif request.form.get('action') == 'cancel':
                db.execute('update staff_customer_links set revoked_at=? where link_id=?', (web.stamp(), identity))
                db.commit()
                return redirect(url_for('.staff_page', tenant=tenant, cid=cid), code=303)
            else:
                abort(400)
    if identity:
        result = status(db, tenant, read_link(db, tenant, identity, cid=cid))
    db.commit()
    return web.page(salon=salon, mode='staff-customer-link', team_account=account,
                    link_customer=record, link_qr=qr, link_status=result)


def claim_account(db, tenant, row, account):
    profile=db.execute('select * from web_customer_profiles where tenant=? and account_id=?',
                       (tenant,account['account_id'])).fetchone()
    if not profile or profile['linked_at'] or not str(account['customer_id']).startswith('pending:'):
        abort(409, 'This online account is already linked. Use sign-in or password reset.')
    if row['claimed_account'] and row['claimed_account'] != account['account_id']:
        abort(410, 'This code has already been used.')
    if row['approved_at']:
        abort(410)
    if not web.matching_registration_birth_date(db,tenant,account['account_id'],row['customer_id'],lock=True):
        abort(409, 'Your date of birth does not match. Ask staff to check the salon record.')
    if profile['requested_at'] and not row['claimed_account']:
        if not row['verified_at']:
            abort(409, 'Ask staff to verify your identity and show a fresh linking QR.')
        # A fresh staff-verified handover may replace only this registration's unapproved request.
        db.execute('update staff_customer_links set revoked_at=? where tenant=? and claimed_account=? and approved_at is null and link_id<>?',
                   (web.stamp(),tenant,account['account_id'],row['link_id']))
    record=customer(db,tenant,row['customer_id'])
    number=record['account_number'] or record['customer_number']
    if not number:abort(409, 'Staff must assign an account number first.')
    db.execute('update staff_customer_links set claimed_account=?,claimed_at=? where link_id=?',
               (account['account_id'],web.stamp(),row['link_id']))
    db.execute('update web_customer_profiles set requested_at=?,old_account_number=? where tenant=? and account_id=? and linked_at is null',
               (web.stamp(),number,tenant,account['account_id']))
    if row['verified_at'] and row['verified_by']:
        claimed=read_link(db,tenant,row['link_id'],lock=True)
        approve(db,tenant,claimed,True,row['verified_by'])
    db.commit()


def finish_registration_link(tenant, token):
    db=p.get_platform_db()
    row=read_link(db,tenant,web.digest(token),lock=True)
    if row['verified_at']:
        claim_account(db,tenant,row,web.member(tenant,{'customer'}))
        return True
    return False


@bp.route('/salon/<tenant>/customer/link-account/<token>', methods=['GET', 'POST'])
def claim(tenant, token):
    salon = web.tenant_record(tenant)
    if not re.fullmatch('[A-Za-z0-9_-]{43}', token):
        abort(404)
    # Valid QR opens are visible to staff even before registration is completed.
    db=p.get_platform_db()
    opened=read_link(db,tenant,web.digest(token))
    if request.method=='GET':
        db.execute('update staff_customer_links set opened_at=? where link_id=?',(web.stamp(),opened['link_id']))
        db.commit()
    if not session.get('salon_account'):
        from customer_onboarding import current_draft, complete
        draft = current_draft()
        row = read_link(p.get_platform_db(), tenant, web.digest(token), lock=True)
        if draft:
            details = json.loads(draft['details_json'])
            saved = customer(p.get_platform_db(), tenant, row['customer_id'])
            if not details['birthday'] or details['birthday'] != saved['birthday']:
                abort(409, 'Your date of birth does not match. Ask staff to check the salon record. No account has been linked.')
            if row['claimed_account'] or row['approved_at']:
                abort(410, 'This QR has already been used. Ask staff for a new code.')
            if request.method == 'GET':
                return web.page(salon=salon, mode='claim-customer-link', link_login=details['email'], preverified=bool(row['verified_at']))
            web.verify_csrf()
            if request.form.get('confirm') != 'yes':
                abort(400)
            complete(tenant)
        else:
            session['salon_pending_link'] = [tenant, token]
            return redirect(url_for('salon.customer_join', tenant=tenant), code=303)
    account = web.member(tenant, {'customer'})
    web.throttle(tenant, 'account-link-check:' + web.digest(token))
    db = p.get_platform_db()
    row = read_link(db, tenant, web.digest(token), lock=True)
    profile = db.execute('select * from web_customer_profiles where tenant=? and account_id=?', (tenant, account['account_id'])).fetchone()
    if not profile or profile['linked_at'] or not str(account['customer_id']).startswith('pending:'):
        abort(409, 'Your online account is already linked. Staff must handle any correction.')
    if row['claimed_account'] and row['claimed_account'] != account['account_id']:
        abort(410, 'This linking code has already been scanned. Ask staff for a new code.')
    if row['approved_at']:
        abort(410)
    if not profile['birthday']:
        session['salon_pending_link'] = [tenant, token]
        return redirect(url_for('salon.complete_customer_registration', tenant=tenant), code=303)
    if not web.matching_registration_birth_date(db, tenant, account['account_id'], row['customer_id']):
        abort(409, 'Your registered date of birth does not match this salon record. Ask staff to verify your identity and review the details in back office. No account has been linked.')
    if request.method == 'POST':
        web.verify_csrf()
        if request.form.get('confirm') != 'yes':
            abort(400)
        claim_account(db, tenant, row, account)
        return redirect(url_for('salon.dashboard', tenant=tenant), code=303)
    db.commit()
    return web.page(salon=salon, mode='claim-customer-link', link_login=account['login'], preverified=bool(row['verified_at']))


@bp.after_request
def private(response):
    response.headers.update({'Cache-Control':'no-store, private', 'Referrer-Policy':'no-referrer', 'X-Content-Type-Options':'nosniff'})
    return response
