"""Private salon uploads and a permissioned, moderated community room catalogue."""
import base64,hashlib,hmac,io,re,secrets
from flask import Blueprint,abort,g,jsonify,request,session,url_for,Response,render_template,redirect
import provider as p
import salon_web as web
import bed_images
bp=Blueprint('room_library',__name__)

def init_schema():
    db=p.get_platform_db()
    db.execute("""create table if not exists room_image_library(
        image_id text primary key,tenant text not null,manufacturer text not null,model text not null,
        title text not null,digest text not null,content text not null,thumbnail text not null,
        state text not null,rights_confirmed integer not null,created_at text not null,
        reviewed_at text,reviewer text,unique(tenant,digest,manufacturer,model))""")
    db.commit()

def upload(db,tenant,data,manufacturer,model,share=False,rights=False):
    manufacturer=str(manufacturer or '').strip();model=str(model or '').strip()
    if not manufacturer or not model or max(len(manufacturer),len(model))>120:
        raise ValueError('Choose a manufacturer and model before uploading a library picture. Use Custom for an unlisted machine.')
    if share and not rights:raise ValueError('Confirm permission to share this photo before contributing it to all salons.')
    data=bed_images.prepare(data);digest=hashlib.sha256(data).hexdigest()
    row=db.execute('select * from room_image_library where tenant=? and digest=? and manufacturer=? and model=?',(tenant,digest,manufacturer,model)).fetchone()
    if row:
        if share and row['state'] in ('private','rejected','withdrawn'):
            db.execute("update room_image_library set state='pending',rights_confirmed=1,reviewed_at=null,reviewer=null where image_id=?",(row['image_id'],))
        return row['image_id']
    from PIL import Image
    with Image.open(io.BytesIO(data)) as image:
        image.thumbnail((320,240));out=io.BytesIO();image.save(out,format='WEBP',quality=75)
    identifier=secrets.token_hex(16)
    db.execute('insert into room_image_library values(?,?,?,?,?,?,?,?,?,?,?,?,?)',
        (identifier,tenant,manufacturer,model,manufacturer+' '+model,digest,base64.b64encode(data).decode(),
         base64.b64encode(out.getvalue()).decode(),'pending' if share else 'private',int(share and rights),web.stamp(),None,None))
    return identifier

def available(db,tenant,identifier):
    if not re.fullmatch('[a-f0-9]{32}',identifier):abort(404)
    row=db.execute("select * from room_image_library where image_id=? and (tenant=? or state='approved')",(identifier,tenant)).fetchone()
    if not row:abort(404)
    return row

def entries(db,tenant,inline=False):
    result=bed_images.builtin_entries()
    for row in db.execute("""select image_id,manufacturer,model,title,thumbnail,state,tenant from room_image_library
        where tenant=? or state='approved' order by manufacturer,model,created_at limit 300""",(tenant,)).fetchall():
        result.append(dict(id='library:'+row['image_id'],manufacturer=row['manufacturer'],model=row['model'],title=row['title'],
            preview='data:image/webp;base64,'+row['thumbnail'] if inline else url_for('room_library.preview',tenant=tenant,identifier=row['image_id']),
            scope='Shared library' if row['state']=='approved' else 'My salon library',state=row['state']))
    return result

def content(db,tenant,choice,manufacturer,model):
    if not choice.startswith('library:'):
        if choice not in bed_images.MODELS or bed_images.MANUFACTURERS.get(choice)!=manufacturer or bed_images.MODELS[choice]!=model:
            raise ValueError('Choose a library picture that matches this manufacturer and model.')
        return bed_images.library_image(choice)
    row=available(db,tenant,choice[8:])
    if (row['manufacturer'],row['model'])!=(manufacturer,model):raise ValueError('Choose a library picture that matches this manufacturer and model.')
    return base64.b64decode(row['content'])

def owner():
    if not (session.get('platform_admin_authenticated') or session.get('salonmax_platform_authed')):abort(403)

def team(tenant):
    if session.get('platform_admin_authenticated') or session.get('salonmax_platform_authed'):return
    web.member(tenant,{'owner','staff'})

