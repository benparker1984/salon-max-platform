import io
import json
import os
import sys
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError, URLError

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pi/till-source'))
from native_till_app import customer_scan as scan
from native_till_app.database import TillRepository


@pytest.fixture
def repo(tmp_path):
    repo = TillRepository.__new__(TillRepository)
    repo.database_path = tmp_path / 'scan.db'
    with repo.connection() as db:
        db.executescript('''
        create table customers(id integer,cloud_public_id text,is_active integer,package_minutes integer);
        insert into customers values(17,'customer-exact',1,90),(18,'customer-other',1,30);
        create table staff_users(id integer,role text,is_active integer);
        insert into staff_users values(2,'staff',1);
        create table till_sessions(id integer,status text);
        insert into till_sessions values(3,'open');
        ''')
    repo.local_device_identity = lambda: {'business_account_public_id': 'salon-a', 'terminal_device_public_id': 'till-a'}
    repo.current_licence_lease = lambda: {'signed_token': 'test-token'}
    repo.sync_settings = lambda: {'sync_api_base_url': 'https://www.salonmax.co.uk/v1'}
    return repo


def card(**changes):
    return json.dumps(dict(type='salonmax-account', version=1, business='salon-a', code='a'*43, **changes))


def transport(monkeypatch, *, public_id='customer-exact', error=None):
    requests = []
    class Opener:
        def open(self, request, timeout):
            requests.append(request)
            assert timeout == 10
            if error:
                raise error
            return io.BytesIO(json.dumps({'ok': True, 'identification_only': True,
                'data': {'customer_public_id': public_id, 'account_number': '18'}}).encode())
    monkeypatch.setattr(scan, 'build_opener', lambda *args: Opener())
    return requests


def session():
    return SimpleNamespace(staff_row={'id': 2}, till_session=SimpleNamespace(id=3))


def test_exact_canonical_account_not_account_number_and_no_minute_changes(repo, monkeypatch):
    requests = transport(monkeypatch)
    before = [tuple(r) for r in repo.fetch_all('select * from customers')]
    assert scan.local_customer(repo, scan.resolve_card(repo, card())) == 17
    assert [tuple(r) for r in repo.fetch_all('select * from customers')] == before
    assert requests[0].full_url == 'https://www.salonmax.co.uk/v1/customers/account-card/resolve'
    assert json.loads(requests[0].data) == {'qr': card()}
    assert requests[0].get_header('Authorization') == 'Bearer test-token'


@pytest.mark.parametrize('raw', ['https://example.com', '{}', 'x'*1001,
    json.dumps({'type':'salonmax-account','version':True,'business':'salon-a','code':'a'*43}),
    json.dumps({'type':'salonmax-account','version':1,'business':'salon-a','code':'x'})])
def test_malformed_cards_never_make_a_request(repo, monkeypatch, raw):
    requests = transport(monkeypatch)
    with pytest.raises(scan.ScanError, match='Salon Max app'):
        scan.resolve_card(repo, raw)
    assert not requests


def test_foreign_salon_blocked_before_network(repo, monkeypatch):
    requests = transport(monkeypatch)
    raw=json.loads(card()); raw['business']='salon-b'
    with pytest.raises(scan.ScanError, match='another salon'):
        scan.resolve_card(repo,json.dumps(raw))
    assert not requests


@pytest.mark.parametrize('error,message', [
    (HTTPError('https://test',404,'Not found',{},None),'expired'),
    (HTTPError('https://test',403,'Forbidden',{},None),'not authorised'),
    (HTTPError('https://test',302,'Redirect',{},None),'could not be checked'),
    (URLError('offline'),'connection')])
def test_revoked_unauthorised_redirect_offline_never_open(repo,monkeypatch,error,message):
    transport(monkeypatch,error=error)
    with pytest.raises(scan.ScanError,match=message): scan.resolve_card(repo,card())


def test_credentials_only_go_to_first_party_and_redirects_disabled(repo,monkeypatch):
    requests=transport(monkeypatch)
    repo.sync_settings=lambda:{'sync_api_base_url':'https://www.salonmax.co.uk.evil/v1'}
    with pytest.raises(scan.ScanError,match='paired'): scan.resolve_card(repo,card())
    assert not requests
    assert scan.NoRedirect().redirect_request(None,None,302,'',{},'https://elsewhere') is None


