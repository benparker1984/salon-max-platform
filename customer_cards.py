"""Private customer QR cards: business-scoped identifiers, never credentials."""
import io
import json
import re
import secrets
import uuid
from flask import Blueprint, abort, flash, g, jsonify, make_response, redirect, request, url_for
import provider as p
import salon_web as web

bp=Blueprint('customer_cards',__name__)


def init_schema():
    p.platform_execute("""create table if not exists customer_qr_scans(
        tenant text not null,scan_id text not null,customer_id text not null,
        device text not null,created_at text not null,primary key(tenant,scan_id))""")
    p.platform_execute('''create table if not exists customer_account_cards (
        tenant text not null, customer_id text not null,
        account_id text not null references web_accounts(account_id) on delete cascade,
        code text not null unique, created_at text not null,
        primary key(tenant,customer_id))''')


def card_for(tenant,account):
    if account['tenant']!=tenant or account['role']!='customer':abort(403)
    customer=p.platform_query_one('''select c.account_number,c.customer_number from cloud_customers c
        join web_accounts a on a.tenant=c.business_account_public_id and a.customer_id=c.customer_public_id
        where c.business_account_public_id=? and c.customer_public_id=? and c.status='active'
          and a.account_id=? and a.role='customer' and a.disabled=0
          and not exists(select 1 from customer_erasures e where e.tenant=c.business_account_public_id and e.customer_id=c.customer_public_id)
          and not exists(select 1 from web_customer_profiles w where w.tenant=a.tenant and w.account_id=a.account_id and coalesce(w.linked_at,'')='')''',
        (tenant,account['customer_id'],account['account_id']))
    if not customer:abort(403)
    card=p.platform_query_one('select * from customer_account_cards where tenant=? and customer_id=? and account_id=?',
        (tenant,account['customer_id'],account['account_id']))
    if not card:
        p.platform_execute('''insert into customer_account_cards values(?,?,?,?,?)
            on conflict(tenant,customer_id) do nothing''',
            (tenant,account['customer_id'],account['account_id'],secrets.token_urlsafe(32),web.stamp()))
        card=p.platform_query_one('select * from customer_account_cards where tenant=? and customer_id=? and account_id=?',
            (tenant,account['customer_id'],account['account_id']))
    if not card:abort(403)
    return dict(card,number=customer['account_number'] or customer['customer_number'] or '',revision=web.digest(card['code'])[:16])


def payload(tenant,code):
    return json.dumps({'type':'salonmax-account','version':1,'business':tenant,'code':code},separators=(',',':'))


@bp.get('/salon/<tenant>/customer/account-card.svg')
def image(tenant):
    import qrcode
    from qrcode.image.svg import SvgPathImage
    web.tenant_record(tenant);account=web.member(tenant,{'customer'});card=card_for(tenant,account)
    output=io.BytesIO()
    qrcode.make(payload(tenant,card['code']),image_factory=SvgPathImage,border=4).save(output)
    response=make_response(output.getvalue());response.headers['Content-Type']='image/svg+xml'
    return response


@bp.post('/salon/<tenant>/customer/account-card/replace')
def replace(tenant):
    web.tenant_record(tenant);account=web.member(tenant,{'customer'});web.verify_csrf()
    if request.form.get('confirm')!='replace':abort(400)
    card_for(tenant,account)
    p.platform_execute('update customer_account_cards set code=?,created_at=? where tenant=? and customer_id=? and account_id=?',
        (secrets.token_urlsafe(32),web.stamp(),tenant,account['customer_id'],account['account_id']))
    flash('Your QR code has been replaced. Previous copies no longer identify your account. Your account number and minutes are unchanged.','account-card')
    return redirect(url_for('salon.dashboard',tenant=tenant,_anchor='my-account-card'),code=303)


@bp.post('/v1/customers/account-card/resolve')
def resolve():
    """Future scanners must already be paired and licensed for this business.

    Identification only: this endpoint cannot sign in, pay, reserve minutes or
    start hardware. All subsequent actions retain their existing authorization.
    """
    body=request.get_json(silent=True) or {};raw=body.get('qr')
    if not isinstance(raw,str) or len(raw)>1000:abort(400)
    try:value=json.loads(raw)
    except (ValueError,TypeError):abort(400)
    if (not isinstance(value,dict) or set(value)!={'type','version','business','code'} or
        value['type']!='salonmax-account' or type(value['version']) is not int or value['version']!=1 or
        not isinstance(value['business'],str) or not isinstance(value['code'],str) or
        not re.fullmatch('[A-Za-z0-9_-]{43}',value['code'])):abort(400)
    tenant=g.device_terminal['business_account_public_id']
    if value['business']!=tenant:abort(403)
    row=p.platform_query_one('''select c.customer_public_id,c.account_number,c.customer_number from customer_account_cards q
        join web_accounts a on a.account_id=q.account_id and a.tenant=q.tenant and a.customer_id=q.customer_id
        join cloud_customers c on c.business_account_public_id=q.tenant and c.customer_public_id=q.customer_id
        where q.tenant=? and q.code=? and a.role='customer' and a.disabled=0 and c.status='active'
          and not exists(select 1 from customer_erasures e where e.tenant=q.tenant and e.customer_id=q.customer_id)
          and not exists(select 1 from web_customer_profiles w where w.tenant=a.tenant and w.account_id=a.account_id and coalesce(w.linked_at,'')='')''',
        (tenant,value['code']))
    if not row:abort(404)
    scan_id=body.get('scan_id') or uuid.uuid4().hex
    if not isinstance(scan_id,str) or not re.fullmatch('[a-f0-9]{32}',scan_id):abort(400)
    prior=p.platform_query_one('select customer_id,device from customer_qr_scans where tenant=? and scan_id=?',(tenant,scan_id))
    if prior and (prior['customer_id']!=row['customer_public_id'] or prior['device']!=g.device_terminal['terminal_device_public_id']):abort(409)
    p.platform_execute("""insert into customer_qr_scans values(?,?,?,?,?) on conflict do nothing""",
        (tenant,scan_id,row['customer_public_id'],g.device_terminal['terminal_device_public_id'],web.stamp()))
    return jsonify(ok=True,data={'customer_public_id':row['customer_public_id'],
        'account_number':row['account_number'] or row['customer_number'] or ''},identification_only=True)


@bp.after_request
def private(response):
    response.headers.update({'Cache-Control':'no-store, private','Referrer-Policy':'no-referrer',
        'X-Content-Type-Options':'nosniff','Vary':'Cookie'})
    return response
