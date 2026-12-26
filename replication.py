"""Coherent customer snapshot for paired tills.

Amounts are read together, after the device's writes have committed. Consumers
must not combine this snapshot with the legacy correction-delta feed.
"""
import importlib
import json
import math
import re
import hashlib
import secrets
import base64
from decimal import Decimal, ROUND_HALF_UP
from flask import Blueprint, g, jsonify, request, render_template, session, abort, redirect, url_for, flash, Response
import provider as p

shared = importlib.import_module("pi.till-source.native_till_app.shared_state")

bp = Blueprint("replication", __name__)
CREATE_DEFAULTS={
    "staff_users":{"name":"","pin_code":"","role":"staff","is_active":1},
    "package_products":{"name":"","code":"","minutes_included":30,"price":30.0,"validity_days":365,"is_active":1},
    "retail_products":{"name":"","sku":"","size_label":"","unit_label":"","price":0.0,
        "stock_quantity":0,"commission_rate":0.0,"is_active":1,"group_name":None},
    "product_groups":{"name":"","sort_order":0,"is_active":1},
}


def init_schema():
    db = p.get_platform_db()
    db.executescript("""
        create table if not exists shared_records (
            tenant text not null, kind text not null, record_key text not null,
            payload text not null, primary key(tenant,kind,record_key));
        create table if not exists shared_receipts (
            tenant text not null, device text not null, operation_id text not null,
            request_json text not null, response_json text not null,
            primary key(tenant,device,operation_id));
        create table if not exists shared_enrolment (
            tenant text primary key, seed_device text not null, enabled integer not null default 0);
        create table if not exists cloud_redemptions (
            tenant text not null, device text not null, operation_id text not null,
            customer_id text not null, minutes integer not null, state text not null,
            primary key(tenant,device,operation_id));
        create table if not exists shared_assets (
            tenant text not null,digest text not null,content_type text not null,content text not null,
            primary key(tenant,digest));
    """)
    db.commit()


def store_asset(db,tenant,data,digest=None):
    if not data or len(data)>shared.shared_images.MAX_BYTES:
        raise ValueError("Choose an image no larger than 2 MB.")
    mime=shared.shared_images.content_type(data)
    actual=hashlib.sha256(data).hexdigest()
    if digest is not None and digest!=actual:
        raise ValueError("Image checksum does not match.")
    db.execute("insert into shared_assets values(?,?,?,?) on conflict do nothing",
               (tenant,actual,mime,base64.b64encode(data).decode()))
    return actual


@bp.route("/v1/sync/assets/<digest>",methods=["GET","POST"])
def asset(digest):
    if not re.fullmatch(r"[a-f0-9]{64}",digest):
        abort(404)
    tenant=g.device_terminal["business_account_public_id"]
    db=p.get_platform_db()
    if request.method=="POST":
        try:
            encoded=(request.get_json(silent=True) or {}).get("content","")
            if not isinstance(encoded,str) or len(encoded)>3*1024*1024:
                raise ValueError("Image is too large.")
            store_asset(db,tenant,base64.b64decode(encoded,validate=True),digest)
            db.commit()
        except ValueError as error:
            db.rollback()
            return jsonify(ok=False,error=str(error)),400
        return jsonify(ok=True)
    row=db.execute("select * from shared_assets where tenant=? and digest=?",(tenant,digest)).fetchone()
    if not row:
        abort(404)
    response=Response(base64.b64decode(row["content"]),mimetype=row["content_type"])
    response.headers.update({"Cache-Control":"private, max-age=31536000, immutable","X-Content-Type-Options":"nosniff"})
    return response


