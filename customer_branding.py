"""Business-scoped customer appearance and in-app promotions, never customer data."""
import base64
import json
import re
import secrets
from datetime import datetime, timezone, date
from flask import Blueprint, abort, make_response, render_template, request, redirect, url_for, Response, session
import provider as p
import salon_web as web
import replication

bp = Blueprint('branding', __name__)
DEFAULTS = dict(accent='#6ee7f7', background='#0c1523', surface='#142339', tagline='', welcome='',
                logo='', cover='', featured='', promotions=[])


def init_schema():
    p.platform_execute('''create table if not exists customer_app_branding (
        tenant text primary key, payload text not null, revision text not null)''')


def foreground(colour):
    rgb=[int(colour[i:i+2],16)/255 for i in (1,3,5)]
    linear=[v/12.92 if v<=0.04045 else ((v+0.055)/1.055)**2.4 for v in rgb]
    luminance=sum(v*w for v,w in zip(linear,(0.2126,0.7152,0.0722)))
    return '#000000' if (luminance+0.05)/0.05 >= 1.05/(luminance+0.05) else '#ffffff'


def settings(tenant):
    row=p.platform_query_one('select * from customer_app_branding where tenant=?',(tenant,))
    shared=p.platform_query_one("select payload from shared_records where tenant=? and kind='business_settings' and record_key='salon'",(tenant,))
    source=json.loads(shared['payload']) if shared else {}
    value=dict(DEFAULTS,promotions=[])
    for field,shared_field in [('accent','till_button_color'),('background','till_background_color'),('surface','till_primary_color')]:
        if re.fullmatch('#[a-fA-F0-9]{6}',str(source.get(shared_field,''))):value[field]=source[shared_field]
    if row:value.update(json.loads(row['payload']))
    value['revision']=row['revision'] if row else ''
    value['text']=foreground(value['surface']);value['button_text']=foreground(value['accent'])
    value['background_text']=foreground(value['background'])
    value['logo_url']=(url_for('branding.image',tenant=tenant,digest=value['logo']) if value['logo'] else
                       url_for('replication.public_image',tenant=tenant,digest=source['logo_asset']) if source.get('logo_asset') else '')
    value['cover_url']=url_for('branding.image',tenant=tenant,digest=value['cover']) if value['cover'] else ''
    return value


def customer_context(tenant):
    from checkout import offers
    value=settings(tenant)
    catalogue={row['offer_id']:dict(row) for row in offers(tenant)}
    today=datetime.now(timezone.utc).date().isoformat()
    value['featured_offer']=catalogue.get(value['featured'])
    active=[]
    for promotion in value['promotions']:
        if not promotion['enabled'] or (promotion['start'] and today<promotion['start']) or (promotion['end'] and today>promotion['end']):continue
        course=catalogue.get(promotion['course']) if promotion['course'] else None
        if promotion['course'] and not course:continue
        active.append(dict(promotion,artwork_url=url_for('branding.image',tenant=tenant,digest=promotion['artwork']) if promotion.get('artwork') else '',offer=course,url=url_for('salon.dashboard',tenant=tenant,section='top-up',
            _anchor='course-'+course['offer_id'] if course else 'courses')))
    value['active_promotions']=active
    return value


def short(form,key,limit):
    value=form.get(key,'').strip()
    if len(value)>limit:raise ValueError('Keep '+key.replace('_',' ')+' under '+str(limit)+' characters.')
    return value


def save(tenant):
    web.verify_csrf()
    db=p.get_platform_db()
    if p.postgres():db.raw.execute('select pg_advisory_xact_lock(hashtextextended(%s,0))',(tenant,))
    row=db.execute('select revision from customer_app_branding where tenant=?',(tenant,)).fetchone()
    if request.form.get('revision','')!=(row['revision'] if row else ''):
        abort(409,'Branding changed in another window. Reload before saving.')
    value={k:v for k,v in settings(tenant).items() if k in DEFAULTS}
    for key in ('accent','background','surface'):
        colour=request.form.get(key,'')
        if not re.fullmatch('#[a-fA-F0-9]{6}',colour):raise ValueError('Choose a valid '+key+' colour.')
        value[key]=colour.lower()
    value.update(tagline=short(request.form,'tagline',100),welcome=short(request.form,'welcome',350))
    for key in ('logo','cover'):
        if request.form.get('remove_'+key)=='yes':value[key]=''
        upload=request.files.get(key)
        if upload and upload.filename:value[key]=replication.store_asset(db,tenant,upload.read(2*1024*1024+1))
    from checkout import offers
    catalogue={row['offer_id'] for row in offers(tenant)}
    value['featured']=request.form.get('featured','')
    if value['featured'] and value['featured'] not in catalogue:raise ValueError('Choose an active course from this salon.')
    previous=value['promotions']
    value['promotions']=[]
    for index in range(3):
        prefix='promo_'+str(index)+'_'
        promo={key:short(request.form,prefix+key,limit) for key,limit in [('title',80),('body',300),('button',40),('course',200),('start',10),('end',10)]}
        promo['enabled']=request.form.get(prefix+'enabled')=='yes'
        promo['artwork']=previous[index].get('artwork','') if index<len(previous) else ''
        if request.form.get(prefix+'remove_artwork')=='yes':promo['artwork']=''
        upload=request.files.get(prefix+'artwork')
        if upload and upload.filename:promo['artwork']=replication.store_asset(db,tenant,upload.read(2*1024*1024+1))
        promo['artwork_alt']=short(request.form,prefix+'artwork_alt',500)
        promo['artwork_only']=request.form.get(prefix+'artwork_only')=='yes'
        promo['no_link']=request.form.get(prefix+'no_link')=='yes'
        if promo['artwork_only'] and not promo['artwork']:raise ValueError('Upload artwork before choosing artwork-only display.')
        for field in ('start','end'):
            if promo[field]:
                try:date.fromisoformat(promo[field])
                except ValueError:raise ValueError('Choose valid promotion dates.')
        if promo['start'] and promo['end'] and promo['end']<promo['start']:raise ValueError('Promotion end must follow its start.')
        if promo['course'] and promo['course'] not in catalogue:raise ValueError('Promotions can only link to this salon’s active courses.')
        if promo['enabled'] and not promo['title']:raise ValueError('Give each enabled promotion a title.')
        value['promotions'].append(promo)
    db.execute('insert into customer_app_branding values(?,?,?) on conflict(tenant) do update set payload=excluded.payload,revision=excluded.revision',
               (tenant,json.dumps(value),secrets.token_hex(16)))
    db.commit()


