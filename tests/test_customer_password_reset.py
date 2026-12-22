import re
import json
from contextlib import nullcontext

from werkzeug.security import generate_password_hash
from test_salon_isolation import platform, tenant, other_tenant, salons


def test_email_transport_identifies_application_and_reply_address(monkeypatch):
    import salon_web as web
    monkeypatch.setenv('SALONMAX_TRANSACTIONAL_EMAIL_KEY', 'fixture-only')
    monkeypatch.setenv('SALONMAX_TRANSACTIONAL_EMAIL_FROM', 'Salon Max <accounts@example.invalid>')
    monkeypatch.setenv('SALONMAX_PUBLIC_SUPPORT_EMAIL', 'salonmaxcontrols@gmail.com')
    requests = []
    monkeypatch.setattr(web, 'urlopen', lambda request, timeout: requests.append(request) or nullcontext())
    web.send_customer_email('test@example.invalid', 'Reset fixture', 'Fixture body')
    request = requests[0]
    assert request.get_header('User-agent') == 'SalonMax/1.0 (+https://www.salonmax.co.uk)'
    message = json.loads(request.data)
    assert message['to'] == ['test@example.invalid']
    assert message['reply_to'] == 'salonmaxcontrols@gmail.com'


def test_customer_reset_expiry_replacement_reuse_and_session_revocation(platform, salons, monkeypatch):
    import salon_web as web
    app, p = platform
    current, other = salons
    email = 'reset-fixture@example.invalid'
    old_password = 'Original disposable password'
    new_password = 'Replacement disposable password'
    old_hash = generate_password_hash(old_password)
    with current['customer'].session_transaction() as state:
        identity = state['salon_account']
        state['salon_proof'] = web.digest(old_hash)
    with app.app_context():
        p.platform_execute('update web_accounts set login=?,password_hash=? where tenant=? and account_id=?',
                           (email, old_hash, current['business'], identity))
        p.platform_execute('update cloud_customers set email=? where business_account_public_id=? and customer_public_id=?',
                           (email, current['business'], current['ids'][0]))
    sent = []
    monkeypatch.setenv('SALONMAX_TRANSACTIONAL_EMAIL_KEY', 'fixture-only')
    monkeypatch.setenv('SALONMAX_TRANSACTIONAL_EMAIL_FROM', 'fixture@example.invalid')
    monkeypatch.setattr(web, 'send_customer_email', lambda recipient, subject, body: sent.append((recipient, body)))
    browser = app.test_client()
    with browser.session_transaction() as state:
        state['salon_csrf'] = 'reset-fixture'
    base = '/salon/' + current['business']
    def request_link(address=email):
        response = browser.post(base + '/customer/reset', data={'csrf': 'reset-fixture', 'email': address})
        assert response.status_code == 200
        return response
    request_link('unknown@example.invalid')
    assert not sent
    request_link()
    assert sent[-1][0] == email and '30 minutes' in sent[-1][1]
    first = re.search(r'/salon/[^/]+/activate/[A-Za-z0-9_-]+', sent[-1][1])[0]
    assert browser.get(first.replace(current['business'], other['business'])).status_code == 404
    with app.app_context():
        p.platform_execute('update web_accounts set invite_until=? where tenant=? and account_id=?',
                           ('2000-01-01T00:00:00Z', current['business'], identity))
    assert browser.get(first).status_code == 404
    request_link()
    second = re.search(r'/salon/[^/]+/activate/[A-Za-z0-9_-]+', sent[-1][1])[0]
    request_link()
    third = re.search(r'/salon/[^/]+/activate/[A-Za-z0-9_-]+', sent[-1][1])[0]
    assert browser.get(second).status_code == 404
    assert browser.post(third, data={'csrf': 'reset-fixture', 'password': new_password}).status_code == 303
    assert browser.get(third).status_code == 404
    assert current['customer'].get(base + '/').status_code == 403
    assert browser.post(base + '/customer', data={'csrf': 'reset-fixture', 'login': email,
                                                'password': old_password}).status_code == 200
    assert browser.post(base + '/customer', data={'csrf': 'reset-fixture', 'login': email,
                                                'password': new_password}).status_code == 303
    assert other['customer'].get('/salon/' + other['business'] + '/').status_code == 200
