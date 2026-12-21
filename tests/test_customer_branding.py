import base64
import io
import re
from datetime import datetime, timedelta, timezone
import pytest
from test_salon_isolation import platform,tenant,other_tenant,salons


@pytest.fixture
def branded(platform,salons):
    yield salons
    app,p=platform
    with app.app_context():
        for salon in salons:p.platform_execute('delete from customer_app_branding where tenant=?',(salon['business'],))


def form(platform,salon,**changes):
    app,p=platform
    with app.app_context():
        row=p.platform_query_one('select revision from customer_app_branding where tenant=?',(salon['business'],))
    return dict(csrf='isolation-test',revision=row['revision'] if row else '',accent='#ffb000',
        background='#101020',surface='#202036',tagline='Your local salon',welcome='Welcome back.',featured='',**changes)


def test_branding_preview_and_promotions_are_owner_only_and_business_scoped(platform,branded):
    a,b=branded; path='/salon/'+a['business']+'/app-branding'
    assert a['owner'].get(path).status_code==200
    assert a['owner'].get(path+'/preview').status_code==200
    for client in (a['customer'],b['owner'],platform[0].test_client()):
        assert client.get(path).status_code==403
        assert client.get(path+'/preview').status_code==403
        assert client.post(path,data=form(platform,a)).status_code==403
    assert a['owner'].post(path,data={**form(platform,a),'csrf':'wrong'}).status_code==400
    data=form(platform,a)
    data.update(tagline='PRIVATE_BRAND_A',welcome='<script>bad()</script>',featured='same-course',
        promo_0_enabled='yes',promo_0_title='PRIVATE_PROMOTION_A',promo_0_body='<b>Message</b>',promo_0_course='same-course')
    assert a['owner'].post(path,data=data).status_code==303
    own=a['customer'].get('/salon/'+a['business']+'/')
    other=b['customer'].get('/salon/'+b['business']+'/')
    assert b'PRIVATE_BRAND_A' in own.data and b'PRIVATE_PROMOTION_A' in own.data
    assert b'PRIVATE_BRAND_A' not in other.data and b'PRIVATE_PROMOTION_A' not in other.data
    assert b'<script>bad()' not in own.data and b'&lt;script&gt;bad()' in own.data
    assert b'&lt;b&gt;Message' in own.data
    assert b'--app-accent:#ffb000' in own.data
    assert own.headers['Cache-Control']=='no-store'
    preview=a['owner'].get(path+'/preview')
    assert b'no customer data' in preview.data and b'PRIVATE_0_123' not in preview.data


def test_invalid_colours_dates_foreign_courses_and_stale_saves_do_not_publish(platform,branded):
    app,p=platform;a,b=branded;path='/salon/'+a['business']+'/app-branding'
    initial=form(platform,a)
    assert a['owner'].post(path,data=initial).status_code==303
    assert a['owner'].post(path,data=initial).status_code==409
    for changes in ({'accent':'red;display:none'}, {'featured':'only-1'},
                    {'promo_0_enabled':'yes','promo_0_title':'Invalid','promo_0_course':'only-1'},
                    {'promo_0_enabled':'yes','promo_0_title':'Invalid','promo_0_start':'2026-02-31'},
                    {'promo_0_enabled':'yes','promo_0_title':'Invalid','promo_0_start':'2026-05-02','promo_0_end':'2026-05-01'}):
        data={**form(platform,a),**changes}
        response=a['owner'].post(path,data=data)
        assert response.status_code==200 and b'role="alert"' in response.data
        with app.test_request_context():
            import customer_branding as branding
            saved=branding.settings(a['business'])
            assert saved['accent']=='#ffb000' and saved['featured']=='' and not any(x['enabled'] for x in saved['promotions'])


def test_scheduled_cards_use_live_prices_and_retired_courses_disappear(platform,branded):
    app,p=platform;a,b=branded;path='/salon/'+a['business']+'/app-branding'
    today=datetime.now(timezone.utc).date(); yesterday=(today-timedelta(days=1)).isoformat();tomorrow=(today+timedelta(days=1)).isoformat()
    data=form(platform,a);data['featured']='same-course'
    for index,title in enumerate(('ExpiredCard','FutureCard','CurrentCard')):
        data.update({f'promo_{index}_enabled':'yes',f'promo_{index}_title':title,f'promo_{index}_course':'same-course'})
    data.update(promo_0_end=yesterday,promo_1_start=tomorrow,promo_2_start=today.isoformat(),promo_2_end=today.isoformat())
    assert a['owner'].post(path,data=data).status_code==303
    url='/salon/'+a['business']+'/'
    page=a['customer'].get(url)
    assert b'CurrentCard' in page.data and b'ExpiredCard' not in page.data and b'FutureCard' not in page.data
    assert ('/salon/'+a['business']+'/customer/top-up#course-same-course').encode() in page.data
    with app.app_context():p.platform_execute("update web_offers set amount=1234 where tenant=? and offer_id='same-course'",(a['business'],))
    assert b'12.34' in a['customer'].get(url).data
    with app.app_context():p.platform_execute("update web_offers set active=0 where tenant=? and offer_id='same-course'",(a['business'],))
    page=a['customer'].get(url)
    assert b'CurrentCard' not in page.data and b'Featured course' not in page.data


