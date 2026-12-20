import base64
import importlib.util
from pathlib import Path
import pytest
from backoffice_relay_protocol import allowed


@pytest.mark.parametrize('path',['/','/customers/1/details','/sunbed-settings/2/reset-retube','/reports?selected_day=2026-12-20','/static/uploads/bed.png'])
def test_existing_operational_paths_are_supported(path):assert allowed(path)


@pytest.mark.parametrize('path',['https://evil.example/customers','//evil.example/staff','/platform','/v1/devices/pair','/gpio-test','/customers/../platform',
                                '/customers/%252e%252e/platform','/customers/1\r\nHeader: value','/customers\\platform'])
def test_other_destinations_and_privileged_controls_are_rejected(path):assert not allowed(path)


def test_worker_posts_only_to_loopback_and_preserves_original_body():
    path=Path(__file__).resolve().parents[1]/'pi/backoffice_relay_worker.py'
    spec=importlib.util.spec_from_file_location('relay_worker',path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    requests=[]
    class Result:
        headers={'Content-Type':'text/html','Location':'/customers/1'};status=303
        def read(self,size):return b''
        def __enter__(self):return self
        def __exit__(self,*args):pass
    class Opener:
        def open(self,request,timeout):requests.append(request);return Result()
    worker=module.Worker()
    import time,threading
    worker.sessions['fixture']=(Opener(),threading.Lock(),time.monotonic())
    job={'viewer':'fixture','path':'/customers/1/details','method':'POST','content_type':'application/x-www-form-urlencoded',
         'body':base64.b64encode(b'first_name=Fixture').decode()}
    result=worker.local(job)
    assert requests[0].full_url=='http://127.0.0.1:5001/customers/1/details'
    assert requests[0].data==b'first_name=Fixture'
    assert result['location']=='/customers/1'
    job['path']='https://evil.example/customers'
    with pytest.raises(ValueError):worker.local(job)


def test_embedded_images_do_not_need_additional_blocking_browser_requests():
    from backoffice_relay import Rewrite
    image=base64.b64encode(b'image fixture').decode()
    parser=Rewrite('/salon/office','token',assets={'/static/bed.jpg':{'content_type':'image/jpeg','body':image}})
    parser.feed('<img src="/static/bed.jpg"><script src="/static/customer-live.js"></script>')
    output=''.join(parser.output)
    assert 'src="data:image/jpeg;base64,'+image+'"' in output
    assert 'src="/static/customer-live.js"' in output
