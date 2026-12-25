import json,re,uuid
import pytest
from test_provider_recovery import platform,tenant,sale


@pytest.fixture
def office(platform,tenant):
    import backoffice,replication,salon_web as web
    app,p=platform;business,_,device,headers=tenant;account=uuid.uuid4().hex
    with app.app_context():
        p.platform_execute("insert into web_accounts(account_id,tenant,login,role) values (?,?,'independent-owner','owner')",(account,business))
        slug=backoffice.setup(business,'Independent test')
        db=p.get_platform_db();settings=dict(p.business_settings_row())
        payload={k:settings[k] for k in replication.shared.FIELDS['business_settings'] if k in settings}
        payload.update(logo_asset='',till_primary_color='#155e75',till_button_color='#1976d2',till_background_color='#111111',till_text_color='#ffffff',till_theme_preset='test')
        records=[('business_settings','salon',payload),('staff_users','test-owner',{'name':'Owner','pin_code':'1234','role':'owner','is_active':1}),
            ('package_products','PKG30',{'name':'30 minutes','code':'PKG30','minutes_included':30,'price':30.0,'validity_days':365,'is_active':1}),
            ('product_groups','Creams',{'name':'Creams','sort_order':0,'is_active':1}),
            ('retail_products','TESTSKU',{'name':'Lotion','sku':'TESTSKU','size_label':'10','unit_label':'ml','price':5.0,'stock_quantity':10,'commission_rate':0.0,'is_active':1,'group_name':'Creams'})]
        replication.exchange(db,business,'fixture',{'operation_id':uuid.uuid4().hex,'edits':[{'kind':k,'key':key,'before':None,'after':value} for k,key,value in records]});db.commit()
    client=app.test_client()
    with client.session_transaction() as state:state['salon_team_sessions']={business:[account,'']}
    return client,'/'+slug+'/cloud/',account


def fields(response):
    text=response.get_data(as_text=True)
    return {key:re.search('name="'+key+'" value="([^"]+)"',text).group(1) for key in ('_office_csrf','operation_id','office_version')}


@pytest.mark.parametrize('path',['','business-settings','customers','staff','pricing','packages','store','transactions','till-sessions','reports','sunbed-settings','course-orders','awaiting-payments','support'])
def test_every_cloud_screen_works_without_a_live_pi(platform,tenant,office,path):
    client,base,_=office
    response=client.get(base+path)
    assert response.status_code==200,response.get_data(as_text=True)
    assert b'Cloud back office' in response.data
    assert b'Offline' in response.data
    assert b'Opening your salon' not in response.data


def test_customer_creation_edit_and_minutes_work_offline_once(platform,tenant,office):
    app,p=platform;client,base,_=office;business=tenant[0]
    response=client.post(base+'customers/create',data={**fields(client.get(base+'customers')),'first_name':'Cloud','last_name':'Customer','email':'cloud@example.test'})
    assert response.status_code==303
    customer_url=response.location.split('?')[0];page=client.get(customer_url);assert page.status_code==200
    data={**fields(page),'minutes':'30'}
    adjustment=client.post(customer_url+'/topup-minutes',data=data)
    assert adjustment.status_code==303
    assert client.post(customer_url+'/topup-minutes',data=data).status_code==303
    with app.app_context():
        customer=p.platform_query_one('select * from cloud_customers where business_account_public_id=?',(business,))
        assert customer['customer_number']==customer['account_number']=='1001'
        assert p.platform_query_one('select minutes_available from cloud_customer_minute_summary where customer_public_id=?',(customer['customer_public_id'],))['minutes_available']==30
    detail=client.get(customer_url)
    assert client.post(customer_url+'/details',data={**fields(detail),'first_name':'Changed','last_name':'Name','email':'corrected@example.test','birthday':'1990-02-03'}).status_code==303
    with app.app_context():
        corrected=p.platform_query_one('select first_name,email,birthday from cloud_customers where business_account_public_id=?',(business,))
        assert dict(corrected)==dict(first_name='Changed',email='corrected@example.test',birthday='1990-02-03')


