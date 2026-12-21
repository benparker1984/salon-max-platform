"""Stripe Checkout for in-salon services."""
import csv
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import stripe
from decimal import Decimal
from urllib.parse import urlsplit

from flask import Blueprint, abort, flash, g, jsonify, redirect, request, url_for

import provider as p
import salon_web as web
from storage import postgres
from werkzeug.exceptions import Forbidden

bp = Blueprint("checkout", __name__)


def init_schema():
    db = p.get_platform_db()
    db.executescript("""
        create table if not exists web_offers (
            tenant text not null,
            offer_id text not null,
            title text not null,
            minutes integer not null check(minutes > 0),
            amount integer not null check(amount > 0),
            active integer not null default 1,
            primary key(tenant, offer_id)
        );
        create table if not exists web_orders (
            order_id text primary key,
            tenant text not null,
            customer_id text not null,
            stripe_account text not null,
            offer_id text not null,
            minutes integer not null,
            amount integer not null,
            paid_at text
        );
        create table if not exists web_order_payment_audit (
            tenant text not null, order_id text not null, actor text not null,
            source text not null, payment_method text not null, confirmed_at text not null,
            primary key(tenant,order_id)
        );
        create table if not exists web_payment_sessions (
            order_id text primary key references web_orders(order_id) on delete cascade,
            tenant text not null, customer_id text not null, attempt_key text not null,
            title text not null, session_id text unique, checkout_url text,
            state text not null default 'pending', live integer not null default 0,
            payment_intent text, updated_at text not null,
            unique(tenant,customer_id,attempt_key)
        );
        create table if not exists web_payment_events (
            account_id text not null, live integer not null, event_id text not null,
            order_id text not null references web_orders(order_id) on delete cascade,
            event_type text not null, processed_at text not null,
            primary key(account_id,live,event_id)
        );
    """)
    columns = {row["name"] for row in db.execute("select * from pragma_table_info('web_offers')")}
    if "validity_days" not in columns:
        db.execute("alter table web_offers add column validity_days integer not null default 365")
    db.execute("create table if not exists till_course_sync (tenant text primary key)")
    db.execute("""create unique index if not exists one_pending_salon_order
        on web_orders (tenant,customer_id,offer_id) where stripe_account='' and paid_at is null""")
    db.commit()


def stripe_account(tenant):
    from stripe_connect import checkout_account
    return checkout_account(tenant)


def legacy_stripe_account(tenant):
    """Inspection only: legacy environment maps cannot enable checkout."""
    try:
        accounts = json.loads(os.environ.get("SALONMAX_STRIPE_ACCOUNTS", "{}"))
        value = accounts.get(tenant) if isinstance(accounts, dict) else None
        return value if isinstance(value, str) and re.fullmatch(r'acct_[A-Za-z0-9]+', value) else None
    except ValueError:
        return None


def release_ready(tenant):
    secret=os.environ.get('SALONMAX_STRIPE_SECRET_KEY','')
    allowed = (secret.startswith(('sk_live_','rk_live_')) and os.environ.get('SALONMAX_STRIPE_LIVE_ENABLED')=='1')
    if secret.startswith(('sk_test_','rk_test_')):
        try:
            tenants=json.loads(os.environ.get('SALONMAX_STRIPE_TEST_TENANTS','[]'))
            allowed=(isinstance(tenants,list) and tenant in tenants
                and (p.app.config.get('TESTING') or os.environ.get('SALONMAX_STRIPE_SANDBOX')=='1'))
        except (ValueError,TypeError):allowed=False
    return bool(allowed and os.environ.get('SALONMAX_STRIPE_WEBHOOK_SECRET')
        and os.environ.get('SALONMAX_STRIPE_CONNECT_WEBHOOK_SECRET'))


def configured(tenant):
    return bool(release_ready(tenant) and stripe_account(tenant))


def stripe_client():
    from stripe_connect import sdk
    return sdk()


