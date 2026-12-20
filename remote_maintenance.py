"""Owner-only bounded recovery requests; no arbitrary commands or remote shell."""
import hashlib,hmac,json,re,secrets
from flask import Blueprint,abort,g,jsonify,request,redirect,url_for
import provider as p
import salon_web as web

bp=Blueprint('remote_maintenance',__name__)
ACTIONS={'diagnostics','restart_backoffice','restart_till','check_updates','cash_open','cash_close','reset_retube'}


@bp.get('/salon/<tenant>/till-support')
def landing(tenant):
    from backoffice import office_url
    web.tenant_record(tenant)
    address=office_url(tenant)
    if not address:abort(404)
    return redirect(address+'/cloud/support',303)


def init_schema():
    db=p.get_platform_db()
    db.executescript('''create table if not exists remote_till_health(
        tenant text not null,device text not null,last_seen text not null,health text not null,observations text not null,observed_at text not null default '',
        primary key(tenant,device));
        create table if not exists remote_till_commands(
        command_id text primary key,tenant text not null,device text not null,actor text not null,proof text not null,
        action text not null,payload text not null,state text not null,claim text not null,created_at text not null,
        expires text not null,completed_at text not null,result text not null);
        create table if not exists remote_cash_sessions(tenant text not null,device text not null,local_id integer not null,
        opened_at text not null,record text not null,last_reported text not null,
        primary key(tenant,device,local_id,opened_at));''')
    if 'observed_at' not in {r['name'] for r in db.execute("select * from pragma_table_info('remote_till_health')")}:
        db.execute("alter table remote_till_health add column observed_at text not null default ''")
    db.commit()


def status_rows(tenant):
    from backoffice import paired_tills
    rows=[]
    for terminal in paired_tills(tenant):
        row=p.platform_query_one('select * from remote_till_health where tenant=? and device=?',(tenant,terminal['terminal_id']))
        rows.append(dict(terminal,online=bool(row and row['last_seen']>web.stamp(-45)),
            maintenance_seen=row['last_seen'] if row else '',health=json.loads(row['health']) if row else {},
            observed_at=(row['observed_at'] or 'Not reported') if row else 'Not reported'))
    return rows


def queue(db,scope,device,action,payload,operation,require_online=False):
    if action not in ACTIONS:abort(400)
    terminal=next((r for r in status_rows(scope['tenant']) if r['terminal_id']==device),None)
    if not terminal:abort(404)
    if require_online and not terminal['online']:abort(409,'The independent maintenance agent is offline. Restore power or internet at the salon first.')
    if db.execute("select count(*) as n from remote_till_commands where tenant=? and device=? and state in ('pending','running')",(scope['tenant'],device)).fetchone()['n']>=10:abort(429,'Review the existing pending requests first.')
    now=web.stamp();actor=scope['account']
    db.execute('insert into remote_till_commands values(?,?,?,?,?,?,?,?,?,?,?,?,?)',
        (operation,scope['tenant'],device,actor['account_id'],web.digest(actor['password_hash']) if actor['password_hash'] else '',
        action,json.dumps(payload),'pending','',now,web.stamp(900),'',''))


def support_action(db,scope,form,operation):
    action=form.get('action','');device=form.get('device','')
    if form.get('confirm')!='yes':abort(400,'Confirm the maintenance request.')
    if action=='rollback':
        import updates
        row=next((x for x in status_rows(scope['tenant']) if x['terminal_id']==device),None)
        if not row:abort(404)
        previous=row['health'].get('previous','')
        if not previous or not updates.manifest(previous):abort(409,'No approved previous release is available.')
        p.platform_query_one('select 1')
        db.execute('update cloud_terminal_registry set desired_app_version=? where business_account_public_id=? and terminal_device_public_id=?',(previous,scope['tenant'],device))
        db.execute("update managed_till_updates set request_id=?,message=? where business_id=? and terminal_id=?",(operation,'Owner requested the previous approved release; waiting for the managed idle boundary.',scope['tenant'],device))
        queue(db,scope,device,'check_updates',{},operation)
        db.execute("update remote_till_commands set state='completed',completed_at=?,result=? where command_id=?",(web.stamp(),'Previous approved target '+previous+' saved. Installation awaits connectivity and the managed safe-idle check.',operation))
        return
    if action not in {'diagnostics','restart_backoffice','restart_till','check_updates'}:abort(400)
    queue(db,scope,device,action,{},operation,require_online=action!='diagnostics')


