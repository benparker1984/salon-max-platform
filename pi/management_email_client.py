"""Send reports via the authenticated cloud; no email-provider key on the till."""
import hashlib
import json
from urllib.request import Request,urlopen
from urllib.error import HTTPError


def send(subject,body):
    if subject.startswith('Shift Summary'):
        return True,'Cash-up report will be sent by the hosted email worker after the till syncs.'
    from backoffice_relay_worker import Worker
    try:
        address,headers=Worker().credentials()
        address=address.rsplit('/backoffice/relay',1)[0]+'/email/management'
        operation=hashlib.sha256((subject+'\n'+body).encode()).hexdigest()
        data=json.dumps(dict(subject=subject,body=body,operation_id=operation)).encode()
        try:response=urlopen(Request(address,data=data,headers=headers),timeout=25)
        except HTTPError as error:response=error
        with response:result=json.load(response)
        return bool(result.get('ok')),result.get('message','Cloud email request could not be confirmed.')
    except Exception:
        return False,'Cloud email request could not be confirmed. Check Email delivery history before sending again.'
