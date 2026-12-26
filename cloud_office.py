"""Pi-layout back office backed by tenant-scoped cloud records, never by a live Pi.

The disposable SQLite connection is a read projection for the existing report
queries. It contains one tenant only, lives in memory, and is never a write source.
All mutations use the authoritative PostgreSQL records and existing replication.
"""
import hashlib
import hmac
import json
import secrets
import sqlite3
from pathlib import Path
from urllib.parse import urlencode
from flask import Blueprint, abort, g, redirect, render_template, request, session, url_for, flash
from werkzeug.exceptions import Forbidden
import provider as p
import salon_web as web
import replication
import backoffice

bp=Blueprint('cloud_office',__name__)
PATHS={'dashboard':'','settings':'business-settings','sunbeds':'sunbed-settings','customers':'customers',
       'staff':'staff','pricing':'pricing','packages':'packages','store':'store','transactions':'transactions',
       'tills':'till-sessions','reports':'reports','course-orders':'course-orders','awaiting-payments':'awaiting-payments','support':'support','payments':'payments'}
LINKS={'dashboard':'','business_settings':'business-settings','update_business_settings':'business-settings/update',
 'sunbed_settings':'sunbed-settings','update_sunbed_settings':'sunbed-settings/{sunbed_id}/update',
 'reset_sunbed_retube':'sunbed-settings/{sunbed_id}/reset-retube','customers':'customers',
 'customer_detail':'customers/{customer_id}','course_notification_test':'customers/{customer_id}/course-notification-test','customer_edit_details':'customers/{customer_id}/details',
 'set_customer_archived':'customers/{customer_id}/archive','customer_topup_minutes':'customers/{customer_id}/topup-minutes',
 'create_customer':'customers/create','import_ivy_customers':'customers/import-ivy','staff':'staff',
 'save_staff':'staff/{staff_id}','pricing':'pricing','update_pricing':'pricing/update','packages':'packages',
 'create_package':'packages/create','store':'store','create_product_group':'store/groups/create',
 'create_retail_product':'store/products/create','update_retail_product':'store/products/{product_id}/update',
 'adjust_retail_product_stock':'store/products/{product_id}/adjust-stock','transactions':'transactions',
 'till_sessions':'till-sessions','open_till_session':'till-sessions/open',
 'close_till_session':'till-sessions/{session_id}/close','reports':'reports','email_test':'emails/test','email_selected_day_report':'reports/email-selected-day'}


def init_schema():
    db=p.get_platform_db()
    db.executescript('''create table if not exists cloud_office_ids(
        tenant text not null,kind text not null,public_id text not null,local_id integer not null,
        primary key(tenant,kind,public_id),unique(tenant,kind,local_id));
        create table if not exists cloud_office_operations(
        tenant text not null,operation_id text not null,actor text not null,path text not null,
        request_hash text not null,details text not null,created_at text not null,
        primary key(tenant,operation_id));''');db.commit()


def lock(db,tenant):
    if p.postgres():db.raw.execute('select pg_advisory_xact_lock(hashtextextended(%s,0))',(tenant,))


def local_id(db,tenant,kind,key):
    row=db.execute('select local_id from cloud_office_ids where tenant=? and kind=? and public_id=?',(tenant,kind,key)).fetchone()
    if row:return row['local_id']
    lock(db,tenant)
    row=db.execute('select local_id from cloud_office_ids where tenant=? and kind=? and public_id=?',(tenant,kind,key)).fetchone()
    if row:return row['local_id']
    number=db.execute('select coalesce(max(local_id),0)+1 as n from cloud_office_ids where tenant=? and kind=?',(tenant,kind)).fetchone()['n']
    db.execute('insert into cloud_office_ids values(?,?,?,?)',(tenant,kind,key,number));return number


def public_id(db,tenant,kind,number):
    row=db.execute('select public_id from cloud_office_ids where tenant=? and kind=? and local_id=?',(tenant,kind,str(number))).fetchone()
    if not row:abort(404)
    return row['public_id']


def office_url(endpoint,**values):
    scope=g.cloud_office_scope
    if endpoint=='static':return url_for(endpoint,**values)
    if endpoint=='course_orders.index':
        path='awaiting-payments' if values.pop('awaiting',False) else 'course-orders'
    elif endpoint=='course_orders.confirm':path='course-orders/'+values.pop('order_id')+'/confirm'
    elif endpoint in LINKS:
        pattern=LINKS[endpoint]
        if endpoint=='save_staff' and 'staff_id' not in values:path='staff/create'
        else:
            import re
            fields=re.findall(r'{([^}]+)}',pattern);path=pattern.format(**values)
            for key in fields:values.pop(key,None)
    else:return url_for(endpoint,**values)
    return url_for('cloud_office.page',slug=scope['slug'],path=path,**values)