def payment_state(order):
    if order.get('online_state') == 'refund_review':
        return 'Refund — salon review required'
    if order['paid_at']:
        return 'Paid'
    return {'pending': 'Awaiting online payment', 'processing': 'Payment processing',
            'expired': 'Checkout expired — no minutes added',
            'failed': 'Payment failed — no minutes added'}.get(order.get('online_state'),
                                                             'Awaiting payment at salon')


def offers(tenant):
    return p.platform_query_all("select * from web_offers where tenant=? and active=1 order by amount", (tenant,))


@bp.route("/v1/courses", methods=["GET", "POST"])
def sync_courses():
    tenant = g.device_terminal["business_account_public_id"]
    db = p.get_platform_db()
    from replication import enabled
    if request.method == "POST" and enabled(db,tenant):
        return jsonify(ok=False,error="This salon uses shared course settings; use the current shared sync client."),409
    if request.method == "POST":
        body = request.get_json()
        changes = body.get("courses")
        if not isinstance(changes, list) or len(changes) > 500:
            abort(400, "Invalid course updates.")
        if postgres():
            db.raw.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (tenant,))
        enrolled = db.execute("select 1 from till_course_sync where tenant=?", (tenant,)).fetchone()
        if body.get("initial") is True and not enrolled:
            db.execute("update web_offers set active=0 where tenant=?", (tenant,))
            db.execute("insert into till_course_sync (tenant) values (?)", (tenant,))
        for course in changes:
            if not isinstance(course, dict):
                abort(400, "Invalid course.")
            code = course.get("code")
            title = course.get("title")
            if (not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", code)
                    or not isinstance(title, str) or not title.strip() or len(title) > 80
                    or any(type(course.get(field)) is not int or not low <= course[field] <= high
                           for field, low, high in (("minutes", 1, 10000), ("amount", 1, 100000),
                                                    ("validity_days", 0, 36500), ("active", 0, 1)))):
                abort(400, "Check the course code, name, minutes, price and validity.")
            db.execute("""
                insert into web_offers (tenant,offer_id,title,minutes,amount,validity_days,active)
                values (?,?,?,?,?,?,?)
                on conflict (tenant,offer_id) do update set title=excluded.title,
                    minutes=excluded.minutes, amount=excluded.amount,
                    validity_days=excluded.validity_days, active=excluded.active
            """, (tenant, "till:" + code, title, course["minutes"], course["amount"],
                  course["validity_days"], course["active"]))
        db.commit()
    rows = db.execute("""
        select substr(offer_id,6) as code,title,minutes,amount,validity_days,active
        from web_offers where tenant=? and offer_id like 'till:%' order by offer_id
    """, (tenant,)).fetchall()
    return jsonify(ok=True, courses=[dict(row) for row in rows])