@bp.get("/salon/<tenant>/shared-images/<digest>")
def public_image(tenant,digest):
    if not re.fullmatch(r"[a-f0-9]{64}",digest):
        abort(404)
    import salon_web
    salon_web.tenant_record(tenant)
    db=p.get_platform_db()
    referenced=any(digest in shared.shared_images.digests([json.loads(r["payload"])]) for r in db.execute(
        "select payload from shared_records where tenant=?",(tenant,)).fetchall())
    row=db.execute("select * from shared_assets where tenant=? and digest=?",(tenant,digest)).fetchone() if referenced else None
    if not row:
        abort(404)
    response=Response(base64.b64decode(row["content"]),mimetype=row["content_type"])
    response.headers.update({"Cache-Control":"public, max-age=31536000, immutable","X-Content-Type-Options":"nosniff"})
    return response


def reconcile_redemption(db, tenant, device, operation, customer, minutes):
    """Close an absent intent atomically, without touching either minute ledger."""
    if p.postgres():
        db.raw.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (tenant,))
    row = db.execute("select * from cloud_redemptions where tenant=? and device=? and operation_id=?",
                     (tenant, device, operation)).fetchone()
    if row and (row["customer_id"] != customer or row["minutes"] != minutes):
        raise ValueError("Authorisation identity does not match.")
    if row:
        return row["state"]
    if db.execute("""select 1 from cloud_customer_minute_ledger
            where business_account_public_id=? and terminal_device_public_id=? and source_event_id=? limit 1""",
            (tenant,device,operation)).fetchone():
        return "review_required"
    # A tombstone also prevents a delayed original request from reserving minutes.
    db.execute("insert into cloud_redemptions values(?,?,?,?,?,?)",
               (tenant, device, operation, customer, minutes, "cancelled"))
    return "cancelled"


@bp.post("/v1/sync/reconcile-authorisation")
def reconcile_authorisation():
    terminal = g.device_terminal
    body = request.get_json(silent=True) or {}
    operation, customer, minutes = body.get("operation_id"), body.get("customer_public_id"), body.get("minutes")
    if (not isinstance(operation, str) or not re.fullmatch(r"[a-f0-9]{32}", operation)
            or not isinstance(customer, str) or not customer or type(minutes) is not int or not 1 <= minutes <= 10000):
        abort(400)
    db = p.get_platform_db()
    try:
        state = reconcile_redemption(db, terminal["business_account_public_id"],
            terminal["terminal_device_public_id"], operation, customer, minutes)
        db.commit()
    except ValueError as error:
        db.rollback()
        return jsonify(ok=False, error=str(error)), 409
    response = jsonify(ok=True, state=state, operation_id=operation, customer_public_id=customer, minutes=minutes)
    response.headers["Cache-Control"] = "no-store, private"
    return response