def test_owner_only_maintenance_csrf_and_offline_restart_denial(platform,tenant,office):
    app,p=platform;client,base,account=office;business,_,device,headers=tenant
    form={**fields(client.get(base+'support')),'action':'restart_till','device':device,'confirm':'yes'}
    assert client.post(base+'support/action',data=form).status_code==409
    assert client.post(base+'support/action',data={**form,'_office_csrf':'wrong'}).status_code==400
    anonymous=app.test_client();assert anonymous.post(base+'support/action',data=form).status_code==403
    with app.app_context():p.platform_execute("update web_accounts set role='staff' where account_id=?",(account,))
    assert client.post(base+'support/action',data=form).status_code==403


def test_shared_stock_edit_is_offline_and_rejects_stale_overwrite(platform,tenant,office):
    app,p=platform;client,base,_=office;business=tenant[0]
    page=client.get(base+'store');data=fields(page)
    path=re.search('action="([^"]+/products/[0-9]+/adjust-stock)"',page.text).group(1)
    result=client.post(path,data={**data,'change_quantity':'-4','reason':'Stock count'})
    assert result.status_code==303
    with app.app_context():
        assert json.loads(p.platform_query_one("select payload from shared_records where tenant=? and kind='retail_products' and record_key='TESTSKU'",(business,))['payload'])['stock_quantity']==6
    assert client.post(path,data={**data,'operation_id':uuid.uuid4().hex,'change_quantity':'-4'}).status_code==409


def test_offline_business_settings_staff_roles_and_course_catalogue(platform,tenant,office):
    app,p=platform;client,base,_=office;business=tenant[0]
    assert client.post(base+'business-settings/update',data={**fields(client.get(base+'business-settings')),'business_name':'Cloud salon'}).status_code==303
    assert client.post(base+'staff/create',data={**fields(client.get(base+'staff')),'action':'save','name':'New Manager','pin_code':'5678','role':'manager'}).status_code==303
    packages=client.get(base+'packages');target=re.search('action="([^"]+/packages/[0-9]+/update)"',packages.text).group(1)
    assert client.post(target,data={**fields(packages),'name':'Revised course','price':'24.50','minutes_included':'35','validity_days':'180','is_active':'1'}).status_code==303
    with app.app_context():
        assert p.platform_query_one('select business_name from cloud_business_accounts where business_account_public_id=?',(business,))['business_name']=='Cloud salon'
        roster=[json.loads(r['payload']) for r in p.platform_query_all("select payload from shared_records where tenant=? and kind='staff_users'",(business,))]
        assert any(r['name']=='New Manager' and r['role']=='manager' for r in roster)
        course=p.platform_query_one("select * from web_offers where tenant=? and offer_id='till:PKG30'",(business,))
        assert (course['title'],course['minutes'],course['amount'])==('Revised course',35,2450)


def test_offline_payment_confirmation_uses_single_existing_credit_authority(platform,tenant,office):
    app,p=platform;client,base,_=office;business=tenant[0]
    assert client.post(base+'customers/create',data={**fields(client.get(base+'customers')),'first_name':'Course','last_name':'Buyer'}).status_code==303
    order=uuid.uuid4().hex
    with app.app_context():
        cid=p.platform_query_one('select customer_public_id from cloud_customers where business_account_public_id=?',(business,))['customer_public_id']
        p.platform_execute("insert into web_orders(order_id,tenant,customer_id,stripe_account,offer_id,minutes,amount) values(?,?,?,'','till:PKG30',30,3000)",(order,business,cid))
    form={**fields(client.get(base+'awaiting-payments')),'received':'yes','payment_method':'cash','pin_code':'1234'}
    target=base+'course-orders/'+order+'/confirm'
    from concurrent.futures import ThreadPoolExecutor
    with client.session_transaction() as state:credentials=dict(state)
    def confirm():
        browser=app.test_client()
        with browser.session_transaction() as state:state.update(credentials)
        return browser.post(target,data=form).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:assert list(pool.map(lambda _:confirm(),range(2)))==[303,303]
    assert client.post(target,data=form).status_code==303
    with app.app_context():
        assert p.platform_query_one('select minutes_available from cloud_customer_minute_summary where customer_public_id=?',(cid,))['minutes_available']==30
        assert p.platform_query_one("select count(*) as n from cloud_customer_minute_ledger where customer_public_id=? and entry_type='web_purchase'",(cid,))['n']==1