@bp.route("/salon/<tenant>/offers", methods=["GET", "POST"])
def manage(tenant):
    salon = web.tenant_record(tenant)
    try:
        account = web.member(tenant, {"owner"})
    except Forbidden:
        if request.method != "GET":
            raise
        response = web.page(salon=salon, mode="course-owner-required")
        response.status_code = 403
        return response
    if request.method == "POST":
        web.verify_csrf()
        if request.form.get("confirm_paid"):
            db = p.get_platform_db()
            order = db.execute("""
                select * from web_orders where tenant=? and order_id=? and stripe_account=''
            """, (tenant, request.form["confirm_paid"])).fetchone()
            if not order:
                abort(404)
            credit_order(db, order)
            flash("Payment recorded and minutes credited.", "courses")
            return redirect(url_for("checkout.manage", tenant=tenant), code=303)
        offer_id = request.form.get("retire")
        edit_id = request.form.get("edit")
        from replication import enabled
        if enabled(p.get_platform_db(),tenant):
            return redirect(url_for("replication.editor",tenant=tenant,kind="package_products"),code=303)
        if request.form.get("action") == "import-till-courses":
            count = import_till_courses(tenant, request.form.get("courses", ""))
            flash(f"Imported {count} courses from the till list.", "courses")
        elif offer_id:
            p.platform_execute("update web_offers set active=0 where tenant=? and offer_id=?", (tenant, offer_id))
        else:
            title = request.form.get("title", "").strip()
            try:
                minutes = int(request.form.get("minutes", ""))
                amount = int(request.form.get("amount", ""))
                validity_days = int(request.form.get("validity_days", "365"))
            except ValueError:
                abort(400, "Enter whole minutes and a price in pence.")
            if not title or len(title) > 80 or not 1 <= minutes <= 10000 or not 30 <= amount <= 100000 or not 0 <= validity_days <= 36500:
                abort(400, "Check the package name, minutes and price.")
            db = p.get_platform_db()
            enrolled = db.execute("select 1 from till_course_sync where tenant=?", (tenant,)).fetchone()
            if edit_id:
                db.execute("""
                    update web_offers set title=?,minutes=?,amount=?,validity_days=?
                    where tenant=? and offer_id=? and active=1
                """, (title, minutes, amount, validity_days, tenant, edit_id))
            else:
                code = ("till:WEB-" if enrolled else "") + secrets.token_hex(8)
                db.execute("insert into web_offers (tenant,offer_id,title,minutes,amount,validity_days) values (?,?,?,?,?,?)",
                           (tenant, code, title, minutes, amount, validity_days))
            db.commit()
        return redirect(url_for("checkout.manage", tenant=tenant), code=303)
    sales = p.platform_query_all("""
        select orders.paid_at, orders.minutes, orders.amount, offers.title
        from web_orders orders left join web_offers offers
          on offers.tenant=orders.tenant and offers.offer_id=orders.offer_id
        where orders.tenant=? and orders.paid_at is not null
        order by orders.paid_at desc,orders.order_id desc limit 50
    """, (tenant,))
    pending = p.platform_query_all("""
        select o.order_id,o.minutes,o.amount,c.first_name,c.last_name,c.customer_number,w.title
        from web_orders o join cloud_customers c
          on c.business_account_public_id=o.tenant and c.customer_public_id=o.customer_id
        join web_offers w on w.tenant=o.tenant and w.offer_id=o.offer_id
        where o.tenant=? and o.stripe_account='' and o.paid_at is null
        order by o.order_id
    """, (tenant,))
    from replication import enabled
    return web.page(salon=salon, mode="offers", pending=pending, offers=offers(tenant), sales=sales, team_account=account,
        shared_courses_url=url_for("replication.editor",tenant=tenant,kind="package_products") if enabled(p.get_platform_db(),tenant) else None)


def import_till_courses(tenant, raw):
    if not raw.strip() or len(raw) > 24000:
        abort(400, "Paste up to 100 courses from your till.")
    courses = {}
    separator = "\t" if "\t" in raw.partition("\n")[0] else ","
    for row in csv.reader(raw.splitlines(), delimiter=separator):
        if not row or not any(cell.strip() for cell in row):
            continue
        if [cell.strip().lower() for cell in row[:2]] == ["name", "code"]:
            continue
        if len(row) not in (4, 5):
            abort(400, "Each course needs a name, code, minutes and GBP price.")
        title, code, minutes_text, price_text = (cell.strip() for cell in row[:4])
        code = code.upper()
        pounds = price_text.removeprefix("GBP ").removeprefix(chr(163)).strip()
        if not re.fullmatch(r"[0-9]{1,5}", minutes_text) or not re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,2})?", pounds):
            abort(400, "Check the course minutes and GBP price.")
        minutes, price = int(minutes_text), int(Decimal(pounds) * 100)
        if (not title or len(title) > 80 or not re.fullmatch(r"[A-Z0-9_-]{1,40}", code)
                or not 1 <= minutes <= 10000 or not 30 <= price <= 100000
                or code in courses or len(courses) >= 100):
            abort(400, "Check the course details and use each package code once.")
        validity = row[4].strip() if len(row) == 5 else "365"
        if not validity.isdecimal() or not 0 <= int(validity) <= 36500:
            abort(400, "Enter valid course days.")
        courses[code] = (title, minutes, price, int(validity))
    if not courses:
        abort(400, "Paste at least one course.")
    db = p.get_platform_db()
    for code, (title, minutes, price, validity) in courses.items():
        db.execute("""
            insert into web_offers (tenant,offer_id,title,minutes,amount,validity_days)
            values (?,?,?,?,?,?)
            on conflict (tenant,offer_id) do update set title=excluded.title,
                minutes=excluded.minutes, amount=excluded.amount, validity_days=excluded.validity_days
        """, (tenant, "till:" + code, title, minutes, price, validity))
    db.commit()
    return len(courses)