@bp.route('/salon/<tenant>/app-branding',methods=['GET','POST'])
def manage(tenant):
    salon=web.tenant_record(tenant);web.member(tenant,{'owner'})
    # Five bounded 2 MB images plus multipart headers; other routes retain 10 MB.
    if request.method=='POST':request.max_content_length=12*1024*1024
    import backoffice
    address=backoffice.office_url(tenant)
    if not address:abort(404)
    error=None
    if request.method=='POST':
        try:save(tenant)
        except ValueError as failure:
            p.get_platform_db().rollback();error=str(failure)
        else:return redirect(url_for('branding.manage',tenant=tenant,saved='1'),code=303)
    from checkout import offers
    value=settings(tenant)
    # Preserve draft text/choices on validation errors; images must be reselected.
    if error:
        for key in ('tagline','welcome','accent','background','surface','featured'):
            candidate=request.form.get(key,value[key])
            if key not in ('accent','background','surface') or re.fullmatch('#[a-fA-F0-9]{6}',candidate):value[key]=candidate
        old=value['promotions']
        value['promotions']=[dict({key:request.form.get('promo_'+str(i)+'_'+key,'') for key in ('title','body','button','course','start','end','artwork_alt')},
            artwork=old[i].get('artwork','') if i<len(old) else '',
            artwork_only=request.form.get('promo_'+str(i)+'_artwork_only')=='yes',no_link=request.form.get('promo_'+str(i)+'_no_link')=='yes',
            enabled=request.form.get('promo_'+str(i)+'_enabled')=='yes') for i in range(3)]
    value['promotions']+= [dict(title='',body='',button='',course='',start='',end='',enabled=False) for _ in range(3-len(value['promotions']))]
    response=make_response(render_template('app_branding.html',salon=salon,branding=value,offers=offers(tenant),error=error,
        csrf=session.setdefault('salon_csrf',secrets.token_urlsafe(32)),sections=backoffice.SECTIONS,slug=address.lstrip('/')))
    response.headers['Cache-Control']='no-store, private'
    return response


@bp.get('/salon/<tenant>/app-branding/preview')
def preview(tenant):
    salon=web.tenant_record(tenant);web.member(tenant,{'owner'})
    response=make_response(render_template('app_branding_preview.html',salon=salon,branding=customer_context(tenant)))
    response.headers['Cache-Control']='no-store, private'
    response.headers['X-Frame-Options']='SAMEORIGIN'
    return response


@bp.get('/salon/<tenant>/app-images/<digest>')
def image(tenant,digest):
    web.tenant_record(tenant)
    if not re.fullmatch('[a-f0-9]{64}',digest):abort(404)
    value=settings(tenant)
    poster=digest in {promo.get('artwork') for promo in value['promotions']}
    if digest not in {value['logo'],value['cover']}:
        if not poster:abort(404)
        active={promo.get('artwork') for promo in customer_context(tenant)['active_promotions']}
        if digest not in active:
            from werkzeug.exceptions import Forbidden
            try:web.member(tenant,{'owner'})
            except Forbidden:abort(404)
    row=p.platform_query_one('select * from shared_assets where tenant=? and digest=?',(tenant,digest))
    if not row:abort(404)
    response=Response(base64.b64decode(row['content']),mimetype=row['content_type'])
    response.headers.update({'Cache-Control':'no-store' if poster else 'public, max-age=3600','X-Content-Type-Options':'nosniff'})
    return response
