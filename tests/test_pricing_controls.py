import importlib,json
from datetime import datetime,timezone
import pytest
from test_replication import till
from test_customer_linking import platform,tenant
from test_cloud_office import office,fields
policy=importlib.import_module('pi.till-source.native_till_app.pricing')

@pytest.mark.parametrize('clock,price',[('09:59',0.7),('10:00',0.4),('10:59',0.4),('11:00',0.7),('20:00',0.4),('21:00',0.7)])
def test_happy_hour_boundaries(clock,price):
    settings=dict(policy.DEFAULTS,happy_hour_enabled=1,happy_hour_price_per_minute=0.4)
    assert policy.current_price(settings,0.7,datetime.fromisoformat('2026-12-26T'+clock+':00+00:00'))==price

def test_disabled_overnight_and_bst():
    settings=dict(policy.DEFAULTS,happy_hour_price_per_minute=0.3)
    assert policy.current_price(settings,0.7,datetime(2026,7,1,9,30,tzinfo=timezone.utc))==0.7
    settings['happy_hour_enabled']=1
    assert policy.current_price(settings,0.7,datetime(2026,7,1,9,30,tzinfo=timezone.utc))==0.3
    settings.update(happy_hour_1_start='23:00',happy_hour_1_end='01:00',happy_hour_2_start='00:00',happy_hour_2_end='00:00')
    assert policy.current_price(settings,0.7,datetime(2026,12,26,0,30))==0.3
    assert policy.current_price(settings,0.7,datetime(2026,12,26,1,0))==0.7

@pytest.mark.parametrize('field,value',[('happy_hour_enabled','2'),('happy_hour_1_start','25:00'),('happy_hour_2_end','bad'),('peak_price_per_minute','nan'),('happy_hour_price_per_minute','-1')])
def test_invalid_prices_and_schedule(field,value):
    form={k:str(v) for k,v in policy.DEFAULTS.items()};form[field]=value
    with pytest.raises(ValueError):policy.form_values(form)

def test_till_preserves_standard_rules_and_applies_enabled_schedule(till):
    with till.connection() as db:
        db.execute('create table business_settings(id integer primary key,peak_price_per_minute real,happy_hour_enabled integer,happy_hour_price_per_minute real,happy_hour_1_start text,happy_hour_1_end text,happy_hour_2_start text,happy_hour_2_end text)')
        db.execute("insert into business_settings values(1,0.65,0,0.4,'10:00','11:00','20:00','21:00')")
        db.execute('insert into pricing_rules(site_id,device_id,price_per_minute,is_active) values(1,null,0.55,1)')
        db.execute('insert into pricing_rules(site_id,device_id,price_per_minute,is_active) values(1,2,0.75,1)')
    now=datetime(2026,12,26,10,30)
    assert till.price_per_minute_for(1,1,now)==0.55
    assert till.price_per_minute_for(1,2,now)==0.75
    till.execute('update business_settings set happy_hour_enabled=1')
    assert till.price_per_minute_for(1,2,now)==0.4
    assert till.price_per_minute_for(1,2,datetime(2026,12,26,11))==0.75
    assert till.get_customer(1)['package_minutes']==20

def test_cloud_pricing_is_only_editor_and_business_save_preserves_it(platform,tenant,office):
    app,p=platform;client,base,_=office
    page=client.get(base+'pricing')
    assert page.status_code==200 and 'happy_hour_2_end' in page.text
    form={k:str(v) for k,v in policy.DEFAULTS.items()};form.update(happy_hour_enabled='1',happy_hour_price_per_minute='0.42')
    response=client.post(base+'pricing/update',data={**fields(page),**form,'pricing_section':'schedule'})
    assert response.status_code==303,response.text
    business=client.get(base+'business-settings')
    assert 'name="happy_hour_price_per_minute"' not in business.text and 'Peak Price:' not in business.text
    assert client.post(base+'business-settings/update',data={**fields(business),'business_name':'Renamed'}).status_code==303
    with app.app_context():
        data=json.loads(p.platform_query_one("select payload from shared_records where tenant=? and kind='business_settings'",(tenant[0],))['payload'])
        assert data['happy_hour_enabled']==1 and data['happy_hour_price_per_minute']==0.42
    page=client.get(base+'pricing');bad={**form,'happy_hour_1_start':'99:00'}
    assert client.post(base+'pricing/update',data={**fields(page),**bad,'pricing_section':'schedule'}).status_code==409