@bp.post("/v1/sync/reserve-minutes")
def reserve_minutes():
    terminal = g.device_terminal
    tenant,device = terminal["business_account_public_id"],terminal["terminal_device_public_id"]
    body = request.get_json(silent=True) or {}
    operation,customer,minutes = body.get("operation_id",""),body.get("customer_public_id",""),body.get("minutes")
    if (not isinstance(operation,str) or not re.fullmatch(r"[a-f0-9]{32}",operation)
            or not isinstance(customer,str) or type(minutes) is not int or not 1<=minutes<=10000):
        abort(400)
    cancel = body.get("cancel") is True
    db = p.get_platform_db()
    if p.postgres():
        db.raw.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))",(tenant,))
    if not cancel and not db.execute("select 1 from cloud_customers where business_account_public_id=? and customer_public_id=? and status='active'",
                      (tenant,customer)).fetchone():
        return jsonify(ok=False,error="The linked customer account is unavailable."),409
    existing = db.execute("select * from cloud_redemptions where tenant=? and device=? and operation_id=?",
                          (tenant,device,operation)).fetchone()
    if not cancel and enabled(db,tenant):
        staff=db.execute("select payload from shared_records where tenant=? and kind='staff_users' and record_key=?",
                         (tenant,body.get("staff_shared_id") or "")).fetchone()
        if not staff or not json.loads(staff["payload"]).get("is_active"):
            return jsonify(ok=False,error="Wait for an active staff account to sync before using course minutes.",
                           error_code="STAFF_UNAVAILABLE",definitive=not bool(existing)),409
    if existing and (existing["customer_id"]!=customer or existing["minutes"]!=minutes):
        return jsonify(ok=False,error="Authorisation identity does not match."),409
    if existing and existing["state"]=="committed":
        return jsonify(ok=False,error="This session has already been recorded."),409
    if existing and existing["state"]=="cancelled":
        return jsonify(ok=True,state="cancelled",operation_id=operation)
    if existing and not cancel:
        return jsonify(ok=True,state="reserved",operation_id=operation)
    if not existing:
        db.execute("insert into cloud_redemptions values(?,?,?,?,?,?)",
            (tenant,device,operation,customer,minutes,"cancelled" if cancel else "reserved"))
    if not cancel or existing:
        summary = p.ensure_cloud_customer_minute_summary(db,tenant,customer)
        delta = minutes if cancel else -minutes
        after = int(summary["minutes_available"])+delta
        if after<0:
            db.rollback()
            return jsonify(ok=False,error="Not enough synced course minutes are available.",definitive=True),409
        db.execute("""insert into cloud_customer_minute_ledger(business_account_public_id,customer_public_id,
            terminal_device_public_id,source_event_id,entry_type,delta_minutes,minutes_after,notes,created_at)
            values(?,?,?,?,?,?,?,?,?)""",(tenant,customer,device,operation,
            "reservation_cancelled" if cancel else "minutes_reserved",delta,after,
            "Cancelled unstarted session" if cancel else "Reserved for till session",p.now_utc_text()))
        db.execute("update cloud_customer_minute_summary set minutes_available=?,updated_at=current_timestamp where customer_public_id=?",
                   (after,customer))
    if cancel:
        db.execute("update cloud_redemptions set state='cancelled' where tenant=? and device=? and operation_id=?",
                   (tenant,device,operation))
    db.commit()
    response = jsonify(ok=True,state="cancelled" if cancel else "reserved",operation_id=operation)
    response.headers["Cache-Control"]="no-store, private"
    return response


