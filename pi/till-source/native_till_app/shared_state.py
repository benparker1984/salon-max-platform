"""Versioned, durable shared configuration replication.

No customer credentials, terminal identity, GPIO assignments or cash sessions
belong in this feed. Conflicting edits are retained for review, never discarded.
"""
import json
import uuid
import hashlib
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from . import shared_images

# Explicit fields keep device credentials and hardware wiring off the shared feed.
FIELDS = {
    "sites": ("name","code","is_active"),
    "devices": ("device_name","device_number","is_active"),
    "staff_users": ("name", "pin_code", "role", "is_active"),
    "package_products": ("name", "code", "minutes_included", "price", "validity_days", "is_active"),
    "retail_products": ("name", "sku", "size_label", "unit_label", "price", "stock_quantity", "commission_rate", "is_active"),
    "product_groups": ("name", "sort_order", "is_active"),
    "business_settings": ("business_name", "currency_symbol", "default_package_validity_days",
        "logo_asset",
        "till_primary_color", "till_button_color", "till_background_color", "till_text_color",
        "peak_price_per_minute", "happy_hour_price_per_minute", "happy_hour_enabled",
        "happy_hour_1_start", "happy_hour_1_end", "happy_hour_2_start", "happy_hour_2_end",
        "till_theme_preset", "management_report_emails", "email_reports_enabled",
        "report_from_email", "smtp_host", "smtp_port", "smtp_username", "smtp_password", "smtp_use_tls",
        "auto_email_shift_reports", "auto_email_daily_reports", "default_prep_minutes", "default_cooldown_minutes"),
    "pricing_rules": ("price_per_minute", "is_active"),
    "sunbeds": ("room_number", "room_name", "bed_name", "display_name", "manufacturer", "model",
        "bed_type", "is_active", "bed_image_asset", "catalogue_asset", "catalogue_name"),
}


def install(db):
    db.executescript("""
        create table if not exists replica_baseline (
            kind text not null, record_key text not null, payload text not null,
            primary key(kind,record_key));
        create table if not exists replica_pending (
            operation_id text primary key, body text not null);
        create table if not exists replica_health (
            id integer primary key, last_success text, error text not null default '');
        create table if not exists replica_conflict (id integer primary key,response text not null);
    """)
    for table in FIELDS:
        columns = {r["name"] for r in db.execute(f"pragma table_info({table})")}
        if columns and "shared_id" not in columns:
            db.execute(f"alter table {table} add column shared_id text")
        if columns:
            if table == "staff_users":
                # Existing copies can bootstrap the same PIN identity; conflicting
                # names/roles still stop at the server instead of silently merging.
                for row in db.execute("select id,pin_code from staff_users where shared_id is null").fetchall():
                    key = "staff_" + hashlib.sha256(str(row["pin_code"]).encode()).hexdigest()
                    if db.execute("select 1 from staff_users where shared_id=?",(key,)).fetchone():
                        key = "staff_" + uuid.uuid4().hex
                    db.execute("update staff_users set shared_id=? where id=?", (key,row["id"]))
            db.execute(f"update {table} set shared_id=lower(hex(randomblob(16))) where shared_id is null")
            db.execute(f"create unique index if not exists {table}_shared_id on {table}(shared_id)")
    db.commit()


def bind(repo):
    identity=repo.local_device_identity()
    if identity is None:
        raise ValueError("Pair this till before synchronising.")
    tenant=identity["business_account_public_id"]
    with repo.connection() as db:
        db.execute("create table if not exists replica_identity(id integer primary key,tenant text not null)")
        row=db.execute("select tenant from replica_identity where id=1").fetchone()
        if row and row["tenant"]!=tenant:
            raise ValueError("This database belongs to another salon. Complete the fresh-install reset first.")
        db.execute("insert into replica_identity values(1,?) on conflict(id) do nothing",(tenant,))
        db.execute("""create table if not exists replica_site_mapping(id integer primary key,
            site_public_id text,local_site_id integer,site_code text,site_name text)""")
        mapped=db.execute("select 1 from replica_site_mapping where id=1").fetchone()
    if not mapped:
        lease=repo.current_licence_lease()
        base=str(repo.sync_settings().get("sync_api_base_url") or "").rstrip("/")
        if lease is None or not base.startswith("https://"):
            raise ValueError("Connect this paired till to verify its site identity.")
        headers={"X-SalonMax-Business-Id":tenant,"X-SalonMax-Device-Id":identity["terminal_device_public_id"],
                 "Authorization":"Bearer "+lease["signed_token"]}
        with urlopen(Request(base+"/sync/site-identity",headers=headers),timeout=15) as response:
            result=json.load(response)
        site=result.get("site",{})
        if result.get("ok") is not True or site.get("site_public_id")!=identity["site_public_id"] or not site.get("site_code"):
            raise ValueError("The paired site's identity needs review.")
        with repo.connection() as db:
            db.execute("begin immediate")
            local=db.execute("select site_id from terminals order by id limit 1").fetchone()
            if not local:
                raise ValueError("The paired till needs a local site allocation.")
            if db.execute("select 1 from sites where code=? and id<>?",(site["site_code"],local["site_id"])).fetchone():
                raise ValueError("Duplicate site identity needs reconciliation before synchronising.")
            db.execute("update sites set name=?,code=? where id=?",(site["site_name"],site["site_code"],local["site_id"]))
            db.execute("insert into replica_site_mapping values(1,?,?,?,?)",
                (site["site_public_id"],local["site_id"],site["site_code"],site["site_name"]))


