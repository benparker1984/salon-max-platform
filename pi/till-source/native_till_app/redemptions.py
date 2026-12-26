"""Durable authorisation of course minutes before a tanning session starts."""
import json
import uuid
import time
from urllib.request import Request,urlopen
from urllib.error import HTTPError,URLError


def install(db):
    db.execute("""create table if not exists local_redemptions(
        operation_id text primary key, request_key text not null,
        customer_public_id text not null, minutes integer not null, state text not null)""")

    db.execute("""create table if not exists local_redemption_diagnostics(
        operation_id text primary key, created_at real not null, last_error text not null default '',
        reconciled_at real, resolution text)""")


def send(repo,body,endpoint="/sync/reserve-minutes"):

    identity,lease=repo.local_device_identity(),repo.current_licence_lease()
    base=str(repo.sync_settings().get("sync_api_base_url") or "").rstrip("/")
    if not base.startswith("https://") or identity is None or lease is None:
        raise ValueError("Course-minute sessions need an online, paired till.")
    headers={"Content-Type":"application/json","X-SalonMax-Business-Id":identity["business_account_public_id"],
        "X-SalonMax-Device-Id":identity["terminal_device_public_id"],"Authorization":"Bearer "+lease["signed_token"]}
    with urlopen(Request(base+endpoint,data=json.dumps(body).encode(),headers=headers),timeout=10) as response:
        result=json.load(response)
    if result.get("ok") is not True:
        raise ValueError("Course-minute authorisation needs attention.")
    return result


def authorise(repo,customer_id,minutes,request_key,staff_user_id=None):
    customer=repo.get_customer(customer_id)
    identity=str(customer["cloud_public_id"] or "") if "cloud_public_id" in customer.keys() else ""
    if not identity or identity.startswith("pending_"):
        raise ValueError("Wait for this customer's account to sync before using course minutes.")
    with repo.connection() as db:
        install(db)
        db.execute("begin immediate")
        if db.execute("select 1 from local_sync_outbox where status!='acknowledged' limit 1").fetchone():
            raise ValueError("Wait for pending sales to sync before using course minutes.")
        existing=db.execute("select * from local_redemptions where state in ('pending','authorised','cancelling') limit 1").fetchone()
        if existing:
            if existing["state"]=="cancelling" or existing["request_key"]!=request_key or existing["minutes"]!=minutes:
                raise ValueError("Finish or cancel the pending session authorisation first.")
            operation=existing["operation_id"]
        else:
            operation=uuid.uuid4().hex
            db.execute("insert into local_redemptions values(?,?,?,?, 'pending')",(operation,request_key,identity,minutes))
    with repo.connection() as db:
        db.execute("insert into local_redemption_diagnostics(operation_id,created_at) values(?,?) on conflict do nothing", (operation,time.time()))
    body={"operation_id":operation,"customer_public_id":identity,"minutes":minutes}
    if staff_user_id:
        staff=repo.fetch_one("select * from staff_users where id=?",(staff_user_id,))
        if staff is not None and "shared_id" in staff.keys():
            body["staff_shared_id"]=staff["shared_id"]
    try:
        result=send(repo,body)
    except HTTPError as error:
        repo.execute("update local_redemption_diagnostics set last_error=? where operation_id=?", ("HTTP "+str(error.code),operation))
        try:
            reply=json.load(error)
        except (ValueError,OSError):
            reply={}
        if reply.get("definitive") is True:
            repo.execute("update local_redemptions set state='rejected' where operation_id=?",(operation,))
            if reply.get("error_code")=="STAFF_UNAVAILABLE":
                raise ValueError("Wait for an active staff account to sync before using course minutes.") from None
            raise ValueError("Not enough synced course minutes are available. Refresh the customer account.") from None
        raise ValueError("Authorisation is pending. The session has not started; retry the same session or cancel the authorisation.") from None
    except (URLError,TimeoutError,OSError) as error:
        repo.execute("update local_redemption_diagnostics set last_error=? where operation_id=?", (type(error).__name__,operation))
        raise ValueError("Connection lost. The session has not started; retry the same session or cancel the authorisation.") from None
    if result.get("state")!="reserved":
        repo.execute("update local_redemptions set state='cancelled' where operation_id=?",(operation,))
        raise ValueError("This authorisation was cancelled. Start a new session request.")
    repo.execute("update local_redemptions set state='authorised' where operation_id=?",(operation,))
    return {"operation_id":operation,"minutes":minutes}


def cancel_pending(repo):
    with repo.connection() as db:
        install(db)
        db.execute("begin immediate")
        rows=db.execute("select * from local_redemptions where state in ('pending','authorised','cancelling')").fetchall()
        for row in rows:
            db.execute("update local_redemptions set state='cancelling' where operation_id=?",(row["operation_id"],))
    for row in rows:
        result=send(repo,{"operation_id":row["operation_id"],"customer_public_id":row["customer_public_id"],
                         "minutes":row["minutes"],"cancel":True})
        if result.get("state")!="cancelled":
            raise ValueError("Cancellation was not acknowledged; keep this request pending.")
        repo.execute("update local_redemptions set state='cancelled' where operation_id=?",(row["operation_id"],))
    return len(rows)


def reconcile_pending(repo):
    """Recover only cloud-confirmed closed intents; never release reserved minutes."""
    with repo.connection() as db:
        install(db)
        rows=db.execute("""select r.* from local_redemptions r
            left join local_redemption_diagnostics d on d.operation_id=r.operation_id
            where r.state in ('pending','cancelling') and (d.created_at is null or d.created_at<?)""",
            (time.time()-60,)).fetchall()
        # A recorded sale awaiting acknowledgement must never be discarded.
        payloads=[r[0] for r in db.execute("select payload_json from local_sync_outbox")]
    cleared=0
    for row in rows:
        if any(row["operation_id"] in payload for payload in payloads):
            continue
        try:
            result=send(repo,{"operation_id":row["operation_id"],"customer_public_id":row["customer_public_id"],
                             "minutes":row["minutes"]},endpoint="/sync/reconcile-authorisation")
            if (result.get("state") != "cancelled" or result.get("operation_id") != row["operation_id"]
                    or result.get("customer_public_id") != row["customer_public_id"] or result.get("minutes") != row["minutes"]):
                continue
            with repo.connection() as db:
                changed=db.execute("update local_redemptions set state='cancelled' where operation_id=? and state in ('pending','cancelling')",(row["operation_id"],)).rowcount
                db.execute("""insert into local_redemption_diagnostics values(?,?,?, ?,?)
                    on conflict(operation_id) do update set reconciled_at=excluded.reconciled_at,resolution=excluded.resolution""",
                    (row["operation_id"],time.time(),"",time.time(),"Cloud confirmed closed; no minute movement"))
                cleared+=changed
        except (HTTPError,URLError,TimeoutError,OSError,ValueError):
            # Uncertain outcomes retain the protection, but do not block other sync.
            continue
    return cleared