@bp.post("/salon/<tenant>/buy")
def buy(tenant):
    web.tenant_record(tenant)
    account = web.member(tenant, {"customer"})
    web.verify_csrf()
    customer = p.platform_query_one("""
        select customer_public_id from cloud_customers
        where business_account_public_id=? and customer_public_id=? and status='active'
    """, (tenant, account["customer_id"]))
    if not customer:
        abort(403)
    offer = p.platform_query_one("select * from web_offers where tenant=? and offer_id=? and active=1",
                                 (tenant, request.form.get("offer_id")))
    if not offer:
        abort(404)
    connected = stripe_account(tenant)
    secret = os.environ.get("SALONMAX_STRIPE_SECRET_KEY")
    order_id = secrets.token_hex(24)
    if not configured(tenant):
        p.platform_execute("""
            insert into web_orders (order_id,tenant,customer_id,stripe_account,offer_id,minutes,amount)
            values (?,?,?,'',?,?,?) on conflict do nothing
        """, (order_id, tenant, customer["customer_public_id"], offer["offer_id"], offer["minutes"], offer["amount"]))
        flash("Course requested. Pay at the salon. Your minutes will appear after the salon confirms payment.", "course-order")
        return redirect(url_for("salon.dashboard", tenant=tenant, section="top-up"), code=303)
    from stripe_connect import configuration, merchant
    try:
        if merchant(connected, configuration())['status'] != 'ready':
            abort(409, 'This salon must complete its Stripe requirements before taking online payments.')
    except (stripe.StripeError, ValueError):
        abort(503, 'Online payments are temporarily unavailable. Please contact the salon.')
    attempt = request.form.get('purchase_key', '')
    if not re.fullmatch(r'[a-f0-9]{48}', attempt):
        abort(400, 'Refresh the course page before starting payment.')
    db = p.get_platform_db()
    if postgres():
        db.raw.execute('select pg_advisory_xact_lock(hashtextextended(%s,0))', (tenant,))
    saved = db.execute('''select o.*,s.title,s.session_id,s.checkout_url,s.state,s.live
        from web_payment_sessions s join web_orders o on o.order_id=s.order_id
        where s.tenant=? and s.customer_id=? and s.attempt_key=?''',
        (tenant, customer['customer_public_id'], attempt)).fetchone()
    if saved:
        if saved['offer_id'] != offer['offer_id']:
            abort(409, 'Refresh the course page before choosing a different course.')
        if saved['paid_at']:
            db.commit()
            return redirect(url_for('salon.dashboard',tenant=tenant,section='top-up'),code=303)
        if saved['state'] in {'expired','failed','refund_review'}:
            abort(409, 'This checkout is closed. Refresh the course page to start again.')
        if saved['checkout_url']:
            db.commit()
            return redirect(saved['checkout_url'], code=303)
        if saved['stripe_account'] != connected:
            abort(409, 'The salon payment connection changed. Contact the salon to check this order.')
        order_id, connected = saved['order_id'], saved['stripe_account']
        amount, title = saved['amount'], saved['title']
    else:
        amount, title = offer['amount'], offer['title']
        db.execute('''insert into web_orders
            (order_id,tenant,customer_id,stripe_account,offer_id,minutes,amount) values (?,?,?,?,?,?,?)''',
            (order_id,tenant,customer['customer_public_id'],connected,offer['offer_id'],offer['minutes'],amount))
        db.execute('''insert into web_payment_sessions
            (order_id,tenant,customer_id,attempt_key,title,live,updated_at) values (?,?,?,?,?,?,?)''',
            (order_id,tenant,customer['customer_public_id'],attempt,title,int(secret.startswith(('sk_live_','rk_live_'))),p.now_utc_text()))
    db.commit()
    params = {
        "mode": "payment",
        "success_url": "https://www.salonmax.co.uk" + url_for("salon.dashboard", tenant=tenant, section="top-up") + "?checkout=returned",
        "cancel_url": "https://www.salonmax.co.uk" + url_for("salon.dashboard", tenant=tenant, section="top-up") + "?checkout=cancelled",
        "metadata": {"order_id": order_id},
        "payment_intent_data": {"metadata": {"order_id": order_id}},
        "line_items": [{"quantity": 1, "price_data": {"currency": "gbp",
            "unit_amount": amount, "product_data": {"name": title}}}],
        # Stable across retries, with eight random letters derived from the random order ID.
        "integration_identifier": "salonmax_" + ''.join(chr(97 + int(c,16)) for c in order_id[:8]),
    }
    try:
        from stripe_connect import as_dict
        created = as_dict(stripe_client().v1.checkout.sessions.create(params,
            options={'stripe_account': connected, 'idempotency_key': order_id}))
        destination, session_id = created['url'], created['id']
    except (stripe.StripeError, TimeoutError, KeyError, ValueError):
        abort(502, "Checkout is temporarily unavailable.")
    parsed = urlsplit(destination)
    if (parsed.scheme != "https" or parsed.netloc != "checkout.stripe.com"
            or not isinstance(session_id,str) or not re.fullmatch(r'cs_[A-Za-z0-9_]+',session_id)):
        abort(502)
    p.platform_execute('''update web_payment_sessions set session_id=?,checkout_url=?,updated_at=?
        where order_id=? and (session_id is null or session_id=?)''',
        (session_id,destination,p.now_utc_text(),order_id,session_id))
    return redirect(destination, code=303)


