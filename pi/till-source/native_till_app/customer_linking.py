"""Staff-controlled app linking; network work is dispatched by the till UI."""
import base64
import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from .customer_scan import NoRedirect, ScanError, scan_context


def call(repo, body):
    identity, lease = repo.local_device_identity(), repo.current_licence_lease()
    base = str(repo.sync_settings().get('sync_api_base_url') or '').rstrip('/')
    if base != 'https://www.salonmax.co.uk/v1' or not identity or not lease or not lease['signed_token']:
        raise ScanError('App linking needs an online, paired Salon Max till.')
    request = Request(base + '/customers/app-link', data=json.dumps(body).encode(), headers={
        'Content-Type':'application/json', 'Authorization':'Bearer ' + lease['signed_token'],
        'X-SalonMax-Business-Id':identity['business_account_public_id'],
        'X-SalonMax-Device-Id':identity['terminal_device_public_id']})
    try:
        with build_opener(NoRedirect()).open(request, timeout=10) as response:
            raw = response.read(131073)
        if len(raw) > 131072:
            raise ValueError()
        result = json.loads(raw)
        if not isinstance(result, dict) or result.get('ok') is not True:
            raise ValueError()
        return result
    except HTTPError as error:
        messages = {403:'An active staff PIN and paired till are required.',
                    404:'This account or linking code is unavailable for this till.',
                    409:'This account is already linked, or its date of birth is missing or does not match. Review the details in back office.',
                    410:'This linking QR expired or was replaced. Generate a new code.',
                    429:'Too many PIN attempts. Wait before trying again.'}
        raise ScanError(messages.get(error.code, 'Unable to link this account. Check the pending request in the back office.')) from None
    except (URLError, OSError, ValueError, KeyError, TypeError):
        raise ScanError('Unable to check app linking online. Check the connection and try again.') from None


def show_dialog(parent, repo, staff_session, customer_id, background):
    from .app import Qt, QPixmap, QCheckBox, QDialog, QLabel, QLineEdit, QMessageBox, QPushButton, QVBoxLayout
    context = scan_context(repo, staff_session)
    customer = repo.get_customer(customer_id)
    if not customer or not customer['is_active'] or not customer['cloud_public_id'] or str(customer['cloud_public_id']).startswith('pending_'):
        raise ScanError('Sync this customer to the cloud before linking their app.')
    cid = customer['cloud_public_id']
    dialog = QDialog(parent)
    dialog.setWindowTitle('Link customer app')
    dialog.resize(560, 720)
    layout = QVBoxLayout(dialog)
    title = QLabel(f"{customer['first_name']} {customer['last_name']} · Account {customer['account_number'] or customer['customer_number']}\nDate of birth: {customer['birthday'] or 'Not on file'}")
    title.setWordWrap(True)
    title.setTextFormat(Qt.TextFormat.PlainText)
    layout.addWidget(title)
    hint = QLabel('Check the person’s name and identification against this customer record first. Then show the private QR. They scan it, create their login and open their account. No second staff approval is needed. Courses cannot be shared.')
    hint.setWordWrap(True)
    layout.addWidget(hint)
    pin = QLineEdit()
    pin.setEchoMode(QLineEdit.EchoMode.Password)
    pin.setPlaceholderText('Your staff PIN')
    pin.setMaxLength(12)
    layout.addWidget(pin)
    image = QLabel()
    image.setAlignment(Qt.AlignmentFlag.AlignCenter)
    layout.addWidget(image)
    status = QLabel('Generate a private QR code. It expires in 10 minutes.')
    status.setWordWrap(True)
    status.setTextFormat(Qt.TextFormat.PlainText)
    layout.addWidget(status)
    generate = QPushButton('Show linking QR')
    generate.setEnabled(False)
    check = QPushButton("Check customer's scan")
    check.setEnabled(False)
    verified = QCheckBox("I checked this person’s name and identification against this existing account.")
    confirm = QPushButton('Confirm account link')
    confirm.setEnabled(False)
    for widget in (verified, generate, check, confirm):
        layout.addWidget(widget)
    close = QPushButton('Close')
    close.clicked.connect(dialog.reject)
    layout.addWidget(close)
    state = {'link_id':None, 'ready':False}

    def perform(action):
        try:
            if scan_context(repo, staff_session) != context:
                raise ScanError('Your staff session changed. Close this screen and sign in again.')
            body = {'action':action, 'pin_code':pin.text(), 'customer_public_id':cid,
                    'link_id':state['link_id'], 'verified':verified.isChecked()}
            result = background(dialog, 'Checking customer app link', lambda: call(repo, body))
            if scan_context(repo, staff_session) != context:
                raise ScanError('Your staff session changed. Close this screen and sign in again.')
            if action == 'create':
                pixmap = QPixmap()
                if not pixmap.loadFromData(base64.b64decode(result['qr_png'], validate=True)):
                    raise ScanError('Unable to display the linking QR.')
                image.setPixmap(pixmap.scaled(320, 320, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation))
                state.update(link_id=result['link_id'], ready=False)
                confirm.setEnabled(False)
                check.setEnabled(True)
                status.setText('Ask the customer to scan, create their login and open their account. No second staff approval is needed. This QR expires in 10 minutes.')
            elif result['state'] == 'linked':
                image.clear()
                pin.clear()
                status.setText('Account linked. Ask the customer to refresh their app. Their existing minutes and history are unchanged.')
                for widget in (generate, check, verified, confirm):
                    widget.setEnabled(False)
            else:
                registration = result.get('registration')
                state['ready'] = bool(registration) and result.get('birth_date_matches') is True
                confirm.setEnabled(state['ready'] and verified.isChecked())
                if registration:
                    status.setText('Customer requesting the link:\n' + registration['full_name'] + '\n' + registration['login'] + '\nRegistered date of birth: ' + str(registration.get('birthday') or 'Missing') +
                        ('\nExact date-of-birth match confirmed. Check their name and identification before approving.' if state['ready'] else '\nLinking blocked: date of birth is missing or does not match. Staff must review the details in back office.'))
                else:
                    status.setText('Waiting for the customer to scan and confirm on their phone.')
        except Exception as error:
            QMessageBox.warning(dialog, 'Customer app link', str(error) if isinstance(error, ScanError) else 'Unable to display the linking code. Try again or use the back office.')
    generate.clicked.connect(lambda: perform('create'))
    check.clicked.connect(lambda: perform('status'))
    verified.toggled.connect(lambda checked: confirm.setEnabled(checked and state['ready']))
    verified.toggled.connect(generate.setEnabled)
    confirm.clicked.connect(lambda: perform('approve'))
    dialog.exec()
    pin.clear()