def records(db):
    result = {}
    for kind, fields in FIELDS.items():
        columns = {r["name"] for r in db.execute(f"pragma table_info({kind})")}
        if not columns:
            continue
        for row in db.execute(f"select * from {kind}"):
            if not row["shared_id"]:
                continue
            key = row["shared_id"]
            if kind == "business_settings":
                key = "salon"
            elif kind in {"retail_products", "package_products"}:
                key = row["sku" if kind == "retail_products" else "code"]
            payload = {f: row[f] for f in fields if f in columns}
            payload.update(shared_images.capture(kind,row))
            if kind == "sites":
                key = row["code"]
            if kind in {"pricing_rules", "sunbeds", "devices"}:
                site = db.execute("select code from sites where id=?", (row["site_id"],)).fetchone() if row["site_id"] else None
                payload["site_code"] = site["code"] if site else None
                if kind == "devices":
                    key = json.dumps([payload["site_code"],row["device_number"]])
                elif kind == "pricing_rules":
                    device = db.execute("select device_number from devices where id=?", (row["device_id"],)).fetchone() if row["device_id"] else None
                    payload["device_number"] = device["device_number"] if device else None
                    key = json.dumps([payload["site_code"], payload["device_number"]])
                else:
                    key = json.dumps([payload["site_code"], row["room_number"]])
            if kind == "retail_products" and "group_id" in columns:
                group = db.execute("select name from product_groups where id=?", (row["group_id"],)).fetchone()
                payload["group_name"] = group["name"] if group else None
            if kind == "product_groups":
                key = row["name"]
            identity = (kind, str(key))
            if identity in result:
                raise ValueError("Duplicate shared record identity requires review: " + kind)
            result[identity] = (row["id"], payload)
    return result


def prepare(db):
    """Persist the operation before HTTP; a lost reply retries the same operation."""
    db.execute("begin immediate")
    pending = db.execute("select * from replica_pending limit 1").fetchone()
    if pending:
        db.commit()
        return pending["operation_id"], json.loads(pending["body"])
    current = records(db)
    baseline = {(r["kind"],r["record_key"]):json.loads(r["payload"])
                for r in db.execute("select * from replica_baseline")}
    edits = []
    for (kind,key), (_, value) in current.items():
        old = baseline.get((kind,key))
        if old != value:
            edits.append({"kind":kind,"key":key,"before":old,"after":value})
    # A hard delete must propagate as an archive, retaining historical references.
    for (kind,key), old in baseline.items():
        if (kind,key) not in current:
            edits.append({"kind":kind,"key":key,"before":old,"after":{**old,"is_active":0}})
    op = uuid.uuid4().hex
    body = {"operation_id":op,"edits":edits}
    db.execute("insert into replica_pending values(?,?)", (op,json.dumps(body,sort_keys=True)))
    db.commit()
    return op, body


def merge(before, after, current):
    """Merge independent fields; quantities commute, concurrent scalar edits conflict."""
    if before is None:
        if current is not None and current != after:
            raise ValueError("Existing record differs from initial till data; review required.")
        return after
    if current is None:
        raise ValueError("Shared record is missing; review required.")
    result = dict(current)
    for field, value in after.items():
        if before.get(field) == value:
            continue
        if field == "stock_quantity":
            result[field] = int(current.get(field,0)) + int(value) - int(before.get(field,0))
            if result[field] < 0:
                raise ValueError("Stock would become negative; review required.")
        elif current.get(field) not in (before.get(field), value):
            raise ValueError("Concurrent changes to " + field + " require review.")
        else:
            result[field] = value
    return result


def fingerprint(current):
    return hashlib.sha256(json.dumps(sorted((k[0],k[1],v[1]) for k,v in current.items()),sort_keys=True).encode()).hexdigest()