def queue_control(db,scope,path,form,operation):
    from cloud_office import public_id
    tenant=scope['tenant'];parts=path.split('/')
    if path.endswith('reset-retube'):
        key=public_id(db,tenant,'sunbeds',parts[1]);matches=[]
        for row in db.execute('select * from remote_till_health where tenant=?',(tenant,)).fetchall():
            obs=json.loads(row['observations'])
            if key in obs.get('sunbeds',{}):matches.append((row,obs['sunbeds'][key]))
        if len(matches)!=1:abort(409,'A unique observed till is required before resetting this bed.')
        row,expected=matches[0];queue(db,scope,row['device'],'reset_retube',{'key':key,'expected':expected},operation);return
    if path=='till-sessions/open':
        device=public_id(db,tenant,'terminals',form.get('terminal_id',''))
        row=db.execute('select * from remote_till_health where tenant=? and device=?',(tenant,device)).fetchone()
        if not row:abort(409,'Wait for this till to report its cash-session state.')
        obs=json.loads(row['observations']);staff=public_id(db,tenant,'staff_users',form.get('opened_by_user_id',''))
        payload={'opening_float':float(form.get('opening_float','')),'staff_key':staff,'expected_open_ids':[r['id'] for r in obs.get('sessions',[]) if r['status']=='open']}
        if not 0<=payload['opening_float']<=1000000:abort(400)
        queue(db,scope,device,'cash_open',payload,operation);return
    if len(parts)==3 and parts[-1]=='close':
        identity=public_id(db,tenant,'cash-sessions',parts[1]);device,local,opened_at=identity.split(':',2)
        row=db.execute('select * from remote_till_health where tenant=? and device=?',(tenant,device)).fetchone()
        obs=json.loads(row['observations']) if row else {}
        expected=next((r for r in obs.get('sessions',[]) if str(r['id'])==local and r['opened_at']==opened_at),None)
        if not expected or expected['status']!='open':abort(409,'Reload the cash-session record before closing it.')
        counted=float(form.get('counted_cash',''))
        if not 0<=counted<=1000000:abort(400)
        payload={'expected':expected,'counted_cash':counted,'staff_key':public_id(db,tenant,'staff_users',form.get('closed_by_user_id','')),
            'closing_notes':'Remote owner cash up; request '+operation}
        queue(db,scope,device,'cash_close',payload,operation);return
    abort(404)


def populate_observations(db,tenant,memory,ids,sites,terminals):
    from cloud_office import local_id,insert
    g.cloud_office_scope['sunbed_telemetry']={}
    for row in db.execute('select * from remote_till_health where tenant=?',(tenant,)).fetchall():
        obs=json.loads(row['observations']);device=row['device']
        g.cloud_office_scope['sunbed_telemetry'].update(obs.get('sunbeds',{}))
    for row in db.execute('select * from remote_cash_sessions where tenant=? order by opened_at',(tenant,)).fetchall():
        device=row['device'];cash=json.loads(row['record'])
        if device not in terminals:continue
        terminal=memory.execute('select site_id from terminals where id=?',(terminals[device],)).fetchone()
        projected=dict(cash,id=local_id(db,tenant,'cash-sessions',device+':'+str(cash['id'])+':'+cash['opened_at']),terminal_id=terminals[device],
            site_id=terminal['site_id'],opened_by_user_id=ids['staff_users'].get(cash.get('opened_by_key'),0),
            closed_by_user_id=ids['staff_users'].get(cash.get('closed_by_key')))
        insert(memory,'till_sessions',projected)


