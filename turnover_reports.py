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
    daily=[]
    for grouped in (False,True):
        site_column="site_id" if grouped else "'*'"
        grouping='date(created_at),site_id' if grouped else 'date(created_at)'
        for row in db.execute("""select date(created_at) as day,"""+site_column+""" as site,
            count(*) as transactions,count(distinct customer_id) as customers,
            sum(case when customer_id is null then 1 else 0 end) as walkins,
            sum(total_amount) as sales,
            sum(case when payment_method='cash' then total_amount else 0 end) as cash,
            sum(case when payment_method='card' then total_amount else 0 end) as card,
            sum(case when transaction_type='tanning_sale' and (payment_method='package_minutes'
                or notes like '%Used % account mins%') then 1 else 0 end) as course_visits,
            count(distinct case when transaction_type='tanning_sale' and (payment_method='package_minutes'
                or notes like '%Used % account mins%') then customer_id end) as course_customers
            from transactions where status='completed' and date(created_at) is not null
            group by """+grouping).fetchall():
            daily.append(dict(day=row['day'],site=str(row['site'] or ''),
                **{k:int(row[k] or 0) for k in ('transactions','customers','walkins','course_visits','course_customers')},
                **{k:money(row[k]) for k in ('sales','cash','card')}))
    return dict(daily=daily,rows=[dict(day=r['day'],site=str(r['site_id'] or ''),transactions=r['transactions'],
            **{k:money(r[k]) for k in ('sales','cash','card','courses','retail','tanning')}) for r in rows],
        sites=[dict(id=str(r['id']),name=r['name']) for r in db.execute('select id,name from sites order by name').fetchall()],
        today=datetime.now(timezone.utc).date().isoformat())


