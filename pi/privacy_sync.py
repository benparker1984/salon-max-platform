"""Erase a requested customer's personal data from this paired installation.

Run by the profile worker before profile writes. Never reports an acknowledgement
while that customer's financial writes or session authorisation are pending.
"""
import json
import re
import sqlite3
import time
from pathlib import Path
from urllib.request import Request,urlopen
from privacy_redaction import financial_payload


def columns(db,table):
    return {r[1] for r in db.execute('pragma table_info('+table+')')}


def matches(payload,job,cid=None):
    if not isinstance(payload,dict):return False
    legacy='cust_'+re.sub(r'[^a-z0-9]+','-',str(job.get('tenant','')).strip().lower()).strip('-')+'_'+re.sub(r'[^a-z0-9]+','-',str(payload.get('customer_id') or '').strip().lower()).strip('-')
    return (payload.get('customer_public_id')==job['customer_id'] or legacy==job['customer_id'] or
        (job['customer_number'] and str(payload.get('customer_number') or '')==job['customer_number']) or
        (cid is not None and str(payload.get('customer_id') or '')==str(cid)))


def scrub(db,job,*,restored_copy=False):
    """Only this installation's customer tables; balances and financial IDs remain."""
    db.row_factory=sqlite3.Row
    db.execute('pragma secure_delete=on')
    db.execute('begin immediate')
    try:
        if columns(db,'local_device_identity'):
            identity=db.execute('select business_account_public_id from local_device_identity order by id desc limit 1').fetchone()
            if identity and identity[0]!=job['tenant']:
                raise ValueError('Erasure business does not match this database.')
        fields=columns(db,'customers')
        if not fields:
            db.rollback();return
        if 'cloud_public_id' in fields:
            rows=db.execute('select * from customers where cloud_public_id=? or customer_number=?',
                            (job['customer_id'],job['customer_number'])).fetchall()
        else:
            rows=db.execute('select * from customers where customer_number=?',(job['customer_number'],)).fetchall() if job['customer_number'] else []
        if len(rows)>1 or (rows and 'cloud_public_id' in fields and rows[0]['cloud_public_id'] not in ('',None,job['customer_id'])):
            raise ValueError('Erasure identity conflict needs review.')
        if not rows and columns(db,'transactions') and db.execute('''select 1 from transactions t
            left join customers c on c.id=t.customer_id where t.customer_id is not null and c.id is null limit 1''').fetchone():
            raise ValueError('Orphan financial records need identity reconciliation before erasure can be acknowledged.')
        db.execute('''create table if not exists local_customer_erasures(
            customer_id text primary key,customer_number text not null,version text not null)''')
        values={'first_name':'Deleted','last_name':'customer','email':'','phone':'','birthday':'','postal_address':'',
                'notes':'','account_number':'','profile_synced_at':job['cloud_erased_at'],'marketing_opt_in':0,'is_active':0}
        values={k:v for k,v in values.items() if k in fields}
        marked=db.execute('select version from local_customer_erasures where customer_id=?',(job['customer_id'],)).fetchone()
        guarded=db.execute("select 1 from sqlite_master where type='trigger' and name='protect_erased_customer'").fetchone()
        queued=db.execute('select 1 from local_profile_outbox where customer_number=? limit 1',(job['customer_number'],)).fetchone() if columns(db,'local_profile_outbox') else None
        unsettled=False
        if columns(db,'local_sync_outbox'):
            for event in db.execute("select payload_json from local_sync_outbox where status!='acknowledged'"):
                payload=json.loads(event[0])
                if matches(payload,job) or any(matches(payload,job,row['id']) for row in rows):unsettled=True;break
        if columns(db,'local_redemptions') and db.execute("select 1 from local_redemptions where customer_public_id=? and state in ('pending','authorised','cancelling')",(job['customer_id'],)).fetchone():unsettled=True
        if marked and marked[0]==job['cloud_erased_at'] and guarded and not queued and not unsettled and all(all(row[k]==v for k,v in values.items()) for row in rows):
            db.rollback()
            if db.execute('pragma wal_checkpoint(truncate)').fetchone()[0]:
                raise ValueError('Database is busy; erasure checkpoint will retry.')
            return
        for row in rows:
            cid=row['id']
            db.execute('update customers set is_active=0 where id=?',(cid,))
            db.execute('create table if not exists local_erasure_holds(customer_number text primary key)')
            db.execute('insert into local_erasure_holds values(?) on conflict do nothing',(row['customer_number'],))
            db.execute('''create trigger if not exists prevent_erased_reactivation before update on customers
                when new.is_active!=0 and exists(select 1 from local_erasure_holds where customer_number=old.customer_number)
                begin select raise(abort,'This account has a personal-data deletion request.');end''')
            if columns(db,'local_sync_outbox'):
                for event in db.execute('select * from local_sync_outbox').fetchall():
                    payload=json.loads(event['payload_json'])
                    if matches(payload,job,cid):
                        if event['status']!='acknowledged' and not restored_copy:
                            # Keep the account blocked but wait for its already recorded sale.
                            db.commit();raise ValueError('A customer transaction is waiting to sync.')
            if columns(db,'local_redemptions'):
                pending=db.execute("select 1 from local_redemptions where customer_public_id=? and state in ('pending','authorised','cancelling')",(job['customer_id'],)).fetchone()
                if pending and not restored_copy:db.commit();raise ValueError('An existing session authorisation needs to finish.')
            if columns(db,'local_profile_outbox'):
                db.execute('delete from local_profile_outbox where customer_number=?',(row['customer_number'],))
            db.execute('update customers set '+','.join(k+'=?' for k in values)+' where id=?',(*values.values(),cid))
            if columns(db,'transactions'):
                db.execute("update transactions set notes='' where customer_id=?",(cid,))
                if columns(db,'transaction_lines'):
                    db.execute("update transaction_lines set description='Deleted customer transaction' where transaction_id in (select id from transactions where customer_id=?)",(cid,))
            if columns(db,'local_sync_outbox'):
                for event in db.execute('select * from local_sync_outbox').fetchall():
                    payload=json.loads(event['payload_json'])
                    if matches(payload,job,cid):
                        db.execute('update local_sync_outbox set payload_json=? where id=?',(json.dumps(financial_payload(payload,job['customer_id'])),event['id']))
        # Orphan outbox entries also need redaction even if a damaged/older copy
        # no longer has the customer row. Never drop their financial payload.
        if columns(db,'local_sync_outbox'):
            for event in db.execute('select * from local_sync_outbox').fetchall():
                payload=json.loads(event['payload_json'])
                if matches(payload,job):
                    if event['status']!='acknowledged' and not restored_copy:
                        db.commit();raise ValueError('A customer transaction is waiting to sync.')
                    db.execute('update local_sync_outbox set payload_json=? where id=?',(json.dumps(financial_payload(payload,job['customer_id'])),event['id']))
        if job['customer_number'] and columns(db,'local_profile_outbox'):
            db.execute('delete from local_profile_outbox where customer_number=?',(job['customer_number'],))
        db.execute('''insert into local_customer_erasures values(?,?,?) on conflict(customer_id)
            do update set version=excluded.version''',(job['customer_id'],job['customer_number'],job['cloud_erased_at']))
        # A stale open back-office form must not write erased details back later.
        checks=["coalesce(new."+field+",'')!="+"'"+value+"'" for field,value in
                (('first_name','Deleted'),('last_name','customer'),('phone',''),('email',''),('birthday',''),('postal_address',''),('account_number','')) if field in fields]
        checks.append('new.is_active!=0')
        checks.append('new.customer_number is not old.customer_number')
        if 'cloud_public_id' in fields:checks.append('new.cloud_public_id is not old.cloud_public_id')
        db.execute('drop trigger if exists protect_erased_customer')
        db.execute('''create trigger protect_erased_customer before update on customers
            when exists(select 1 from local_customer_erasures e where e.customer_number=old.customer_number)
            and ('''+ ' or '.join(checks)+''') begin
            select raise(abort,'This customer record was erased. Create a new account if they return.');end''')
        db.commit()
    except Exception:
        db.rollback();raise
    # Old WAL page images must be checkpointed before an acknowledgement.
    if db.execute('pragma wal_checkpoint(truncate)').fetchone()[0]:
        raise ValueError('Database is busy; erasure checkpoint will retry.')