def safe_observations(db,tenant,raw):
    import math
    output={k:raw[k] for k in ('site_public_id','local_site_id','local_terminal_id') if k in raw}
    staff_keys={r['record_key'] for r in db.execute("select record_key from shared_records where tenant=? and kind='staff_users'",(tenant,)).fetchall()}
    if 'staff_map' in raw:
        if not isinstance(raw['staff_map'],dict) or len(raw['staff_map'])>1000:abort(400)
        output['staff_map']={k:v for k,v in raw['staff_map'].items() if isinstance(k,str) and k.isdigit() and isinstance(v,str) and v in staff_keys}
    dates={'opened_at','closed_at'};integers={'id','site_id','terminal_id','opened_by_user_id','closed_by_user_id'}
    amounts={'opening_float','expected_cash','counted_cash','variance'}
    if 'sessions' in raw:
        if not isinstance(raw['sessions'],list) or len(raw['sessions'])>500:abort(400)
        sessions=[]
        for source in raw['sessions']:
            if not isinstance(source,dict):abort(400)
            record={k:v for k,v in source.items() if k in dates|integers|amounts|{'status'}}
            if type(record.get('id')) is not int or record['id']<=0 or not record.get('opened_at') or record.get('status') not in {'open','closed'}:abort(400)
            for key,value in record.items():
                if value is None:continue
                if key in dates and (not isinstance(value,str) or len(value)>50 or not re.fullmatch(r'[0-9:T Z.+-]+',value)):abort(400)
                if key in integers and (type(value) is not int or value<0):abort(400)
                if key in amounts and (type(value) not in (int,float) or not math.isfinite(value) or abs(value)>1000000000):abort(400)
            sessions.append(record)
        output['sessions']=sessions
    if 'sunbeds' in raw:
        if not isinstance(raw['sunbeds'],dict) or len(raw['sunbeds'])>500:abort(400)
        bed_keys={r['record_key'] for r in db.execute("select record_key from shared_records where tenant=? and kind='sunbeds'",(tenant,)).fetchall()};beds={}
        for key,record in raw['sunbeds'].items():
            if key not in bed_keys:continue
            if not isinstance(record,dict):abort(400)
            value={k:v for k,v in record.items() if k in {'total_minutes_used','retube_minutes_used','session_count','last_retube_reset_at'}}
            for field,item in value.items():
                if item is None:continue
                if field=='last_retube_reset_at':
                    if not isinstance(item,str) or len(item)>50 or item and not re.fullmatch(r'[0-9:T Z.+-]+',item):abort(400)
                elif type(item) not in (int,float) or not math.isfinite(item) or item<0:abort(400)
            beds[key]=value
        output['sunbeds']=beds
    return output


