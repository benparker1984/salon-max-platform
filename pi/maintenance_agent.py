"""Independent outbound maintenance agent: fixed actions, no shell or hardware I/O."""
import json,os,re,secrets,shutil,socket,sqlite3,subprocess,sys,time
from pathlib import Path
from urllib.request import Request,urlopen,build_opener
from backoffice_relay_worker import Worker,NoRedirect

ROOT=Path.home()/'Salon-Max'
DB=Path.home()/'till-build/till_backoffice.db'
UPDATES=Path.home()/'.local/share/salonmax-updater'
STATE=Path.home()/'.local/share/salonmax-maintenance'
CASH_FIELDS=('id','site_id','terminal_id','opened_by_user_id','closed_by_user_id','opened_at','closed_at','opening_float','expected_cash','counted_cash','variance','status')
BED_FIELDS=('total_minutes_used','retube_minutes_used','session_count','last_retube_reset_at')


def read_json(path):
    try:return json.loads(path.read_text())
    except (OSError,ValueError):return {}


def fresh_heartbeat():
    heartbeat=read_json(UPDATES/'heartbeat.json')
    return heartbeat if 0<=time.time()-float(heartbeat.get('timestamp',0))<10 else {}


def service(unit,user=False):
    try:return subprocess.check_output(['systemctl']+(['--user'] if user else [])+['show',unit,'-p','ActiveState','--value'],timeout=3,text=True).strip()
    except (OSError,subprocess.SubprocessError):return 'unknown'


def clean(value):
    text=str(value or '')[:300]
    text=re.sub(r'[A-Za-z0-9_.+-]+@[A-Za-z0-9.-]+','[email]',text)
    text=re.sub(r'(?i)(bearer\s+\S+|sm-lease:\S+|[a-f0-9]{48,})','[redacted]',text)
    return text.replace('\n',' ')


def snapshot():
    state=read_json(UPDATES/'state.json');heartbeat=fresh_heartbeat()
    health={'agent_version':'1','version':state.get('installed',''),'previous':state.get('previous',''),
        'native_state':service('salonmax-native-till.service',True),'backoffice_state':service('salonmax-backoffice.service'),
        'disk_free_mb':shutil.disk_usage(ROOT).free//1048576,'heartbeat_fresh':bool(heartbeat),
        'hardware_idle':heartbeat.get('hardware_idle') is True,'restart_safe':heartbeat.get('safe') is True}
    if service('salonmax-backoffice-recovery.service',True)=='active':health['backoffice_state']='active (owner recovery service)'
    observations={}
    try:
        with sqlite3.connect(DB.as_uri()+'?mode=ro',uri=True,timeout=3) as db:
            db.row_factory=sqlite3.Row
            health['database_check']=db.execute('pragma quick_check(1)').fetchone()[0]
            identity=db.execute('select * from local_device_identity order by id desc limit 1').fetchone()
            terminal=db.execute('select id,site_id from terminals order by id limit 1').fetchone()
            observations.update(site_public_id=identity['site_public_id'],local_site_id=terminal['site_id'],local_terminal_id=terminal['id'])
            tables={r[0] for r in db.execute("select name from sqlite_master where type='table'")}
            if 'replica_health' in tables:
                row=db.execute('select last_success,error from replica_health where id=1').fetchone()
                if row:health.update(sync_last_success=row['last_success'] or '',sync_error=clean(row['error']))
            observations['staff_map']={str(r['id']):r['shared_id'] for r in db.execute('select id,shared_id from staff_users')}
            observations['sessions']=[{k:r[k] for k in CASH_FIELDS} for r in db.execute('select * from till_sessions order by id desc limit 500')]
            beds={}
            for row in db.execute('select b.*,s.code as site_code from sunbeds b left join sites s on s.id=b.site_id'):
                key=json.dumps([row['site_code'],row['room_number']]);beds[key]={k:row[k] for k in BED_FIELDS}
            observations['sunbeds']=beds
    except (sqlite3.Error,OSError,TypeError):
        health['database_check']='Unavailable; inspect the Pi before changing data';observations={}
    return health,observations


def api(health,observations,reply=None):
    url,headers=credentials();url=url.replace('/backoffice/relay','/maintenance/channel')
    body={'health':health,'observations':observations}
    if reply:body['reply']=reply
    with build_opener(NoRedirect()).open(Request(url,data=json.dumps(body).encode(),headers=headers),timeout=18) as response:
        data=response.read(1048577)
        if len(data)>1048576:raise ValueError('Maintenance response too large')
        return json.loads(data)