def scrub_platform(db,job):
    """Tenant-scoped legacy hosted-cache database, not another salon's data."""
    db.row_factory=sqlite3.Row
    if not columns(db,'cloud_customers'):return
    db.execute('pragma secure_delete=on');db.execute('begin immediate')
    try:
        customer=job['customer_id'];tenant=job['tenant']
        fields=columns(db,'cloud_customers')
        values={'first_name':'Deleted','last_name':'customer','email':'','phone':'','birthday':'','postal_address':'',
                'notes':'','account_number':'','profile_synced_at':job['cloud_erased_at'],'marketing_opt_in':0,'status':'archived'}
        values={k:v for k,v in values.items() if k in fields}
        db.execute('update cloud_customers set '+','.join(k+'=?' for k in values)+' where business_account_public_id=? and customer_public_id=?',(*values.values(),tenant,customer))
        for table in ('cloud_customer_minute_ledger','cloud_customer_balance_ledger'):
            if columns(db,table):db.execute('update '+table+" set notes='',source_reference='' where business_account_public_id=? and customer_public_id=?",(tenant,customer))
        if columns(db,'cloud_support_notes'):db.execute('delete from cloud_support_notes where business_account_public_id=? and customer_public_id=?',(tenant,customer))
        if columns(db,'cloud_sync_events'):
            for event in db.execute('select id,payload_json from cloud_sync_events where business_account_public_id=?',(tenant,)).fetchall():
                payload=json.loads(event['payload_json'])
                if matches(payload,job):db.execute('update cloud_sync_events set payload_json=? where id=?',(json.dumps(financial_payload(payload,customer)),event['id']))
        if columns(db,'web_accounts'):
            for row in db.execute("select account_id from web_accounts where tenant=? and customer_id=? and role='customer'",(tenant,customer)).fetchall():
                for table in ('web_customer_profiles','web_customer_pairings'):
                    if columns(db,table):db.execute('delete from '+table+' where tenant=? and account_id=?',(tenant,row['account_id']))
                if columns(db,'web_account_recovery'):db.execute('delete from web_account_recovery where account_id=?',(row['account_id'],))
            db.execute("delete from web_accounts where tenant=? and customer_id=? and role='customer'",(tenant,customer))
        for table in ('web_marketing_consent','web_marketing_outbox'):
            if columns(db,table):db.execute('delete from '+table+' where tenant=? and customer_id=?',(tenant,customer))
        db.commit()
    except Exception:db.rollback();raise
    if db.execute('pragma wal_checkpoint(truncate)').fetchone()[0]:raise ValueError('Legacy cache erasure checkpoint is busy.')


