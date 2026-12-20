"""Install tested privacy/profile workers without restarting the till or hardware."""
import argparse
import os
import shutil
import subprocess
import sqlite3
import re
import signal
import time
import getpass
from pathlib import Path


def restart_backoffice(application):
    unit='salonmax-backoffice.service'
    def properties():
        raw=subprocess.check_output(['systemctl','show',unit,'-p','User','-p','MainPID','-p','Restart'],text=True)
        return dict(line.split('=',1) for line in raw.splitlines() if '=' in line)
    state=properties();pid=int(state.get('MainPID','0'))
    if state.get('User')!=getpass.getuser() or state.get('Restart')!='always' or pid<=0:
        raise RuntimeError('An administrator must reload the back-office service; automatic owned-process restart is not safe here.')
    process=Path('/proc')/str(pid)
    arguments=process.joinpath('cmdline').read_bytes().split(b'\0')
    expected=str(application).encode()
    if (process.stat().st_uid!=os.getuid() or not (expected in arguments or
            (application.name.encode() in arguments and process.joinpath('cwd').resolve()==application.parent.resolve()))):
        raise RuntimeError('The back-office process identity changed; refusing to signal it.')
    # This service is owned by the installing user and has Restart=always.
    # Signal only that process; no sudo password or native-till restart is needed.
    descriptor=os.pidfd_open(pid)
    try:signal.pidfd_send_signal(descriptor,signal.SIGTERM)
    finally:os.close(descriptor)
    deadline=time.monotonic()+20
    while time.monotonic()<deadline:
        current=properties()
        if int(current.get('MainPID','0')) not in (0,pid):return
        time.sleep(0.5)
    raise RuntimeError('Back office has not restarted; inspect its service before continuing.')


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--stage-root',type=Path,default=Path.home()/'Salon-Max/deploy-privacy');args=parser.parse_args()
    root=Path.home()/'Salon-Max'
    destinations={'profile_sync.py':root/'profile_sync.py','privacy_sync.py':root/'privacy_sync.py',
                  'privacy_redaction.py':root/'privacy_redaction.py','privacy_journal.py':root/'ops/privacy_journal.py',
                  'create_backup_bundle.py':root/'ops/create_backup_bundle.py',
                  'privacy_web.py':root/'privacy_web.py',
                  'replay_erasure_journal.py':root/'ops/replay_erasure_journal.py',
                  'customer-live.js':root/'static/customer-live.js'}
    for name in destinations:
        if name.endswith('.py'):compile((args.stage_root/name).read_bytes(),name,'exec')
    with sqlite3.connect(Path.home()/'till-build/till_backoffice.db') as db:
        tenant=db.execute('select business_account_public_id from local_device_identity order by id desc limit 1').fetchone()[0]
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',tenant):raise ValueError('Invalid paired salon identity')
    base=root/'templates/base.html'
    template=base.read_text()
    if 'data-privacy-requests' not in template:
        if template.count('<nav class="nav">')!=1:raise ValueError('Inspect the back-office navigation before patching')
        template=template.replace('<nav class="nav">','<nav class="nav">\n<a data-privacy-requests href="https://www.salonmax.co.uk/salon/'+tenant+'/privacy-requests">Privacy requests</a>',1)
    if 'data-privacy-revision' not in template:
        if template.count('data-live-backoffice="true"')!=1:raise ValueError('Install live back-office support first')
        template=template.replace('data-live-backoffice="true"','data-live-backoffice="true" data-privacy-revision="{{ privacy_revision }}"',1)
    if "v='privacy2'" not in template:
        template=template.replace("filename='customer-live.js'","filename='customer-live.js',v='privacy2'",1)
    application=root/'app.py';code=application.read_text()
    if '_install_privacy_web' not in code:
        marker='if __name__ == "__main__":'
        if code.count(marker)!=1:raise ValueError('Inspect the back-office entry point before patching')
        code=code.replace(marker,'from privacy_web import install as _install_privacy_web\n_install_privacy_web(app)\n\n'+marker,1)
    compile(code,str(application),'exec')
    subprocess.run(['systemctl','--user','stop','salonmax-profile-sync.timer','salonmax-profile-sync.service'],check=True)
    try:
        for name,destination in destinations.items():
            destination.parent.mkdir(parents=True,exist_ok=True)
            temporary=destination.with_name(destination.name+'.privacy-next')
            shutil.copyfile(args.stage_root/name,temporary);temporary.chmod(0o600);os.replace(temporary,destination)
        # The backup command imports the same small, audited scrub module.
        for name in ('privacy_sync.py','privacy_redaction.py'):
            shutil.copyfile(root/name,root/'ops'/name)
        temporary=base.with_name(base.name+'.privacy-next');temporary.write_text(template);os.replace(temporary,base)
        temporary=application.with_name(application.name+'.privacy-next');temporary.write_text(code);os.replace(temporary,application)
    finally:
        subprocess.run(['systemctl','--user','start','salonmax-profile-sync.timer'],check=True)
    restart_backoffice(application)
    print('Privacy workers installed; back office refreshed. Native till and hardware left running.')


if __name__=='__main__':main()
