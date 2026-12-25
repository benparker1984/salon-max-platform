"""Private till staff history; not part of customer account details."""
import uuid


def install(db):
    db.execute("""create table if not exists local_customer_staff_audit(
        audit_id text primary key,customer_local_id integer,customer_public_id text,
        action text not null,actor_id text not null,staff_name text not null,
        source text not null,occurred_at text not null default current_timestamp)""")
    columns={r[1] for r in db.execute('pragma table_info(transactions)')}
    if columns and 'staff_name_snapshot' not in columns:
        db.execute('alter table transactions add column staff_name_snapshot text')
    if columns:
        db.execute("""create trigger if not exists capture_transaction_staff after insert on transactions
            when new.staff_name_snapshot is null begin
            update transactions set staff_name_snapshot=(select name from staff_users where id=new.staff_user_id) where id=new.id;
            end""")


def created(db,customer_id,staff_id):
    install(db)
    if not staff_id:return
    row=db.execute('select * from staff_users where id=? and is_active=1',(staff_id,)).fetchone()
    if not row:raise ValueError('An active staff session is required to create a customer.')
    actor=str(row['shared_id'] or '') if 'shared_id' in row.keys() else ''
    customer=db.execute('select cloud_public_id from customers where id=?',(customer_id,)).fetchone()
    db.execute('insert into local_customer_staff_audit(audit_id,customer_local_id,customer_public_id,action,actor_id,staff_name,source) values(?,?,?,?,?,?,?)',
        ('created:'+uuid.uuid4().hex,customer_id,customer[0],'Customer created',actor,row['name'],'Till'))


def import_rows(db,events):
    install(db)
    for row in events:
        customer=db.execute('select id from customers where cloud_public_id=?',(row['customer_id'],)).fetchone()
        db.execute('insert into local_customer_staff_audit values(?,?,?,?,?,?,?,?) on conflict(audit_id) do nothing',
            (row['audit_id'],customer[0] if customer else None,row['customer_id'],row['action'],row['actor_id'],row['staff_name'],row['source'],row['occurred_at']))
