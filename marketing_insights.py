"""Owner-only, tenant-scoped retention groups derived from synced records."""
from datetime import datetime, timezone, timedelta
from flask import Blueprint, abort, render_template, request, session, url_for, redirect, make_response
import secrets
import provider as p
import salon_web as web

bp=Blueprint('insights',__name__)
SEGMENTS={'all':'All active customers','runout':'Used-up minutes · no new course',
          'inactive':'No visit in the selected period','unused':'Unused minutes · no recent visit',
          'low':'Running low on minutes','unknown':'No minutes · run-out date unknown',
          'no_visits':'No recorded visits','repeat':'Repeat visitors in this period'}


def parameters(values):
    segment=values.get('audience','runout')
    try:days=int(values.get('days',30));low=int(values.get('low',10))
    except (ValueError,TypeError):abort(400)
    if segment not in SEGMENTS or not 7<=days<=365 or not 1<=low<=120:abort(400)
    return segment,days,low


def moment(value):
    try:
        result=datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return result.replace(tzinfo=timezone.utc) if result.tzinfo is None else result.astimezone(timezone.utc)
    except (ValueError,TypeError):return None


def snapshot(tenant,days=30,low=10,now=None,customer_id=None,include_visits=True):
    import marketing
    now=now or datetime.now(timezone.utc);cutoff=now-timedelta(days=days)
    rows=p.platform_query_all('''select c.customer_public_id,c.customer_number,c.account_number,c.first_name,c.last_name,c.email,c.phone,
        coalesce(m.minutes_available,0) as minutes,m.customer_public_id as balance_known
        from cloud_customers c left join cloud_customer_minute_summary m
          on m.business_account_public_id=c.business_account_public_id and m.customer_public_id=c.customer_public_id
        where c.business_account_public_id=? and c.status='active' and not exists
          (select 1 from customer_erasures e where e.tenant=c.business_account_public_id and e.customer_id=c.customer_public_id)'''+
          (' and c.customer_public_id=?' if customer_id else ''),(tenant,customer_id) if customer_id else (tenant,))
    customers={r['customer_public_id']:dict(r,last_visit=None,last_purchase=None,zero_since=None,visits=0) for r in rows}
    numbers={}
    # Include archived identities when detecting reused numbers, including during
    # a single-recipient recheck. An ambiguous legacy visit is never guessed.
    identities=p.platform_query_all('select customer_public_id,customer_number,account_number from cloud_customers where business_account_public_id=?',(tenant,))
    for row in identities:
        cid=row['customer_public_id']
        for number in {row['customer_number'],row['account_number']}:
            if number:numbers.setdefault(str(number),set()).add(cid)
    ledger=p.platform_query_all('''select id,customer_public_id,entry_type,delta_minutes,minutes_after,created_at
        from cloud_customer_minute_ledger where business_account_public_id=?'''+(' and customer_public_id=?' if customer_id else ''),
        (tenant,customer_id) if customer_id else (tenant,))
    ordered=[]
    for row in ledger:
        stamp=moment(row['created_at'])
        if row['customer_public_id'] in customers and stamp and stamp<=now:ordered.append((stamp,row['id'],row))
    for stamp,_,entry in sorted(ordered,key=lambda x:(x[0],x[1])):
        row=customers[entry['customer_public_id']];delta=int(entry['delta_minutes']);after=int(entry['minutes_after']);kind=entry['entry_type']
        if kind in {'minutes_purchased','web_purchase'} and delta>0:row['last_purchase']=stamp
        if kind=='minutes_redeemed' and delta<0:row['last_visit']=stamp
        # Reservations are not completed visits and must never start a lapsed clock.
        if kind=='minutes_reserved':continue
        if after>0 or delta>0:row['zero_since']=None
        elif kind=='minutes_redeemed' and delta<0 and after-delta>0:
            if row['zero_since'] is None:row['zero_since']=stamp
        elif delta<0:row['zero_since']=None  # A management removal is not a used-up course.
    # Paid app orders also cover imported histories where ledger detail is absent.
    for order in p.platform_query_all('select customer_id,paid_at from web_orders where tenant=? and paid_at is not null'+(' and customer_id=?' if customer_id else ''),(tenant,customer_id) if customer_id else (tenant,)):
        stamp=moment(order['paid_at']);row=customers.get(order['customer_id'])
        if row is not None and stamp and stamp<=now and (not row['last_purchase'] or stamp>row['last_purchase']):row['last_purchase']=stamp
    # Read only the identity/date fields needed from tanning events, not free-text notes.
    extract=lambda name: "payload_json::jsonb ->> '"+name+"'" if p.postgres() else "json_extract(payload_json,'$."+name+"')"
    fields=','.join(extract(name)+' as '+name for name in ('customer_public_id','customer_number','account_number','customer_id'))
    events=p.platform_query_all('select occurred_at,'+fields+" from cloud_sync_events where business_account_public_id=? and event_type='transaction.completed' and "+extract('transaction_type')+"='tanning_sale'",(tenant,)) if include_visits else []
    unresolved=0
    for event in events:
        stamp=moment(event['occurred_at'])
        if not stamp or stamp>now:unresolved+=1;continue
        cid=event['customer_public_id']
        if not cid:
            number=event['customer_number'] or event['account_number']
            matches=numbers.get(str(number),set()) if number else set()
            if len(matches)==1:cid=next(iter(matches))
            elif not number and event['customer_id']:cid=p.make_cloud_customer_public_id(tenant,event['customer_id'])
        row=customers.get(cid)
        if row is None:unresolved+=1;continue
        if not row['last_visit'] or stamp>row['last_visit']:row['last_visit']=stamp
        if stamp>=cutoff:row['visits']+=1
    consents={(r['customer_id'],r['channel']):r for r in p.platform_query_all('select customer_id,channel,destination,granted from web_marketing_consent where tenant=?'+(' and customer_id=?' if customer_id else ''),(tenant,customer_id) if customer_id else (tenant,))}
    for cid,row in customers.items():
        since=row['zero_since'];purchase=row['last_purchase']
        if since and purchase and purchase>since:since=None;row['zero_since']=None
        age=lambda stamp:int((now-stamp).total_seconds()//86400) if stamp else None
        row.update(name=(' '.join(filter(None,(row['first_name'],row['last_name']))) or 'Unnamed customer'),
                   account=row['account_number'] or row['customer_number'],visit_days=age(row['last_visit']),zero_days=age(since))
        row['groups']={'all'}
        if row['balance_known'] and row['minutes']<=0:
            if since and (not purchase or purchase<=since):
                if since<=cutoff:row['groups'].add('runout')
            else:row['groups'].add('unknown')
        if row['last_visit'] and row['last_visit']<=cutoff:
            row['groups'].add('inactive')
            if row['minutes']>0:row['groups'].add('unused')
        if row['balance_known'] and 0<row['minutes']<=low:row['groups'].add('low')
        if row['last_visit'] is None:row['groups'].add('no_visits')
        if row['visits']>=2:row['groups'].add('repeat')
        for channel in marketing.CHANNELS:
            address=marketing.destination(row,channel);consent=consents.get((cid,channel))
            granted=bool(address and consent and consent['granted'] and consent['destination']==address)
            row[channel+'_eligible']=granted
            row[channel+'_status']=('Opted in' if granted else 'No valid contact' if not address else
                'Contact changed · renew consent' if consent and consent['granted'] else 'Not opted in')
    result=list(customers.values())
    return dict(rows=result,counts={key:sum(key in row['groups'] for row in result) for key in SEGMENTS},
                unresolved=unresolved,as_of=now.isoformat(timespec='seconds'))


def audience_ids(tenant,segment,days,low,customer_id=None):
    if segment not in SEGMENTS:abort(400)
    return {r['customer_public_id'] for r in snapshot(tenant,days,low,customer_id=customer_id,
        include_visits=segment not in {'runout','low','unknown'})['rows'] if segment in r['groups']}


@bp.get('/salon/<tenant>/marketing-insights')
def page(tenant):
    import backoffice
    import remote_maintenance
    from customer_privacy import revision
    salon=web.tenant_record(tenant);web.member(tenant,{'owner'})
    segment,days,low=parameters(request.args);data=snapshot(tenant,days,low)
    selected=[row for row in data['rows'] if segment in row['groups']]
    selected.sort(key=lambda row:(-(row['zero_days'] or 0) if segment=='runout' else -(row['visit_days'] or 0) if segment in {'inactive','unused'} else row['minutes'] if segment=='low' else -row['visits'] if segment=='repeat' else 0,row['name'].casefold()))
    try:current=max(1,int(request.args.get('page',1)))
    except ValueError:abort(400)
    pages=max(1,(len(selected)+49)//50);current=min(current,pages)
    address=backoffice.office_url(tenant)
    if not address:abort(404)
    response=make_response(render_template('marketing_insights.html',salon=salon,sections=backoffice.SECTIONS,slug=address.lstrip('/'),
        csrf=session.setdefault('salon_csrf',secrets.token_urlsafe(32)),segments=SEGMENTS,segment=segment,days=days,low=low,
        data=data,privacy_revision=revision(tenant),rows=selected[(current-1)*50:current*50],total=len(selected),page=current,pages=pages,
        eligible={channel:sum(row[channel+'_eligible'] for row in selected) for channel in ('email','sms')},
        devices=remote_maintenance.status_rows(tenant)))
    response.headers['Cache-Control']='no-store, private';return response


@bp.get('/salon/<tenant>/marketing-insights/customer/<customer_id>')
def customer(tenant,customer_id):
    import backoffice,cloud_office
    web.tenant_record(tenant);web.member(tenant,{'owner'})
    if not p.platform_query_one("select 1 from cloud_customers where business_account_public_id=? and customer_public_id=? and status='active'",(tenant,customer_id)):abort(404)
    address=backoffice.office_url(tenant)
    if not address:abort(404)
    db=p.get_platform_db();number=cloud_office.local_id(db,tenant,'customers',customer_id);db.commit()
    return redirect(address+'/cloud/customers/'+str(number),code=303)
