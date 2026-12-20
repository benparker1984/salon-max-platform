"""Explicit owner resolution of offline customer-detail conflicts."""
import hashlib
import json
import uuid
from urllib.request import Request,urlopen

FIELDS=("first_name","last_name","birthday","email","phone","postal_address")


def state(db):
    pending=[dict(r) for r in db.execute("select * from local_profile_outbox order by id")]
    numbers={r["customer_number"] for r in pending}
    local=[dict(r) for r in db.execute("select * from customers") if r["customer_number"] in numbers]
    stamp=hashlib.sha256(json.dumps([pending,local],sort_keys=True).encode()).hexdigest()
    return pending,local,stamp


def load(repo):
    with repo.connection() as db:
        pending,local,stamp=state(db)
    identity,lease=repo.local_device_identity(),repo.current_licence_lease()
    base=str(repo.sync_settings().get("sync_api_base_url") or "").rstrip("/")
    if identity is None or lease is None or not base.startswith("https://"):
        raise ValueError("Connect this till before reviewing customer details.")
    headers={"X-SalonMax-Business-Id":identity["business_account_public_id"],
        "X-SalonMax-Device-Id":identity["terminal_device_public_id"],"Authorization":"Bearer "+lease["signed_token"]}
    with urlopen(Request(base+"/customers/profiles",headers=headers),timeout=10) as response:
        remote=json.load(response)
    if remote.get("ok") is not True:
        raise ValueError("Customer details could not be loaded.")
    return {"pending":pending,"local":local,"stamp":stamp,"remote":remote["profiles"]}


def resolve(repo,review,preference):
    if preference not in {"cloud","local"}:
        raise ValueError("Choose cloud details or local edits.")
    remote={r["customer_number"]:r for r in review["remote"]}
    with repo.connection() as db:
        db.execute("begin immediate")
        pending,local,stamp=state(db)
        if stamp!=review["stamp"]:
            raise ValueError("Details changed while reviewing. Reload and review again.")
        for customer in local:
            number=customer["customer_number"]
            cloud=remote.get(number)
            if not cloud or cloud["customer_public_id"]!=customer.get("cloud_public_id"):
                raise ValueError("Customer identity needs reconciliation first.")
            changes={}
            for row in pending:
                if row["customer_number"]==number:
                    changes.update({k:v for k,v in json.loads(row["changes"]).items() if v is not None})
            db.execute("delete from local_profile_outbox where customer_number=?",(number,))
            if preference=="cloud":
                db.execute("update customers set profile_synced_at='__profile_review__' where id=?",(customer["id"],))
                db.execute("update customers set "+",".join(f+"=?" for f in FIELDS)+",profile_synced_at=?,is_active=? where id=?",
                    (*[cloud[f] for f in FIELDS],cloud["profile_synced_at"],int(cloud["status"]=="active"),customer["id"]))
            else:
                profile={k:v for k,v in changes.items() if k in FIELDS}
                status={"status":changes["status"]} if "status" in changes else {}
                for body in (profile,status):
                    if body:
                        db.execute("""insert into local_profile_outbox(event_id,customer_number,changes,expected_version)
                            values(?,?,?,?)""",("profile_"+uuid.uuid4().hex,number,json.dumps(body),cloud["profile_synced_at"]))
