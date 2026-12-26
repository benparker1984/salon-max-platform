"""Tenant-scoped app adoption, online sales and QR identification reporting."""
from datetime import datetime,date,timedelta,timezone
from zoneinfo import ZoneInfo
from collections import defaultdict

def snapshot(db,tenant,query):
    today=datetime.now(ZoneInfo('Europe/London')).date()
    try:
        start=date.fromisoformat(query.get('app_from','') or (today-timedelta(days=29)).isoformat())
        end=date.fromisoformat(query.get('app_to','') or today.isoformat())
        if end<start or (end-start).days>366:raise ValueError()
    except ValueError:start,end=today-timedelta(days=29),today
    def within(value):
        if not value:return False
        try:
            dt=datetime.fromisoformat(str(value).replace('Z','+00:00'))
            if dt.tzinfo is None:dt=dt.replace(tzinfo=timezone.utc)
            return start<=dt.astimezone(ZoneInfo('Europe/London')).date()<=end
        except ValueError:return False
    linked=db.execute("""select count(distinct a.customer_id) as n from web_accounts a
        join cloud_customers c on c.business_account_public_id=a.tenant and c.customer_public_id=a.customer_id
        where a.tenant=? and a.role='customer' and a.disabled=0 and c.status='active'
          and not exists(select 1 from customer_erasures e where e.tenant=a.tenant and e.customer_id=a.customer_id)
          and not exists(select 1 from web_customer_profiles w where w.tenant=a.tenant and w.account_id=a.account_id and coalesce(w.linked_at,'')='')""",(tenant,)).fetchone()['n']
    active=db.execute("select count(*) as n from cloud_customers where business_account_public_id=? and status='active'",(tenant,)).fetchone()['n']
    orders=db.execute("""select o.*,s.live,s.state,w.title from web_orders o
        left join web_payment_sessions s on s.order_id=o.order_id and s.tenant=o.tenant
        left join web_offers w on w.tenant=o.tenant and w.offer_id=o.offer_id where o.tenant=?""",(tenant,)).fetchall()
    paid=[r for r in orders if r['paid_at'] and r['stripe_account'] and r['live']==1 and within(r['paid_at'])]
    manual=[r for r in orders if r['paid_at'] and not r['stripe_account'] and within(r['paid_at'])]
    groups=defaultdict(lambda:dict(count=0,minutes=0,pence=0))
    for row in paid:
        item=groups[row['title'] or 'Archived course'];item['count']+=1;item['minutes']+=int(row['minutes']);item['pence']+=int(row['amount'])
    scans=[r for r in db.execute('select customer_id,created_at from customer_qr_scans where tenant=?',(tenant,)).fetchall() if within(r['created_at'])]
    return dict(start=start.isoformat(),end=end.isoformat(),linked=linked,active=active,
        adoption=round(100*linked/active,1) if active else 0,paid_count=len(paid),paid_minutes=sum(r['minutes'] for r in paid),
        paid_amount=sum(r['amount'] for r in paid)/100,manual_count=len(manual),
        awaiting_now=sum(not r['paid_at'] and (not r['stripe_account'] or r['state'] in ('pending','open')) for r in orders),
        scans=len(scans),unique_scanners=len({r['customer_id'] for r in scans}),courses=[dict(title=k,**v,amount=v['pence']/100) for k,v in sorted(groups.items())])


from flask import Blueprint,g,request,jsonify
bp=Blueprint('app_reports',__name__)
@bp.get('/v1/reports/app')
def device_report():
    import provider as p
    response=jsonify(ok=True,data=snapshot(p.get_platform_db(),g.device_terminal['business_account_public_id'],request.args))
    response.headers['Cache-Control']='no-store, private'
    return response
