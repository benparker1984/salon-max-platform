import base64
import io
import json
from urllib.error import HTTPError

import pytest
from test_customer_scan import repo, qt, session
from native_till_app import customer_linking as links


def test_device_link_transport_is_fixed_host_and_authenticated(repo, monkeypatch):
    calls=[]
    class Opener:
        def open(self, request, timeout):
            calls.append(request)
            assert timeout==10
            return io.BytesIO(b'{"ok":true,"state":"awaiting_scan"}')
    monkeypatch.setattr(links,'build_opener',lambda *_:Opener())
    assert links.call(repo,{'action':'status','pin_code':'1234','link_id':'a'*64})['state']=='awaiting_scan'
    assert calls[0].full_url=='https://www.salonmax.co.uk/v1/customers/app-link'
    assert calls[0].get_header('Authorization')=='Bearer test-token'
    repo.sync_settings=lambda:dict(sync_api_base_url='https://evil.test/v1')
    with pytest.raises(links.ScanError):links.call(repo,{})
    assert len(calls)==1


@pytest.mark.parametrize('code',[403,404,409,410,429])
def test_transport_errors_do_not_leak_response_bodies(repo,monkeypatch,code):
    class Opener:
        def open(self,request,timeout):
            raise HTTPError(request.full_url,code,'error',{},io.BytesIO(b'private data'))
    monkeypatch.setattr(links,'build_opener',lambda *_:Opener())
    with pytest.raises(links.ScanError) as caught:links.call(repo,{})
    assert 'private data' not in str(caught.value)


def test_till_dialog_requires_scan_then_staff_verification_before_approval(qt,repo,monkeypatch):
    import qrcode
    from PySide6.QtWidgets import QCheckBox
    app,application=qt
    repo.get_customer=lambda _:dict(id=17,is_active=1,cloud_public_id='customer-exact',first_name='Legacy',last_name='Customer',account_number='17',customer_number='17',birthday='1990-02-03')
    output=io.BytesIO();qrcode.make('https://www.salonmax.co.uk').save(output,format='PNG')
    calls=[];failures=[]
    def fake_call(repo,body):
        calls.append(dict(body))
        if body['action']=='create':return dict(ok=True,link_id='a'*64,qr_png=base64.b64encode(output.getvalue()).decode())
        if body['action']=='status':return dict(ok=True,state='awaiting_staff',birth_date_matches=True,registration=dict(full_name='Registered Customer',login='own@example.test',birthday='1990-02-03'))
        assert body['action']=='approve' and body['verified'] is True
        return dict(ok=True,state='linked')
    monkeypatch.setattr(links,'call',fake_call)
    def drive():
        try:
            dialog=application.activeModalWidget()
            buttons={b.text():b for b in dialog.findChildren(app.QPushButton)}
            dialog.findChild(app.QLineEdit).setText('1234')
            assert not buttons['Show linking QR'].isEnabled()
            dialog.findChild(QCheckBox).setChecked(True)
            buttons['Show linking QR'].click()
            dialog.findChild(QCheckBox).setChecked(False)
            assert not buttons['Confirm account link'].isEnabled()
            buttons["Check customer's scan"].click()
            assert not buttons['Confirm account link'].isEnabled()
            dialog.findChild(QCheckBox).setChecked(True)
            assert buttons['Confirm account link'].isEnabled()
            buttons['Confirm account link'].click()
            assert not buttons['Confirm account link'].isEnabled()
            assert any('existing minutes and history are unchanged' in label.text() for label in dialog.findChildren(app.QLabel))
            dialog.accept()
        except BaseException as error:
            failures.append(error)
            if application.activeModalWidget():application.activeModalWidget().reject()
    before=[tuple(r) for r in repo.fetch_all('select * from customers')]
    app.QTimer.singleShot(20,drive)
    links.show_dialog(None,repo,session(),17,lambda _parent,_title,operation:operation())
    assert not failures,failures
    assert [c['action'] for c in calls]==['create','status','approve']
    assert [tuple(r) for r in repo.fetch_all('select * from customers')]==before