def run(db,base,headers,home=None):
    home=home or Path.home()
    def call(body=None):
        raw=None if body is None else json.dumps(body).encode()
        with urlopen(Request(base+'/privacy/erasures',data=raw,headers=headers),timeout=15) as response:
            result=json.load(response)
        if result.get('ok') is not True:raise ValueError('Erasure service did not acknowledge the request.')
        return result
    for job in call()['erasures']:
        job={**job,'tenant':headers['X-SalonMax-Business-Id']}
        try:
            scrub(db,job)
            # Known legacy live databases belonging to this installation.
            for path in (home/'Salon-Max/till_backoffice.db',):
                if path.exists():
                    with sqlite3.connect(path,timeout=10) as legacy:scrub(legacy,job)
            path=home/'Salon-Max/salonmax_platform.db'
            if path.exists():
                with sqlite3.connect(path,timeout=10) as legacy:scrub_platform(legacy,job)
            # The native client must also remove names from live queues/dialogs.
            # A fresh heartbeat ties this acknowledgement to the running process.
            heartbeat=json.loads((home/'.local/share/salonmax-updater/heartbeat.json').read_text())
            ui=db.execute('select version,pid from local_privacy_ui_ack where customer_id=?',(job['customer_id'],)).fetchone() if columns(db,'local_privacy_ui_ack') else None
            if (not ui or ui['version']!=job['cloud_erased_at'] or ui['pid']!=heartbeat.get('pid') or
                not 0<=time.time()-heartbeat.get('timestamp',0)<30 or heartbeat.get('restarting')):
                raise ValueError('Waiting for the live till display to clear its personal details.')
        except (ValueError,sqlite3.Error,OSError):
            # No acknowledgement. Keep retrying without blocking unrelated
            # customers' profile edits or dropping financial writes.
            print('A privacy request is waiting for local reconciliation.',flush=True)
            continue
        call({'customer_id':job['customer_id'],'request_id':job['request_id'],'version':job['cloud_erased_at']})


def expire_quarantine(home=None):
    """Expire only explicitly registered, fixed-root migration recovery copies."""
    import shutil
    from datetime import datetime,timezone,timedelta
    root=(home or Path.home())/'Salon-Max/privacy-quarantine'
    if not root.exists():return
    if root.is_symlink():raise ValueError('Privacy quarantine must not be a link')
    for path in root.iterdir():
        marker=path/'snapshot-retention.json'
        if not path.is_dir() or path.is_symlink() or not marker.is_file():continue
        created=datetime.fromisoformat(json.loads(marker.read_text())['created_at'].replace('Z','+00:00'))
        if created.tzinfo is None:raise ValueError('Recovery-copy retention timestamp needs a timezone')
        if created <= datetime.now(timezone.utc)-timedelta(days=90):
            if root.resolve() not in path.resolve().parents or any(p.is_symlink() for p in path.rglob('*')):
                raise ValueError('Unsafe privacy quarantine copy')
            shutil.rmtree(path)