def test_brand_images_are_scoped_validated_and_removed_references_stop_serving(platform,branded):
    app,p=platform;a,b=branded;path='/salon/'+a['business']+'/app-branding'
    png=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aT9sAAAAASUVORK5CYII=')
    data={**form(platform,a),'logo':(io.BytesIO(png),'logo.png')}
    assert a['owner'].post(path,data=data,content_type='multipart/form-data').status_code==303
    with app.test_request_context():
        import customer_branding
        value=customer_branding.settings(a['business']);digest=value['logo'];asset=value['logo_url']
    image=app.test_client().get(asset)
    assert image.status_code==200 and image.mimetype=='image/png' and image.data==png
    assert app.test_client().get(asset.replace(a['business'],b['business'])).status_code==404
    bad={**form(platform,a),'cover':(io.BytesIO(b'<svg onload="bad()"/>'),'cover.svg')}
    assert b'role="alert"' in a['owner'].post(path,data=bad,content_type='multipart/form-data').data
    assert a['owner'].post(path,data={**form(platform,a),'remove_logo':'yes'}).status_code==303
    assert app.test_client().get(asset).status_code==404
    with app.app_context():
        assert p.platform_query_one('select content from shared_assets where tenant=? and digest=?',(a['business'],digest))
        from customer_branding import foreground
        assert foreground('#ffffff')=='#000000' and foreground('#000000')=='#ffffff'


def test_poster_upload_display_only_preservation_and_removal(platform,branded):
    app,p=platform;a,b=branded;path='/salon/'+a['business']+'/app-branding'
    png=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aT9sAAAAASUVORK5CYII=')
    choices=dict(promo_0_enabled='yes',promo_0_title='Salon poster',promo_0_body='Hidden caption',
        promo_0_artwork_alt='Our latest salon offer and its conditions',promo_0_artwork_only='yes',promo_0_no_link='yes')
    data={**form(platform,a),**choices,'promo_0_artwork':(io.BytesIO(png),'poster.png')}
    assert a['owner'].post(path,data=data,content_type='multipart/form-data').status_code==303
    page=a['customer'].get('/salon/'+a['business']+'/')
    article=re.search(r'<article class="promotion promotion-with-artwork artwork-only">(.*?)</article>',page.text,re.S).group(1)
    assert '<img ' in article and '<a ' not in article and 'Hidden caption' not in article
    assert 'Our latest salon offer and its conditions' in article
    with app.test_request_context():
        from customer_branding import settings
        digest=settings(a['business'])['promotions'][0]['artwork']
    asset='/salon/'+a['business']+'/app-images/'+digest
    assert app.test_client().get(asset).data==png
    assert app.test_client().get(asset).headers['Cache-Control']=='no-store'
    assert app.test_client().get(asset.replace(a['business'],b['business'])).status_code==404
    assert a['owner'].post(path,data={**form(platform,a),**choices}).status_code==303
    assert app.test_client().get(asset).data==png
    assert a['owner'].post(path,data={**form(platform,a),**choices,'promo_0_remove_artwork':'yes','promo_0_artwork_only':''}).status_code==303
    assert app.test_client().get(asset).status_code==404


def test_scheduled_poster_is_owner_preview_only_until_published(platform,branded):
    app,p=platform;a,b=branded;path='/salon/'+a['business']+'/app-branding'
    png=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aT9sAAAAASUVORK5CYII=')
    tomorrow=(datetime.now(timezone.utc).date()+timedelta(days=1)).isoformat()
    choices=dict(promo_0_enabled='yes',promo_0_title='Future poster',promo_0_start=tomorrow)
    assert a['owner'].post(path,data={**form(platform,a),**choices,'promo_0_artwork':(io.BytesIO(png),'poster.png')},content_type='multipart/form-data').status_code==303
    with app.test_request_context():
        from customer_branding import settings
        digest=settings(a['business'])['promotions'][0]['artwork']
    asset='/salon/'+a['business']+'/app-images/'+digest
    assert app.test_client().get(asset).status_code==404
    assert a['customer'].get(asset).status_code==404
    assert b['owner'].get(asset).status_code==404
    assert a['owner'].get(asset).status_code==200
    assert 'Future poster' not in a['customer'].get('/salon/'+a['business']+'/').text
    assert a['owner'].post(path,data={**form(platform,a),**choices,'promo_0_start':'','promo_0_course':'same-course'}).status_code==303
    page=a['customer'].get('/salon/'+a['business']+'/')
    article=re.search(r'<article class="promotion promotion-with-artwork">(.*?)</article>',page.text,re.S).group(1)
    assert '<a href="/salon/'+a['business']+'/customer/top-up#course-same-course"' in article
    assert '<img ' in article and 'Future poster' in article


def test_bad_and_oversized_artwork_are_rejected_atomically(platform,branded):
    app,p=platform;a,b=branded;path='/salon/'+a['business']+'/app-branding'
    choices=dict(promo_0_enabled='yes',promo_0_title='Must not publish')
    for content,name in ((b'<svg onload="bad()"/>','poster.svg'),(b'\x89PNG\r\n\x1a\n'+b'x'*(2*1024*1024),'huge.png')):
        response=a['owner'].post(path,data={**form(platform,a),**choices,'promo_0_artwork':(io.BytesIO(content),name)},content_type='multipart/form-data')
        assert response.status_code==200 and b'role="alert"' in response.data
        with app.app_context():assert not p.platform_query_one('select 1 from customer_app_branding where tenant=?',(a['business'],))
    response=a['owner'].post(path,data={**form(platform,a),**choices,'promo_0_artwork_only':'yes'})
    assert b'Upload artwork before choosing' in response.data