def verified_event():
    secret = os.environ.get("SALONMAX_STRIPE_WEBHOOK_SECRET")
    if not secret:
        abort(503)
    try:
        event = stripe.Webhook.construct_event(request.get_data(),request.headers.get('Stripe-Signature',''),secret,tolerance=300).to_dict()
    except (ValueError,stripe.SignatureVerificationError):abort(400)
    if not isinstance(event,dict) or not isinstance(event.get('type'),str):
        abort(400)
    return event


@bp.post("/salon/payments/webhook")
def webhook():
    event = verified_event()
    supported = {'checkout.session.completed','checkout.session.async_payment_succeeded',
                 'checkout.session.async_payment_failed','checkout.session.expired','charge.refunded'}
    if event["type"] not in supported:
        return "", 204
    checkout = (event.get('data') or {}).get('object')
    if not isinstance(checkout,dict):abort(400)
    event_id=event.get('id')
    if not isinstance(event_id,str) or not re.fullmatch(r'evt_[A-Za-z0-9_]+',event_id):abort(400)
    order_id = (checkout.get("metadata") or {}).get("order_id")
    db = p.get_platform_db()
    if event['type']=='charge.refunded' and not order_id and isinstance(checkout.get('payment_intent'),str):
        matched=db.execute('''select s.order_id from web_payment_sessions s join web_orders o
            on o.order_id=s.order_id where s.payment_intent=? and o.stripe_account=?''',
            (checkout['payment_intent'],event.get('account'))).fetchone()
        order_id=matched['order_id'] if matched else None
    if not isinstance(order_id,str):
        return "", 204
    order = db.execute("select * from web_orders where order_id=?", (order_id,)).fetchone()
    if not order:
        return "", 204
    if not order["stripe_account"]:
        abort(400)
    # Serialize with all other minute changes and re-read state after acquiring the lock.
    if postgres():
        db.raw.execute('select pg_advisory_xact_lock(hashtextextended(%s,0))',(order['tenant'],))
    order=db.execute('select * from web_orders where order_id=?',(order_id,)).fetchone()
    payment = db.execute('select * from web_payment_sessions where order_id=?',(order_id,)).fetchone()
    if (not payment or event.get('account') != order['stripe_account']
            or type(event.get('livemode')) is not bool or event['livemode'] != bool(payment['live'])):
        abort(400)
    if db.execute('select 1 from web_payment_events where account_id=? and live=? and event_id=?',
                  (order['stripe_account'],payment['live'],event_id)).fetchone():
        return '',204
    def processed():
        db.execute('insert into web_payment_events values (?,?,?,?,?,?)',
            (order['stripe_account'],payment['live'],event_id,order_id,event['type'],p.now_utc_text()))
        db.commit()
        return '',204
    if event['type']=='charge.refunded':
        if not payment['payment_intent'] or checkout.get('payment_intent')!=payment['payment_intent']:
            abort(400)
        # Retrieve the charge in its original merchant context, not from a signed but old snapshot.
        from stripe_connect import as_dict
        try:charge=as_dict(stripe_client().v1.charges.retrieve(checkout['id'],options={'stripe_account':order['stripe_account']}))
        except (stripe.StripeError,ValueError,KeyError):abort(503)
        if (charge.get('payment_intent')!=payment['payment_intent'] or charge.get('livemode')!=bool(payment['live'])
                or not charge.get('amount_refunded',0)>0):abort(400)
        db.execute("update web_payment_sessions set state='refund_review',updated_at=? where order_id=?",
                   (p.now_utc_text(),order_id))
        return processed()
    if ((payment['session_id'] and checkout.get('id') != payment['session_id'])
            or not isinstance(checkout.get('id'),str) or not checkout['id'].startswith('cs_')):
        abort(400)
    from stripe_connect import as_dict
    try:
        current=as_dict(stripe_client().v1.checkout.sessions.retrieve(checkout['id'],
            params={'expand':['payment_intent.latest_charge']},options={'stripe_account':order['stripe_account']}))
    except (stripe.StripeError,ValueError):abort(503)
    if (current.get('id')!=checkout['id'] or current.get('mode')!='payment'
            or current.get('livemode')!=bool(payment['live'])
            or (current.get('metadata') or {}).get('order_id')!=order_id
            or current.get('currency')!='gbp' or current.get('amount_total')!=order['amount']):abort(400)
    # A webhook may beat the HTTP create response (or that response may be lost).
    # The durable random order metadata and current provider object bind it safely.
    db.execute('update web_payment_sessions set session_id=? where order_id=? and session_id is null',
               (current['id'],order_id))
    intent=current.get('payment_intent') or {}
    if not isinstance(intent,dict):abort(503)
    charge=intent.get('latest_charge') or {}
    if isinstance(charge,dict) and charge.get('amount_refunded',0)>0:
        db.execute("update web_payment_sessions set state='refund_review',payment_intent=?,updated_at=? where order_id=?",
                   (intent.get('id'),p.now_utc_text(),order_id))
        return processed()
    if current.get('payment_status')!='paid' and (current.get('status')=='expired'
            or intent.get('status') in {'canceled','requires_payment_method'}):
        state='expired' if current.get('status')=='expired' else 'failed'
        db.execute('''update web_payment_sessions set state=?,updated_at=? where order_id=?
            and not exists(select 1 from web_orders where order_id=? and paid_at is not null)''',
            (state,p.now_utc_text(),order_id,order_id))
        return processed()
    if current.get('payment_status') != 'paid':
        db.execute("update web_payment_sessions set state='processing',updated_at=? where order_id=? and state='pending'",
                   (p.now_utc_text(),order_id))
        return processed()
    if (intent.get('status')!='succeeded' or intent.get('currency')!='gbp'
            or intent.get('amount_received')!=order['amount'] or intent.get('livemode')!=bool(payment['live'])
            or (intent.get('metadata') or {}).get('order_id')!=order_id
            or not isinstance(intent.get('id'),str) or not re.fullmatch(r'pi_[A-Za-z0-9]+',intent['id'])
            or (payment['payment_intent'] and payment['payment_intent']!=intent['id'])):
        abort(400)
    if payment['state']=='refund_review':
        return processed()
    credit_order(db, order, payment_audit={'actor':'stripe','source':'stripe-webhook','payment_method':'online card'},commit=False)
    db.execute("update web_payment_sessions set state='paid',payment_intent=?,updated_at=? where order_id=? and state!='refund_review'",
               (intent['id'],p.now_utc_text(),order_id))
    return processed()


