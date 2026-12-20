import importlib.util
from pathlib import Path
import sqlite3
from flask import Flask,render_template_string,request,redirect

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('unified_office',ROOT/'pi/unified_backoffice_web.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)


def test_business_settings_preserves_password_and_updates_existing_and_new_controls():
    db=sqlite3.connect(':memory:');db.row_factory=sqlite3.Row
    db.executescript('''create table local_device_identity(id integer,business_account_public_id text);
        insert into local_device_identity values(1,'test');
        create table business_settings(id integer,business_name text,smtp_password text,
        till_primary_color text,till_button_color text,till_background_color text,till_text_color text,
        till_theme_preset text,till_logo_path text);
        insert into business_settings values(1,'Original','private-fixture','#112233','#223344','#334455','#445566','original','');''')
    app=Flask(__name__);app.secret_key='test-only'
    @app.get('/settings')
    def settings():return render_template_string('{{ unified_settings_csrf }}')
    @app.post('/settings')
    def update_business_settings():
        db.execute('update business_settings set business_name=?,smtp_password=?',(request.form['business_name'],request.form['smtp_password']))
        db.commit();return redirect('/settings')
    module.install(app,lambda:db)
    client=app.test_client();csrf=client.get('/settings').text
    form={'unified_csrf':csrf,'business_name':'Updated','smtp_password':'','till_theme_preset':'new-theme',
          **dict(zip(module.COLORS,['#aabbcc','#bbccdd','#ccddee','#ddeeff']))}
    assert client.post('/settings',data={**form,'unified_csrf':'wrong'}).status_code==400
    assert db.execute('select business_name from business_settings').fetchone()[0]=='Original'
    assert client.post('/settings',data=form).status_code==302
    saved=dict(db.execute('select * from business_settings').fetchone())
    assert saved['business_name']=='Updated' and saved['smtp_password']=='private-fixture'
    assert saved['till_theme_preset']=='new-theme' and saved['till_primary_color']=='#aabbcc'
    bad={**form,'business_name':'Must not save','till_primary_color':'invalid'}
    assert client.post('/settings',data=bad).status_code==400
    assert db.execute('select business_name from business_settings').fetchone()[0]=='Updated'


def test_business_template_patch_preserves_existing_controls_and_is_repeatable():
    import sys
    sys.path.insert(0,str(ROOT/'pi'))
    from install_unified_backoffice import patch_business
    original='<h1>Business Settings</h1><form><input name="business_name"><input name="smtp_password" value="{{ settings.smtp_password }}">\n        </form>'
    updated=patch_business(original)
    assert patch_business(updated)==updated
    assert 'name="business_name"' in updated and 'name="smtp_password"' in updated
    assert 'business_settings_extra.html' in updated
    assert 'value="{{ settings.smtp_password }}"' not in updated