def credentials():
    path=STATE/'connection.json'
    try:
        url,headers=Worker().credentials()
        STATE.mkdir(parents=True,mode=0o700,exist_ok=True)
        temporary=path.with_suffix('.next');temporary.write_text(json.dumps({'url':url,'headers':headers}));temporary.chmod(0o600);os.replace(temporary,path)
        return url,headers
    except (OSError,sqlite3.Error,ValueError):
        cached=read_json(path)
        if cached.get('url')!='https://www.salonmax.co.uk/v1/backoffice/relay':raise ValueError('Maintenance pairing unavailable')
        return cached['url'],cached['headers']


def require_idle():
    heartbeat=fresh_heartbeat()
    if not heartbeat or heartbeat.get('safe') is not True or heartbeat.get('hardware_idle') is not True:
        raise ValueError('Blocked: sign out when all beds and queues are idle. A fresh safety heartbeat is required.')
    return heartbeat


def perform(action,payload):
    if action=='diagnostics':return 'Diagnostics refreshed through the independent maintenance connection.'
    if action=='restart_backoffice':
        if service('salonmax-backoffice-recovery.service',True)=='active':
            subprocess.run(['systemctl','--user','restart','salonmax-backoffice-recovery.service'],check=True,timeout=20)
        elif service('salonmax-backoffice.service') in {'inactive','failed'}:
            subprocess.run(['systemctl','--user','start','salonmax-backoffice-recovery.service'],check=True,timeout=20)
        else:
            from maintenance_restart import restart_backoffice
            restart_backoffice(ROOT/'app.py')
        deadline=time.monotonic()+20
        while time.monotonic()<deadline:
            try:
                with urlopen('http://127.0.0.1:5001/',timeout=3) as response:
                    if response.status==200:return 'Local back office recovered and answered its HTTP check. Native till and beds were not restarted.'
            except OSError:pass
            time.sleep(1)
        raise ValueError('Back office did not pass its HTTP check. Cloud access remains available; inspect database and service diagnostics.')
    if action=='check_updates':
        url,headers=credentials();url=url.replace('/backoffice/relay','/updates/manifest')
        with urlopen(Request(url,headers=headers),timeout=18) as response:manifest=json.load(response)
        return 'Approved target: '+str(manifest['release']['version'])+'. The managed updater checks every 60 seconds and installs only at its safe idle boundary.'
    if action=='restart_till':
        heartbeat=require_idle()
        nonce=secrets.token_hex(16)
        temporary=UPDATES/'restart-request.maintenance-next'
        temporary.write_text(json.dumps({'pid':heartbeat['pid'],'timestamp':time.time(),'maintenance_nonce':nonce}));temporary.chmod(0o600)
        os.replace(temporary,UPDATES/'restart-request.json')
        # The Qt thread rechecks safety before quitting; do not kill its process.
        deadline=time.monotonic()+35
        while time.monotonic()<deadline:
            current=fresh_heartbeat()
            if current and current.get('pid')!=heartbeat['pid']:
                if read_json(UPDATES/'restart-request.json').get('maintenance_nonce')==nonce:(UPDATES/'restart-request.json').unlink(missing_ok=True)
                return 'Till restarted through the cooperative safe boundary.'
            time.sleep(1)
        if read_json(UPDATES/'restart-request.json').get('maintenance_nonce')==nonce:(UPDATES/'restart-request.json').unlink(missing_ok=True)
        raise ValueError('Restart was not confirmed. No force restart was attempted; inspect diagnostics before retrying.')
    if action not in {'reset_retube','cash_open','cash_close'}:raise ValueError('Unsupported maintenance action')
    require_idle()
    with sqlite3.connect(DB.as_uri()+'?mode=ro',uri=True,timeout=3) as db:
        db.row_factory=sqlite3.Row
        if action=='reset_retube':
            candidates=[r for r in db.execute('select b.*,s.code as site_code from sunbeds b left join sites s on s.id=b.site_id') if json.dumps([r['site_code'],r['room_number']])==payload['key']]
            if len(candidates)!=1:raise ValueError('Bed identity changed; review the current record.')
            bed=candidates[0]
            if {k:bed[k] for k in BED_FIELDS}!=payload['expected']:raise ValueError('Bed usage changed; reload and review before resetting.')
            path='/sunbed-settings/'+str(bed['id'])+'/reset-retube';form={}
        else:
            staff=db.execute('select * from staff_users where shared_id=? and is_active=1',(payload['staff_key'],)).fetchone()
            if not staff:raise ValueError('Selected staff profile is unavailable.')
            if action=='cash_open':
                opened=[r[0] for r in db.execute("select id from till_sessions where status='open' order by id desc")]
                if opened!=payload['expected_open_ids']:raise ValueError('Open sessions changed; review before opening another session.')
                terminal=db.execute('select id,site_id from terminals order by id limit 1').fetchone()
                path='/till-sessions/open';form={'site_id':terminal['site_id'],'terminal_id':terminal['id'],'opened_by_user_id':staff['id'],'opening_float':payload['opening_float']}
            else:
                expected=payload['expected'];cash=db.execute('select * from till_sessions where id=?',(expected['id'],)).fetchone()
                if not cash or {k:cash[k] for k in CASH_FIELDS}!=expected:raise ValueError('Cash session changed; review its latest values before closing.')
                path='/till-sessions/'+str(cash['id'])+'/close';form={'counted_cash':payload['counted_cash'],'closed_by_user_id':staff['id'],'closing_notes':payload.get('closing_notes','')}
    require_idle()
    import base64
    from urllib.parse import urlencode
    result=Worker().local({'viewer':'maintenance-'+secrets.token_hex(16),'method':'POST','path':path,
        'content_type':'application/x-www-form-urlencoded','body':base64.b64encode(urlencode(form).encode()).decode()})
    if result['status'] not in (200,302,303):raise ValueError('Local back office rejected the action; inspect its current record.')
    with sqlite3.connect(DB.as_uri()+'?mode=ro',uri=True,timeout=3) as db:
        db.row_factory=sqlite3.Row
        if action=='reset_retube':
            verified=db.execute('select retube_minutes_used,last_retube_reset_at from sunbeds where id=?',(bed['id'],)).fetchone()
            applied=verified and verified['retube_minutes_used']==0 and verified['last_retube_reset_at']!=bed['last_retube_reset_at']
        elif action=='cash_open':
            applied=db.execute("select 1 from till_sessions where terminal_id=? and status='open' and id not in ("+','.join('?' for _ in payload['expected_open_ids'])+")",(terminal['id'],*payload['expected_open_ids'])).fetchone() is not None if payload['expected_open_ids'] else db.execute("select 1 from till_sessions where terminal_id=? and status='open'",(terminal['id'],)).fetchone() is not None
        else:
            verified=db.execute('select status,counted_cash from till_sessions where id=?',(payload['expected']['id'],)).fetchone()
            applied=verified and verified['status']=='closed' and abs(float(verified['counted_cash'])-float(payload['counted_cash']))<0.005
    if not applied:raise ValueError('The local change was not confirmed. Inspect the current record before trying again.')
    return 'Till-specific action applied after checking the original record and safe idle state.'


