"""Install the owner-maintenance service without touching the native till."""
import argparse,hashlib,json,os,shutil,subprocess,sys
from datetime import datetime,timezone
from pathlib import Path


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--stage-root',type=Path,required=True)
    args=parser.parse_args();root=Path.home()/'Salon-Max';stage=args.stage_root
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    rollback=root/'ops/independent-maintenance-rollback'/stamp;rollback.mkdir(parents=True,mode=0o700)
    destinations={root/'maintenance_agent.py':stage/'maintenance_agent.py',root/'maintenance_restart.py':stage/'install_privacy_sync.py'}
    for target,source in destinations.items():
        text=source.read_text();compile(text,str(target),'exec')
        if target.exists():shutil.copy2(target,rollback/target.name)
        temporary=target.with_suffix('.next');temporary.write_text(text);temporary.chmod(0o600);os.replace(temporary,target)
    base=root/'templates/base.html';source=base.read_text()
    if 'backoffice-controls.js' not in source:
        source=source.replace('</head>','<script src="/static/backoffice-controls.js?v=independent1" defer></script>\n</head>',1)
    if 'data-till-support' not in source:
        marker='</nav>'
        if source.count(marker)!=1:raise RuntimeError('Review the existing navigation before patching.')
        updated=source.replace(marker,'<a data-till-support href="https://www.salonmax.co.uk/salon/{{ salon_tenant }}/till-support">Till Support</a>\n'+marker,1)
        source=updated
    if source!=base.read_text():
        shutil.copy2(base,rollback/'base.html');temporary=base.with_suffix('.next');temporary.write_text(source);temporary.chmod(0o600);os.replace(temporary,base)
    for name in ('customer-live.js','backoffice-controls.js'):
        target=root/'static'/name
        if target.exists():shutil.copy2(target,rollback/name)
        temporary=target.with_suffix('.next');shutil.copy2(stage/name,temporary);temporary.chmod(0o600);os.replace(temporary,target)
    # Cache only the current, already-issued device connection, separately from
    # the trading DB. A DB fault must not also disable maintenance authentication.
    sys.path.insert(0,str(root))
    from maintenance_agent import credentials
    credentials()
    from maintenance_restart import restart_backoffice
    restart_backoffice(root/'app.py')
    unit=Path.home()/'.config/systemd/user/salonmax-maintenance.service';unit.parent.mkdir(parents=True,exist_ok=True)
    recovery_unit=unit.with_name('salonmax-backoffice-recovery.service')
    recovery_unit.write_text('[Unit]\nDescription=Owner-requested Salon Max back office recovery\nAfter=network-online.target\n\n[Service]\nType=simple\nWorkingDirectory='+str(root)+
        '\nEnvironmentFile=-'+str(root/'.salonmax_systemd_env')+'\nExecCondition=/usr/bin/python3 '+str(root/'maintenance_agent.py')+
        ' --can-start-backoffice\nExecStart=/usr/bin/python3 '+str(root/'app.py')+'\nRestart=on-failure\nRestartSec=5\nUMask=0077\nNoNewPrivileges=true\n')
    unit.write_text('[Unit]\nDescription=Salon Max independent owner maintenance\nAfter=network-online.target\n\n[Service]\nType=simple\nWorkingDirectory='+str(root)+
        '\nExecStart=/usr/bin/python3 '+str(root/'maintenance_agent.py')+'\nRestart=always\nRestartSec=10\nUMask=0077\nNoNewPrivileges=true\nNice=10\n\n[Install]\nWantedBy=default.target\n')
    subprocess.run(['systemctl','--user','daemon-reload'],check=True)
    subprocess.run(['systemctl','--user','enable','--now','salonmax-maintenance.service'],check=True)
    subprocess.run(['systemctl','--user','restart','salonmax-maintenance.service'],check=True)
    (rollback/'installed.json').write_text(json.dumps({str(t.relative_to(root)):hashlib.sha256(t.read_bytes()).hexdigest() for t in destinations},indent=2))
    print('Independent maintenance installed. Native till, tanning sessions and local database were not restarted or edited.')


if __name__=='__main__':main()
