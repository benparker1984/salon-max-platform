"""Bound simulator initialization so failures identify the startup stage."""
import json
import os
import subprocess
import sys

device = sys.argv[1]
rows = json.loads(subprocess.check_output(['xcrun', 'simctl', 'list', 'devices', '-j'], timeout=30))
row = next(d for group in rows['devices'].values() for d in group if d['udid'] == device)
print('Selected simulator initial state:', row['state'], flush=True)
if row['state'] != 'Booted':
    subprocess.run(['xcrun', 'simctl', 'boot', device], check=True, timeout=60)
simulator_app = os.path.join(os.environ['DEVELOPER_DIR'], 'Applications', 'Simulator.app')
subprocess.run(['open', '-a', simulator_app, '--args', '-CurrentDeviceUDID', device], check=True, timeout=30)
subprocess.run(['xcrun', 'simctl', 'bootstatus', device, '-b'], check=True, timeout=300)
print('Simulator boot completed; starting screenshot test.', flush=True)
