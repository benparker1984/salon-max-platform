import importlib.util
import json
import sqlite3
from pathlib import Path
import pytest

spec=importlib.util.spec_from_file_location('privacy_sync',Path(__file__).resolve().parents[1]/'pi/privacy_sync.py')
worker=importlib.util.module_from_spec(spec);spec.loader.exec_module(worker)


def database(path):
    db=sqlite3.connect(path);db.row_factory=sqlite3.Row
    db.executescript('''pragma journal_mode=wal;
        create table customers(id integer primary key,customer_number text,account_number text,
          first_name text,last_name text,email text,phone text,birthday text,postal_address text,
          profile_synced_at text,is_active integer,package_minutes integer,account_balance real,cloud_public_id text);
        insert into customers values(1,'1001','1001','EraseCanary','Person','erasecanary@example.test','07712345678','1980-01-01','Private address','v1',1,47,3.5,'cus_test');
        insert into customers values(2,'1002','1002','Other','Person','other@example.test','','','','v1',1,10,0,'cus_other');
        create table transactions(id integer primary key,customer_id integer,notes text,total_amount real);
        insert into transactions values(1,1,'EraseCanary private note',30);
        create table transaction_lines(transaction_id integer,description text,minutes integer);
        insert into transaction_lines values(1,'EraseCanary note',30);
        create table local_profile_outbox(customer_number text,changes text);
        insert into local_profile_outbox values('1001','{"first_name":"EraseCanary"}');
        create table local_sync_outbox(id integer primary key,payload_json text,status text);
    ''')
    db.execute('insert into local_sync_outbox values(1,?,?)',(json.dumps({'customer_id':1,'customer_number':'1001','customer_first_name':'EraseCanary','notes':'Private address','transaction_type':'minutes_topup','minutes':4}), 'acknowledged'))
    db.commit();return db


JOB={'request_id':'test','customer_id':'cus_test','customer_number':'1001','cloud_erased_at':'v2','tenant':'salon'}


def test_replica_erasure_preserves_minutes_and_blocks_stale_forms(tmp_path):
    db=database(tmp_path/'local.db')
    worker.scrub(db,JOB);worker.scrub(db,JOB)
    row=db.execute('select * from customers where id=1').fetchone()
    assert (row['first_name'],row['email'],row['birthday'],row['postal_address'],row['is_active'])==('Deleted','','','',0)
    assert (row['package_minutes'],row['account_balance'])==(47,3.5)
    assert db.execute('select first_name from customers where id=2').fetchone()[0]=='Other'
    assert db.execute('select count(*) from local_profile_outbox').fetchone()[0]==0
    assert 'EraseCanary' not in db.execute('select payload_json from local_sync_outbox').fetchone()[0]
    assert db.execute('select total_amount from transactions').fetchone()[0]==30
    assert b'EraseCanary' not in (tmp_path/'local.db').read_bytes()
    for statement in ("update customers set first_name='Old form' where id=1",'update customers set is_active=1 where id=1',"update customers set customer_number='new' where id=1"):
        with pytest.raises(sqlite3.IntegrityError):db.execute(statement)
        db.rollback()


def test_pending_financial_write_delays_ack_but_is_not_lost(tmp_path):
    db=database(tmp_path/'pending.db')
    db.execute("update local_sync_outbox set status='pending'");db.commit()
    with pytest.raises(ValueError,match='transaction is waiting'):worker.scrub(db,JOB)
    assert db.execute('select is_active from customers where id=1').fetchone()[0]==0
    with pytest.raises(sqlite3.IntegrityError):db.execute('update customers set is_active=1 where id=1')
    db.rollback()
    assert db.execute('select package_minutes from customers where id=1').fetchone()[0]==47
    db.execute("update local_sync_outbox set status='acknowledged'");db.commit()
    worker.scrub(db,JOB)
    assert db.execute('select email from customers where id=1').fetchone()[0]==''


def test_another_business_cannot_erase_a_customer_with_same_number(tmp_path):
    db=database(tmp_path/'other-salon.db')
    db.execute('create table local_device_identity(id integer primary key,business_account_public_id text)')
    db.execute("insert into local_device_identity values(1,'other-business')");db.commit()
    with pytest.raises(ValueError,match='business does not match'):worker.scrub(db,JOB)
    row=db.execute('select first_name,is_active,package_minutes from customers where id=1').fetchone()
    assert tuple(row)==('EraseCanary',1,47)


def test_live_queue_redaction_does_not_change_session_or_financial_values():
    from dataclasses import dataclass
    import importlib
    runtime=importlib.import_module('pi.till-source.native_till_app.privacy_runtime')
    @dataclass
    class Sale:
        customer_id:int
        customer_name:str
        customer_account:str
        minutes:int
        total_amount:float
    sale=Sale(1,'EraseCanary','private',7,3.5)
    state={'bed_states':{1:{'active_sale':sale,'active_customer_name':'EraseCanary','active_customer_account':'private','time_left':123,'current_phase':'tanning'}},
           'bed_queues':{1:[{'customer_id':1,'customer_name':'EraseCanary','customer_account':'private','minutes':7},
                            {'customer_id':2,'customer_name':'Other','minutes':8}]},'sale_baskets':{1:['unsold'],2:['other']}}
    runtime.redact_runtime(state,{1})
    assert state['bed_states'][1]['time_left']==123 and state['bed_states'][1]['current_phase']=='tanning'
    assert (sale.minutes,sale.total_amount)==(7,3.5)
    assert sale.customer_name=='Deleted customer' and sale.customer_account==''
    assert state['bed_queues'][1][1]['customer_name']=='Other'
    assert 1 not in state['sale_baskets'] and state['sale_baskets'][2]==['other']
