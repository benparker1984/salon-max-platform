"""Staff-only customer activity. Never included in customer-app responses."""
import json
from datetime import datetime, timezone
import provider as p


def init_schema():
    p.platform_execute("""create table if not exists customer_staff_audit (
        tenant text not null, audit_id text not null, customer_id text not null,
        action text not null, actor_id text not null, staff_name text not null,
        source text not null, occurred_at text not null, primary key(tenant,audit_id))""")


def actor_name(db,tenant,actor):
    key=str(actor or '')
    staff_key=key.split(':',1)[-1] if key.startswith('term_') else key
    row=db.execute("select payload from shared_records where tenant=? and kind='staff_users' and record_key=?",(tenant,staff_key)).fetchone()
    if row:return str(json.loads(row['payload']).get('name') or 'Staff member')
    row=db.execute("select login from web_accounts where tenant=? and account_id=? and role in ('owner','staff')",(tenant,key)).fetchone()
    return row['login'] if row else 'Not recorded (legacy)'


def record(db,tenant,identity,customer,action,actor,source,occurred_at=None,name=None):
    db.execute('insert into customer_staff_audit values(?,?,?,?,?,?,?,?) on conflict(tenant,audit_id) do nothing',
        (tenant,identity,customer,action,str(actor or ''),name or actor_name(db,tenant,actor),source,occurred_at or p.now_utc_text()))


def rows(db,tenant,customer=None):
    result=[dict(r) for r in db.execute('select * from customer_staff_audit where tenant=?'+(' and customer_id=?' if customer else '')+' order by occurred_at desc',
                                     (tenant,customer) if customer else (tenant,)).fetchall()]
    known={r['audit_id'] for r in result}
    for row in db.execute('select * from staff_customer_links where tenant=?'+(' and customer_id=?' if customer else ''),
                          (tenant,customer) if customer else (tenant,)).fetchall():
        for action,field,identity in [('QR issued','verified_at','qr-issued:'+row['link_id']),('App account linked','approved_at','qr-linked:'+row['link_id'])]:
            if identity in known or not row[field]:continue
            actor=row['verified_by'] or row['source'].removeprefix('web:')
            result.append(dict(tenant=tenant,audit_id=identity,customer_id=row['customer_id'],action=action,
                actor_id=actor,staff_name=actor_name(db,tenant,actor),source='Till' if row['source'].startswith('term_') else 'Back office',occurred_at=row[field]))
    for row in db.execute('select * from cloud_office_operations where tenant=? order by created_at desc limit 5000',(tenant,)).fetchall():
        identity='office:'+row['operation_id']
        if identity in known:continue
        details=json.loads(row['details'])
        cid=details.get('customer_id')
        if not cid:
            parts=str(details.get('return_path') or '').split('/')
            if len(parts)==2 and parts[0]=='customers' and parts[1].isdigit():
                mapped=db.execute("select public_id from cloud_office_ids where tenant=? and kind='customers' and local_id=?",(tenant,int(parts[1]))).fetchone()
                if mapped:cid=mapped['public_id']
        if not cid or customer and cid!=customer:continue
        action={'create':'Customer created','details':'Customer details corrected','archive':'Customer status changed','topup-minutes':'Minutes adjusted'}.get(row['path'].split('/')[-1])
        if not action:continue
        result.append(dict(tenant=tenant,audit_id=identity,customer_id=cid,action=action,actor_id=row['actor'],
            staff_name=actor_name(db,tenant,row['actor']),source='Back office',occurred_at=row['created_at']))
    erased={r['customer_id'] for r in db.execute('select customer_id from customer_erasures where tenant=?',(tenant,)).fetchall()}
    def timestamp(row):
        try:
            value=datetime.fromisoformat(row['occurred_at'].replace('Z','+00:00'))
            return value.replace(tzinfo=timezone.utc).timestamp() if value.tzinfo is None else value.timestamp()
        except (ValueError,TypeError):return 0
    return sorted((r for r in result if r['customer_id'] not in erased),key=timestamp,reverse=True)