def install_helpers():
    original_db=p.get_db;original_render=p.render_template
    def scoped_db():
        return g.cloud_office_db if g.get('cloud_office_scope') else original_db()
    def scoped_render(name,**context):
        if not g.get('cloud_office_scope'):return original_render(name,**context)
        scope=g.cloud_office_scope
        if name=='sunbed_settings.html':
            import room_library
            context['room_library_entries']=room_library.entries(p.get_platform_db(),scope['tenant'])
        if name=='customer_detail.html':
            customer=context.get('customer')
            if customer and customer['cloud_public_id']:
                context['marketing_preferences']=p.platform_query_all('select channel,destination,granted,updated_at from web_marketing_consent where tenant=? and customer_id=? order by channel',(scope['tenant'],customer['cloud_public_id']))
                import course_notifications
                cid=customer['cloud_public_id'];tenant=scope['tenant']
                context['course_push_ready']=course_notifications.configured()
                context['course_push_enabled']=p.platform_query_one('select enabled from course_push_settings where tenant=? and customer_id=?',(tenant,cid))
                context['course_push_devices']=p.platform_query_one('select count(*) as n from course_push_devices where tenant=? and customer_id=?',(tenant,cid))['n']
                context['course_push_test_allowed']=(customer['account_number']=='1004' and customer['first_name']=='TILLQR' and customer['last_name']=='DISPOSABLE')
                context['course_push_history']=p.platform_query_all('select j.body,j.created_at,d.status from course_push_jobs j left join course_push_deliveries d on d.job_id=j.job_id where j.tenant=? and j.customer_id=? order by j.created_at desc limit 10',(tenant,cid))

        if name=='business_settings.html':
            import email_delivery
            context['hosted_email_ready']=email_delivery.enabled()
            context['email_worker_status']={r['name']:r['value'] for r in p.platform_query_all('select name,value from email_worker_state')}
            context['email_history']=p.platform_query_all('select recipient,subject,status,created_at from office_email_deliveries where tenant=? order by created_at desc limit 20',(scope['tenant'],))
        if name=='reports.html':
            import turnover_reports
            context['turnover_chart']=turnover_reports.series(p.get_db())
            context['day_till_log']=turnover_reports.day_log(p.get_db(),context['selected_day'],request.args.get('graph_site',''),request.args.get('report_period','day'))
            import app_reports
            context['app_report']=app_reports.snapshot(p.get_platform_db(),scope['tenant'],request.args)
        context.update(url_for=office_url,salon_tenant=scope['tenant'],unified_settings_csrf=scope['csrf'],
            privacy_revision=scope['privacy_revision'],cloud_office=scope,notice=request.args.get('notice',''),
            staff_token=scope['csrf'],edit_token=scope['csrf'],busyness_url=url_for('salon.busyness_settings',tenant=scope['tenant']))
        return render_template('independent/'+name,**context)
    p.get_db=scoped_db;p.render_template=scoped_render
    @p.app.teardown_appcontext
    def close_projection(error):
        db=g.pop('cloud_office_db',None)
        if db is not None:db.close()


def insert(db,table,row):
    columns={r[1] for r in db.execute('pragma table_info('+table+')')}
    data={k:v for k,v in row.items() if k in columns and v is not None}
    if data:db.execute('insert into '+table+'('+','.join(data)+') values('+','.join('?' for _ in data)+')',tuple(data.values()))


