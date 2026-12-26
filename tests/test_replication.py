import importlib
import json
import sqlite3
import uuid
import base64
import io
from contextlib import contextmanager
from pathlib import Path

import pytest

shared = importlib.import_module("pi.till-source.native_till_app.shared_state")
native = importlib.import_module("pi.till-source.native_till_app.database")


@pytest.fixture
def cloud(monkeypatch):
    import replication
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    monkeypatch.setattr(replication.p,"get_platform_db",lambda:db)
    monkeypatch.setattr(replication.p,"postgres",lambda:False)
    replication.init_schema()
    db.executescript("""
        create table web_offers(tenant text,offer_id text,title text,minutes integer,amount integer,
            validity_days integer,active integer,primary key(tenant,offer_id));
        create table cloud_business_accounts(business_account_public_id text primary key,business_name text);
        create table cloud_business_sites(business_account_public_id text,site_code text,site_name text,status text);
    """)
    def send(device, body):
        try:
            result = replication.exchange(db,"salon",device,body)
            db.commit()
            return result
        except Exception:
            db.rollback()
            raise
    yield db, send
    db.close()


def replica():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        create table staff_users(id integer primary key,name text,pin_code text,role text,is_active integer);
        insert into staff_users values(1,'Owner','1234','owner',1);
        create table retail_products(id integer primary key,name text,sku text,price real,stock_quantity integer,is_active integer);
        insert into retail_products values(1,'Lotion','LOTION',10,20,1);
        create table business_settings(id integer primary key,business_name text,peak_price_per_minute real);
        insert into business_settings values(1,'Salon',0.65);
    """)
    shared.install(db)
    return db


def cycle(db, send, name):
    operation, body = shared.prepare(db)
    response = send(name,body)
    shared.apply(db,operation,response)
    return operation,body,response


def test_three_replicas_converge_stock_staff_settings_and_lost_reply(cloud):
    _, send = cloud
    a,b,c = replica(),replica(),replica()
    for db,name in ((a,"a"),(b,"b"),(c,"c")):
        cycle(db,send,name)
    a.execute("update retail_products set stock_quantity=stock_quantity-2")
    a.execute("update staff_users set name='New name',role='manager',pin_code='6789'")
    a.commit()
    b.execute("update retail_products set stock_quantity=stock_quantity-3")
    b.execute("update business_settings set peak_price_per_minute=0.75")
    b.commit()
    operation,body = shared.prepare(a)
    first = send("a",body)  # reply lost; persisted operation survives
    assert shared.prepare(a) == (operation,body)
    assert send("a",body) == first
    shared.apply(a,operation,first)
    cycle(b,send,"b")
    for db,name in ((c,"c"),(a,"a"),(b,"b")):
        cycle(db,send,name)
        assert db.execute("select stock_quantity from retail_products").fetchone()[0] == 15
        assert tuple(db.execute("select name,pin_code,role from staff_users").fetchone()) == ("New name","6789","manager")
        assert db.execute("select peak_price_per_minute from business_settings").fetchone()[0] == 0.75


def test_conflicts_retain_pending_and_do_not_commit_partial_batch(cloud):
    db,send = cloud
    a,b = replica(),replica()
    cycle(a,send,"a"); cycle(b,send,"b")
    a.execute("update retail_products set price=12"); a.commit()
    b.execute("update retail_products set price=14"); b.commit()
    cycle(a,send,"a")
    operation,body = shared.prepare(b)
    with pytest.raises(ValueError,match="Concurrent"):
        send("b",body)
    assert shared.prepare(b) == (operation,body)
    assert b.execute("select price from retail_products").fetchone()[0] == 14
    price = json.loads(db.execute("select payload from shared_records where kind='retail_products'").fetchone()[0])["price"]
    assert price == 12


def test_edits_during_download_are_preserved(cloud):
    _,send = cloud
    a = replica()
    cycle(a,send,"a")
    a.execute("update retail_products set stock_quantity=18"); a.commit()
    operation,body = shared.prepare(a)
    response = send("a",body)
    a.execute("update retail_products set stock_quantity=17"); a.commit()
    shared.apply(a,operation,response)
    assert a.execute("select stock_quantity from retail_products").fetchone()[0] == 17
    cycle(a,send,"a")
    b = replica()
    # Existing initial data intentionally differs: don't overwrite with stale seed.
    with pytest.raises(ValueError,match="initial"):
        cycle(b,send,"b")


def test_business_isolation_and_receipt_body_binding(cloud):
    db,send = cloud
    import replication
    a = replica()
    _,body,_ = cycle(a,send,"a")
    body["edits"] = []
    with pytest.raises(ValueError,match="reused"):
        send("a",body)
    result = replication.exchange(db,"other","a",{"operation_id":uuid.uuid4().hex,"edits":[]})
    assert result["records"] == []


@pytest.mark.parametrize('preference,price',[('local',14),('cloud',12)])
def test_owner_conflict_resolution_keeps_stock_movements(cloud,preference,price):
    db,send=cloud
    import replication
    a,b=replica(),replica()
    cycle(a,send,'a');cycle(b,send,'b')
    a.execute('update retail_products set price=12,stock_quantity=17');a.commit()
    b.execute('update retail_products set price=14,stock_quantity=18');b.commit()
    cycle(a,send,'a')
    shared.prepare(b)
    b.execute('insert into replica_conflict values(1,?)',(json.dumps(replication.shared_snapshot(db,'salon')),));b.commit()
    class Repo:
        @contextmanager
        def connection(self):
            yield b
            b.commit()
    shared.resolve(Repo(),preference,shared.fingerprint(shared.records(b)))
    cycle(b,send,'b')
    cycle(a,send,'a')
    assert tuple(a.execute('select price,stock_quantity from retail_products').fetchone())==(price,15)


@pytest.fixture
def till(tmp_path):
    repo = native.TillRepository.__new__(native.TillRepository)
    repo.database_path = tmp_path / "till.db"
    with repo.connection() as db:
        db.executescript((Path(__file__).resolve().parents[1] / "schema.sql").read_text())
        db.execute("alter table customers add column birthday text")
        db.execute("alter table customers add column postal_address text")
        db.execute("alter table customers add column profile_synced_at text")
        db.execute("insert into customers(customer_number,first_name,last_name,package_minutes) values('1001','Test','Customer',20)")
        db.execute("insert into staff_users(name,pin_code,role,is_active) values('Owner','1234','owner',1)")
    return repo


def snapshot(minutes=25):
    return {"format":"customer-state-v1","customers":[{"customer_public_id":"shared-customer",
        "customer_number":"1001","account_number":"1001","first_name":"Test","last_name":"Customer",
        "phone":"","email":"","birthday":"","postal_address":"","profile_synced_at":"2026-12-18",
        "status":"active","minutes_available":minutes,"current_balance":"0.00"}]}


def test_snapshot_is_idempotent_and_rejects_pending_or_intervening_sale(till):
    till.apply_customer_state(snapshot(),0)
    assert till.apply_customer_state(snapshot(),0)['imported_count']==0
    assert till.get_customer(1)["package_minutes"] == 25
    event = till.enqueue_sync_event(event_type="transaction.completed",payload={})
    with pytest.raises(ValueError,match="waiting"):
        till.apply_customer_state(snapshot(99),0)
    till.mark_sync_event_acknowledged(event)
    with pytest.raises(ValueError,match="changed during"):
        till.apply_customer_state(snapshot(99),0)
    assert till.get_customer(1)["package_minutes"] == 25


def test_sale_and_outbox_rollback_together(till, monkeypatch):
    till.execute("insert into package_products(name,code,minutes_included,price,validity_days) values('Course','C30',30,30,365)")
    def fail(**kwargs):
        raise OSError("simulated outbox write failure")
    monkeypatch.setattr(till,"enqueue_sync_event",fail)
    with pytest.raises(OSError):
        till.record_package_sale(customer_id=1,site_id=1,terminal_id=1,staff_user_id=1,
                                 till_session_id=None,package_product_id=1,payment_method="card")
    assert till.get_customer(1)["package_minutes"] == 20
    assert till.fetch_one("select count(*) from transactions")[0] == 0


def test_queued_profile_edits_follow_acknowledged_versions(till):
    profile = importlib.import_module('pi.profile_sync')
    with till.connection() as db:
        profile.install(db)
        db.execute("update customers set profile_synced_at='v1' where id=1")
        db.execute("update customers set first_name='First edit' where id=1")
        db.execute("update customers set first_name='Second edit' where id=1")
        db.commit()
        versions=[]
        def send(body=None):
            if body is None:
                return {'profiles':[]}
            versions.append(body['expected_version'])
            return {'ok':True,'profile_synced_at':'v'+str(len(versions)+1)}
        profile.sync(db,send)
        assert versions == ['v1','v2']
        assert db.execute('select count(*) from local_profile_outbox').fetchone()[0] == 0


def test_lost_authorisation_reply_retries_same_intent_before_recording_session(till,monkeypatch):
    from urllib.error import URLError
    redemptions=importlib.import_module('pi.till-source.native_till_app.redemptions')
    till.ensure_shared_customer_identity()
    till.execute("update customers set cloud_public_id='shared-customer' where id=1")
    operations=[]
    def send(repo,body):
        operations.append(body['operation_id'])
        if len(operations)==1:
            raise URLError('reply lost after server commit')
        return {'ok':True,'state':'reserved'}
    monkeypatch.setattr(redemptions,'send',send)
    args=dict(customer_id=1,site_id=1,terminal_id=1,device_id=1,minutes=5,
              payment_method='package_minutes',staff_user_id=1,till_session_id=None)
    with pytest.raises(ValueError,match='not started'):
        till.record_tanning_sale(**args)
    assert till.fetch_one('select count(*) from transactions')[0]==0
    assert till.get_customer(1)['package_minutes']==20
    synced=till.apply_customer_state(snapshot(15),0)
    assert synced['held_customer_ids']==['shared-customer']
    assert till.get_customer(1)['package_minutes']==20
    result=till.record_tanning_sale(**args)
    assert result['account_minutes_used']==5
    assert operations[0]==operations[1]
    assert till.get_customer(1)['package_minutes']==15
    assert till.fetch_one('select state from local_redemptions')[0]=='complete'
    with pytest.raises(ValueError,match='pending sales'):
        till.record_tanning_sale(**args)


def test_owner_profile_review_coalesces_edits_without_changing_minutes(till):
    profile=importlib.import_module('pi.profile_sync')
    review=importlib.import_module('pi.till-source.native_till_app.profile_review')
    till.ensure_shared_customer_identity()
    till.execute("update customers set cloud_public_id='shared-customer',profile_synced_at='v1' where id=1")
    with till.connection() as db:
        profile.install(db)
        db.execute("update customers set first_name='Wrong' where id=1")
        db.execute("update customers set first_name='Corrected' where id=1")
    with till.connection() as db:
        pending,local,stamp=review.state(db)
    cloud=snapshot()['customers'][0]
    cloud.update(profile_synced_at='v2')
    choice={'pending':pending,'local':local,'stamp':stamp,'remote':[cloud]}
    review.resolve(till,choice,'local')
    rows=till.fetch_all('select * from local_profile_outbox')
    assert len(rows)==1
    assert json.loads(rows[0]['changes'])=={'first_name':'Corrected'}
    assert rows[0]['expected_version']=='v2'
    assert till.get_customer(1)['package_minutes']==20


def test_shared_images_use_verified_content_and_preserve_missing_catalogue_names(tmp_path,monkeypatch):
    images=importlib.import_module('pi.till-source.native_till_app.shared_images')
    root=tmp_path/'salon'
    monkeypatch.setenv('SALONMAX_SHARED_ROOT',str(root))
    uploads=root/'static/uploads';uploads.mkdir(parents=True)
    png=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aS9sAAAAASUVORK5CYII=')
    source=uploads/'logo.png';source.write_bytes(png)
    payload=images.capture('business_settings',{'till_logo_path':'/static/uploads/logo.png'})
    values=images.local_values('business_settings',payload,{'till_logo_path'})
    assert (root/values['till_logo_path'].lstrip('/')).read_bytes()==png
    missing=images.capture('sunbeds',{'default_catalogue_image_file':'missing.png'})
    assert missing=={'catalogue_asset':'','catalogue_name':'missing.png'}
    assert images.local_values('sunbeds',missing,{'default_catalogue_image_file'})['default_catalogue_image_file']=='missing.png'
    outside=tmp_path/'private.png';outside.write_bytes(png)
    with pytest.raises(ValueError,match='missing'):
        images.capture('business_settings',{'till_logo_path':str(outside)})
    (images.cache()/payload['logo_asset']).write_bytes(b'damaged')
    with pytest.raises(ValueError,match='checksum'):
        images.local_values('business_settings',payload,{'till_logo_path'})


def test_repairing_cannot_send_previous_salon_state_or_drop_pending_sales(till,monkeypatch):
    till.execute("insert into sites(name,code) values('Local default','DEFAULT')")
    till.execute("insert into terminals(site_id,name) values(1,'Till')")
    till.execute("insert into local_device_identity(business_account_public_id,site_public_id,terminal_device_public_id) values('first-salon','site-a','device-a')")
    monkeypatch.setattr(till,'current_licence_lease',lambda:{'signed_token':'test-token'})
    monkeypatch.setattr(till,'sync_settings',lambda:{'sync_api_base_url':'https://example.invalid/v1'})
    monkeypatch.setattr(shared,'urlopen',lambda *args,**kwargs:io.BytesIO(json.dumps({'ok':True,'site':{
        'site_public_id':'site-a','site_code':'CANONICAL','site_name':'Shared site'}}).encode()))
    shared.bind(till)
    assert till.fetch_one('select code from sites where id=1')[0]=='CANONICAL'
    till.execute("update local_device_identity set business_account_public_id='other-salon'")
    with pytest.raises(ValueError,match='another salon'):
        shared.bind(till)
    event=till.enqueue_sync_event(event_type='transaction.completed',payload={})
    with pytest.raises(ValueError,match='pending sales'):
        till.reset_for_fresh_salon_install(business_name='New',site_name='New site',terminal_name='New till')
    assert till.fetch_one('select count(*) from customers')[0]==1
    till.mark_sync_event_acknowledged(event)
    with till.connection() as db:
        shared.install(db)
        shared.prepare(db)
    till.reset_for_fresh_salon_install(business_name='New',site_name='New site',terminal_name='New till')
    assert till.fetch_one('select count(*) from replica_pending')[0]==0
    assert till.fetch_one('select count(*) from replica_identity')[0]==0
    assert till.fetch_one('select count(*) from customers')[0]==0


def test_fresh_till_pulls_shared_roster_instead_of_publishing_defaults(till):
    till.execute("insert into sites(name,code) values('Shared site','CANONICAL')")
    till.execute("insert into terminals(site_id,name) values(1,'Fresh till')")
    till.mark_shared_bootstrap()
    with till.connection() as db:
        shared.install(db)
        db.execute('create table replica_site_mapping(id integer primary key,site_public_id text,local_site_id integer,site_code text,site_name text)')
        db.execute("insert into replica_site_mapping values(1,'site',1,'CANONICAL','Shared site')")
        operation=uuid.uuid4().hex
        db.execute('insert into replica_pending values(?,?)',(operation,json.dumps({'operation_id':operation,'edits':[]})))
    records=[{'kind':'sites','key':'CANONICAL','payload':{'name':'Shared site','code':'CANONICAL','is_active':1}},
        {'kind':'staff_users','key':'staff-shared','payload':{'name':'Canonical owner','pin_code':'6789','role':'owner','is_active':1}}]
    with till.connection() as db:
        shared.apply(db,operation,{'ok':True,'records':records},bootstrap=True,force=True)
    assert not till.shared_bootstrap_pending()
    assert [r['name'] for r in till.fetch_all('select * from staff_users')]==['Canonical owner']
    assert till.fetch_one('select site_id from terminals')[0]==1


def test_live_backoffice_patch_preserves_template_and_account_identity():
    installer=importlib.import_module('pi.install_shared_sync')
    original='<head></head><div class="shell">{% block content %}{% endblock %}</div>'
    patched=installer.patch_base(original)
    assert installer.patch_base(patched)==patched
    assert '{% block content %}{% endblock %}' in patched
    assert 'data-live-region="backoffice-content"' in patched
    label=installer.patch_account_labels('{{ customer.customer_number }}')
    assert 'customer.account_number or customer.customer_number' in label
    assert 'Pending sync' in label


@pytest.mark.parametrize('state',['pending','authorised','cancelling'])
def test_uncertain_redemption_holds_only_its_customer_and_other_topups_auto_sync(till,state):
    till.ensure_shared_customer_identity()
    till.execute("update customers set cloud_public_id='shared-customer' where id=1")
    redemptions=importlib.import_module('pi.till-source.native_till_app.redemptions')
    with till.connection() as db:
        redemptions.install(db)
        db.execute('insert into local_redemptions values(?,?,?,?,?)',('intent','request','shared-customer',6,state))
    payload=snapshot(14)
    other=dict(payload['customers'][0],customer_public_id='other-customer',customer_number='1004',account_number='1004',minutes_available=120)
    payload['customers'].append(other)
    result=till.apply_customer_state(payload,0)
    assert result['held_customer_ids']==['shared-customer']
    assert till.get_customer(1)['package_minutes']==20
    assert till.fetch_one("select package_minutes from customers where cloud_public_id='other-customer'")[0]==120
    assert till.fetch_one('select state from local_redemptions')[0]==state
    assert till.fetch_one('select count(*) from local_sync_outbox')[0]==0
    assert till.apply_customer_state(payload,0)['imported_count']==0


def test_reconcile_absent_tombstone_blocks_late_reservation_without_ledger(cloud):
    import replication
    from flask import g
    db,_=cloud
    db.execute('create table cloud_customer_minute_ledger(business_account_public_id text,terminal_device_public_id text,source_event_id text)')
    db.execute("create table cloud_customers(business_account_public_id text,customer_public_id text,status text)")
    db.execute("insert into cloud_customers values('salon','customer','active')")
    op='a'*32
    assert replication.reconcile_redemption(db,'salon','device',op,'customer',6)=='cancelled'
    assert replication.reconcile_redemption(db,'salon','device',op,'customer',6)=='cancelled'
    with replication.p.app.test_request_context(json={'operation_id':op,'customer_public_id':'customer','minutes':6}):
        g.device_terminal={'business_account_public_id':'salon','terminal_device_public_id':'device'}
        assert replication.reserve_minutes().get_json()['state']=='cancelled'
    # No ledger/summary tables exist: touching balances would have failed.
    assert db.execute('select count(*) from cloud_redemptions').fetchone()[0]==1


@pytest.mark.parametrize('state',['reserved','committed','cancelled'])
def test_reconcile_preserves_existing_cloud_states_and_scope(cloud,state):
    import replication
    db,_=cloud;op='b'*32
    db.execute('create table cloud_customer_minute_ledger(business_account_public_id text,terminal_device_public_id text,source_event_id text)')
    db.execute('insert into cloud_redemptions values(?,?,?,?,?,?)',('salon','device',op,'customer',6,state))
    assert replication.reconcile_redemption(db,'salon','device',op,'customer',6)==state
    with pytest.raises(ValueError):
        replication.reconcile_redemption(db,'salon','device',op,'other',6)
    assert replication.reconcile_redemption(db,'other-salon','device',op,'customer',6)=='cancelled'
    assert db.execute("select state from cloud_redemptions where tenant='salon'").fetchone()[0]==state


@pytest.mark.parametrize('remote',['cancelled','reserved','committed','offline','wrong-identity'])
def test_native_reconciliation_never_changes_minutes(till,monkeypatch,remote):
    from urllib.error import URLError
    r=importlib.import_module('pi.till-source.native_till_app.redemptions')
    op='c'*32
    with till.connection() as db:
        r.install(db)
        db.execute('insert into local_redemptions values(?,?,?,?,?)',(op,'request','shared-customer',6,'pending'))
    def send(repo,body,endpoint):
        assert endpoint=='/sync/reconcile-authorisation'
        if remote=='offline': raise URLError('offline')
        return dict(ok=True,state='cancelled' if remote=='wrong-identity' else remote,
                    operation_id=op,customer_public_id='wrong' if remote=='wrong-identity' else 'shared-customer',minutes=6)
    monkeypatch.setattr(r,'send',send)
    before=till.get_customer(1)['package_minutes']
    assert r.reconcile_pending(till)==(1 if remote=='cancelled' else 0)
    assert till.fetch_one('select state from local_redemptions')[0]==('cancelled' if remote=='cancelled' else 'pending')
    assert till.get_customer(1)['package_minutes']==before
    assert till.fetch_one('select count(*) from transactions')[0]==0
    assert till.fetch_one('select count(*) from local_sync_outbox')[0]==0


def test_reconciliation_skips_fresh_requests(till,monkeypatch):
    import time
    r=importlib.import_module('pi.till-source.native_till_app.redemptions');op='d'*32
    with till.connection() as db:
        r.install(db)
        db.execute('insert into local_redemptions values(?,?,?,?,?)',(op,'request','shared-customer',6,'pending'))
        db.execute('insert into local_redemption_diagnostics(operation_id,created_at) values(?,?)',(op,time.time()))
    monkeypatch.setattr(r,'send',lambda *a,**kw:pytest.fail('Fresh request must not be reconciled'))
    assert r.reconcile_pending(till)==0


def test_reconcile_orphan_ledger_requires_review(cloud):
    import replication
    db,_=cloud;op='e'*32
    db.execute('create table cloud_customer_minute_ledger(business_account_public_id text,terminal_device_public_id text,source_event_id text)')
    db.execute('insert into cloud_customer_minute_ledger values(?,?,?)',('salon','device',op))
    assert replication.reconcile_redemption(db,'salon','device',op,'customer',6)=='review_required'
    assert db.execute('select count(*) from cloud_redemptions').fetchone()[0]==0
