import importlib.util,json,sqlite3,uuid
from pathlib import Path
import pytest
from test_cloud_office import platform,tenant,office,fields


def test_independent_agent_claims_once_and_acknowledges_lost_response(platform,tenant,office):
    app,p=platform;client,base,_=office;business,site,device,headers=tenant
    agent=app.test_client();body={'health':{'agent_version':'1','database_check':'ok','native_state':'failed','backoffice_state':'failed'},'observations':{'site_public_id':site,'sessions':[],'sunbeds':{},'staff_map':{}}}
    assert agent.post('/v1/maintenance/channel',json=body).status_code==403
    assert agent.post('/v1/maintenance/channel',headers=headers,json=body).json['command'] is None
    form={**fields(client.get(base+'support')),'action':'restart_backoffice','device':device,'confirm':'yes'}
    assert client.post(base+'support/action',data=form).status_code==303
    assert client.post(base+'support/action',data=form).status_code==303
    claimed=agent.post('/v1/maintenance/channel',headers=headers,json=body).json['command']
    assert claimed['action']=='restart_backoffice'
    assert agent.post('/v1/maintenance/channel',headers=headers,json=body).json['command'] is None
    reply={'command_id':claimed['command_id'],'claim':claimed['claim'],'state':'completed','result':'Restarted'}
    assert agent.post('/v1/maintenance/channel',headers=headers,json={**body,'reply':reply}).status_code==200
    assert agent.post('/v1/maintenance/channel',headers=headers,json={**body,'reply':reply}).status_code==200
    with app.app_context():
        rows=p.platform_query_all('select state from remote_till_commands where tenant=?',(business,))
        assert len(rows)==1 and rows[0]['state']=='completed'


def test_revoked_owner_command_is_cancelled_and_unknown_action_rejected(platform,tenant,office):
    app,p=platform;client,base,account=office;business,site,device,headers=tenant
    body={'health':{},'observations':{'site_public_id':site}}
    agent=app.test_client();agent.post('/v1/maintenance/channel',headers=headers,json=body)
    form={**fields(client.get(base+'support')),'action':'shell','device':device,'confirm':'yes'}
    assert client.post(base+'support/action',data=form).status_code==400
    form['action']='diagnostics';assert client.post(base+'support/action',data=form).status_code==303
    with app.app_context():p.platform_execute('update web_accounts set disabled=1 where account_id=?',(account,))
    assert agent.post('/v1/maintenance/channel',headers=headers,json=body).json['command'] is None
    with app.app_context():assert p.platform_query_one('select state from remote_till_commands where tenant=?',(business,))['state']=='cancelled'


def agent_module():
    import sys
    root=Path(__file__).resolve().parents[1];sys.path.insert(0,str(root/'pi'))
    spec=importlib.util.spec_from_file_location('maintenance_test_agent',root/'pi/maintenance_agent.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module


def test_local_receipt_prevents_second_execution_after_response_loss(tmp_path,monkeypatch):
    module=agent_module();monkeypatch.setattr(module,'STATE',tmp_path)
    count=[];monkeypatch.setattr(module,'perform',lambda action,payload:count.append(action) or 'Completed')
    command={'command_id':uuid.uuid4().hex,'claim':'fixture','action':'restart_backoffice','payload':{}}
    assert module.execute_once(command)['state']=='completed'
    assert module.execute_once(command)['state']=='completed'
    assert count==['restart_backoffice']


@pytest.mark.parametrize('heartbeat',[{}, {'safe':False,'hardware_idle':True}, {'safe':True,'hardware_idle':False}])
def test_restart_never_forces_missing_or_busy_safety_heartbeat(monkeypatch,heartbeat):
    module=agent_module();monkeypatch.setattr(module,'fresh_heartbeat',lambda:heartbeat)
    with pytest.raises(ValueError,match='Blocked'):module.perform('restart_till',{})


def test_agent_connection_survives_unreadable_trading_database(tmp_path,monkeypatch):
    module=agent_module();monkeypatch.setattr(module,'STATE',tmp_path)
    cached={'url':'https://www.salonmax.co.uk/v1/backoffice/relay','headers':{'Authorization':'Bearer disposable-test-only'}}
    (tmp_path/'connection.json').write_text(json.dumps(cached))
    def broken(self):raise sqlite3.DatabaseError('damaged fixture')
    monkeypatch.setattr(module.Worker,'credentials',broken)
    assert module.credentials()==(cached['url'],cached['headers'])


def test_failed_database_report_keeps_last_known_cash_history(platform,tenant,office):
    app,p=platform;client,base,_=office;business,site,device,headers=tenant
    cash={'id':1,'site_id':1,'terminal_id':1,'opened_by_user_id':1,'closed_by_user_id':None,'opened_at':'2026-12-20 09:00:00','closed_at':None,
        'opening_float':100.0,'expected_cash':100.0,'counted_cash':0.0,'variance':0.0,'status':'open'}
    agent=app.test_client();body={'health':{'database_check':'ok'},'observations':{'site_public_id':site,'sessions':[cash],'staff_map':{'1':'test-owner'},'sunbeds':{}}}
    assert agent.post('/v1/maintenance/channel',headers=headers,json=body).status_code==200
    assert b'100.00' in client.get(base+'till-sessions').data
    assert agent.post('/v1/maintenance/channel',headers=headers,json={'health':{'database_check':'Unavailable'},'observations':{}}).status_code==200
    assert b'100.00' in client.get(base+'till-sessions').data
    with app.app_context():assert p.platform_query_one('select count(*) as n from remote_cash_sessions where tenant=?',(business,))['n']==1


def test_busy_till_restart_stays_pending_and_does_not_block_diagnostics(platform,tenant,office):
    app,p=platform;client,base,_=office;business,site,device,headers=tenant;agent=app.test_client()
    busy={'health':{'heartbeat_fresh':True,'hardware_idle':False,'restart_safe':False},'observations':{'site_public_id':site}}
    agent.post('/v1/maintenance/channel',headers=headers,json=busy)
    form={**fields(client.get(base+'support')),'action':'restart_till','device':device,'confirm':'yes'}
    assert client.post(base+'support/action',data=form).status_code==303
    assert agent.post('/v1/maintenance/channel',headers=headers,json=busy).json['command'] is None
    form={**fields(client.get(base+'support')),'action':'diagnostics','device':device,'confirm':'yes'}
    assert client.post(base+'support/action',data=form).status_code==303
    assert agent.post('/v1/maintenance/channel',headers=headers,json=busy).json['command']['action']=='diagnostics'
    idle={**busy,'health':{'heartbeat_fresh':True,'hardware_idle':True,'restart_safe':True}}
    assert agent.post('/v1/maintenance/channel',headers=headers,json=idle).json['command']['action']=='restart_till'


def test_stopped_backoffice_uses_fixed_recovery_service_without_native_restart(monkeypatch):
    module=agent_module();calls=[]
    monkeypatch.setattr(module,'service',lambda unit,user=False:'inactive')
    monkeypatch.setattr(module.subprocess,'run',lambda arguments,**kwargs:calls.append(arguments))
    class Healthy:
        status=200
        def __enter__(self):return self
        def __exit__(self,*args):pass
    monkeypatch.setattr(module,'urlopen',lambda *args,**kwargs:Healthy())
    assert 'recovered' in module.perform('restart_backoffice',{})
    assert calls==[['systemctl','--user','start','salonmax-backoffice-recovery.service']]


def test_recovery_service_refuses_to_duplicate_running_system_backoffice(monkeypatch):
    module=agent_module();monkeypatch.setattr(module,'service',lambda *args:'active')
    assert not module.can_start_backoffice()