def credit_order(db, order, payment_audit=None, *, commit=True):
    tenant, customer, order_id = order["tenant"], order["customer_id"], order["order_id"]
    if postgres():
        db.raw.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (tenant,))
    if not db.execute("""
        select 1 from cloud_customers
        where business_account_public_id=? and customer_public_id=? and status='active'
    """, (tenant, customer)).fetchone():
        abort(409, "The linked salon account is inactive.")
    now = p.now_utc_text()
    claimed = db.execute("update web_orders set paid_at=? where order_id=? and paid_at is null", (now, order_id))
    if claimed.rowcount == 1:
        if payment_audit:
            db.execute("insert into web_order_payment_audit values (?,?,?,?,?,?)",
                       (tenant,order_id,payment_audit['actor'],payment_audit['source'],payment_audit['payment_method'],now))
        summary = p.ensure_cloud_customer_minute_summary(db, tenant, customer)
        if summary["business_account_public_id"] != tenant:
            abort(409)
        after = summary["minutes_available"] + order["minutes"]
        db.execute("""
            insert into cloud_customer_minute_ledger
            (business_account_public_id, customer_public_id, source_reference, entry_type,
             delta_minutes, minutes_after, notes, created_at)
            values (?, ?, ?, 'web_purchase', ?, ?, 'Online package purchase', ?)
        """, (tenant, customer, order_id, order["minutes"], after, now))
        db.execute("""
            update cloud_customer_minute_summary set minutes_available=?, updated_at=?
            where business_account_public_id=? and customer_public_id=?
        """, (after, now, tenant, customer))
    if commit:db.commit()