def projection(db,tenant):
    memory=sqlite3.connect(':memory:');memory.row_factory=sqlite3.Row
    memory.executescript((Path(__file__).parent/'schema.sql').read_text().replace('customer_number text not null unique','customer_number text not null'))
    for name,definition in [('birthday','text'),('postal_address','text'),('cloud_public_id','text')]:
        memory.execute('alter table customers add column '+name+' '+definition)
    shared={}
    for row in db.execute('select * from shared_records where tenant=? order by kind,record_key',(tenant,)).fetchall():
        shared.setdefault(row['kind'],{})[row['record_key']]=json.loads(row['payload'])
    ids={kind:{} for kind in replication.shared.FIELDS}
    for kind,records in shared.items():
        for key,value in records.items():ids[kind][key]=local_id(db,tenant,kind,key)
    registry={}
    for site in db.execute('select * from cloud_business_sites where business_account_public_id=?',(tenant,)).fetchall():
        sid=local_id(db,tenant,'registry-sites',site['site_public_id']);registry[site['site_public_id']]=sid
        insert(memory,'sites',{'id':sid,'name':site['site_name'],'code':site['site_code'],'is_active':int(site['status']=='active')})
    terminals={};terminal_sites={}
    for row in db.execute('select * from cloud_terminal_registry where business_account_public_id=?',(tenant,)).fetchall():
        tid=local_id(db,tenant,'terminals',row['terminal_device_public_id']);terminals[row['terminal_device_public_id']]=tid
        terminal_sites[row['terminal_device_public_id']]=registry.get(row['site_public_id'])
        insert(memory,'terminals',{'id':tid,'name':row['terminal_name'],'site_id':registry.get(row['site_public_id'],0),
            'is_active':int(row['status'] not in ('retired','deleted','suspended'))})
    site_codes={r['code']:r['id'] for r in memory.execute('select id,code from sites')}
    for kind in ('devices','staff_users','package_products','product_groups','retail_products','pricing_rules'):
        for key,value in shared.get(kind,{}).items():
            row=dict(value,id=ids[kind][key])
            if kind=='devices':row['site_id']=site_codes.get(row.get('site_code'),next(iter(registry.values()),0))
            if kind=='pricing_rules':
                row['site_id']=site_codes.get(row.get('site_code'));row['device_id']=ids['devices'].get(json.dumps([row.get('site_code'),row.get('device_number')]))
            if kind=='retail_products':row['group_id']=next((ids['product_groups'][k] for k,v in shared.get('product_groups',{}).items() if v['name']==row.get('group_name')),None)
            insert(memory,kind,row)
    customers={}
    for row in db.execute('''select c.*,coalesce(m.minutes_available,0) as minutes,coalesce(b.current_balance,'0') as balance
        from cloud_customers c left join cloud_customer_minute_summary m on m.business_account_public_id=c.business_account_public_id and m.customer_public_id=c.customer_public_id
        left join cloud_customer_balance_summary b on b.business_account_public_id=c.business_account_public_id and b.customer_public_id=c.customer_public_id
        where c.business_account_public_id=?''',(tenant,)).fetchall():
        cid=local_id(db,tenant,'customers',row['customer_public_id']);customers[row['customer_public_id']]=cid
        insert(memory,'customers',dict(row,id=cid,cloud_public_id=row['customer_public_id'],package_minutes=row['minutes'],
            account_balance=float(row['balance']),is_active=int(row['status']=='active')))
    memory.execute('alter table transactions add column staff_name_snapshot text')
    for column,kind in [('service_device','text'),('service_minutes','integer'),('service_account_minutes','integer')]:
        memory.execute('alter table transactions add column '+column+' '+kind)
    # Derive accounting views from the original canonical events, not a second balance.
    for event in db.execute("select * from cloud_sync_events where business_account_public_id=? and event_type='transaction.completed' order by id",(tenant,)).fetchall():
        payload=json.loads(event['payload_json']);tid=local_id(db,tenant,'transactions',str(event['id']))
        number=str(payload.get('transaction_number') or 'TX-'+str(event['id']))+' / '+str(event['terminal_device_public_id'])[-8:]
        cid=payload.get('customer_public_id')
        if not cid and payload.get('customer_number'):
            matches=memory.execute('select id from customers where customer_number=? limit 2',(str(payload['customer_number']),)).fetchall();customer_id=matches[0][0] if len(matches)==1 else None
        else:customer_id=customers.get(cid or p.make_cloud_customer_public_id(tenant,payload.get('customer_id')))
        insert(memory,'transactions',{'id':tid,'transaction_number':number,'customer_id':customer_id,
            'terminal_id':terminals.get(event['terminal_device_public_id']),'site_id':terminal_sites.get(event['terminal_device_public_id']),
            'staff_user_id':ids['staff_users'].get(payload.get('staff_shared_id')),'staff_name_snapshot':payload.get('staff_name'),
            'transaction_type':payload.get('transaction_type','sale'),'total_amount':float(payload.get('total_amount',0)),
            'service_device':payload.get('device_name',''),'service_minutes':payload.get('minutes',0),'service_account_minutes':payload.get('account_minutes_used',0),
            'payment_method':payload.get('payment_method','unknown'),'notes':payload.get('notes',''),
            'created_at':event['occurred_at'],'status':'completed'})
        event_lines=payload.get('lines') or []
        if not event_lines and (payload.get('product_name') or payload.get('package_name')):
            quantity=payload.get('quantity') or 1
            event_lines=[dict(line_type=payload.get('transaction_type','sale'),description=payload.get('product_name') or payload.get('package_name'),
                quantity=quantity,unit_price=float(payload.get('total_amount') or 0)/quantity,line_total=float(payload.get('total_amount') or 0),minutes=payload.get('minutes_included') or 0)]
        for line in event_lines:
            insert(memory,'transaction_lines',dict(line,transaction_id=tid,line_type=line.get('line_type','sale'),
                description=line.get('description','Sale'),quantity=line.get('quantity',1),unit_price=line.get('unit_price',0),line_total=line.get('line_total',0)))
    g.cloud_office_db=memory
    p.ensure_business_settings_table()
    settings=next(iter(shared.get('business_settings',{}).values()),{})
    cols={r[1] for r in memory.execute('pragma table_info(business_settings)')}
    for key,value in settings.items():
        if key in cols:memory.execute('update business_settings set '+key+'=? where id=1',(value,))
    if settings.get('logo_asset'):
        memory.execute('update business_settings set till_logo_path=? where id=1',(url_for('replication.public_image',tenant=tenant,digest=settings['logo_asset']),))
    for row in reversed(db.execute('select details,created_at from cloud_office_operations where tenant=? order by created_at desc limit 1000',(tenant,)).fetchall()):
        detail=json.loads(row['details'])
        if detail.get('product_key') in ids['retail_products'] and 'change_quantity' in detail:
            insert(memory,'stock_adjustments',dict(product_id=ids['retail_products'][detail['product_key']],change_quantity=detail['change_quantity'],reason=detail.get('reason',''),created_at=row['created_at']))
    return memory,shared,ids,registry,terminals


