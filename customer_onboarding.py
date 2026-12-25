"""Short-lived registration before a QR selects a salon; no global customer access."""
import json
import re
import secrets

from flask import Blueprint, abort, make_response, redirect, render_template, request, session, url_for
from werkzeug.security import generate_password_hash

import provider as p
import salon_web as web

bp = Blueprint('customer_onboarding', __name__)
FIELDS = ('full_name', 'address_line', 'town', 'postcode', 'phone', 'email', 'birthday')


def current_draft():
    identity = session.get('customer_registration_draft')
    if not isinstance(identity, str) or not re.fullmatch('[a-f0-9]{64}', identity):
        return None
    return p.platform_query_one('select * from customer_registration_drafts where draft_id=? and expires_at>?',
                                (identity, web.stamp()))


def complete(tenant):
    web.tenant_record(tenant)
    if session.get('salon_account'):
        abort(409, 'Sign out before creating another account.')
    db = p.get_platform_db()
    draft = current_draft()
    if not draft:
        abort(410, 'Registration expired. Create your account again.')
    details = json.loads(draft['details_json'])
    # Deleting the draft and creating its one tenant account are one transaction.
    removed = db.execute('delete from customer_registration_drafts where draft_id=? and expires_at>?',
                         (draft['draft_id'], web.stamp()))
    if removed.rowcount != 1:
        db.rollback()
        abort(410, 'This registration was already completed or expired.')
    identity = secrets.token_hex(20)
    created = db.execute("""insert into web_accounts(account_id,tenant,login,role,customer_id,password_hash)
        values(?,?,?,'customer',?,?) on conflict do nothing""",
        (identity, tenant, details['email'], 'pending:' + identity, draft['password_hash']))
    if created.rowcount != 1:
        db.rollback()
        abort(409, 'You already have an account at this salon. Sign in instead; your existing account is unchanged.')
    db.execute("""insert into web_customer_profiles(tenant,account_id,full_name,address_line,town,postcode,phone,birthday)
        values(?,?,?,?,?,?,?,?)""", (tenant, identity, details['full_name'], details['address_line'],
        details['town'], details['postcode'], details['phone'], details['birthday']))
    db.commit()
    session.pop('customer_registration_draft', None)
    session['salon_account'] = identity
    session['salon_proof'] = web.digest(draft['password_hash'])
    return identity


def page(**context):
    token = session.setdefault('salon_csrf', secrets.token_urlsafe(32))
    response = make_response(render_template('customer_onboarding.html', csrf=token, contact_optional=True, **context))
    response.headers.update({'Cache-Control':'no-store, private', 'Referrer-Policy':'no-referrer'})
    return response


@bp.route('/salon/create-account', methods=['GET', 'POST'])
def register():
    if session.get('salon_account'):
        abort(409, 'Sign out before creating another account.')
    details, error = {}, None
    if request.method == 'POST':
        from backoffice import valid_email
        web.verify_csrf()
        web.throttle('registration', 'create:' + (request.remote_addr or 'unknown'))
        details = {field: request.form.get(field, '').strip() for field in FIELDS}
        details['email'] = details['email'].lower()
        password = request.form.get('password', '')
        if (any(len(value)>150 for field,value in details.items() if field!='email') or not details['full_name']
            or not valid_email(details['email']) or not web.valid_birth_date(details['birthday'])
            or not 12<=len(password)<=128 or (details['phone'] and not 7<=len(re.sub(r'\D','',details['phone']))<=15)):
            error = 'Check your details and choose a password of at least 12 characters.'
        else:
            db=p.get_platform_db()
            db.execute('delete from customer_registration_drafts where expires_at<=?', (web.stamp(),))
            old=session.get('customer_registration_draft')
            if old:db.execute('delete from customer_registration_drafts where draft_id=?',(old,))
            identity=secrets.token_hex(32)
            db.execute('insert into customer_registration_drafts values(?,?,?,?)',
                       (identity,json.dumps(details),generate_password_hash(password),web.stamp(1800)))
            db.commit()
            session['customer_registration_draft']=identity
            return redirect(url_for('customer_onboarding.register'),code=303)
    return page(draft=bool(current_draft()), details=details,error=error, salon=None)


@bp.route('/salon/<tenant>/customer/finish-registration', methods=['GET','POST'])
def finish(tenant):
    salon=web.tenant_record(tenant)
    if not current_draft():
        return redirect(url_for('salon.customer_join',tenant=tenant),code=303)
    if request.method=='POST':
        web.verify_csrf()
        complete(tenant)
        return redirect(url_for('salon.dashboard',tenant=tenant),code=303)
    return page(draft=True,details={},error=None,salon=salon)


@bp.get('/salon/scan-qr')
def scan_help():
    response=make_response('Open Salon Max on your phone and tap Link my existing account or Scan salon QR to open the camera.')
    response.headers['Cache-Control']='no-store'
    return response