def validate(kind, key, value):
    if kind not in shared.FIELDS or not isinstance(key,str) or not 0 < len(key) <= 200:
        raise ValueError("Invalid shared record identity.")
    allowed = set(shared.FIELDS[kind]) | {"site_code","device_number","group_name"}
    if not isinstance(value,dict) or not value or set(value) - allowed:
        raise ValueError("Invalid shared record fields.")
    required = {"staff_users":{"name","pin_code","role","is_active"},
        "package_products":{"name","code","minutes_included","price","validity_days","is_active"},
        "retail_products":{"name","sku","price","stock_quantity","is_active"},
        "business_settings":{"business_name"},"pricing_rules":{"price_per_minute","is_active"},
        "product_groups":{"name","sort_order","is_active"},"sunbeds":{"room_number","display_name","is_active"},
        "sites":{"name","code","is_active"},"devices":{"device_name","device_number","is_active"}}
    if not required[kind] <= value.keys():
        raise ValueError("Shared record is incomplete.")
    for field in ("name","business_name","display_name","device_name","code","sku"):
        if field in value and (not isinstance(value[field],str) or not value[field].strip()):
            raise ValueError("Enter the record's name and code.")
    if kind == "package_products" and (not value["minutes_included"] or value["price"] <= 0):
        raise ValueError("Courses need positive minutes and price.")
    if kind in {"package_products","retail_products"} and value["code" if kind == "package_products" else "sku"] != key:
        raise ValueError("The shared product code cannot change on an existing record.")
    if kind in {"sites","product_groups"} and value["code" if kind == "sites" else "name"] != key:
        raise ValueError("The shared record code cannot change on an existing record.")
    if kind in {"devices","sunbeds","pricing_rules"}:
        field = {"devices":"device_number","sunbeds":"room_number","pricing_rules":"device_number"}[kind]
        if json.loads(key) != [value.get("site_code"),value.get(field)]:
            raise ValueError("The site/bed assignment cannot change on an existing shared record.")
    for field, item in value.items():
        if isinstance(item,(dict,list)) or isinstance(item,str) and (len(item)>1000 or "\x00" in item):
            raise ValueError("Invalid shared field value.")
        if isinstance(item,float) and not math.isfinite(item):
            raise ValueError("Invalid numeric value.")
        if field in {"logo_asset","bed_image_asset","catalogue_asset"} and (not isinstance(item,str) or item and not re.fullmatch(r"[a-f0-9]{64}",item)):
            raise ValueError("Invalid shared image identity.")
        if field=="catalogue_name" and (not isinstance(item,str) or len(item)>200 or '/' in item or '\\' in item):
            raise ValueError("Invalid catalogue image name.")
        if field in {"happy_hour_enabled","is_active","email_reports_enabled","auto_email_shift_reports","auto_email_daily_reports","smtp_use_tls"} and item not in (0,1):
            raise ValueError("Invalid enabled state.")
        if field in {"stock_quantity","minutes_included","validity_days","room_number"} and (type(item) is not int or item<0):
            raise ValueError("Invalid quantity.")
        if field in {"price","price_per_minute","peak_price_per_minute","happy_hour_price_per_minute","commission_rate"} and (type(item) not in (int,float) or item<0):
            raise ValueError("Invalid price.")
        if field.startswith("happy_hour_") and field.endswith(("_start","_end")) and not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]",str(item)):
            raise ValueError("Enter a valid 24-hour time.")
        if field in {"default_prep_minutes","default_cooldown_minutes","default_package_validity_days","smtp_port"} and (type(item) is not int or not 0<=item<=65535):
            raise ValueError("Invalid timing or port value.")
        if field.endswith("_color") and not re.fullmatch(r"#[a-fA-F0-9]{6}",str(item)):
            raise ValueError("Choose a valid colour.")
        if field=="currency_symbol" and item not in {"GBP","Ã‚Â£"}:
            raise ValueError("This salon's payments currently use GBP.")
    if kind == "staff_users":
        if value.get("role") not in {"owner","manager","staff"}:
            raise ValueError("Invalid staff role.")
        if not re.fullmatch(r"[0-9]{4,12}",str(value.get("pin_code",""))):
            raise ValueError("Staff PIN must contain 4Ã¢â‚¬â€œ12 digits.")


def exchange(db, tenant, device, body):
    if not isinstance(body,dict):
        raise ValueError("Invalid shared sync request.")
    op = body.get("operation_id", "")
    if not re.fullmatch(r"[a-f0-9]{32}",op) or not isinstance(body.get("edits"),list) or len(body["edits"])>500:
        raise ValueError("Invalid shared sync batch.")
    if p.postgres():
        db.raw.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (tenant,))
    sync_registry_sites(db,tenant)
    encoded = hashlib.sha256(json.dumps(body,sort_keys=True).encode()).hexdigest()
    receipt = db.execute("select * from shared_receipts where tenant=? and device=? and operation_id=?",
                         (tenant,device,op)).fetchone()
    if receipt:
        if receipt["request_json"] != encoded:
            raise ValueError("Operation identity was reused with different data.")
        return shared_snapshot(db,tenant)
    identities = set()
    for edit in body["edits"]:
        kind,key = edit["kind"],edit["key"]
        if (kind,key) in identities:
            raise ValueError("Duplicate shared edits.")
        identities.add((kind,key))
        validate(kind,key,edit["after"])
        if edit.get("before") is not None:
            validate(kind,key,edit["before"])
        row = db.execute("select payload from shared_records where tenant=? and kind=? and record_key=?",
                         (tenant,kind,key)).fetchone()
        current = json.loads(row["payload"]) if row else None
        result = shared.merge(edit.get("before"),edit["after"],current)
        validate(kind,key,result)
        db.execute("""insert into shared_records values(?,?,?,?) on conflict(tenant,kind,record_key)
            do update set payload=excluded.payload""", (tenant,kind,key,json.dumps(result,sort_keys=True)))
    pins = set()
    for row in db.execute("select payload from shared_records where tenant=? and kind='staff_users'", (tenant,)):
        staff = json.loads(row["payload"])
        if staff.get("is_active"):
            if staff["pin_code"] in pins:
                raise ValueError("Active staff PINs must be unique.")
            pins.add(staff["pin_code"])
    for row in db.execute("select kind,payload from shared_records where tenant=?",(tenant,)).fetchall():
        value=json.loads(row["payload"])
        for digest in shared.shared_images.digests([value]):
            if not db.execute("select 1 from shared_assets where tenant=? and digest=?",(tenant,digest)).fetchone():
                raise ValueError("Upload the shared image before assigning it.")
        for field,kind in (("site_code","sites"),("group_name","product_groups")):
            if value.get(field) is not None and not db.execute(
                "select 1 from shared_records where tenant=? and kind=? and record_key=?",
                (tenant,kind,value[field])).fetchone():
                raise ValueError("Create the linked "+field+" before assigning this record.")
        if row["kind"]=="pricing_rules" and value.get("device_number") is not None:
            key=json.dumps([value.get("site_code"),value["device_number"]])
            if not db.execute("select 1 from shared_records where tenant=? and kind='devices' and record_key=?",(tenant,key)).fetchone():
                raise ValueError("Create the linked bed before assigning its price.")
    if body["edits"]:
        project(db,tenant)
    result = shared_snapshot(db,tenant)
    if body["edits"]:
        db.execute("insert into shared_receipts values(?,?,?,?,?)",(tenant,device,op,encoded,'{"ok":true}'))
    return result


