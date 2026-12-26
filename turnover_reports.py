"""Read-only daily report series over the existing tenant-only report connection."""
from datetime import datetime,timezone
from decimal import Decimal,ROUND_HALF_UP

def series(db):
    rows=db.execute("""select date(created_at) as day,site_id,count(*) as transactions,
        sum(total_amount) as sales,
        sum(case when payment_method='cash' then total_amount else 0 end) as cash,
        sum(case when payment_method='card' then total_amount else 0 end) as card,
        sum(case when transaction_type='package_sale' then total_amount else 0 end) as courses,
        sum(case when transaction_type='retail_sale' then total_amount else 0 end) as retail,
        sum(case when transaction_type='tanning_sale' then total_amount else 0 end) as tanning
        from transactions where status='completed' and date(created_at) is not null
        group by date(created_at),site_id order by day,site_id""").fetchall()
    money=lambda v:int((Decimal(str(v or 0))*100).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
    return dict(rows=[dict(day=r['day'],site=str(r['site_id'] or ''),transactions=r['transactions'],
            **{k:money(r[k]) for k in ('sales','cash','card','courses','retail','tanning')}) for r in rows],
        sites=[dict(id=str(r['id']),name=r['name']) for r in db.execute('select id,name from sites order by name').fetchall()],
        today=datetime.now(timezone.utc).date().isoformat())
