"""Enrol the reconciled source till using the existing manager backup credentials.

No credential, cookie, token or customer detail is printed. Run preflight and
save a verified recovery backup before using --reconciled.
"""
import argparse
import http.cookiejar
import json
import shlex
import sqlite3
import subprocess
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request,build_opener,HTTPCookieProcessor


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--reconciled',action='store_true',required=True)
    parser.add_argument('--version',required=True)
    args=parser.parse_args()
    root=Path.home()/'Salon-Max'
    state=json.loads((Path.home()/'.local/share/salonmax-updater/state.json').read_text())
    companion=json.loads((root/'shared-sync-installed.json').read_text())
    if state.get('installed')!=args.version or companion.get('version')!=args.version:
        raise RuntimeError('Install and verify the native and companion versions first.')
    with sqlite3.connect(Path.home()/'till-build/till_backoffice.db') as db:
        db.row_factory=sqlite3.Row
        identity=db.execute('select * from local_device_identity order by id desc limit 1').fetchone()
        if db.execute("select 1 from local_sync_outbox where status!='acknowledged' limit 1").fetchone():
            raise RuntimeError('Wait for pending sales to sync before initial reconciliation.')
    values={}
    for line in (root/'.salonmax_systemd_env').read_text().splitlines():
        if '=' in line and not line.startswith('#'):
            key,value=line.split('=',1)
            pieces=shlex.split(value)
            values[key]=pieces[0] if pieces else ''
    origin='https://www.salonmax.co.uk'
    path='/platform/business/'+identity['business_account_public_id']+'/shared-sync'
    opener=build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
    credentials=urlencode({'username':values['SALONMAX_PLATFORM_ADMIN_USERNAME'],
        'password':values['SALONMAX_PLATFORM_ADMIN_PASSWORD'],'next':path}).encode()
    with opener.open(origin+'/platform-login',credentials,timeout=30) as response:
        current=json.load(response)
    body=json.dumps({'csrf':current['csrf'],'seed_device':identity['terminal_device_public_id'],
                     'reconciled':True}).encode()
    with opener.open(Request(origin+path,data=body,headers={'Content-Type':'application/json'}),timeout=30) as response:
        result=json.load(response)
    if result.get('ok') is not True:
        raise RuntimeError('Shared sync enrolment was not acknowledged.')
    # The canonical client now owns the course catalogue; avoid legacy writers.
    subprocess.run(['systemctl','--user','stop','salonmax-course-sync.timer','salonmax-course-sync.service'],check=True)
    subprocess.run(['systemctl','--user','disable','salonmax-course-sync.timer'],check=True,capture_output=True)
    print('Source till enrolled; legacy course writer disabled. Verify shared-record convergence next.')


if __name__=='__main__':
    main()
