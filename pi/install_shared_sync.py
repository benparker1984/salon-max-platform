"""Install profile/live-page support after the managed native client is current.

Does not stop/restart the till, change customer balances or enable Ground Hog.
"""
import argparse
import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
from datetime import datetime,timezone
from pathlib import Path


def patch_base(text):
    if 'data-live-backoffice' in text:
        return text
    marker='{% block content %}{% endblock %}'
    if text.count(marker)!=1 or text.count('<div class="shell">')!=1:
        raise ValueError('Unexpected back-office template; inspect it before applying this patch.')
    text=text.replace('</head>','<script src="{{ url_for(\'static\',filename=\'customer-live.js\') }}" defer></script>\n</head>',1)
    text=text.replace('<div class="shell">','<div class="shell" data-live-backoffice="true">',1)
    return text.replace(marker,'<p data-live-status role="status" aria-live="polite"></p>\n<div data-live-region="backoffice-content">'+marker+'</div>')


def patch_account_labels(text):
    return text.replace('{{ customer.customer_number }}',
        "{% if customer.cloud_public_id and customer.cloud_public_id.startswith('pending_') %}Pending sync{% else %}{{ customer.account_number or customer.customer_number }}{% endif %}")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--version',required=True)
    parser.add_argument('--stage-root',type=Path,default=Path.home()/'Salon-Max/deploy-sync')
    args=parser.parse_args()
    state=json.loads((Path.home()/'.local/share/salonmax-updater/state.json').read_text())
    if state.get('installed')!=args.version:
        raise RuntimeError('Wait for the managed native client to install before updating its companion services.')
    root=Path.home()/'Salon-Max'
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    database=Path.home()/'till-build/till_backoffice.db'
    with sqlite3.connect(database) as db:
        if db.execute('select count(*) from local_profile_outbox').fetchone()[0]:
            raise RuntimeError('Resolve the pending customer edits before changing the profile worker.')
    base=root/'templates/base.html'
    updated=patch_base(base.read_text())
    profile=args.stage_root/'profile_sync.py'
    compile(profile.read_bytes(),str(profile),'exec')
    subprocess.run(['systemctl','--user','stop','salonmax-profile-sync.timer','salonmax-profile-sync.service'],check=True)
    try:
        for source,destination in ((profile,root/'profile_sync.py'),(args.stage_root/'customer-live.js',root/'static/customer-live.js')):
            if destination.exists():
                backup=destination.with_name(destination.name+'.before-shared-'+stamp)
                shutil.copy2(destination,backup)
                backup.chmod(0o600)
            staged=destination.with_name(destination.name+'.shared-next')
            shutil.copyfile(source,staged)
            os.replace(staged,destination)
        shutil.copy2(base,base.with_name(base.name+'.before-shared-'+stamp))
        staged=base.with_name(base.name+'.shared-next')
        staged.write_text(updated)
        os.replace(staged,base)
        for name in ('customers.html','customer_detail.html'):
            template=root/'templates'/name
            before=template.read_text()
            after=patch_account_labels(before)
            if after!=before:
                shutil.copy2(template,template.with_name(template.name+'.before-shared-'+stamp))
                staged=template.with_name(template.name+'.shared-next')
                staged.write_text(after)
                os.replace(staged,template)
        spec=importlib.util.spec_from_file_location('installed_profile_sync',root/'profile_sync.py')
        module=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with sqlite3.connect(database) as db:
            db.row_factory=sqlite3.Row
            module.install(db)
            db.commit()
        (root/'shared-sync-installed.json').write_text(json.dumps({'version':args.version,'installed_at':stamp}))
    finally:
        subprocess.run(['systemctl','--user','start','salonmax-profile-sync.timer'],check=True)
    subprocess.run(['sudo','-n','systemctl','restart','salonmax-backoffice.service'],check=True)
    print('Profile sync and live back-office refresh installed; till service left running.')


if __name__=='__main__':
    main()