def test_missing_customer_refreshes_then_uses_only_exact_active_id(repo,monkeypatch):
    transport(monkeypatch,public_id='customer-new')
    def refresh(repo): repo.execute("insert into customers values(19,'customer-new',1,25)")
    assert scan.local_customer(repo,scan.resolve_card(repo,card(),refresh))==19
    repo.execute('update customers set is_active=0 where id=19')
    with pytest.raises(scan.ScanError,match='unavailable'): scan.resolve_card(repo,card(),lambda repo:None)
    repo.execute("insert into customers values(20,'customer-new',1,10)")
    with pytest.raises(scan.ScanError,match='unavailable'): scan.local_customer(repo,'customer-new')


def test_active_staff_and_current_open_drawer_required(repo):
    current=session()
    assert scan.scan_context(repo,current)==(2,3,'salon-a','till-a')
    repo.execute('update staff_users set is_active=0')
    with pytest.raises(scan.ScanError): scan.scan_context(repo,current)
    repo.execute('update staff_users set is_active=1')
    repo.execute("update till_sessions set status='closed'")
    with pytest.raises(scan.ScanError): scan.scan_context(repo,current)
    current.staff_row=None
    with pytest.raises(scan.ScanError): scan.scan_context(repo,current)


@pytest.fixture
def qt():
    os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
    pytest.importorskip('PySide6')
    from native_till_app import app
    application=app.QApplication.instance() or app.QApplication([])
    yield app,application


def test_scanner_enter_and_repeated_scan_open_correct_account(qt,repo,monkeypatch):
    app,application=qt
    transport(monkeypatch)
    dialog=app.CustomerScanDialog(repo,session)
    dialog.show()
    dialog.input.setText(card())
    dialog.input.returnPressed.emit()
    first=dialog.future
    dialog.scan()
    assert dialog.future is first
    first.result(timeout=2)
    dialog.poll()
    assert dialog.result()==app.QDialog.DialogCode.Accepted and dialog.customer_id==17
    assert not dialog.timer.isActive() and dialog.input.text()==''


def test_cancelled_scan_cannot_later_open_account(qt,repo):
    app,application=qt
    dialog=app.CustomerScanDialog(repo,session)
    pending=Future();dialog.future=pending
    dialog.show();dialog.reject()
    assert pending.cancelled() and not dialog.timer.isActive() and dialog.customer_id is None


def test_client_search_scan_button_opens_account_and_manual_search_still_works(qt,repo,monkeypatch):
    app,application=qt
    transport(monkeypatch)
    monkeypatch.setattr(app,'build_top_strip',lambda *args:app.QWidget())
    repo.search_customers=lambda *args:[]
    opened=[]
    page=app.CustomerSearchPage(repo,session(),opened.append,lambda:None,lambda:None,lambda:None)
    def submit():
        dialog=page.findChild(app.CustomerScanDialog)
        dialog.input.setText(card())
        dialog.input.returnPressed.emit()
    app.QTimer.singleShot(20,submit)
    page.scan_button.click()
    assert opened==[17]
    item=app.QListWidgetItem('Manually selected account')
    item.setData(app.Qt.ItemDataRole.UserRole,18)
    page.list_widget.addItem(item);page.list_widget.setCurrentItem(item)
    page.open_selected()
    assert opened==[17,18]
    page.close()


def test_logout_or_archived_account_during_lookup_does_not_open(qt,repo):
    app,application=qt
    current=session()
    dialog=app.CustomerScanDialog(repo,lambda:current)
    dialog.show()
    pending=Future();dialog.future=pending
    pending.set_result('customer-exact')
    current.staff_row=None
    dialog.poll()
    assert dialog.result()==app.QDialog.DialogCode.Rejected and dialog.customer_id is None
    current=session()
    dialog=app.CustomerScanDialog(repo,lambda:current);dialog.show()
    pending=Future();dialog.future=pending;pending.set_result('customer-exact')
    repo.execute('update customers set is_active=0 where id=17')
    dialog.poll()
    assert dialog.customer_id is None and dialog.input.isEnabled()
    assert 'unavailable' in dialog.status.text()
    dialog.reject()