def day_log(db,selected_day,site='',period='day'):
    """Detailed read-only log; db is the existing tenant-only report projection."""
    from datetime import date,timedelta
    import re
    try:day=date.fromisoformat(str(selected_day))
    except ValueError:day=datetime.now(timezone.utc).date()
    start=day.isoformat()+' 00:00:00';end=(day+timedelta(days=1)).isoformat()+' 00:00:00'
    params=[start,end];where="datetime(t.created_at)>=datetime(?) and datetime(t.created_at)<datetime(?)"
    if site:where+=' and t.site_id=?';params.append(site)
    rows=db.execute("""select t.*,c.id as customer_record_id,c.customer_number,c.account_number,
        c.first_name,c.last_name,s.name as site_name,term.name as terminal_name,
        coalesce(nullif(t.staff_name_snapshot,''),u.name,'Not recorded (legacy)') as staff_name
        from transactions t left join customers c on c.id=t.customer_id
        left join sites s on s.id=t.site_id left join terminals term on term.id=t.terminal_id
        left join staff_users u on u.id=t.staff_user_id where """+where+' order by datetime(t.created_at),t.id',params).fetchall()
    lines={}
    for row in db.execute('select l.* from transaction_lines l join transactions t on t.id=l.transaction_id where '+where+' order by l.id',params).fetchall():
        lines.setdefault(row['transaction_id'],[]).append(dict(row))
    categories={'tanning_sale':'Tanning visits','package_sale':'Course sales','retail_sale':'Retail sales','account_topup':'Account top-ups','minutes_topup':'Minute adjustments'}
    records=[]
    for raw in rows:
        row=dict(raw);row['items']=lines.get(row['id'],[]);row['category']=categories.get(row['transaction_type'],'Other activity')
        used=re.search(r'Used (\d+) account mins',row['notes'] or '',re.I)
        row['used_course']=row['transaction_type']=='tanning_sale' and (row['payment_method']=='package_minutes' or bool(used))
        row['course_minutes']=row.get('service_account_minutes') or (int(used.group(1)) if used else 0)
        row['tanning_minutes']=row.get('service_minutes') or sum(int(r.get('minutes') or 0) for r in row['items'] if r['line_type']=='tanning_sale')
        row['room']=row.get('service_device') or ''
        row['account']=row['account_number'] or row['customer_number'] or ''
        records.append(row)
    completed=[r for r in records if r['status']=='completed']
    groups=[]
    for name in list(categories.values())+['Other activity']:
        group=[r for r in records if r['category']==name]
        if group:groups.append(dict(name=name,rows=group,total=round(sum(r['total_amount'] for r in group if r['status']=='completed'),2)))
    site_row=db.execute('select name from sites where id=?',(site,)).fetchone() if site else None
    shifts=db.execute("""select ts.*,s.name as site_name,term.name as terminal_name,
        u.name as opened_by,v.name as closed_by from till_sessions ts left join sites s on s.id=ts.site_id
        left join terminals term on term.id=ts.terminal_id left join staff_users u on u.id=ts.opened_by_user_id
        left join staff_users v on v.id=ts.closed_by_user_id
        where datetime(ts.opened_at)<datetime(?) and (ts.closed_at is null or datetime(ts.closed_at)>=datetime(?))"""+
        (' and ts.site_id=?' if site else '')+' order by ts.opened_at',[end,start]+([site] if site else [])).fetchall()
    from calendar import monthrange
    period=period if period in ('day','week','month') else 'day'
    try:last_year=day.replace(year=day.year-1)
    except ValueError:last_year=day.replace(year=day.year-1,day=28)
    if period=='week':
        selected_start=day-timedelta(days=day.weekday())
        iso=selected_start.isocalendar()
        try:year_start=date.fromisocalendar(iso.year-1,iso.week,1)
        except ValueError:year_start=date.fromisocalendar(iso.year-1,52,1)
        ranges=[('Selected week',selected_start,selected_start+timedelta(days=6)),
                ('Previous week',selected_start-timedelta(days=7),selected_start-timedelta(days=1)),
                ('Same week last year',year_start,year_start+timedelta(days=6))]
    elif period=='month':
        selected_start=day.replace(day=1);previous_end=selected_start-timedelta(days=1)
        year_start=selected_start.replace(year=day.year-1)
        ranges=[('Selected month',selected_start,day.replace(day=monthrange(day.year,day.month)[1])),
                ('Previous month',previous_end.replace(day=1),previous_end),
                ('Same month last year',year_start,year_start.replace(day=monthrange(year_start.year,year_start.month)[1]))]
    else:
        ranges=[('Selected day',day,day),('Same day last week',day-timedelta(days=7),day-timedelta(days=7)),('Same date last year',last_year,last_year)]
    comparisons=[]
    for label,range_start,range_end in ranges:
        result=db.execute("""select count(*) as transactions,count(distinct customer_id) as customers,
            coalesce(sum(total_amount),0) as revenue,
            coalesce(sum(case when transaction_type='tanning_sale' and (payment_method='package_minutes'
                or notes like '%Used % account mins%') then 1 else 0 end),0) as course_visits
            from transactions where status='completed' and date(created_at)>=? and date(created_at)<=?"""+
            (' and site_id=?' if site else ''),[range_start.isoformat(),range_end.isoformat()]+([site] if site else [])).fetchone()
        comparisons.append(dict(label=label,day=range_start.isoformat(),end=range_end.isoformat(),in_progress=period!='day' and range_start<=datetime.now(timezone.utc).date()<=range_end,**dict(result)))
    current=comparisons[0]
    for comparison in comparisons[1:]:
        changes={}
        for metric in ('revenue','customers','course_visits'):
            now=Decimal(str(current[metric]));previous=Decimal(str(comparison[metric]))
            difference=now-previous
            if not comparison['transactions']:change=dict(label='No recorded baseline',direction='flat')
            elif difference==0:change=dict(label='No change (0%)',direction='flat')
            elif previous==0:change=dict(label='New activity (from 0)',direction='up')
            else:
                percent=(difference/abs(previous)*100).quantize(Decimal('0.1'),rounding=ROUND_HALF_UP)
                direction='up' if difference>0 else 'down'
                change=dict(label=('Up ' if direction=='up' else 'Down ')+str(abs(percent))+'%',direction=direction)
            changes[metric]=change
        comparison['changes']=changes
    return dict(day=day.isoformat(),previous_day=(day-timedelta(days=1)).isoformat(),next_day=(day+timedelta(days=1)).isoformat(),rows=records,groups=groups,site=site,site_name=site_row['name'] if site_row else ('Selected site unavailable' if site else 'All sites'),
        total=round(sum(r['total_amount'] for r in completed),2),completed=len(completed),other_statuses=len(records)-len(completed),
        period=period,comparisons=comparisons,customers=len({r['customer_id'] for r in completed if r['customer_record_id'] is not None}),shifts=[dict(r) for r in shifts])
