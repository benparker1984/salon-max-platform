"""Preserve the Pi UI and expose previously cloud-only configuration controls."""
import hmac
import math
import re
import secrets
from pathlib import Path
from flask import abort,request,session
from werkzeug.datastructures import MultiDict

COLORS=('till_primary_color','till_button_color','till_background_color','till_text_color')


def install(app,get_db):
    if app.extensions.get('salonmax_unified_backoffice'):return
    app.extensions['salonmax_unified_backoffice']=True
    @app.context_processor
    def context():
        row=get_db().execute('select business_account_public_id from local_device_identity order by id desc limit 1').fetchone()
        tenant=row[0] if row else ''
        token=session.setdefault('unified_settings_csrf',secrets.token_urlsafe(32))
        return {'salon_tenant':tenant,'unified_settings_csrf':token}
    original=app.view_functions['update_business_settings']
    def save():
        expected=session.get('unified_settings_csrf','')
        if not expected or not hmac.compare_digest(expected,request.form.get('unified_csrf','')):abort(400,'Refresh Business Settings before saving.')
        try:
            for key,default in [('default_package_validity_days','365'),('default_prep_minutes','3'),('default_cooldown_minutes','3')]:
                if int(request.form.get(key,default).strip())<0:raise ValueError()
            for key,default in [('peak_price_per_minute','0.65'),('happy_hour_price_per_minute','0.55')]:
                value=float(request.form.get(key,default).strip())
                if not math.isfinite(value) or value<0:raise ValueError()
        except ValueError:abort(400,'Enter valid timing and price values before saving.')
        changes={key:request.form.get(key,'') for key in COLORS}
        if any(not re.fullmatch('#[a-fA-F0-9]{6}',value) for value in changes.values()):abort(400,'Choose valid till colours.')
        preset=request.form.get('till_theme_preset','').strip()
        if not re.fullmatch('[A-Za-z0-9_-]{1,64}',preset):abort(400,'Enter a valid theme preset.')
        db=get_db();settings=db.execute('select * from business_settings where id=1').fetchone()
        logo=settings['till_logo_path']
        upload=request.files.get('salon_logo')
        if upload and upload.filename:
            import shared_images
            data=upload.read(shared_images.MAX_BYTES+1)
            try:
                mime=shared_images.content_type(data);digest=shared_images.save(data)
            except ValueError as error:abort(400,str(error))
            logo='/static/shared-images/'+digest+{'image/png':'.png','image/jpeg':'.jpg','image/webp':'.webp'}[mime]
        if request.form.get('clear_salon_logo')=='1':logo=''
        form=MultiDict(request.form)
        if not form.get('smtp_password'):form['smtp_password']=settings['smtp_password']
        request.form=form
        response=original()
        db.execute('update business_settings set '+','.join(key+'=?' for key in COLORS)+',till_theme_preset=?,till_logo_path=? where id=1',
                   (*changes.values(),preset,logo));db.commit()
        return response
    app.view_functions['update_business_settings']=save
