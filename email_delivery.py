"""Hosted email transport. Provider credentials never enter salon settings or tills."""
import json
import os
import re
from urllib.request import Request, urlopen


def addresses(value):
    values=re.split(r'[,;\n]+',value or '') if isinstance(value,str) else value
    result=[]
    for raw in values:
        email=raw.strip().lower()
        if not email:continue
        if len(email)>254 or not re.fullmatch(r'[^@\s<>;,]+@[^@\s<>;,]+\.[^@\s<>;,]+',email):
            raise ValueError('Enter valid email addresses separated by commas.')
        if email not in result:result.append(email)
    if len(result)>20:raise ValueError('Use at most 20 management email addresses.')
    return result


def enabled():
    return bool(os.environ.get('SALONMAX_TRANSACTIONAL_EMAIL_KEY') and os.environ.get('SALONMAX_TRANSACTIONAL_EMAIL_FROM'))


def send(to,subject,body,*,key=None,headers=None):
    recipients=addresses(to)
    if len(recipients)!=1:raise ValueError('Each delivery must have exactly one recipient.')
    if not enabled():raise ValueError('Hosted email delivery is not configured.')
    if not subject or len(subject)>200 or '\r' in subject or '\n' in subject:raise ValueError('Enter a valid email subject.')
    message={'from':os.environ['SALONMAX_TRANSACTIONAL_EMAIL_FROM'],'to':recipients,'subject':subject,'text':body}
    reply=os.environ.get('SALONMAX_PUBLIC_SUPPORT_EMAIL','salonmaxcontrols@gmail.com')
    message['reply_to']=addresses(reply)[0]
    if headers:message['headers']=headers
    request_headers={'Authorization':'Bearer '+os.environ['SALONMAX_TRANSACTIONAL_EMAIL_KEY'],
                     'Content-Type':'application/json','User-Agent':'SalonMax/1.0 (+https://www.salonmax.co.uk)'}
    if key:request_headers['Idempotency-Key']=key
    with urlopen(Request('https://api.resend.com/emails',json.dumps(message).encode(),request_headers),timeout=12) as response:
        result=json.load(response)
    if not result.get('id'):raise ValueError('Email provider did not confirm acceptance.')
    return result['id']
