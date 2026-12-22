"""Validate the synthetic login and save Apple's unpublished review access securely."""
import base64
import http.cookiejar
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils

VERSION = 'db72d450-b1bc-46e3-8058-ba3fe18c2f87'
DEMO = 'biz_salon-max-apple-review-d'
password = os.environ['DEMO_PASSWORD']
assert password

class LoginForm(HTMLParser):
    csrf = None
    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == 'input' and attrs.get('name') == 'csrf':
            self.csrf = attrs.get('value')

opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
opener.addheaders = [('User-Agent','SalonMax/1.0 (+https://www.salonmax.co.uk)')]
url = f'https://www.salonmax.co.uk/salon/{DEMO}/customer'
with opener.open(url, timeout=45) as response:
    form = LoginForm()
    form.feed(response.read().decode())
assert form.csrf, 'Demo login form unavailable'
payload = urllib.parse.urlencode({'login':'apple-review@example.com','password':password,'csrf':form.csrf}).encode()
with opener.open(url, data=payload, timeout=45) as response:
    page = response.read().decode()
    assert response.url == f'https://www.salonmax.co.uk/salon/{DEMO}/'
    assert 'Alex Reviewer' in page and '60 available' in page, 'Synthetic demo login not confirmed'
print('Synthetic Alex Reviewer login and 60-minute balance validated.')

def api(path, data=None, method=None):
    enc = lambda raw: base64.urlsafe_b64encode(raw).rstrip(b'=')
    now = int(time.time())
    message = enc(json.dumps({'alg':'ES256','kid':os.environ['ASC_KEY_ID'],'typ':'JWT'}).encode()) + b'.' + enc(
        json.dumps({'iss':os.environ['ASC_ISSUER_ID'],'iat':now,'exp':now+600,'aud':'appstoreconnect-v1'}).encode())
    key = serialization.load_pem_private_key(os.environ['ASC_PRIVATE_KEY'].encode(), None)
    r,s = utils.decode_dss_signature(key.sign(message, ec.ECDSA(hashes.SHA256())))
    token = (message+b'.'+enc(r.to_bytes(32,'big')+s.to_bytes(32,'big'))).decode()
    request = urllib.request.Request('https://api.appstoreconnect.apple.com/v1/'+path,
        data=json.dumps(data).encode() if data is not None else None, method=method,
        headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(request,timeout=45) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        # Do not log request/response bodies containing credentials.
        raise RuntimeError(f'Apple metadata request failed: HTTP {error.code}') from None

notes = '''On a fresh installation enter salon code biz_salon-max-apple-review-d, or scan the attached salon QR. This links the app to Salon Max Apple Review Demo. Sign in using the supplied review credentials.

Alex Reviewer, account 1001, has 60 synthetic minutes. Review the balance, personal account QR card, course catalogue, pending pay-at-salon course request, preferences, Help and Privacy. There are no real tanning visits in the demo.

The isolated demo has no physical till or connected Stripe account. Production salons can enable Stripe payment for physical salon services. Purchases do not unlock digital content, and the app does not operate tanning equipment.

Support: salonmaxcontrols@gmail.com. Privacy: https://www.salonmax.co.uk/salon/privacy .'''
attributes = {'contactFirstName':'Ben','contactLastName':'Parker','contactPhone':'+447780119343',
    'contactEmail':'salonmaxcontrols@gmail.com','demoAccountRequired':True,
    'demoAccountName':'apple-review@example.com','demoAccountPassword':password,'notes':notes}
existing = api(f'appStoreVersions/{VERSION}/appStoreReviewDetail').get('data')
if existing:
    result = api('appStoreReviewDetails/'+existing['id'], {'data': {'type':'appStoreReviewDetails',
                 'id':existing['id'],'attributes':attributes}}, 'PATCH')
else:
    result = api('appStoreReviewDetails', {'data': {'type':'appStoreReviewDetails','attributes':attributes,
        'relationships': {'appStoreVersion': {'data': {'type':'appStoreVersions','id':VERSION}}}}}, 'POST')
assert result['data']['attributes']['demoAccountName'] == 'apple-review@example.com'
print('Unpublished Apple review contact, instructions and demo credentials saved. No submission created.')