@bp.route('/<slug>/cloud/',defaults={'path':''},methods=['GET','POST'])
@bp.route('/<slug>/cloud/<path:path>',methods=['GET','POST'])
def page(slug,path):
    tenant,salon=backoffice.resolve(slug)
    try:account=web.member(tenant,{'owner'})
    except Forbidden:
        if request.method!='GET':raise
        return redirect(url_for('backoffice.workspace',slug=slug,section='sign-in'),303)
    from customer_privacy import revision
    from remote_maintenance import status_rows
    csrf=session.setdefault('salon_csrf',secrets.token_urlsafe(32));db=p.get_platform_db()
    if request.method=='POST':
        if not hmac.compare_digest(csrf,request.form.get('_office_csrf','')):abort(400,'Refresh this page before saving.')
        if path=='support/action':web.throttle(tenant,'maintenance:'+account['account_id'])
        elif path.startswith('course-orders/') and path.endswith('/confirm'):web.throttle(tenant,'cloud-office-payment')
    lock(db,tenant)
    scope={'tenant':tenant,'slug':slug,'account':account,'csrf':csrf,'privacy_revision':revision(tenant),
           'operation':secrets.token_hex(16),'tills':status_rows(tenant)}
    g.cloud_office_scope=scope
    if request.method=='POST':return mutate(db,scope,path)
    memory,shared,ids,sites,terminals=projection(db,tenant)
    scope['shared']=shared;scope['ids']=ids
    scope['version']=version(db,tenant,path)
    from remote_maintenance import populate_observations
    populate_observations(db,tenant,memory,ids,sites,terminals)
    response=read_page(db,scope,path,memory,shared,ids)
    db.commit()
    from backoffice_relay import Rewrite
    parser=Rewrite('',csrf);parser.feed(response if isinstance(response,str) else response.get_data(as_text=True))
    html=''.join(parser.output)
    # The version and idempotency key accompany every original POST form.
    marker='<input type="hidden" name="_office_csrf" value="'+csrf+'">'
    extra='<input type="hidden" name="operation_id" value="'+scope['operation']+'"><input type="hidden" name="office_version" value="'+scope['version']+'">'
    result=p.app.make_response(html.replace(marker,marker+extra))
    result.headers.update({'Cache-Control':'no-store, private','X-Content-Type-Options':'nosniff'});return result


def read_page(db,scope,path,memory,shared,ids):
    tenant=scope['tenant'];root=path.split('/')[0]
    if path=='payments':
        import stripe_connect
        return stripe_connect.render_page(tenant,base='independent/base.html')
    if path=='support':
        commands=db.execute('select command_id,device,action,state,created_at,completed_at,result from remote_till_commands where tenant=? order by created_at desc limit 50',(tenant,)).fetchall()
        return p.render_template('support.html',devices=scope['tills'],commands=commands)
    if not path:
        totals=dict(p.dashboard_totals());active=memory.execute('select count(*),coalesce(sum(package_minutes),0),coalesce(sum(account_balance),0) from customers where is_active=1').fetchone()
        totals.update(customer_count=active[0],package_minutes_total=active[1],account_balance_total=active[2],
            archived_customer_count=memory.execute('select count(*) from customers where is_active=0').fetchone()[0],
            site_count=memory.execute('select count(*) from sites where is_active=1').fetchone()[0],
            open_till_count=memory.execute("select count(distinct terminal_id) from till_sessions where status='open'").fetchone()[0],
            extra_open_session_count=memory.execute("select count(*)-count(distinct terminal_id) from till_sessions where status='open'").fetchone()[0],terminal_count=memory.execute('select count(*) from terminals where is_active=1').fetchone()[0])
        return p.render_template('dashboard.html',totals=totals,sites=p.query_all('select * from sites where is_active=1'),staff=p.query_all('select * from staff_users where is_active=1'))
    if path=='business-settings':return p.business_settings()
    if path=='staff':return p.render_template('staff.html',staff_rows=p.query_all('select * from staff_users order by name'),staff_roles=('staff','manager','owner'))
    if path=='customers' or root=='customers' and path.split('/')[-1].isdigit():
        online=web.online_statuses(tenant)
        context={'online_status':online,'invite_base':'/salon/'+tenant+'/customer-invite/'}
        if path=='customers':
            archived=request.args.get('archived')=='1';search=request.args.get('q','')[:100]
            return p.render_template('customers.html',customers=p.query_all("select * from customers where is_active=? and lower(first_name||' '||last_name||' '||coalesce(nullif(account_number,''),customer_number,'')) like ? order by last_name,first_name",(0 if archived else 1,'%'+search.lower()+'%')),archived=archived,search=search,**context)
        customer=p.query_one('select * from customers where id=?',(path.split('/')[-1],))
        if not customer:abort(404)
        import staff_audit
        return p.render_template('customer_detail.html',customer=customer,edit_values=customer,transactions=p.customer_transactions(customer['id']),staff_history=staff_audit.rows(db,tenant,customer['cloud_public_id']),**context)
    if path=='store':
        archived=request.args.get('archived')=='1';search=request.args.get('q','')[:100]
        rows=p.query_all("select * from retail_products where is_active=? and lower(name||' '||sku) like ? order by name",(0 if archived else 1,'%'+search.lower()+'%'))
        return p.render_template('store.html',group_rows=p.product_group_rows(),product_rows=rows,stock_adjustment_rows=p.stock_adjustment_rows(),search=search,archived=archived)
    if path=='pricing':return p.pricing()
    if path=='packages':return p.packages()
    if path=='transactions':return p.transactions()
    if path=='till-sessions':return p.till_sessions()
    if path=='reports':return p.reports()
    if path=='sunbed-settings':
        catalogue,by_manufacturer=p.sunbed_catalogue_rows();beds=[]
        for key,value in shared.get('sunbeds',{}).items():
            telemetry=scope.get('sunbed_telemetry',{}).get(key,{})
            beds.append(dict(value,id=ids['sunbeds'][key],bed_number=value.get('room_number',0),custom_name=value.get('display_name',''),telemetry_known=bool(telemetry),
                default_label=value.get('bed_name',''),customer_display_image_path=url_for('replication.public_image',tenant=tenant,digest=value['bed_image_asset']) if value.get('bed_image_asset') else '',
                total_minutes_used=telemetry.get('total_minutes_used',0),retube_minutes_used=telemetry.get('retube_minutes_used',0),
                session_count=telemetry.get('session_count',0),last_retube_reset_at=telemetry.get('last_retube_reset_at','')))
        return p.render_template('sunbed_settings.html',sunbeds=beds,sunbed_catalogue_rows=catalogue,sunbed_catalogue_by_manufacturer=by_manufacturer)
    if path in ('course-orders','awaiting-payments'):
        import checkout
        status='awaiting' if path=='awaiting-payments' else request.args.get('status','all')
        return p.render_template('course_orders.html',orders=checkout.order_rows(tenant,status),order_status=status,course_csrf=scope['csrf'])
    abort(404)