def apply(db, operation_id, response, *, force=False, expected_local=None, baselines=None, retire_unpublished=False, bootstrap=False):
    if response.get("ok") is not True:
        raise ValueError(response.get("error", "Shared sync was not acknowledged."))
    db.execute("begin immediate")
    try:
        pending = db.execute("select body from replica_pending where operation_id=?", (operation_id,)).fetchone()
        if not pending:
            raise ValueError("Sync operation is no longer pending.")
        sent = {(e["kind"],e["key"]):e["after"] for e in json.loads(pending["body"])["edits"]}
        if bootstrap:
            if db.execute("select 1 from transactions limit 1").fetchone() or db.execute("select 1 from local_sync_outbox where status!='acknowledged' limit 1").fetchone():
                raise ValueError("A fresh till acquired sales before initialisation; reconcile it before loading settings.")
            for table in ("till_sessions","customer_packages","staff_shifts","stock_adjustments","sunbed_usage_log"):
                if db.execute("select 1 from sqlite_master where type='table' and name=?",(table,)).fetchone() and db.execute(f"select 1 from {table} limit 1").fetchone():
                    raise ValueError("This replacement contains local history; reconcile it before initialising shared settings.")
            mapping=db.execute("select * from replica_site_mapping where id=1").fetchone()
            if not mapping:
                raise ValueError("Verify the paired site before initialising shared settings.")
            for table in ("pricing_rules","sunbeds","retail_products","package_products","product_groups","staff_users","devices"):
                if db.execute("select 1 from sqlite_master where type='table' and name=?",(table,)).fetchone():
                    db.execute(f"delete from {table}")
            terminal=db.execute("select id from terminals order by id limit 1").fetchone()
            if terminal:
                db.execute("delete from terminals where id<>?",(terminal["id"],))
            db.execute("delete from sites where id<>?",(mapping["local_site_id"],))
        current = records(db)
        if expected_local is not None and fingerprint(current)!=expected_local:
            raise ValueError("Local details changed while reviewing the conflict. Review again.")
        if retire_unpublished:
            remote_keys={(e["kind"],e["key"]) for e in response["records"]}
            for (kind,key),(local_id,value) in current.items():
                if (kind,key) not in remote_keys and "is_active" in value:
                    db.execute(f"update {kind} set is_active=0 where id=?",(local_id,))
        priority = {"sites":0,"product_groups":1,"devices":2}
        for entry in sorted(response["records"], key=lambda e: priority.get(e["kind"],3)):
            kind, key, value = entry["kind"], entry["key"], entry["payload"]
            if kind not in FIELDS or not isinstance(value,dict):
                raise ValueError("Invalid shared record response.")
            local = current.get((kind,key))
            baseline = db.execute("select payload from replica_baseline where kind=? and record_key=?", (kind,key)).fetchone()
            expected = sent.get((kind,key),json.loads(baseline["payload"]) if baseline else None)
            # Retain edits made while HTTP was in flight. Advancing their baseline
            # makes the next request express just those unsent field changes.
            changes = {}
            if not force and local and expected is not None and local[1] != expected:
                changes = {f:v for f,v in local[1].items() if expected.get(f) != v}
                if "stock_quantity" in changes:
                    changes["stock_quantity"] = value["stock_quantity"] + local[1]["stock_quantity"] - expected["stock_quantity"]
            target = {**value,**changes}
            columns = {r["name"] for r in db.execute(f"pragma table_info({kind})")}
            if not columns:
                raise ValueError("Till schema is missing shared table " + kind)
            data = {f:v for f,v in target.items() if f in FIELDS[kind] and f in columns}
            data.update(shared_images.local_values(kind,target,columns))
            for foreign, field, table, natural in (("site_id","site_code","sites","code"),
                                                  ("group_id","group_name","product_groups","name")):
                if field in target and foreign in columns:
                    match = db.execute(f"select id from {table} where {natural}=?", (target[field],)).fetchone()
                    if target[field] is not None and not match:
                        raise ValueError("Missing shared " + field + "; provision this site first.")
                    data[foreign] = match["id"] if match else None
            if kind == "pricing_rules":
                device = db.execute("select id from devices where site_id=? and device_number=?",
                    (data.get("site_id"),target.get("device_number"))).fetchone()
                if target.get("device_number") is not None and not device:
                    raise ValueError("Provision the price's bed before synchronising.")
                data["device_id"] = device["id"] if device else None
            if local:
                db.execute(f"update {kind} set " + ",".join(f + "=?" for f in data) + " where id=?",
                           (*data.values(),local[0]))
            else:
                data["shared_id"] = key
                db.execute(f"insert into {kind}(" + ",".join(data) + ") values(" + ",".join("?" for _ in data) + ")", tuple(data.values()))
            db.execute("""insert into replica_baseline values(?,?,?) on conflict(kind,record_key)
                do update set payload=excluded.payload""", (kind,key,json.dumps(
                    baselines.get((kind,key),value) if baselines is not None else value,sort_keys=True)))
        db.execute("delete from replica_pending where operation_id=?", (operation_id,))
        if bootstrap:
            db.execute("delete from replica_bootstrap where id=1")
        db.execute("""insert into replica_health values(1,current_timestamp,'') on conflict(id)
            do update set last_success=excluded.last_success,error=''""")
        db.commit()
    except Exception:
        db.rollback()
        raise