@bp.post('/v1/maintenance/channel')
def channel():
    terminal=g.device_terminal;tenant=terminal['business_account_public_id'];device=terminal['terminal_device_public_id']
    body=request.get_json(silent=True) or {};db=p.get_platform_db()
    db.execute('delete from backoffice_relay_jobs where expires<?',(web.stamp(),))
    health=body.get('health',{});observations=body.get('observations',{})
    if not isinstance(health,dict) or not isinstance(observations,dict) or len(json.dumps(body))>512000:abort(400)
    # Only explicitly reported operational metadata is retained.
    allowed_health={'version','previous','native_state','backoffice_state','database_check','disk_free_mb','hardware_idle','restart_safe','heartbeat_fresh','sync_last_success','sync_error','agent_version','boot_id'}
    health={k:v for k,v in health.items() if k in allowed_health and isinstance(v,(str,bool,int,float))}
    allowed_observations={'sessions','sunbeds','staff_map','site_public_id','local_site_id','local_terminal_id'}
    observations={k:v for k,v in observations.items() if k in allowed_observations}
    if observations.get('site_public_id') not in (None,terminal['site_public_id']):abort(400)
    observations=safe_observations(db,tenant,observations)
    previous=db.execute('select observations,observed_at from remote_till_health where tenant=? and device=?',(tenant,device)).fetchone()
    observed_at=web.stamp()
    if not observations:
        observations=json.loads(previous['observations']) if previous else {};observed_at=previous['observed_at'] if previous else ''
    db.execute('insert into remote_till_health(tenant,device,last_seen,health,observations,observed_at) values(?,?,?,?,?,?) on conflict(tenant,device) do update set last_seen=excluded.last_seen,health=excluded.health,observations=excluded.observations,observed_at=excluded.observed_at',
        (tenant,device,web.stamp(),json.dumps(health),json.dumps(observations),observed_at))
    staff_map=observations.get('staff_map',{})
    for cash in observations.get('sessions',[]):
        record=dict(cash,opened_by_key=staff_map.get(str(cash.get('opened_by_user_id'))),closed_by_key=staff_map.get(str(cash.get('closed_by_user_id'))))
        db.execute('insert into remote_cash_sessions values(?,?,?,?,?,?) on conflict(tenant,device,local_id,opened_at) do update set record=excluded.record,last_reported=excluded.last_reported',
            (tenant,device,cash['id'],cash['opened_at'],json.dumps(record),observed_at))
    reply=body.get('reply')
    if reply:
        row=db.execute('select * from remote_till_commands where command_id=? and tenant=? and device=?',(reply.get('command_id',''),tenant,device)).fetchone()
        if reply.get('state') not in {'completed','blocked','failed','uncertain'} or not isinstance(reply.get('result',''),str):abort(400)
        if row:
            if not hmac.compare_digest(row['claim'],str(reply.get('claim',''))):abort(403)
            if row['state'] in {'running','uncertain'}:
                db.execute('update remote_till_commands set state=?,result=?,completed_at=? where command_id=?',(reply['state'],reply.get('result','')[:2000],web.stamp(),row['command_id']))
            elif (row['state'],row['result'])!=(reply['state'],reply.get('result','')[:2000]):abort(409)
    db.execute("update remote_till_commands set state='expired',result='Expired without execution' where tenant=? and device=? and state='pending' and expires<?",(tenant,device,web.stamp()))
    db.execute("update remote_till_commands set state='uncertain',result='Execution outcome unknown; inspect before retrying' where tenant=? and device=? and state='running' and expires<?",(tenant,device,web.stamp()))
    if p.postgres():db.raw.execute('select pg_advisory_xact_lock(hashtextextended(%s,0))',('maintenance:'+device,))
    candidates=db.execute("select * from remote_till_commands where tenant=? and device=? and state='pending' order by created_at limit 10",(tenant,device)).fetchall()
    command=None
    for candidate in candidates:
        if candidate['action'] in {'restart_till','cash_open','cash_close','reset_retube'} and not (health.get('heartbeat_fresh') is True and health.get('hardware_idle') is True and health.get('restart_safe') is True):
            db.execute('update remote_till_commands set result=? where command_id=?',('Waiting for a fresh signed-out, idle safety signal',candidate['command_id']));continue
        command=candidate;break
    claim=''
    if command:
        actor=db.execute("select * from web_accounts where tenant=? and account_id=? and role='owner' and disabled=0",(tenant,command['actor'])).fetchone()
        proof=web.digest(actor['password_hash']) if actor and actor['password_hash'] else ''
        if not actor or not hmac.compare_digest(proof,command['proof']):
            db.execute("update remote_till_commands set state='cancelled',result='Owner access changed before dispatch' where command_id=?",(command['command_id'],));command=None
        else:
            claim=secrets.token_urlsafe(32)
            db.execute("update remote_till_commands set state='running',claim=? where command_id=?",(claim,command['command_id']))
    db.commit()
    response=jsonify(ok=True,command={'command_id':command['command_id'],'action':command['action'],'payload':json.loads(command['payload']),'claim':claim} if command else None)
    response.headers['Cache-Control']='no-store';return response
