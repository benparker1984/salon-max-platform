"""Exchange only the deletion journal with the software manager's backup PC.

Credentials stay on the paired Pi. stdout contains journal IDs, never credentials.
Acknowledgement is called only after the PC has durably saved that journal.
"""
import argparse
import http.cookiejar
import json
import shlex
import sys
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import build_opener,HTTPCookieProcessor


def main():
    parser=argparse.ArgumentParser();parser.add_argument('action',choices=('export','ack'));args=parser.parse_args()
    values={}
    for line in (Path.home()/'Salon-Max/.salonmax_systemd_env').read_text().splitlines():
        if '=' in line and not line.startswith('#'):
            key,value=line.split('=',1);parts=shlex.split(value);values[key]=parts[0] if parts else ''
    opener=build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
    origin='https://www.salonmax.co.uk'
    data=urlencode({'username':values['SALONMAX_PLATFORM_ADMIN_USERNAME'],'password':values['SALONMAX_PLATFORM_ADMIN_PASSWORD'],
                    'next':'/platform/privacy/erasure-journal.json'}).encode()
    with opener.open(origin+'/platform-login',data,timeout=30) as response:journal=json.load(response)
    if journal.get('format')!='salonmax-erasure-journal':raise ValueError('Unexpected deletion journal')
    if args.action=='export':
        print(json.dumps(journal));return
    saved=json.load(sys.stdin)
    if saved.get('format')!='salonmax-erasure-journal':raise ValueError('Invalid saved journal')
    ids=[row['request_id'] for row in saved['erasures']]
    with opener.open(origin+'/platform/privacy/journal-ack',timeout=15) as response:csrf=json.load(response)['csrf']
    with opener.open(origin+'/platform/privacy/journal-ack',urlencode({'csrf':csrf,'request_ids':json.dumps(ids)}).encode(),timeout=30) as response:
        if json.load(response).get('ok') is not True:raise ValueError('Journal acknowledgement failed')
    print('Recovery deletion journal acknowledged.')


if __name__=='__main__':main()
