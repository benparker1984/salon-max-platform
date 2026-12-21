"""Install the common Pi controls and the outbound-only owner back-office relay."""
import argparse
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from install_privacy_sync import restart_backoffice


def patch_business(source):
    if 'data-app-branding' not in source:
        marker='<h1>Business Settings</h1>'
        if source.count(marker)!=1:raise ValueError('Inspect the business heading before patching')
        source=source.replace(marker,marker+'\n<p><a data-app-branding href="https://www.salonmax.co.uk/salon/{{ salon_tenant }}/app-branding">Customer App Branding &amp; Promotions</a></p>',1)
    if 'data-customer-qr' not in source:
        marker='<h1>Business Settings</h1>'
        if source.count(marker)!=1:raise ValueError('Inspect the business heading before patching')
        source=source.replace(marker,marker+'\n<p><a data-customer-qr href="https://www.salonmax.co.uk/salon/{{ salon_tenant }}/customer-qr">Customer app QR code</a></p>',1)
    if 'business_settings_extra.html' not in source:
        marker='        </form>'
        if source.count(marker)!=1:raise ValueError('Inspect the business form before patching')
        source=source.replace(marker,"            {% include 'business_settings_extra.html' %}\n"+marker,1)
    source=source.replace('value="{{ settings.smtp_password }}"','value="" placeholder="Leave blank to keep the current password" autocomplete="new-password"')
    if 'data-salon-structure' not in source:
        marker='<h1>Business Settings</h1>'
        links='''<p data-salon-structure><a href="https://www.salonmax.co.uk/salon/{{ salon_tenant }}/shared-settings?kind=sites">Sites</a> ·
<a href="https://www.salonmax.co.uk/salon/{{ salon_tenant }}/shared-settings?kind=devices">Bed Devices</a></p>'''
        if source.count(marker)!=1:raise ValueError('Inspect the business heading before patching')
        source=source.replace(marker,marker+'\n'+links,1)
    return source


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--stage-root',type=Path,required=True);args=parser.parse_args()
    root=Path.home()/'Salon-Max';stage=args.stage_root
    application=root/'app.py';code=application.read_text()
    if '_install_unified_backoffice' not in code:
        marker='if __name__ == "__main__":'
        if code.count(marker)!=1:raise ValueError('Inspect the app entry point')
        code=code.replace(marker,'from unified_backoffice_web import install as _install_unified_backoffice\n_install_unified_backoffice(app,get_db)\n\n'+marker,1)
    base=(root/'templates/base.html').read_text()
    if 'data-marketing-insights' not in base:
        if base.count('</nav>')!=1:raise ValueError('Inspect the existing navigation')
        base=base.replace('</nav>','<a data-marketing-insights href="https://www.salonmax.co.uk/salon/{{ salon_tenant }}/marketing-insights">Marketing Insights</a>\n</nav>',1)
    if 'data-salon-marketing' not in base:
        marker='<a href="{{ url_for(\'reports\') }}">Reports</a>'
        if base.count(marker)!=1:raise ValueError('Inspect the reports menu before patching')
        base=base.replace(marker,marker+'''\n<a data-salon-marketing href="https://www.salonmax.co.uk/salon/{{ salon_tenant }}/marketing">Marketing</a>''',1)
    business=patch_business((root/'templates/business_settings.html').read_text())
    store=(root/'templates/store.html').read_text()
    if 'data-product-groups' not in store:
        marker='{% block content %}'
        store=store.replace(marker,marker+'''<div class="panel"><a data-product-groups href="https://www.salonmax.co.uk/salon/{{ salon_tenant }}/shared-settings?kind=product_groups">Manage shared Product Groups</a></div>''',1)
    for name,updated in [('base.html',base),('business_settings.html',business),('store.html',store)]:
        previous=(root/'templates'/name).read_text()
        for attribute in ('name','href','action'):
            old=set(re.findall(attribute+r'="([^"]*)"',previous))
            new=set(re.findall(attribute+r'="([^"]*)"',updated))
            if not old.issubset(new):raise ValueError('An existing '+attribute+' was lost from '+name)
    destinations={application:code,root/'templates/base.html':base,root/'templates/business_settings.html':business,root/'templates/store.html':store}
    for name in ('backoffice_relay_worker.py','backoffice_relay_protocol.py','unified_backoffice_web.py','shared_images.py'):
        value=(stage/name).read_text();compile(value,name,'exec');destinations[root/name]=value
    destinations[root/'templates/business_settings_extra.html']=(stage/'business_settings_extra.html').read_text()
    destinations[root/'static/customer-live.js']=(stage/'customer-live.js').read_text()
    compile(code,str(application),'exec')
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ');backup=root/'ops/unified-office-rollback'/stamp;backup.mkdir(parents=True)
    manifest={}
    for destination,text in destinations.items():
        if destination.exists():
            previous=backup/destination.relative_to(root);previous.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(destination,previous)
        temporary=destination.with_name(destination.name+'.unified-next');temporary.write_text(text);temporary.chmod(0o600);os.replace(temporary,destination)
        manifest[str(destination.relative_to(root))]=hashlib.sha256(destination.read_bytes()).hexdigest()
    (backup/'installed.json').write_text(json.dumps(manifest,indent=2))
    unit=Path.home()/'.config/systemd/user/salonmax-backoffice-relay.service';unit.parent.mkdir(parents=True,exist_ok=True)
    unit.write_text('[Unit]\nDescription=Salon Max authenticated owner back office relay\nAfter=network-online.target\n\n[Service]\n'
                    'Type=simple\nWorkingDirectory='+str(root)+'\nExecStart=/usr/bin/python3 '+str(root/'backoffice_relay_worker.py')+
                    '\nRestart=always\nRestartSec=5\nUMask=0077\nNice=10\n\n[Install]\nWantedBy=default.target\n')
    restart_backoffice(application)
    subprocess.run(['systemctl','--user','daemon-reload'],check=True)
    subprocess.run(['systemctl','--user','enable','--now','salonmax-backoffice-relay.service'],check=True)
    subprocess.run(['systemctl','--user','restart','salonmax-backoffice-relay.service'],check=True)
    print('Unified Pi controls and outbound back-office relay installed; native till and beds left running.')


if __name__=='__main__':main()
