import importlib.util
from pathlib import Path
from urllib.error import URLError
from flask import Flask

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('course_orders_web',ROOT/'pi/course_orders_web.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)


def application(tmp_path,transport):
    (tmp_path/'base.html').write_text('<nav>Existing back office controls</nav>{% block content %}{% endblock %}')
    (tmp_path/'course_orders.html').write_text((ROOT/'pi/course_orders.html').read_text(encoding='utf-8'),encoding='utf-8')
    (tmp_path/'stripe_payments_local.html').write_text((ROOT/'pi/stripe_payments_local.html').read_text(encoding='utf-8'),encoding='utf-8')
    app=Flask(__name__,template_folder=str(tmp_path));app.secret_key='isolated-test-only';app.config['TESTING']=True
    module.install(app,lambda:None,transport=transport)
    return app


def test_local_order_form_requires_csrf_receipt_and_keeps_pin_out_of_response(tmp_path):
    calls=[]
    def transport(path,body):
        calls.append((path,body))
        return {'orders':[{'order_id':'a'*48,'first_name':'Test','last_name':'Customer','account_number':'1001',
            'title':'30 Minute Package','minutes':30,'amount':3000,'paid_at':None,'customer_status':'active'}]}
    app=application(tmp_path,transport);client=app.test_client()
    page=client.get('/awaiting-payments')
    assert page.status_code==200 and b'Awaiting Payments' in page.data and b'Existing back office controls' in page.data
    assert b'href="/course-orders"' in page.data
    assert b'href="/awaiting-payments"' in page.data
    assert b'href="/course-orders?status=paid"' in page.data
    client.get('/course-orders?status=paid')
    assert calls[-1][0]=='/course-orders?status=paid'
    calls.pop()
    assert page.headers['Cache-Control']=='no-store'
    path='/course-orders/'+'a'*48+'/confirm'
    assert client.post(path,data={'received':'yes'}).status_code==400
    with client.session_transaction() as state:csrf=state['course_orders_csrf']
    form={'csrf':csrf,'pin_code':'8765','payment_method':'cash'}
    assert client.post(path,data=form).status_code==303
    assert len(calls)==1
    form['received']='yes'
    response=client.post(path,data=form,follow_redirects=True)
    assert calls[1][1]['pin_code']=='8765'
    assert b'8765' not in response.data
    with client.session_transaction() as state:assert '8765' not in str(dict(state))


def test_unavailable_orders_do_not_claim_empty_or_paid(tmp_path):
    def transport(path,body):raise URLError('offline')
    client=application(tmp_path,transport).test_client()
    response=client.get('/awaiting-payments')
    assert b'Course orders are unavailable' in response.data
    assert b'No orders awaiting payment' not in response.data


def test_local_stripe_settings_requires_csrf_and_does_not_expose_owner_pin(tmp_path):
    calls=[]
    def transport(path,body):
        calls.append((path,body))
        if body is None:return {'payments':{'platform_ready':True,'connected':False}}
        return {'tenant':'salon-a','url':'https://www.salonmax.co.uk/salon/salon-a/payments/device-entry?token=fixture'}
    client=application(tmp_path,transport).test_client()
    page=client.get('/payments');assert page.status_code==200 and b'Connect Stripe' in page.data
    assert client.post('/payments/manage',data={'pin_code':'1234'}).status_code==400
    with client.session_transaction() as state:csrf=state['stripe_payments_csrf']
    response=client.post('/payments/manage',data={'csrf':csrf,'pin_code':'1234'})
    assert response.status_code==303 and response.location.startswith('https://www.salonmax.co.uk/salon/salon-a/')
    assert b'1234' not in response.data and calls[-1][1]['pin_code']=='1234'


def test_local_stripe_settings_rejects_untrusted_redirect(tmp_path):
    def transport(path,body):
        return {'payments':{'platform_ready':True,'connected':False}} if body is None else {'tenant':'salon-a','url':'https://evil.test/'}
    client=application(tmp_path,transport).test_client();client.get('/payments')
    with client.session_transaction() as state:csrf=state['stripe_payments_csrf']
    response=client.post('/payments/manage',data={'csrf':csrf,'pin_code':'1234'},follow_redirects=True)
    assert response.status_code==200 and b'could not be opened' in response.data


def test_installer_preserves_existing_routes_and_menu():
    import sys
    sys.path.insert(0,str(ROOT/'pi'))
    from install_course_orders import patch_application,patch_navigation
    source='def existing_action():\n    return 1\n\nif __name__ == "__main__":\n    run_app()\n'
    patched=patch_application(source)
    assert 'def existing_action():' in patched
    assert patch_application(patched)==patched
    nav='<a href="{{ url_for(\'packages\') }}">Packages</a><a href="/reports">Reports</a>'
    patched=patch_navigation(nav)
    assert 'Awaiting Payments' in patched and 'Course Orders' in patched
    assert '<a href="/reports">Reports</a>' in patched and 'Packages</a>' in patched
    assert patch_navigation(patched)==patched