def execute_once(command):
    cid=command['command_id']
    if not re.fullmatch('[a-f0-9]{32}',cid):raise ValueError('Invalid command identity')
    STATE.mkdir(parents=True,mode=0o700,exist_ok=True)
    with sqlite3.connect(STATE/'receipts.db') as db:
        db.execute('create table if not exists receipts(id text primary key,state text,result text)')
        row=db.execute('select state,result from receipts where id=?',(cid,)).fetchone()
        if row:
            state,result=row
            return {'command_id':cid,'claim':command['claim'],'state':'uncertain' if state=='running' else state,
                'result':'Interrupted operation; inspect before retrying' if state=='running' else result}
        db.execute("insert into receipts values(?,'running','')",(cid,));db.commit()
        try:result=perform(command['action'],command.get('payload',{}));state='completed'
        except ValueError as error:result=clean(error);state='blocked'
        except Exception as error:result='Action failed ('+type(error).__name__+'); inspect diagnostics before retrying.';state='failed'
        db.execute('update receipts set state=?,result=? where id=?',(state,result,cid));db.commit()
        return {'command_id':cid,'claim':command['claim'],'state':state,'result':result}


def main():
    os.umask(0o077);reply=None
    while True:
        try:
            health,observations=snapshot();response=api(health,observations,reply);reply=None
            command=response.get('command')
            if command:reply=execute_once(command);continue
        except Exception:pass
        time.sleep(15)


def can_start_backoffice():
    if service('salonmax-backoffice.service') not in {'inactive','failed'}:return False
    with socket.socket() as probe:
        probe.settimeout(2)
        return probe.connect_ex(('127.0.0.1',5001))!=0


if __name__=='__main__':
    if sys.argv[1:]==['--can-start-backoffice']:raise SystemExit(0 if can_start_backoffice() else 1)
    if sys.argv[1:]:raise SystemExit('Unsupported maintenance invocation')
    main()
