import io,re,uuid
import pytest
from PIL import Image
from test_salon_isolation import platform,tenant,other_tenant,salons
from test_cloud_office import office,fields

def photo(color='blue'):
    out=io.BytesIO();Image.new('RGB',(800,600),color).save(out,format='JPEG');return out.getvalue()

def administrator(app):
    client=app.test_client()
    with client.session_transaction() as s:s['platform_admin_authenticated']=True
    return client

def token(page):return re.search('name="csrf" value="([^"]+)"',page.text).group(1)

def test_private_consent_moderation_and_withdrawal_isolate_salons(platform,salons):
    import room_library
    app,p=platform;a,b=salons
    with app.app_context():
        db=p.get_platform_db()
        identifier=room_library.upload(db,a['business'],photo(),'megaSun / KBL','K7');db.commit()
        assert room_library.upload(db,a['business'],photo(),'megaSun / KBL','K7')==identifier
        assert not any(r['id']=='library:'+identifier for r in room_library.entries(db,b['business']))
        with pytest.raises(ValueError):room_library.upload(db,a['business'],photo('red'),'megaSun / KBL','K7',True,False)
    private='/salon/'+a['business']+'/room-library/'+identifier+'/image'
    assert a['owner'].get(private).status_code==200
    assert b['owner'].get(private).status_code==403
    assert a['customer'].get(private).status_code==403
    assert app.test_client().get('/v1/room-images/'+identifier,headers=b['headers']).status_code==404
    manage='/salon/'+a['business']+'/room-library'
    page=a['owner'].get(manage)
    assert a['owner'].post(manage,data={'csrf':token(page),'image_id':identifier,'action':'submit','rights':'1'}).status_code==303
    with app.app_context():
        assert not any(r['id']=='library:'+identifier for r in room_library.entries(p.get_platform_db(),b['business']))
    admin=administrator(app);path='/platform/room-image-library';page=admin.get(path)
    assert admin.post(path,data={'csrf':'wrong','image_id':identifier,'action':'approve'}).status_code==400
    assert b['owner'].post(path,data={'csrf':token(page),'image_id':identifier,'action':'approve'}).status_code in (302,403)
    assert admin.post(path,data={'csrf':token(page),'image_id':identifier,'action':'approve'}).status_code==303
    response=app.test_client().get('/v1/room-images',headers=b['headers']);assert response.status_code==200
    entry=next(r for r in response.json['entries'] if r['id']=='library:'+identifier)
    assert entry['scope']=='Shared library' and 'tenant' not in entry
    assert app.test_client().get('/v1/room-images/'+identifier,headers=b['headers']).status_code==200
    page=a['owner'].get(manage)
    assert a['owner'].post(manage,data={'csrf':token(page),'image_id':identifier,'action':'withdraw'}).status_code==303
    assert app.test_client().get('/v1/room-images/'+identifier,headers=b['headers']).status_code==404
    assert app.test_client().get('/v1/room-images/'+identifier,headers=a['headers']).status_code==200
    assert a['customer'].get('/v1/room-images').status_code==403

def test_contributed_upload_needs_explicit_rights_and_does_not_auto_publish(platform,salons):
    import base64
    app,p=platform;a,b=salons
    body=dict(content=base64.b64encode(photo()).decode(),manufacturer='megaSun / KBL',model='K7',share=True,rights=False,state='approved')
    assert app.test_client().post('/v1/room-images',json=body,headers=a['headers']).status_code==400
    body['rights']=True
    response=app.test_client().post('/v1/room-images',json=body,headers=a['headers']);assert response.status_code==200
    identifier=response.json['image_id']
    with app.app_context():
        row=p.platform_query_one('select * from room_image_library where image_id=?',(identifier,))
        assert row['state']=='pending' and row['rights_confirmed']==1
    assert app.test_client().get('/v1/room-images/'+identifier,headers=b['headers']).status_code==404
    assert app.test_client().get('/v1/room-images/../../private',headers=a['headers']).status_code==404

def test_builtin_pictures_are_tagged_and_room_picker_has_consent(platform,tenant,office):
    import bed_images
    entries=bed_images.builtin_entries()
    assert {r['model'] for r in entries}>={'K7','K9S','7900 Alpha Deluxe','smartSun'}
    assert all(len(bed_images.library_image(r['id']))<2*1024*1024 for r in entries)
    client,base,_=office
    page=client.get(base+'sunbed-settings')
    assert page.status_code==200 and 'room-library-data' in page.text and '7900 Alpha Deluxe' in page.text


def test_ergoline_model_selection_and_manufacturer_validation(platform,tenant,office):
    import bed_images,room_library,replication,json
    app,p=platform;client,base,_=office;business=tenant[0]
    entries=[r for r in bed_images.builtin_entries() if r['manufacturer']=='Ergoline']
    assert len(entries)==20
    choice=next(r['id'] for r in entries if r['model']=='Essence 440')
    assert not any(r['manufacturer']=='megaSun / KBL' and r['id']==choice for r in bed_images.builtin_entries())
    with app.app_context():
        db=p.get_platform_db()
        with pytest.raises(ValueError):room_library.content(db,business,choice,'megaSun / KBL','Essence 440')
        with pytest.raises(ValueError):room_library.content(db,business,choice,'Ergoline','Essence 48')
        assert room_library.content(db,business,choice,'Ergoline','Essence 440')==bed_images.library_image(choice)
        edits=[{'kind':'sites','key':'ERGOTEST','before':None,'after':dict(name='Ergoline test',code='ERGOTEST',is_active=1)},
            {'kind':'sunbeds','key':json.dumps(['ERGOTEST',1]),'before':None,'after':dict(site_code='ERGOTEST',room_number=1,room_name='Room 1',bed_name='Bed 1',display_name='Test bed',manufacturer='',model='',bed_type='lay_down',is_active=1)}]
        replication.exchange(db,business,'fixture',{'operation_id':uuid.uuid4().hex,'edits':edits});db.commit()
    page=client.get(base+'sunbed-settings')
    path=re.search('action="([^\"]+/sunbed-settings/[0-9]+/update)"',page.text).group(1)
    assert client.post(path,data={**fields(page),'manufacturer':'Ergoline','model':'Essence 440','custom_name':'Test bed','room_image_choice':choice}).status_code==303
    with app.app_context():
        row=p.platform_query_one("select payload from shared_records where tenant=? and kind='sunbeds'",(business,))
        saved=json.loads(row['payload'])
        assert saved['manufacturer']=='Ergoline' and saved['model']=='Essence 440' and len(saved['bed_image_asset'])==64
        assert p.platform_query_one('select count(*) as n from cloud_customer_minute_ledger where business_account_public_id=?',(business,))['n']==0


def test_palette_room_images_preserve_transparency():
    import bed_images
    image=Image.new('P',(32,32));image.putpalette([255,0,0,0,255,0]+[0]*762);image.info['transparency']=bytes([0,255])
    raw=io.BytesIO();image.save(raw,format='PNG')
    converted=Image.open(io.BytesIO(bed_images.prepare(raw.getvalue())))
    assert converted.mode=='RGBA' and converted.getpixel((0,0))[3]==0
