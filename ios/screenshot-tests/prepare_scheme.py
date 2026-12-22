"""Configure only the generated ephemeral test scheme; never print credentials."""
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

path = Path(sys.argv[1])
assert path.name == 'ScreenshotCapture.xcscheme'
password = os.environ['SALONMAX_DEMO_PASSWORD']
assert password
tree = ET.parse(path)
action = tree.getroot().find('TestAction')
assert action is not None
action.set('shouldUseLaunchSchemeArgsEnv','NO')
environment = action.find('EnvironmentVariables')
if environment is None:
    environment = ET.SubElement(action,'EnvironmentVariables')
ET.SubElement(environment,'EnvironmentVariable',key='SALONMAX_DEMO_PASSWORD',value=password,isEnabled='YES')
tree.write(path,encoding='utf-8',xml_declaration=True)
path.chmod(0o600)
print('Configured temporary screenshot test scheme; credential not displayed.')