def order_rows(tenant, status="all"):
    condition = "and o.paid_at is null and (o.stripe_account='' or s.state in ('pending','processing'))" if status == "awaiting" else "and o.paid_at is not null" if status == "paid" else ""
    rows = p.platform_query_all("""
        select o.order_id,o.customer_id,o.offer_id,o.minutes,o.amount,o.paid_at,o.stripe_account,
               s.state as online_state,
               c.customer_number,c.account_number,c.first_name,c.last_name,c.status as customer_status,
               coalesce(w.title,'Tanning course') as title,
               coalesce(a.payment_method,'') as payment_method
        from web_orders o join cloud_customers c
          on c.business_account_public_id=o.tenant and c.customer_public_id=o.customer_id
        left join web_offers w on w.tenant=o.tenant and w.offer_id=o.offer_id
        left join web_order_payment_audit a on a.tenant=o.tenant and a.order_id=o.order_id
        left join web_payment_sessions s on s.order_id=o.order_id and s.tenant=o.tenant
        where o.tenant=? """ + condition + """
        order by case when o.paid_at is null then 0 else 1 end,o.paid_at desc,o.order_id limit 500
    """, (tenant,))
    return [dict(row, payment_status=payment_state(dict(row)), online_payment=bool(row['stripe_account'])) for row in rows]