def csrf():return session.setdefault('room_library_csrf',secrets.token_urlsafe(32))
def verify():
    if not hmac.compare_digest(session.get('room_library_csrf','!'),request.form.get('csrf','')):abort(400)

def image_response(data):
    response=Response(data,mimetype='image/webp');response.headers.update({'Cache-Control':'no-store, private','X-Content-Type-Options':'nosniff'});return response

@bp.get('/salon/<tenant>/room-library/<identifier>/image')
def preview(tenant,identifier):
    team(tenant);return image_response(base64.b64decode(available(p.get_platform_db(),tenant,identifier)['thumbnail']))

@bp.route('/platform/room-image-library',methods=['GET','POST'])
def moderate():
    owner();db=p.get_platform_db()
    if request.method=='POST':
        verify();identifier=request.form.get('image_id','');action=request.form.get('action')
        row=db.execute('select * from room_image_library where image_id=?',(identifier,)).fetchone()
        if not row:abort(404)
        if action=='approve' and row['state']=='pending' and row['rights_confirmed']:state='approved'
        elif action=='reject' and row['state']=='pending':state='rejected'
        elif action=='withdraw' and row['state']=='approved':state='withdrawn'
        else:abort(409)
        db.execute('update room_image_library set state=?,reviewed_at=?,reviewer=? where image_id=?',
            (state,web.stamp(),'platform-owner',identifier));db.commit()
        return redirect(url_for('room_library.moderate'),303)
    rows=db.execute("select image_id,tenant,manufacturer,model,title,state,rights_confirmed,created_at from room_image_library where state in ('pending','approved') order by created_at desc limit 200").fetchall()
    return render_template('room_library_review.html',rows=rows,csrf=csrf())

@bp.route('/salon/<tenant>/room-library',methods=['GET','POST'])
def manage(tenant):
    team(tenant);db=p.get_platform_db()
    if request.method=='POST':
        verify();row=db.execute('select * from room_image_library where image_id=? and tenant=?',(request.form.get('image_id',''),tenant)).fetchone()
        if not row:abort(404)
        if request.form.get('action')=='submit':
            if request.form.get('rights')!='1':abort(400,'Confirm permission to share.')
            if row['state'] not in ('private','rejected','withdrawn'):abort(409)
            state='pending'
            db.execute('update room_image_library set rights_confirmed=1 where image_id=?',(row['image_id'],))
        elif request.form.get('action')=='withdraw':state='withdrawn'
        else:abort(400)
        db.execute('update room_image_library set state=?,reviewed_at=?,reviewer=? where image_id=?',(state,web.stamp(),'contributing-salon',row['image_id']));db.commit()
        return redirect(url_for('room_library.manage',tenant=tenant),303)
    rows=db.execute('select image_id,manufacturer,model,title,state from room_image_library where tenant=? order by created_at desc',(tenant,)).fetchall()
    return render_template('room_library_manage.html',rows=rows,tenant=tenant,csrf=csrf())

@bp.get('/v1/room-images')
def device_entries():
    tenant=g.device_terminal['business_account_public_id']
    response=jsonify(ok=True,entries=entries(p.get_platform_db(),tenant,inline=True));response.headers['Cache-Control']='no-store, private';return response

@bp.get('/v1/room-images/<identifier>')
def device_image(identifier):
    row=available(p.get_platform_db(),g.device_terminal['business_account_public_id'],identifier)
    return image_response(base64.b64decode(row['content']))

@bp.post('/v1/room-images')
def device_upload():
    body=request.get_json(silent=True) or {};db=p.get_platform_db()
    try:
        encoded=body.get('content','')
        if not isinstance(encoded,str) or len(encoded)>3*1024*1024:raise ValueError('Image is too large.')
        identifier=upload(db,g.device_terminal['business_account_public_id'],base64.b64decode(encoded,validate=True),
            body.get('manufacturer'),body.get('model'),body.get('share') is True,body.get('rights') is True)
        db.commit()
    except (ValueError,TypeError) as error:
        db.rollback();return jsonify(ok=False,error=str(error)),400
    return jsonify(ok=True,image_id=identifier)