def sync_registry_sites(db,tenant):
    # Site names/status edited in the software-manager console participate in
    # the same stream, including newly provisioned branches.
    for site in db.execute("select site_code,site_name,status from cloud_business_sites where business_account_public_id=?",(tenant,)).fetchall():
        if not site["site_code"]:
            continue
        payload={"code":site["site_code"],"name":site["site_name"],"is_active":int(site["status"]=="active")}
        encoded=json.dumps(payload,sort_keys=True)
        db.execute("""insert into shared_records values(?,'sites',?,?) on conflict(tenant,kind,record_key)
            do update set payload=excluded.payload where shared_records.payload<>excluded.payload""",(tenant,site["site_code"],encoded))


def shared_snapshot(db,tenant):
    sync_registry_sites(db,tenant)
    return {"ok":True,"records":[{"kind":r["kind"],"key":r["record_key"],"payload":json.loads(r["payload"])}
        for r in db.execute("select * from shared_records where tenant=? order by kind,record_key",(tenant,)).fetchall()]}


def enabled(db, tenant):
    row = db.execute("select enabled from shared_enrolment where tenant=?",(tenant,)).fetchone()
    return bool(row and row["enabled"])


@bp.route("/platform/business/<tenant>/shared-sync", methods=["GET","POST"])
def enrol(tenant):
    if not (session.get("platform_admin_authenticated") or session.get("salonmax_platform_authed")):
        abort(403)
    db = p.get_platform_db()
    if not db.execute("select 1 from cloud_business_accounts where business_account_public_id=?",(tenant,)).fetchone():
        abort(404)
    csrf = session.setdefault("shared_sync_csrf",secrets.token_urlsafe(32))
    if request.method == "POST":
        body = request.get_json(silent=True) or {}
        if not isinstance(body,dict):
            abort(400)
        if not secrets.compare_digest(csrf,str(body.get("csrf") or "")):
            abort(403)
        if body.get("enabled") is False:
            db.execute("update shared_enrolment set enabled=0 where tenant=?",(tenant,))
            db.commit()
            return jsonify(ok=True,enabled=False)
        seed = str(body.get("seed_device") or "")
        if not db.execute("select 1 from cloud_terminal_registry where business_account_public_id=? and terminal_device_public_id=?",
                          (tenant,seed)).fetchone():
            abort(400)
        if body.get("reconciled") is not True:
            abort(409,"Reconcile the source till and save a backup first.")
        db.execute("""insert into shared_enrolment values(?,?,1) on conflict(tenant)
            do update set seed_device=excluded.seed_device,enabled=1""",(tenant,seed))
        db.commit()
    row = db.execute("select * from shared_enrolment where tenant=?",(tenant,)).fetchone()
    response = jsonify(ok=True,csrf=csrf,enrolment=dict(row) if row else None)
    response.headers["Cache-Control"] = "no-store, private"
    return response


