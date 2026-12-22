"""Add a demo-only credential to the ephemeral test runner; never print it."""
import os
import plistlib
import sys
from pathlib import Path

path = Path(sys.argv[1])
data = plistlib.loads(path.read_bytes())
password = os.environ.get('SALONMAX_DEMO_PASSWORD', '')
if not password:
    raise SystemExit('Missing encrypted demo password secret')
changed = 0

def visit(node):
    global changed
    if isinstance(node, dict):
        if 'TestBundlePath' in node and 'SalonMaxScreenshotTests' in str(node['TestBundlePath']):
            node.setdefault('EnvironmentVariables', {})['SALONMAX_DEMO_PASSWORD'] = password
            changed += 1
            return
        for value in node.values():
            visit(value)
    elif isinstance(node, list):
        for value in node:
            visit(value)

visit(data)
if not changed:
    raise SystemExit('Screenshot test target missing from run manifest')
path.write_bytes(plistlib.dumps(data))
path.chmod(0o600)
print('Prepared ephemeral demo test runner; no credential printed')
