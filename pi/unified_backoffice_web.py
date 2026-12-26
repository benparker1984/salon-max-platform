"""Preserve the Pi UI and expose previously cloud-only configuration controls."""
import hmac
import math
import re
import secrets
from pathlib import Path
from flask import abort,request,session,render_template,redirect,url_for
from werkzeug.datastructures import MultiDict

COLORS=('till_primary_color','till_button_color','till_background_color','till_text_color')


def install(app,get_db):
    if app.extensions.get('salonmax_unified_backoffice'):return
    app.extensions['salonmax_unified_backoffice']=True
    # Replace the web report transport, leaving the till process and hardware alone.
    report_view=app.view_functions.get('email_selected_day_report')
    if report_view:
        from management_email_client import send as send_report
        report_view.__globals__['send_management_email']=send_report
    @app.context_processor
    def context():
        row=get_db().execute('select business_account_public_id from local_device_identity order by id desc limit 1').fetchone()
        tenant=row[0] if row else ''
        token=session.setdefault('unified_settings_csrf',secrets.token_urlsafe(32))
        values={'salon_tenant':tenant,'unified_settings_csrf':token}
        if request.endpoint=='sunbed_settings':
            from room_library_client import entries
            values['room_library_entries']=entries(get_db())
        if request.endpoint=='reports':
            from turnover_reports import series,day_log
            from datetime import datetime,timezone
            values['turnover_chart']=series(get_db())
            values['day_till_log']=day_log(get_db(),request.args.get('selected_day') or datetime.now(timezone.utc).date().isoformat(),request.args.get('graph_site',''),request.args.get('report_period','day'))
            try:
                import json
                from urllib.request import Request,urlopen
                from urllib.parse import urlencode
                from backoffice_relay_worker import Worker
                address,headers=Worker().credentials()
                address=address.rsplit('/backoffice/relay',1)[0]+'/reports/app?'+urlencode({k:request.args.get(k,'') for k in ('app_from','app_to')})
                with urlopen(Request(address,headers=headers),timeout=4) as response:values['app_report']=json.load(response)['data']
            except Exception:
                values['app_report_unavailable']=True
        return values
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
        for key in ("peak_price_per_minute","happy_hour_price_per_minute","happy_hour_1_start","happy_hour_1_end","happy_hour_2_start","happy_hour_2_end"):
            if key in settings.keys():form[key]=str(settings[key])
        if 'management_report_emails' in form:
            from email_delivery import addresses
            try:form['management_report_emails']=', '.join(addresses(form['management_report_emails']))
            except ValueError as error:abort(400,str(error))
        if not form.get('smtp_password'):form['smtp_password']=settings['smtp_password']
        request.form=form
        response=original()
        db.execute('update business_settings set '+','.join(key+'=?' for key in COLORS)+',till_theme_preset=?,till_logo_path=? where id=1',
                   (*changes.values(),preset,logo));db.commit()
        return response
    app.view_functions['update_business_settings']=save

    # Both Pi and cloud render the same consolidated Pricing controls.
    def pricing_page():
        db=get_db()
        if 'happy_hour_enabled' not in {r[1] for r in db.execute('pragma table_info(business_settings)')}:
            db.execute('alter table business_settings add column happy_hour_enabled integer not null default 0');db.commit()
        rules=db.execute("""select r.id,s.name as site_name,d.device_name,r.price_per_minute
            from pricing_rules r left join sites s on s.id=r.site_id left join devices d on d.id=r.device_id
            where r.is_active=1 order by s.name,d.device_name""").fetchall()
        return render_template('pricing.html',rules=rules,settings=db.execute('select * from business_settings where id=1').fetchone(),notice=request.args.get('notice',''))
    def pricing_save():
        expected=session.get('unified_settings_csrf','')
        if not expected or not hmac.compare_digest(expected,request.form.get('unified_csrf','')):abort(400,'Refresh Pricing before saving.')
        import pricing_policy
        db=get_db()
        try:
            if request.form.get('pricing_section')=='schedule':
                values=pricing_policy.form_values(request.form)
                db.execute('update business_settings set '+','.join(k+'=?' for k in values)+' where id=1',tuple(values.values()))
            else:
                value=float(request.form.get('price_per_minute',''))
                if not math.isfinite(value) or value<0:raise ValueError('Enter a valid price.')
                db.execute('update pricing_rules set price_per_minute=? where id=?',(value,request.form.get('rule_id','')))
            db.commit()
        except ValueError as error:
            db.rollback();return redirect(url_for('pricing',notice=str(error)))
        return redirect(url_for('pricing',notice='Pricing saved.'))
    app.view_functions['pricing']=pricing_page
    app.view_functions['update_pricing']=pricing_save

    original_bed_save=app.view_functions.get('update_sunbed_settings')
    if original_bed_save:
        app.config['MAX_CONTENT_LENGTH']=24*1024*1024
        def bed_save(sunbed_id):
            import bed_images,io
            from werkzeug.datastructures import FileStorage
            from room_library_client import entries,enqueue,flush
            expected=session.get('unified_settings_csrf','')
            if not expected or not hmac.compare_digest(expected,request.form.get('unified_csrf','')):abort(400,'Refresh Sunbed Settings before saving.')
            files=MultiDict(request.files);upload=files.get('customer_display_image_file')
            choice=request.form.get('room_image_choice','keep')
            manufacturer=request.form.get('manufacturer','').strip();model=request.form.get('model','').strip()
            share=request.form.get('share_room_photo')=='1';rights=request.form.get('room_photo_rights')=='1'
            try:
                if share and (not rights or not(upload and upload.filename)):raise ValueError('Choose a photo and confirm permission before sharing.')
                if choice.startswith('library:'):
                    entry=next((r for r in entries(get_db()) if r['id']==choice),None)
                    if not entry or (entry['manufacturer'],entry['model'])!=(manufacturer,model):raise ValueError('Choose a picture matching the selected manufacturer and model.')
                    db=get_db();db.execute('insert or ignore into sunbed_model_catalogue(manufacturer,model,is_active) values(?,?,1)',(manufacturer,model));db.commit()
                data=bed_images.library_image(choice) if choice not in ('keep','clear') else None
                uploaded_data=None
                if upload and upload.filename:
                    if not manufacturer or not model:raise ValueError('Choose a manufacturer and model before uploading a library picture.')
                    uploaded_data=bed_images.prepare(upload.read(bed_images.UPLOAD_LIMIT+1));data=uploaded_data
                if data:files['customer_display_image_file']=FileStorage(stream=io.BytesIO(data),filename='room.webp',content_type='image/webp')
            except ValueError as error:abort(400,str(error))
            request.files=files
            response=original_bed_save(sunbed_id)
            if response.status_code<400 and uploaded_data:
                enqueue(get_db(),uploaded_data,manufacturer,model,share,rights)
                try:flush(get_db())
                except Exception:pass
            if choice=='clear' and not (upload and upload.filename):
                db=get_db();db.execute("update sunbeds set customer_display_image_path='',default_catalogue_image_file='' where id=?",(sunbed_id,));db.commit()
            return response
        app.view_functions['update_sunbed_settings']=bed_save