@bp.route('/salon/<tenant>/course-orders',methods=['GET','POST'])
def orders_page(tenant):
    salon=web.tenant_record(tenant)
    try:account=web.member(tenant,{'owner'})
    except Forbidden:
        if request.method!='GET':raise
        response=web.page(salon=salon,mode='course-owner-required');response.status_code=403;return response
    status=request.args.get('status','all')
    if status not in {'all','awaiting','paid'}:abort(400)
    if request.method=='POST':
        web.verify_csrf()
        method=request.form.get('payment_method','')
        if method not in {'cash','card'} or request.form.get('received')!='yes':
            abort(400,'Select the payment method and confirm payment was received.')
        order=p.platform_query_one("select * from web_orders where tenant=? and order_id=? and stripe_account=''",(tenant,request.form.get('order_id','')))
        if not order:abort(404)
        credit_order(p.get_platform_db(),order,payment_audit={'actor':account['account_id'],'source':'hosted-backoffice','payment_method':method})
        flash('Payment confirmed. Minutes credited once across the salon.','courses')
        return redirect(url_for('checkout.orders_page',tenant=tenant,status=status),code=303)
    return web.page(salon=salon,mode='course-orders',team_account=account,orders=order_rows(tenant,status),order_status=status)


@bp.get('/v1/course-orders')
def device_orders():
    tenant=g.device_terminal['business_account_public_id']
    status=request.args.get('status','all')
    if status not in {'all','awaiting','paid'}:abort(400)
    response=jsonify(ok=True,tenant=tenant,orders=[dict(row) for row in order_rows(tenant,status)])
    response.headers['Cache-Control']='no-store'
    return response


@bp.post('/v1/course-orders/confirm')
def device_confirm_order():
    tenant=g.device_terminal['business_account_public_id']
    device=g.device_terminal['terminal_device_public_id']
    body=request.get_json(silent=True) or {}
    pin=body.get('pin_code','')
    order_id=body.get('order_id','')
    payment_method=body.get('payment_method','')
    if (not isinstance(pin,str) or not re.fullmatch(r'[0-9]{4,12}',pin)
            or not isinstance(order_id,str) or not re.fullmatch(r'(?:[a-f0-9]{32}|[a-f0-9]{48})',order_id)
            or payment_method not in {'cash','card'}):
        return jsonify(ok=False,error='Enter an owner or manager PIN and select cash or card.'),400
    web.throttle(tenant,'course-payment:'+device)
    actor=None
    for row in p.platform_query_all("select record_key,payload from shared_records where tenant=? and kind='staff_users'",(tenant,)):
        fields=json.loads(row['payload'])
        if (fields.get('is_active') and fields.get('role') in {'owner','manager'}
                and hmac.compare_digest(str(fields.get('pin_code','')),pin)):
            actor=row['record_key'];break
    if not actor:
        return jsonify(ok=False,error='An active owner or manager PIN is required.'),403
    db=p.get_platform_db()
    attempt=hashlib.sha256(f"{tenant}:course-payment:{device}".encode()).hexdigest()
    db.execute('delete from web_login_attempts where attempt_key=?',(attempt,))
    order=db.execute("select * from web_orders where tenant=? and order_id=? and stripe_account=''",(tenant,order_id)).fetchone()
    if not order:abort(404)
    credit_order(db,order,payment_audit={'actor':actor,'source':device,'payment_method':payment_method})
    return jsonify(ok=True,tenant=tenant,order_id=order_id,status='paid')
