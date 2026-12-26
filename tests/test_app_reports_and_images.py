import io,os,uuid,json
from datetime import datetime,timezone
import pytest
from PIL import Image
from test_customer_cards import platform,tenant,other_tenant,salons,card
from test_cloud_office import office,fields

def test_large_photo_resized_and_metadata_removed():
    import bed_images
    photo=Image.frombytes('RGB',(1800,1800),os.urandom(1800*1800*3))
    raw=io.BytesIO();photo.save(raw,format='PNG');assert raw.tell()>2*1024*1024
    result=bed_images.prepare(raw.getvalue())
    assert len(result)<2*1024*1024
    with Image.open(io.BytesIO(result)) as im:assert max(im.size)<=1600 and not im.getexif()
    with pytest.raises(ValueError):bed_images.prepare(b'not an image')
    with pytest.raises(ValueError):bed_images.library_image('../../private')
    assert bed_images.library_image('megasun-k7')

def test_cloud_catalogue_restored(platform,tenant,office):
    client,base,_=office
    page=client.get(base+'sunbed-settings')
    assert page.status_code==200 and 'megaSun / KBL' in page.text and 'K9S' in page.text

def test_app_reports_tenant_scoped_live_sales_and_qr_idempotency(platform,salons):
    import customer_cards,app_reports
    app,p=platform;a,b=salons;now=datetime.now(timezone.utc).isoformat()
    a['customer'].get('/salon/'+a['business']+'/')
    qr=customer_cards.payload(a['business'],card(platform,a)['code'])
    scan=uuid.uuid4().hex
    for _ in range(2):
        assert app.test_client().post('/v1/customers/account-card/resolve',json={'qr':qr,'scan_id':scan},headers=a['headers']).status_code==200
    assert app.test_client().post('/v1/customers/account-card/resolve',json={'qr':qr},headers=b['headers']).status_code==403
    with app.app_context():
        for salon,live,amount in [(a,1,3000),(a,0,9900),(b,1,8800)]:
            order=uuid.uuid4().hex
            p.platform_execute('insert into web_orders values(?,?,?,?,?,?,?,?)',(order,salon['business'],salon['ids'][0],'acct_test','same-course',30,amount,now))
            p.platform_execute("insert into web_payment_sessions(order_id,tenant,customer_id,attempt_key,title,state,live,updated_at) values(?,?,?,?,?,'paid',?,?)",(order,salon['business'],salon['ids'][0],order,'Course',live,now))
        stats=app_reports.snapshot(p.get_platform_db(),a['business'],{})
        assert stats['linked']==2 and stats['paid_count']==1 and stats['paid_amount']==30 and stats['paid_minutes']==30
        assert stats['scans']==1 and stats['unique_scanners']==1
        assert app_reports.snapshot(p.get_platform_db(),b['business'],{})['scans']==0
    page=a['owner'].get('/'+a['slug']+'/cloud/reports')
    assert page.status_code==200 and 'Customer app and QR usage' in page.text
    assert a['customer'].get('/'+a['slug']+'/cloud/reports').status_code==303
    assert a['customer'].get('/v1/reports/app').status_code==403
    assert app.test_client().get('/v1/reports/app',headers=a['headers']).json['data']['scans']==1


def test_cloud_room_library_and_large_upload_save_without_customer_changes(platform,tenant,office):
    import replication,re
    app,p=platform;client,base,_=office;business=tenant[0]
    with app.app_context():
        db=p.get_platform_db()
        edits=[{'kind':'sites','key':'TESTROOM','before':None,'after':dict(name='Test room site',code='TESTROOM',is_active=1)},
            {'kind':'sunbeds','key':json.dumps(['TESTROOM',1]),'before':None,'after':dict(site_code='TESTROOM',room_number=1,room_name='Room 1',bed_name='Bed 1',display_name='Test bed',manufacturer='',model='',bed_type='lay_down',is_active=1)}]
        replication.exchange(db,business,'fixture',{'operation_id':uuid.uuid4().hex,'edits':edits});db.commit()
    page=client.get(base+'sunbed-settings')
    path=re.search('action="([^"]+/sunbed-settings/[0-9]+/update)"',page.text).group(1)
    data={**fields(page),'manufacturer':'megaSun / KBL','model':'K7','custom_name':'Test bed','room_image_choice':'megasun-k7'}
    assert client.post(path,data=data).status_code==303
    with app.app_context():
        saved=json.loads(p.platform_query_one("select payload from shared_records where tenant=? and kind='sunbeds'",(business,))['payload'])
        assert saved['manufacturer']=='megaSun / KBL' and saved['model']=='K7' and len(saved['bed_image_asset'])==64
    raw=io.BytesIO();Image.frombytes('RGB',(1800,1800),os.urandom(1800*1800*3)).save(raw,format='PNG');raw.seek(0)
    page=client.get(base+'sunbed-settings')
    response=client.post(path,data={**fields(page),'manufacturer':'megaSun / KBL','model':'K7','room_image_choice':'keep','customer_display_image_file':(raw,'large.png')},content_type='multipart/form-data')
    assert response.status_code==303,response.text
    with app.app_context():
        row=p.platform_query_one("select payload from shared_records where tenant=? and kind='sunbeds'",(business,))
        digest=json.loads(row['payload'])['bed_image_asset']
        asset=p.platform_query_one('select content from shared_assets where tenant=? and digest=?',(business,digest))
        import base64
        assert len(base64.b64decode(asset['content']))<2*1024*1024
        assert p.platform_query_one('select count(*) as n from cloud_customer_minute_ledger where business_account_public_id=?',(business,))['n']==0