def version(db,tenant,path):
    rows=[dict(r) for r in db.execute('select kind,record_key,payload from shared_records where tenant=? order by kind,record_key',(tenant,)).fetchall()]
    parts=path.split('/')
    if len(parts)>1 and parts[0]=='customers' and parts[1].isdigit():
        cid=public_id(db,tenant,'customers',parts[1])
        row=db.execute('select profile_synced_at,status from cloud_customers where business_account_public_id=? and customer_public_id=?',(tenant,cid)).fetchone()
        rows.append(dict(row) if row else {})
    return hmac.new(str(p.app.secret_key).encode(),json.dumps(rows,sort_keys=True).encode(),hashlib.sha256).hexdigest()


def number(value,integer=False):
    import math
    result=int(value) if integer else float(value)
    if not math.isfinite(result) or abs(result)>100000000:raise ValueError('Enter a valid amount.')
    return result


def customer_create(db,tenant,profile):
    import customer_profiles
    rows=db.execute('select customer_number,account_number from cloud_customers where business_account_public_id=?',(tenant,)).fetchall()
    nums=[1000]+[int(r[k]) for r in rows for k in ('customer_number','account_number') if str(r[k] or '').isascii() and str(r[k] or '').isdigit()]
    next_number=str(max(nums)+1);cid='cus_'+secrets.token_hex(16)
    db.execute("insert into cloud_customers(business_account_public_id,customer_public_id,customer_number,account_number,first_name,last_name,status) values(?,?,?,?,?,?,'active')",
        (tenant,cid,next_number,next_number,profile.get('first_name',''),profile.get('last_name','')))
    customer_profiles.save_profile(db,tenant,cid,profile)
    p.ensure_cloud_customer_minute_summary(db,tenant,cid);p.ensure_cloud_customer_balance_summary(db,tenant,cid)
    return cid


