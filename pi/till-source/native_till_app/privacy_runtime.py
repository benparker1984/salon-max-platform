"""Remove erased customer names from live till views without changing bed timing."""
from dataclasses import is_dataclass
import os


def redact_runtime(value,ids,seen=None):
    seen=seen if seen is not None else set()
    if id(value) in seen:return
    if not isinstance(value,(dict,list,tuple)) and not is_dataclass(value):return
    seen.add(id(value))
    def selected(item):
        cid=item.get('customer_id') if isinstance(item,dict) else getattr(item,'customer_id',None)
        try:return int(cid) in ids
        except (TypeError,ValueError):return False
    if isinstance(value,dict):
        if selected(value):
            for field in ('customer_name','customer_account'):
                if field in value:value[field]='Deleted customer' if field=='customer_name' else ''
        if selected(value.get('active_sale')):
            value['active_customer_name']='Deleted customer';value['active_customer_account']=''
        if isinstance(value.get('sale_baskets'),dict):
            for cid in ids:
                value['sale_baskets'].pop(cid,None);value['sale_baskets'].pop(str(cid),None)
        for item in value.values():redact_runtime(item,ids,seen)
    elif isinstance(value,(list,tuple)):
        for item in value:redact_runtime(item,ids,seen)
    else:
        if selected(value):
            if hasattr(value,'customer_name'):value.customer_name='Deleted customer'
            if hasattr(value,'customer_account'):value.customer_account=''
        for item in vars(value).values():redact_runtime(item,ids,seen)


def pending(repo):
    with repo.connection() as db:
        if not db.execute("select 1 from sqlite_master where name='local_customer_erasures'").fetchone():return []
        db.execute('''create table if not exists local_privacy_ui_ack(
            customer_id text primary key,version text not null,pid integer not null)''')
        return [dict(row) for row in db.execute('''select e.customer_id,e.customer_number,e.version,c.id as local_id
            from local_customer_erasures e left join customers c on c.cloud_public_id=e.customer_id
            left join local_privacy_ui_ack a on a.customer_id=e.customer_id
            where a.customer_id is null or a.version!=e.version or a.pid!=?''',(os.getpid(),)).fetchall()]


def acknowledge(repo,jobs):
    with repo.connection() as db:
        for job in jobs:
            if db.execute("select 1 from sqlite_master where name='local_customer_staff_audit'").fetchone():
                db.execute("delete from local_customer_staff_audit where customer_public_id=?",(job["customer_id"],))
            db.execute('''insert into local_privacy_ui_ack values(?,?,?) on conflict(customer_id)
                do update set version=excluded.version,pid=excluded.pid''',(job['customer_id'],job['version'],os.getpid()))