def resolve(repo, preference, expected_local):
    if preference not in {"cloud","local"}:
        raise ValueError("Choose the cloud version or the local edits.")
    with repo.connection() as db:
        conflict=db.execute("select response from replica_conflict where id=1").fetchone()
        pending=db.execute("select operation_id from replica_pending limit 1").fetchone()
        if not conflict or not pending:
            raise ValueError("There is no saved shared-data conflict to resolve.")
        response=json.loads(conflict["response"])
        if shared_images.digests([e["payload"] for e in response["records"]]):
            identity,lease=repo.local_device_identity(),repo.current_licence_lease()
            base=str(repo.sync_settings().get("sync_api_base_url") or "").rstrip("/")
            if not base.startswith("https://") or identity is None or lease is None:
                raise ValueError("Connect the paired till to load these shared images.")
            headers={"X-SalonMax-Business-Id":identity["business_account_public_id"],
                     "X-SalonMax-Device-Id":identity["terminal_device_public_id"],"Authorization":"Bearer "+lease["signed_token"]}
            shared_images.download(base,headers,response["records"])
        current=records(db)
        remote={(e["kind"],e["key"]):dict(e["payload"]) for e in response["records"]}
        for entry in response["records"]:
                identity=(entry["kind"],entry["key"])
                if identity not in current:
                    continue
                saved=db.execute("select payload from replica_baseline where kind=? and record_key=?",identity).fetchone()
                before=json.loads(saved["payload"]) if saved else {}
                local=current[identity][1]
                target=dict(entry["payload"])
                for field,value in local.items():
                    if before.get(field)!=value:
                        if field=="stock_quantity":
                            target[field]=(target.get(field,0)+value-before[field]) if field in before else (value if preference=="local" else target[field])
                        elif preference=="local":
                            target[field]=value
                entry["payload"]=target
        apply(db,pending["operation_id"],response,force=True,expected_local=expected_local,
              baselines=remote,retire_unpublished=preference=="cloud")
        db.execute("delete from replica_conflict where id=1")


def sync(repo):
    identity, lease = repo.local_device_identity(), repo.current_licence_lease()
    base = str(repo.sync_settings().get("sync_api_base_url") or "").rstrip("/")
    if identity is None or lease is None or not base.startswith("https://"):
        raise ValueError("Shared sync requires a paired till and HTTPS.")
    with repo.connection() as db:
        install(db)
        bootstrap=repo.shared_bootstrap_pending()
        if bootstrap:
            saved=db.execute("select operation_id,body from replica_pending limit 1").fetchone()
            if saved:
                operation_id,body=saved["operation_id"],json.loads(saved["body"])
            else:
                operation_id=uuid.uuid4().hex
                body={"operation_id":operation_id,"edits":[]}
                db.execute("insert into replica_pending values(?,?)",(operation_id,json.dumps(body)))
                db.commit()
        else:
            operation_id, body = prepare(db)
        headers = {"Content-Type":"application/json",
            "X-SalonMax-Business-Id":identity["business_account_public_id"],
            "X-SalonMax-Device-Id":identity["terminal_device_public_id"],
            "Authorization":"Bearer " + lease["signed_token"]}
        try:
            shared_images.upload(db,identity["business_account_public_id"],base,headers,body["edits"])
            with urlopen(Request(base + "/sync/shared-state",data=json.dumps(body).encode(),headers=headers),timeout=15) as response:
                result = json.load(response)
            shared_images.download(base,headers,result["records"])
            apply(db,operation_id,result,bootstrap=bootstrap,force=bootstrap)
        except Exception as error:
            db.rollback()
            if isinstance(error,HTTPError) and error.code==409:
                try:
                    conflict=json.load(error)
                    if isinstance(conflict.get("records"),list):
                        db.execute("""insert into replica_conflict values(1,?) on conflict(id)
                            do update set response=excluded.response""",(json.dumps({"ok":True,"records":conflict["records"]}),))
                except (ValueError,OSError):
                    pass
            db.execute("""insert into replica_health(id,error) values(1,'Shared sync requires attention')
                on conflict(id) do update set error=excluded.error""")
            db.commit()
            raise