def mutate(db,scope,path):
    import re,hmac
    tenant=scope['tenant'];form=request.form;operation=form.get('operation_id','')
    if not hmac.compare_digest(scope['csrf'],form.get('_office_csrf','')):abort(400,'Refresh this page before saving.')
    if not re.fullmatch('[a-f0-9]{32}',operation):abort(400)
    # Audit hashes cannot reveal PIN/password values through dictionary attacks.
    signature={'fields':{k:form.getlist(k) for k in form if k not in {'_office_csrf','csrf'}},'uploads':{}}
    for key,upload in request.files.items():
        limit=20*1024*1024 if path.startswith('sunbed-settings/') else 2*1024*1024
        data=upload.read(limit+1)
        if len(data)>limit:abort(413,'Choose a room photo no larger than 20 MB.')
        signature['uploads'][key]=hashlib.sha256(data).hexdigest();upload.seek(0)
    digest=hmac.new(str(p.app.secret_key).encode(),json.dumps(signature,sort_keys=True).encode(),hashlib.sha256).hexdigest()
    prior=db.execute('select * from cloud_office_operations where tenant=? and operation_id=?',(tenant,operation)).fetchone()
    if prior:
        if prior['path']!=path or prior['request_hash']!=digest or prior['actor']!=scope['account']['account_id']:abort(409)
        return redirect(url_for('cloud_office.page',slug=scope['slug'],path=json.loads(prior['details'])['return_path']),303)
    if form.get('office_version')!=version(db,tenant,path):abort(409,'This record changed. Reload and review the latest values before saving.')
    details={};destination=path.split('/')[0];notice='Saved in the cloud. Connected tills receive shared changes on their next sync.'
    try:
        if path=='support/action':
            from remote_maintenance import support_action
            support_action(db,scope,form,operation);destination='support';notice='Owner maintenance request recorded. Its result will appear below.'
        elif path.startswith('customers/') and len(path.split('/'))==3 and path.split('/')[1].isdigit():
            import customer_profiles
            from customer_privacy import erased
            _,lid,action=path.split('/');cid=public_id(db,tenant,'customers',lid);destination='customers/'+lid;details={'customer_id':cid}
            row=db.execute('select * from cloud_customers where business_account_public_id=? and customer_public_id=?',(tenant,cid)).fetchone()
            if not row or erased(db,tenant,cid):abort(409,'This customer account has been erased.')
            if action=='course-notification-test':
                import course_notifications
                from datetime import datetime,timezone
                if (row['account_number'],row['first_name'],row['last_name'])!=('1004','TILLQR','DISPOSABLE') or form.get('confirm_disposable')!='yes':abort(403)
                if not course_notifications.configured():raise ValueError('Apple push credentials must be configured before testing a real notification.')
                if not db.execute('select 1 from course_push_devices where tenant=? and customer_id=?',(tenant,cid)).fetchone():raise ValueError('Enable course-use notifications on the disposable account in the new TestFlight build first.')
                db.execute('insert into course_push_tests values(?,?) on conflict do nothing',(tenant,cid));db.commit()
                queued=course_notifications.enqueue(tenant,cid,'test:'+operation,9,datetime.now(timezone.utc).isoformat(),True)
                notice='Test notification queued. No sale or minute deduction was created.' if queued else 'Enable course-use notifications on the disposable account first.'
            elif action=='details':customer_profiles.save_profile(db,tenant,cid,{k:form.get(k,'') for k in customer_profiles.LIMITS},expected=row['profile_synced_at'])
            elif action=='archive':
                status={'archive':'archived','restore':'active'}.get(form.get('action'))
                if not status:abort(400)
                db.execute('update cloud_customers set status=?,profile_synced_at=?,updated_at=? where business_account_public_id=? and customer_public_id=?',(status,web.stamp(),web.stamp(),tenant,cid))
            elif action=='topup-minutes':
                if row['status']!='active':abort(409)
                delta=number(form.get('minutes',''),True)
                if not delta or abs(delta)>100000:raise ValueError('Enter a non-zero whole-minute adjustment.')
                summary=p.ensure_cloud_customer_minute_summary(db,tenant,cid);after=int(summary['minutes_available'])+delta
                if after<0:raise ValueError('An adjustment cannot take course minutes below zero.')
                db.execute("insert into cloud_customer_minute_ledger(business_account_public_id,customer_public_id,source_reference,entry_type,delta_minutes,minutes_after,notes,created_at) values(?,?,?,'management_adjustment',?,?,?,?)",
                    (tenant,cid,'cloud-office:'+operation,delta,after,'Owner back-office adjustment',p.now_utc_text()))
                db.execute('update cloud_customer_minute_summary set minutes_available=?,updated_at=? where business_account_public_id=? and customer_public_id=?',(after,p.now_utc_text(),tenant,cid))
                details={'customer_id':cid,'delta_minutes':delta};notice='Minute adjustment saved once. The app is updated; offline tills receive it when they reconnect.'
            else:abort(404)
        elif path=='customers/create':
            import customer_profiles
            cid=customer_create(db,tenant,{k:form.get(k,'') for k in customer_profiles.LIMITS});destination='customers/'+str(local_id(db,tenant,'customers',cid));details={'customer_id':cid}
        elif path=='customers/import-ivy':
            import re
            lines=form.get('ivy_export_text','').splitlines()
            if len(lines)>5000:raise ValueError('Import at most 5,000 rows at a time.')
            imported=0
            for line in lines:
                cells=[x.strip() for x in re.split(r'\t+',line.strip())]
                if len(cells)<5 or cells[0].lower()=='card number':continue
                balance,minutes=p.parse_ivy_balance_text('\t'.join(cells[4:]))
                existing=db.execute('select customer_number from cloud_customers where business_account_public_id=? and account_number=?',(tenant,cells[0])).fetchone()
                if existing:n=existing['customer_number']
                else:
                    existing_numbers=db.execute('select customer_number from cloud_customers where business_account_public_id=?',(tenant,)).fetchall()
                    n=str(max([1000]+[int(r['customer_number']) for r in existing_numbers if str(r['customer_number']).isdigit()])+1)
                result=p.upsert_cloud_import_customer(db,business_account_public_id=tenant,row={'customer_number':n,'account_number':cells[0],
                    'first_name':cells[1] or 'Unknown','last_name':cells[2] or '-', 'current_balance':balance,'minutes_available':minutes},source_reference='cloud-office:'+operation)
                if result.get('conflict'):raise ValueError('Import identity conflicts with an existing or erased customer. No rows were saved.')
                imported+=1
            notice=str(imported)+' customers imported in one audited operation.';destination='customers'
        elif path.startswith('course-orders/') and path.endswith('/confirm'):
            import checkout
            if form.get('received')!='yes' or form.get('payment_method') not in {'cash','card'}:abort(400)
            staff=[(r['record_key'],json.loads(r['payload'])) for r in db.execute("select record_key,payload from shared_records where tenant=? and kind='staff_users'",(tenant,)).fetchall()]
            actor=next((key for key,row in staff if row.get('is_active') and row.get('role') in {'owner','manager'} and hmac.compare_digest(str(row.get('pin_code','')),form.get('pin_code',''))),None)
            if not actor:abort(403,'An active owner or manager PIN is required.')
            order=db.execute("select * from web_orders where tenant=? and order_id=? and stripe_account=''",(tenant,path.split('/')[1])).fetchone()
            if not order:abort(404)
            # credit_order's conditional paid_at claim remains the single credit authority.
            checkout.credit_order(db,order,payment_audit={'actor':actor,'source':'cloud-backoffice','payment_method':form['payment_method']},commit=False)
            destination='course-orders';notice='Payment recorded. Course minutes were credited once.'
        elif path=='emails/test':
            import hosted_email
            kind=form.get('kind','management')
            if kind not in {'management','customer','marketing'}:abort(400)
            sent,message=hosted_email.management(tenant,'Salon Max '+kind+' email test',
                'This is a controlled Salon Max '+kind+' email delivery test. No customer records, balances or minutes have been changed. No real customer campaign has been sent.',
                'test:'+operation)
            destination='business-settings';notice=message if sent else 'Test not sent: '+message
        elif path=='reports/email-selected-day':
            projection(db,tenant)
            # Claim before sending: an uncertain SMTP response must not auto-send twice.
            details={'return_path':'reports','state':'email_requested'}
            db.execute('insert into cloud_office_operations values(?,?,?,?,?,?,?)',(tenant,operation,scope['account']['account_id'],path,digest,json.dumps(details),web.stamp()));db.commit()
            day=p.parse_date_or_default(form.get('selected_day',''),p.datetime.now().date())
            sent,message=p.send_daily_summary_email_for_date(day)
            return redirect(url_for('cloud_office.page',slug=scope['slug'],path='reports',notice=message if sent else 'Report was not sent: '+message),303)
        elif path.startswith('till-sessions/') or path.endswith('/reset-retube'):
            from remote_maintenance import queue_control
            queue_control(db,scope,path,form,operation);notice='Queued for the selected till. It has not been applied yet; see Till Support for its result.'
            if form.get('closing_notes'):details['cash_up_notes']=form['closing_notes'][:500]
            destination='till-sessions' if path.startswith('till-sessions') else 'sunbed-settings'
        else:
            destination,details=save_shared(db,scope,path,form,operation)
            if details.get('archived_delete'):notice='Staff personal details removed. An anonymous archived reference remains for financial history across connected tills.'
    except (ValueError,KeyError,TypeError,OverflowError) as error:
        db.rollback();abort(409,str(error))
    if details.get('customer_id') and not path.endswith('/course-notification-test'):
        import staff_audit
        action={'create':'Customer created','details':'Customer details corrected','archive':'Customer status changed','topup-minutes':'Minutes adjusted'}.get(path.split('/')[-1],'Customer updated')
        staff_audit.record(db,tenant,'office:'+operation,details['customer_id'],action,scope['account']['account_id'],'Back office')
    details['return_path']=destination
    queued=db.execute('select device,action from remote_till_commands where tenant=? and command_id=?',(tenant,operation)).fetchone()
    if queued:details.update(device=queued['device'],action=form.get('action') if path=='support/action' else queued['action'])
    db.execute('insert into cloud_office_operations values(?,?,?,?,?,?,?)',(tenant,operation,scope['account']['account_id'],path,digest,json.dumps(details),web.stamp()))
    db.commit()
    return redirect(url_for('cloud_office.page',slug=scope['slug'],path=destination,notice=notice),303)


