"""Capture the real simulator display after demo-only native readiness checks."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

device, bundle, destination = sys.argv[1:]
output = Path(destination)
output.mkdir(parents=True, exist_ok=True)
password = os.environ['SALONMAX_DEMO_PASSWORD']
assert password
app_id = 'uk.co.salonmax.portal'

def run(args, *, env=None, timeout=90, check=True):
    return subprocess.run(args, env=env, check=check, timeout=timeout,
                          text=True, capture_output=True).stdout.strip()

run(['xcrun','simctl','install',device,bundle], timeout=120)
container = Path(run(['xcrun','simctl','get_app_container',device,app_id,'data']))
ready = container / 'Documents' / 'screenshot-ready.json'
for screen, name in [('overview','01-account-overview'),('card','02-account-card'),
                     ('courses','03-course-catalogue'),('help','04-help')]:
    run(['xcrun','simctl','terminate',device,app_id], check=False, timeout=30)
    ready.unlink(missing_ok=True)
    environment = dict(os.environ)
    environment['SIMCTL_CHILD_SALONMAX_SCREENSHOT_PASSWORD'] = password
    environment['SIMCTL_CHILD_SALONMAX_SCREENSHOT_SCREEN'] = screen
    run(['xcrun','simctl','launch',device,app_id,'-salonCode','biz_salon-max-apple-review-d'], env=environment)
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        try:
            state = json.loads(ready.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            state = {}
        if state == {'screen':screen,'state':'ready'}:
            break
        time.sleep(1)
    else:
        run(['xcrun','simctl','io',device,'screenshot','--type=png',str(output / ('diagnostic-'+screen+'.png'))])
        raise SystemExit('Native page readiness timed out: ' + screen)
    time.sleep(1.5)
    run(['xcrun','simctl','io',device,'screenshot','--type=png',str(output / (name+'.png'))])
    print('Captured native synthetic screen:', name, flush=True)