@bp.get("/v1/sync/site-identity")
def site_identity():
    terminal=g.device_terminal
    row=p.get_platform_db().execute("""select site_public_id,site_code,site_name from cloud_business_sites
        where business_account_public_id=? and site_public_id=?""",
        (terminal["business_account_public_id"],terminal["site_public_id"])).fetchone()
    if not row:
        abort(409)
    response=jsonify(ok=True,site=dict(row))
    response.headers["Cache-Control"]="no-store, private"
    return response


def project(db,tenant):
    """Customer-facing catalogue and salon title read projections of shared data."""
    for row in db.execute("select kind,record_key,payload from shared_records where tenant=?",(tenant,)).fetchall():
        value = json.loads(row["payload"])
        if row["kind"] == "package_products":
            amount = int((Decimal(str(value["price"])) * 100).quantize(Decimal("1"),rounding=ROUND_HALF_UP))
            db.execute("""insert into web_offers(tenant,offer_id,title,minutes,amount,validity_days,active)
                values(?,?,?,?,?,?,?) on conflict(tenant,offer_id) do update set
                title=excluded.title,minutes=excluded.minutes,amount=excluded.amount,
                validity_days=excluded.validity_days,active=excluded.active""",
                (tenant,"till:"+row["record_key"],value["name"],value["minutes_included"],amount,
                 value["validity_days"],value["is_active"]))
        elif row["kind"] == "business_settings" and value.get("business_name"):
            db.execute("update cloud_business_accounts set business_name=? where business_account_public_id=?",
                       (value["business_name"],tenant))
        elif row["kind"] == "sites":
            db.execute("""update cloud_business_sites set site_name=?,status=?
                where business_account_public_id=? and site_code=?""",
                (value["name"],"active" if value["is_active"] else "archived",tenant,value["code"]))