def save_shared(db,scope,path,form,operation):
    tenant=scope['tenant'];parts=path.split('/');root=parts[0];details={}
    kinds={'business-settings':'business_settings','staff':'staff_users','pricing':'pricing_rules','packages':'package_products','store':'retail_products','sunbed-settings':'sunbeds'}
    if root not in kinds:abort(404)
    kind=kinds[root];creating=parts[-1]=='create'
    if path=='store/groups/create':kind='product_groups'
    schedule=root=='pricing' and form.get('pricing_section')=='schedule'
    if schedule:kind='business_settings'
    if root=='business-settings' or schedule:key='salon'
    elif creating:key=form.get('name' if kind=='product_groups' else 'code' if kind=='package_products' else 'sku' if kind=='retail_products' else '', '').strip() if kind!='staff_users' else 'staff_'+secrets.token_hex(16)
    elif root=='pricing':key=public_id(db,tenant,kind,form.get('rule_id',''))
    else:key=public_id(db,tenant,kind,parts[2] if root=='store' else parts[1])
    row=db.execute('select payload from shared_records where tenant=? and kind=? and record_key=?',(tenant,kind,key)).fetchone()
    if creating and row:raise ValueError('This record already exists. Open it to edit.')
    if not creating and not row:abort(404)
    before=json.loads(row['payload']) if row else None
    after=dict(before or replication.CREATE_DEFAULTS.get(kind,{}))
    if schedule:
        policy=__import__('importlib').import_module('pi.till-source.native_till_app.pricing')
        after.update(policy.form_values(form))
    elif root=='business-settings':
        for k,old in list(after.items()):
            if k not in replication.shared.FIELDS[kind] or k=='logo_asset' or k.startswith('happy_hour_') or k=='peak_price_per_minute':continue
            if k in {'email_reports_enabled','smtp_use_tls','auto_email_shift_reports','auto_email_daily_reports'}:after[k]=int(k in form)
            elif k in form and not(k=='smtp_password' and not form[k]):after[k]=number(form[k],True) if type(old) is int else number(form[k]) if type(old) is float else form[k].strip()
        if 'management_report_emails' in form:
            import email_delivery
            after['management_report_emails']=', '.join(email_delivery.addresses(form['management_report_emails']))
        if request.files.get('salon_logo') and request.files['salon_logo'].filename:after['logo_asset']=replication.store_asset(db,tenant,request.files['salon_logo'].read(2*1024*1024+1))
        if form.get('clear_salon_logo')=='1':after['logo_asset']=''
    elif root=='staff':
        action=form.get('action','save')
        if action in {'archive','restore','delete'}:
            after['is_active']=int(action=='restore');details['archived_delete']=action=='delete'
            if action=='delete':after.update(name='Deleted staff member',pin_code=''.join(str(secrets.randbelow(10)) for _ in range(12)),role='staff')
        elif action=='save':
            for keyname in ('name','role','pin_code'):
                if form.get(keyname):after[keyname]=form[keyname].strip()
        else:abort(400)
        if before and before.get('is_active') and before.get('role')=='owner' and (not after.get('is_active') or after.get('role')!='owner'):
            others=[json.loads(r['payload']) for r in db.execute("select payload from shared_records where tenant=? and kind='staff_users' and record_key<>?",(tenant,key)).fetchall()]
            if not any(r.get('is_active') and r.get('role')=='owner' for r in others):raise ValueError('Keep at least one active owner till profile.')
    elif root=='sunbed-settings':
        after.update(manufacturer=form.get('manufacturer','').strip(),model=form.get('model','').strip(),display_name=form.get('custom_name','').strip() or before.get('bed_name') or before.get('room_name') or 'Bed '+str(before['room_number']))
        upload=request.files.get('customer_display_image_file')
        import bed_images
        choice=form.get('room_image_choice','keep')
        if choice=='clear':after.update(bed_image_asset='',catalogue_asset='',catalogue_name='')
        elif choice!='keep':
            import room_library
            after['bed_image_asset']=replication.store_asset(db,tenant,room_library.content(db,tenant,choice,after['manufacturer'],after['model']))
        if upload and upload.filename:
            import room_library
            data=bed_images.prepare(upload.read(bed_images.UPLOAD_LIMIT+1))
            room_library.upload(db,tenant,data,after['manufacturer'],after['model'],form.get('share_room_photo')=='1',form.get('room_photo_rights')=='1')
            after['bed_image_asset']=replication.store_asset(db,tenant,data)
    else:
        fields=replication.shared.FIELDS[kind]
        for field in fields:
            if field not in form:continue
            old=after.get(field)
            if field in {'stock_quantity','minutes_included','validity_days','sort_order','is_active'}:after[field]=number(form[field],True)
            elif field in {'price','commission_rate','price_per_minute'}:after[field]=number(form[field])
            else:after[field]=form[field].strip()
        if kind=='retail_products':
            gid=form.get('group_id','')
            after['group_name']=public_id(db,tenant,'product_groups',gid) if gid else None
            if parts[-1]=='adjust-stock':
                delta=number(form.get('change_quantity',''),True);after['stock_quantity']=int(before['stock_quantity'])+delta
                details.update(product_key=key,change_quantity=delta,reason=form.get('reason','')[:500])
    replication.exchange(db,tenant,'cloud-owner',{'operation_id':operation,'edits':[{'kind':kind,'key':key,'before':before,'after':after}]})
    return root,details
