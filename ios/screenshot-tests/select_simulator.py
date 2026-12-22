"""Select a device; let Xcode own boot, install and test lifecycle."""
import json
import os
import subprocess

def command(*args):
    return subprocess.run(args, check=True, timeout=90, capture_output=True, text=True).stdout

runtimes = json.loads(command('xcrun','simctl','list','runtimes','-j'))['runtimes']
runtime_suffix = os.environ.get('SCREENSHOT_RUNTIME', 'iOS-26-2')
runtime = next(r['identifier'] for r in runtimes if r['isAvailable'] and r['identifier'].endswith(runtime_suffix))
kind = 'com.apple.CoreSimulator.SimDeviceType.' + os.environ['DEVICE']
devices = json.loads(command('xcrun','simctl','list','devices','available','-j'))['devices'].get(runtime,[])
matches = [d for d in devices if d.get('deviceTypeIdentifier') == kind]
if matches:
    print(matches[0]['udid'])
else:
    print(command('xcrun','simctl','create','SalonMaxCapture',kind,runtime).strip())