@bp.route("/salon/<tenant>/shared-settings", methods=["GET","POST"])
def editor(tenant):
    import salon_web as web
    salon = web.tenant_record(tenant)
    account=web.member(tenant,{"owner"})
    db = p.get_platform_db()
    if not enabled(db,tenant):
        abort(409,"Shared settings await reconciliation.")
    kind = request.values.get("kind","business_settings")
    if kind not in shared.FIELDS:
        abort(404)
    if request.method=='GET':
        import backoffice_relay
        from backoffice import office_url
        target={'business_settings':'settings','sunbeds':'sunbeds','staff_users':'staff',
                'package_products':'packages','retail_products':'store','pricing_rules':'pricing'}.get(kind)
        if target and request.args.get('appearance')!='1' and office_url(tenant):
            return backoffice_relay.entry(office_url(tenant).strip('/'),target)
    if request.method == "POST":
        web.verify_csrf()
        if p.postgres():
            db.raw.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))",(tenant,))
        key = request.form.get("key","")
        creating=request.form.get("action")=="create" and kind in CREATE_DEFAULTS
        if creating:
            before=None
            after=dict(CREATE_DEFAULTS[kind])
        else:
            row = db.execute("select payload from shared_records where tenant=? and kind=? and record_key=?",
                             (tenant,kind,key)).fetchone()
            if not row:
                abort(404)
            if not secrets.compare_digest(hashlib.sha256(row["payload"].encode()).hexdigest(),request.form.get("revision","")):
                abort(409,"This record changed. Reload and review the latest details before saving.")
            before = json.loads(row["payload"])
            after = dict(before)
        try:
            for field in list(after):
                if field not in request.form:
                    continue
                raw = request.form[field].strip()
                if field in {"pin_code","smtp_password"} and not raw:
                    continue
                old = after[field]
                after[field] = int(raw) if type(old) is int else float(raw) if type(old) is float else (raw or None) if old is None else raw
            if creating:
                key=after.get("code") or after.get("sku") or (after["name"] if kind=="product_groups" else "staff_"+secrets.token_hex(16))
            for virtual in shared.shared_images.MAPPING.get(kind,{}):
                upload=request.files.get(virtual)
                if upload and upload.filename:
                    after[virtual]=store_asset(db,tenant,upload.read(shared.shared_images.MAX_BYTES+1))
                if request.form.get("clear_"+virtual)=="1":
                    after[virtual]=""
                    if virtual=="catalogue_asset":
                        after["catalogue_name"]=""
            exchange(db,tenant,"hosted-owner",{"operation_id":secrets.token_hex(16),"edits":[
                {"kind":kind,"key":key,"before":before,"after":after}]})
            db.commit()
        except (ValueError,KeyError,TypeError) as error:
            db.rollback()
            abort(409,str(error))
        flash("Saved. Connected tills will receive the change on their next sync.")
        return redirect(url_for("replication.editor",tenant=tenant,kind=kind),code=303)
    rows = db.execute("select * from shared_records where tenant=? and kind=? order by record_key",(tenant,kind)).fetchall()
    entries = [{"key":r["record_key"],"revision":hashlib.sha256(r["payload"].encode()).hexdigest(),
                "fields":json.loads(r["payload"])} for r in rows]
    token = session.setdefault("salon_csrf",secrets.token_urlsafe(32))
    from backoffice import SECTIONS,office_url
    address=office_url(tenant)
    response = p.app.make_response(render_template("shared_settings.html",salon=salon,tenant=tenant,
        kind=kind,kinds=shared.FIELDS,entries=entries,csrf=token,create_fields=CREATE_DEFAULTS.get(kind),
        account=account,sections=SECTIONS,appearance_only=kind=='business_settings' and request.args.get('appearance')=='1',slug=address.lstrip('/') if address else '',section={
            'business_settings':'settings','sunbeds':'sunbeds','staff_users':'staff','package_products':'packages',
            'retail_products':'store','pricing_rules':'pricing'}.get(kind)))
    response.headers["Cache-Control"] = "no-store, private"
    return response


@bp.post("/v1/sync/shared-state")
def shared_state():
    terminal = g.device_terminal
    tenant, device = terminal["business_account_public_id"],terminal["terminal_device_public_id"]
    db = p.get_platform_db()
    enrolled = db.execute("select * from shared_enrolment where tenant=?", (tenant,)).fetchone()
    if not enrolled or not enrolled["enabled"]:
        return jsonify(ok=False,error="Shared sync awaits initial reconciliation."),409
    if device != enrolled["seed_device"] and not db.execute("select 1 from shared_records where tenant=? limit 1",(tenant,)).fetchone():
        return jsonify(ok=False,error="The nominated source till must sync first."),409
    try:
        result = exchange(db,tenant,device,request.get_json(silent=True) or {})
        db.commit()
    except (ValueError,KeyError,TypeError) as error:
        db.rollback()
        return jsonify(ok=False,error=str(error),records=shared_snapshot(db,tenant)["records"]),409
    response = jsonify(result)
    db.commit()
    response.headers["Cache-Control"] = "no-store, private"
    return response


@bp.get("/v1/sync/customer-state")
def customer_state():
    tenant = g.device_terminal["business_account_public_id"]
    db = p.get_platform_db()
    if p.postgres():
        db.raw.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (tenant,))
    rows = db.execute("""
        select c.customer_public_id,c.customer_number,c.account_number,
            c.first_name,c.last_name,c.phone,c.email,c.birthday,c.postal_address,
            c.profile_synced_at,c.status,
            coalesce(m.minutes_available,0) as minutes_available,
            coalesce(b.current_balance,'0.00') as current_balance
        from cloud_customers c
        left join cloud_customer_minute_summary m
            on m.business_account_public_id=c.business_account_public_id
            and m.customer_public_id=c.customer_public_id
        left join cloud_customer_balance_summary b
            on b.business_account_public_id=c.business_account_public_id
            and b.customer_public_id=c.customer_public_id
        where c.business_account_public_id=?
        order by c.customer_public_id
    """, (tenant,)).fetchall()
    import staff_audit
    response = jsonify(ok=True, data={"format": "customer-state-v1",
        "customers": [dict(row) for row in rows], "staff_audit":staff_audit.rows(db,tenant)})
    response.headers["Cache-Control"] = "no-store, private"
    return response


