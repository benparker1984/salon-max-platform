"""Compare all shared data without changing local records or financial balances."""
import argparse
import importlib
import json
import sqlite3
import sys
import uuid
from pathlib import Path
from urllib.request import Request,urlopen


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--database',type=Path,default=Path.home()/'till-build/till_backoffice.db')
    args=parser.parse_args()
    state=json.loads((Path.home()/'.local/share/salonmax-updater/state.json').read_text())
    sys.path.insert(0,str(Path.home()/'.local/share/salonmax-updater/releases'/state['installed']))
    shared=importlib.import_module('native_till_app.shared_state')
    with sqlite3.connect(args.database.as_uri()+'?mode=ro',uri=True,timeout=20) as db:
        db.row_factory=sqlite3.Row
        identity=db.execute('select * from local_device_identity order by id desc limit 1').fetchone()
        lease=db.execute('select signed_token from local_licence_lease order by id desc limit 1').fetchone()
        base=db.execute('select sync_api_base_url from business_settings where id=1').fetchone()[0].rstrip('/')
        if not base.startswith('https://'):
            raise ValueError('Audit requires the paired HTTPS service.')
        headers={'X-SalonMax-Business-Id':identity['business_account_public_id'],
            'X-SalonMax-Device-Id':identity['terminal_device_public_id'],'Authorization':'Bearer '+lease['signed_token'],
            'Content-Type':'application/json'}
        def request(path,body=None):
            data=None if body is None else json.dumps(body).encode()
            with urlopen(Request(base+path,data=data,headers=headers),timeout=20) as response:
                value=json.load(response)
            if value.get('ok') is not True:
                raise ValueError('Audit request was not acknowledged.')
            return value
        remote=request('/sync/shared-state',{'operation_id':uuid.uuid4().hex,'edits':[]})
        expected={(r['kind'],r['key']):r['payload'] for r in remote['records']}
        actual={key:value[1] for key,value in shared.records(db).items()}
        differences=[]
        for key in sorted(actual.keys()|expected.keys()):
            if actual.get(key)!=expected.get(key):
                fields=sorted(f for f in (actual.get(key,{})|expected.get(key,{})) if actual.get(key,{}).get(f)!=expected.get(key,{}).get(f))
                differences.append({'kind':key[0],'key':key[1],'fields':fields or ['record presence']})
        customer_state=request('/sync/customer-state')['data']['customers']
        profiles={r['customer_public_id']:r for r in customer_state}
        customers=db.execute('select * from customers').fetchall()
        for row in customers:
            cloud=profiles.get(row['cloud_public_id'])
            if not cloud:
                differences.append({'kind':'customer','number':row['customer_number'],'fields':['identity']})
                continue
            fields=[f for f in ('first_name','last_name','email','phone','birthday','postal_address','customer_number','account_number')
                    if str(row[f] or '')!=str(cloud[f] or '')]
            if row['package_minutes']!=cloud['minutes_available']:fields.append('minutes')
            if round(float(row['account_balance']),2)!=round(float(cloud['current_balance']),2):fields.append('balance')
            if bool(row['is_active'])!=(cloud['status']=='active'):fields.append('archive status')
            if fields:differences.append({'kind':'customer','number':row['customer_number'],'fields':fields})
        counts={kind:sum(key[0]==kind for key in actual) for kind in shared.FIELDS}
        pending={}
        for name,where in (('local_sync_outbox'," where status!='acknowledged'"),('local_profile_outbox',''),('replica_pending','')):
            pending[name]=db.execute('select count(*) from '+name+where).fetchone()[0]
        health=db.execute('select last_success,error from replica_health where id=1').fetchone()
        print(json.dumps({'installed_version':state['installed'],'shared_records':counts,
            'local_customers':len(customers),'cloud_customers':len(customer_state),
            'total_minutes':sum(r['package_minutes'] for r in customers),'pending':pending,
            'replica_health':dict(health) if health else None,'differences':differences},indent=2))
        return 0 if not differences and not any(pending.values()) else 1


if __name__=='__main__':
    raise SystemExit(main())
