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
