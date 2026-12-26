"""Online, salon-scoped customer card identification. Never authorises a sale."""
from __future__ import annotations

import json
import uuid
import re
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


class ScanError(ValueError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def scan_context(repo, session):
    """Recheck the actual staff and drawer, including after an asynchronous lookup."""
    if session.staff_row is None or session.till_session is None:
        raise ScanError("Sign in and open the till before scanning a customer card.")
    staff_id, drawer_id = int(session.staff_row['id']), int(session.till_session.id)
    staff = repo.fetch_one('select role,is_active from staff_users where id=?', (staff_id,))
    drawer = repo.fetch_one('select status from till_sessions where id=?', (drawer_id,))
    identity = repo.local_device_identity()
    if (not staff or not staff['is_active'] or str(staff['role']).strip().lower() not in ('staff', 'manager', 'owner')
            or not drawer or drawer['status'] != 'open' or not identity):
        raise ScanError("Your staff session is no longer available. Sign in again.")
    return (staff_id, drawer_id, identity['business_account_public_id'], identity['terminal_device_public_id'])


def local_customer(repo, public_id):
    rows = repo.fetch_all('select id,is_active from customers where cloud_public_id=?', (public_id,))
    if len(rows) != 1 or not rows[0]['is_active']:
        raise ScanError("This account is unavailable on this till. Check customer sync or search manually.")
    return int(rows[0]['id'])


def resolve_card(repo, raw, refresh_customers=None):
    identity, lease = repo.local_device_identity(), repo.current_licence_lease()
    base = str(repo.sync_settings().get('sync_api_base_url') or '').rstrip('/')
    if (base != 'https://www.salonmax.co.uk/v1' or not identity or not lease
            or not lease['signed_token'] or not identity['business_account_public_id']
            or not identity['terminal_device_public_id']):
        raise ScanError("Customer QR scanning needs an online, paired Salon Max till.")
    try:
        if not isinstance(raw, str) or len(raw) > 1000:
            raise ValueError()
        card = json.loads(raw)
        if (not isinstance(card, dict) or set(card) != {'type', 'version', 'business', 'code'}
                or card['type'] != 'salonmax-account' or type(card['version']) is not int
                or card['version'] != 1 or not isinstance(card['code'], str)
                or not re.fullmatch(r'[A-Za-z0-9_-]{43}', card['code'])):
            raise ValueError()
    except (ValueError, TypeError):
        raise ScanError("Scan a customer account QR from the Salon Max app.") from None
    if card['business'] != identity['business_account_public_id']:
        raise ScanError("This customer card belongs to another salon.")
    request = Request(base + '/customers/account-card/resolve',
        data=json.dumps({'qr': raw,'scan_id':uuid.uuid4().hex}).encode(), headers={
            'Content-Type': 'application/json',
            'X-SalonMax-Business-Id': identity['business_account_public_id'],
            'X-SalonMax-Device-Id': identity['terminal_device_public_id'],
            'Authorization': 'Bearer ' + lease['signed_token']})
    try:
        with build_opener(NoRedirect()).open(request, timeout=10) as response:
            payload = json.loads(response.read(8193))
        if not isinstance(payload, dict) or not isinstance(payload.get('data'), dict):
            raise ValueError()
        public_id = payload['data']['customer_public_id']
        if (payload.get('ok') is not True or payload.get('identification_only') is not True
                or not isinstance(public_id, str) or not public_id or len(public_id) > 200):
            raise ValueError()
    except HTTPError as exc:
        if exc.code == 404:
            raise ScanError("This customer card has expired, been replaced or is unavailable.") from None
        if exc.code in (401, 403):
            raise ScanError("The card or till is not authorised for this salon. Check pairing and sign-in.") from None
        raise ScanError("The card could not be checked. Try again or search manually.") from None
    except (URLError, OSError, ValueError, KeyError, TypeError):
        raise ScanError("Cannot check this card online. Check the connection or search manually.") from None
    try:
        local_customer(repo, public_id)
    except ScanError:
        if refresh_customers is not None:
            try:
                refresh_customers(repo)
            except Exception:
                raise ScanError("Customer sync is unavailable. Try again or search manually.") from None
        local_customer(repo, public_id)
    return public_id
