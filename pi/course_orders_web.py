"""Course orders in the existing Pi back office; one cloud credit, no local double credit."""
import hmac
import json
import secrets
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for


def install(app, get_db, transport=None):
    if app.extensions.get('salonmax_course_orders'):return
    app.extensions['salonmax_course_orders']=True
    bp=Blueprint('course_orders',__name__)

    def send(path, body=None):
        if transport:return transport(path,body)
        db=get_db()
        settings=db.execute('select sync_api_base_url,sync_stub_enabled from business_settings where id=1').fetchone()
        identity=db.execute('select * from local_device_identity order by id desc limit 1').fetchone()
        lease=db.execute('select signed_token from local_licence_lease order by id desc limit 1').fetchone()
        if (not settings or settings['sync_stub_enabled'] or not identity or not lease
                or settings['sync_api_base_url'].rstrip('/')!='https://www.salonmax.co.uk/v1'):
            raise ValueError('This till must be paired and online to manage customer orders.')
        headers={'Authorization':'Bearer '+lease['signed_token'],
                 'X-SalonMax-Business-Id':identity['business_account_public_id'],
                 'X-SalonMax-Device-Id':identity['terminal_device_public_id'],
                 'Content-Type':'application/json'}
        req=Request(settings['sync_api_base_url'].rstrip('/')+path,
                    data=json.dumps(body).encode() if body is not None else None,headers=headers)
        with urlopen(req,timeout=8) as response:data=json.load(response)
        if data.get('ok') is not True or data.get('tenant')!=identity['business_account_public_id']:
            raise ValueError('The order service did not acknowledge this salon.')
        return data

    @bp.route('/course-orders',methods=['GET'],defaults={'awaiting':False})
    @bp.route('/awaiting-payments',methods=['GET'],defaults={'awaiting':True})
    def index(awaiting=False):
        status='awaiting' if awaiting else request.args.get('status','all')
        if status not in {'all','awaiting','paid'}:abort(400)
        orders=[];error=None
        try:orders=send('/course-orders?'+urlencode({'status':status}))['orders']
        except (URLError,TimeoutError,OSError,ValueError,KeyError):
            error='Course orders are unavailable. Check the internet connection and refresh. No payment has been confirmed.'
        token=session.setdefault('course_orders_csrf',secrets.token_urlsafe(32))
        response=app.make_response(render_template('course_orders.html',orders=orders,error=error,
                    order_status=status,course_csrf=token))
        response.headers['Cache-Control']='no-store'
        return response

    @bp.get('/payments')
    def payments():
        data={};error=None
        try:data=send('/stripe-connect/status')['payments']
        except (URLError,TimeoutError,OSError,ValueError,KeyError):
            error='Payment settings are unavailable. Check the internet connection and refresh.'
        token=session.setdefault('stripe_payments_csrf',secrets.token_urlsafe(32))
        response=app.make_response(render_template('stripe_payments_local.html',payments=data,error=error,payments_csrf=token))
        response.headers.update({'Cache-Control':'no-store, private','Referrer-Policy':'no-referrer'})
        return response

    @bp.post('/payments/manage')
    def manage_payments():
        expected=session.get('stripe_payments_csrf','')
        if not expected or not hmac.compare_digest(expected,request.form.get('csrf','')):abort(400)
        try:
            data=send('/stripe-connect/owner-link',{'pin_code':request.form.get('pin_code','')})
            destination=data['url'];parsed=urlsplit(destination)
            if (parsed.scheme!='https' or parsed.netloc!='www.salonmax.co.uk'
                    or parsed.path!='/salon/'+data['tenant']+'/payments/device-entry'):raise ValueError('Invalid payment settings link')
            response=redirect(destination,303);response.headers['Referrer-Policy']='no-referrer'
            return response
        except HTTPError as exc:
            flash('An active owner PIN is required.' if exc.code==403 else
                  'Payment settings could not be opened. Check the connection and try again.','stripe-payments')
        except (URLError,TimeoutError,OSError,ValueError,KeyError):
            flash('Payment settings could not be opened. Check the connection and try again.','stripe-payments')
        return redirect(url_for('course_orders.payments'),303)

    @bp.post('/course-orders/<order_id>/confirm')
    def confirm(order_id):
        expected=session.get('course_orders_csrf','')
        if not expected or not hmac.compare_digest(expected,request.form.get('csrf','')):abort(400)
        if request.form.get('received')!='yes':
            flash('Confirm that the payment was actually received.','course-orders')
            return redirect(url_for('course_orders.index',awaiting=True),code=303)
        try:
            send('/course-orders/confirm',{'order_id':order_id,'pin_code':request.form.get('pin_code',''),
                                         'payment_method':request.form.get('payment_method','')})
            flash('Payment confirmed. Course minutes are credited once and will sync to every connected till and the customer app.','course-orders')
        except HTTPError as error:
            message={400:'Check the payment method and owner or manager PIN.',403:'An active owner or manager PIN is required.',
                     404:'This order could not be found for this salon.',409:'The linked customer is inactive. Payment was not confirmed.',
                     429:'Too many PIN attempts. Wait 15 minutes before trying again.'}.get(error.code,
                     'Payment confirmation could not be verified. Refresh the order status before trying again.')
            flash(message,'course-orders')
        except (URLError,TimeoutError,OSError,ValueError):
            flash('The connection was interrupted. Refresh and check the order before trying again. Retrying the same order cannot add minutes twice.','course-orders')
        return redirect(url_for('course_orders.index',awaiting=True),code=303)

    app.register_blueprint(bp)