@bp.post("/v1/sync/register-customer")
def register_customer():
    import customer_profiles
    tenant = g.device_terminal["business_account_public_id"]
    body = request.get_json(silent=True) or {}
    identity = str(body.get("creation_id") or "")
    number = str(body.get("customer_number") or "")
    profile = body.get("profile")
    if not isinstance(profile,dict):
        abort(400)
    db = p.get_platform_db()
    if p.postgres():
        db.raw.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))",(tenant,))
    if identity:
        if not re.fullmatch(r"pending_[a-f0-9]{32}",identity):
            abort(400)
        public_id = "cus_" + identity[8:]
        row = db.execute("select * from cloud_customers where customer_public_id=?",(public_id,)).fetchone()
        if row and row["business_account_public_id"] != tenant:
            abort(409)
        if not row:
            numbers = db.execute("select customer_number,account_number from cloud_customers where business_account_public_id=?",(tenant,)).fetchall()
            numeric = [1000]+[int(r[f]) for r in numbers for f in ("customer_number","account_number") if str(r[f] or "").isascii() and str(r[f] or "").isdigit()]
            number = str(max(numeric)+1)
            db.execute("""insert into cloud_customers(business_account_public_id,customer_public_id,
                customer_number,account_number,first_name,last_name,status) values(?,?,?,?,?,?,'active')""",
                (tenant,public_id,number,number,profile.get("first_name",""),profile.get("last_name","")))
            try:
                customer_profiles.save_profile(db,tenant,public_id,profile)
            except customer_profiles.ProfileError as error:
                db.rollback()
                return jsonify(ok=False,error=str(error)),400
            row = db.execute("select * from cloud_customers where customer_public_id=?",(public_id,)).fetchone()
    else:
        # One-time adoption of pre-existing rows: number alone is insufficient.
        matches = db.execute("select * from cloud_customers where business_account_public_id=? and customer_number=?",
                             (tenant,number)).fetchall()
        if len(matches)!=1 or any(str(matches[0][f] or "").strip()!=str(profile.get(f) or "").strip()
                                  for f in ("first_name","last_name")):
            return jsonify(ok=False,error="Existing customer identity needs reconciliation."),409
        row = matches[0]
    from customer_privacy import erased
    if erased(db,tenant,row['customer_public_id']):
        return jsonify(ok=False,error="This customer record was erased; create a new account instead."),409
    import staff_audit
    creator=body.get('created_by')
    if isinstance(creator,dict) and creator.get('actor_id'):
        staff=db.execute("select payload from shared_records where tenant=? and kind='staff_users' and record_key=?",(tenant,creator['actor_id'])).fetchone()
        if not staff:abort(409,'The creating staff identity needs to sync first.')
        audit_id=str(creator.get('audit_id') or '')
        if not re.fullmatch(r'created:[a-f0-9]{32}',audit_id):abort(400)
        staff_audit.record(db,tenant,audit_id,row['customer_public_id'],'Customer created',creator['actor_id'],'Till',
            occurred_at=str(creator.get('occurred_at') or p.now_utc_text())[:50], name=str(creator.get('staff_name') or json.loads(staff['payload'])['name'])[:150])
    db.commit()
    response = jsonify(ok=True,customer_public_id=row["customer_public_id"],customer_number=row["customer_number"],account_number=row["account_number"])
    response.headers["Cache-Control"] = "no-store, private"
    return response
