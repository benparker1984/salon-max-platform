"""Outbound-only relay to the existing loopback back office. Never runs commands."""
import base64
from concurrent.futures import ThreadPoolExecutor
import http.cookiejar
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
from urllib.error import HTTPError,URLError
from urllib.request import Request,urlopen,build_opener,HTTPCookieProcessor,HTTPRedirectHandler
from backoffice_relay_protocol import allowed,LIMIT


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None


class Images(HTMLParser):
    def __init__(self):super().__init__();self.paths=set()
    def handle_starttag(self,tag,attrs):
        path=dict(attrs).get('src','')
        if tag=='img' and path.startswith('/static/') and allowed(path):self.paths.add(path)


class Worker:
    def __init__(self):self.sessions={};self.lock=threading.Lock()
    def credentials(self):
        path=Path(os.environ.get('SALONMAX_DB_PATH') or Path.home()/'till-build/till_backoffice.db')
        with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True) as db:
            db.row_factory=sqlite3.Row
            settings=db.execute('select sync_api_base_url,sync_stub_enabled from business_settings where id=1').fetchone()
            identity=db.execute('select * from local_device_identity order by id desc limit 1').fetchone()
            lease=db.execute('select signed_token from local_licence_lease order by id desc limit 1').fetchone()
        if (not settings or settings['sync_stub_enabled'] or not identity or not lease
                or settings['sync_api_base_url'].rstrip('/')!='https://www.salonmax.co.uk/v1'):
            raise ValueError('Pair this till before enabling its back-office relay.')
        return settings['sync_api_base_url'].rstrip('/')+'/backoffice/relay',{
            'Authorization':'Bearer '+lease['signed_token'],'X-SalonMax-Business-Id':identity['business_account_public_id'],
            'X-SalonMax-Device-Id':identity['terminal_device_public_id'],'Content-Type':'application/json'}
    def exchange(self,body=None):
        url,headers=self.credentials()
        with urlopen(Request(url,data=json.dumps(body).encode() if body is not None else None,headers=headers),timeout=18) as response:
            return json.load(response)
    def local(self,job):
        if not allowed(job['path']) or job['method'] not in {'GET','POST'}:raise ValueError('Unsupported salon operation')
        body=base64.b64decode(job['body'],validate=True)
        if len(body)>LIMIT:raise ValueError('Request too large')
        with self.lock:
            self.sessions={k:v for k,v in self.sessions.items() if time.monotonic()-v[2]<600}
            if job['viewer'] not in self.sessions:
                self.sessions[job['viewer']]=(build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()),NoRedirect()),threading.Lock(),time.monotonic())
            opener,lock,_=self.sessions[job['viewer']]
            self.sessions[job['viewer']]=(opener,lock,time.monotonic())
        headers={'Content-Type':job['content_type']} if job['content_type'] else {}
        req=Request('http://127.0.0.1:5001'+job['path'],data=body if job['method']=='POST' else None,method=job['method'],headers=headers)
        with lock:
            try:response=opener.open(req,timeout=20)
            except HTTPError as error:response=error
            with response:
                raw=response.read(LIMIT+1)
                if len(raw)>LIMIT:raise ValueError('Response too large')
                location=response.headers.get('Location','')
                if location and not allowed(location):raise ValueError('Unsupported redirect')
                result={'status':response.status,'content_type':response.headers.get('Content-Type','application/octet-stream'),
                        'location':location,'disposition':response.headers.get('Content-Disposition',''),'body':base64.b64encode(raw).decode()}
                if result['content_type'].startswith('text/html'):
                    images=Images();images.feed(raw.decode('utf-8'));assets={};total=len(raw)
                    for path in sorted(images.paths)[:32]:
                        try:
                            with opener.open('http://127.0.0.1:5001'+path,timeout=5) as image:
                                mime=image.headers.get('Content-Type','').split(';')[0]
                                if mime not in {'image/png','image/jpeg','image/webp','image/gif'}:continue
                                data=image.read(LIMIT-total+1)
                                if total+len(data)>LIMIT:continue
                                assets[path]={'content_type':mime,'body':base64.b64encode(data).decode()};total+=len(data)
                        except (OSError,ValueError):continue
                    result['inline_assets']=assets
                return result
    def run_job(self,job,claim):
        try:response=self.local(job)
        except (OSError,ValueError,KeyError):response={'error':True}
        # Reply delivery retries the SAME result, never repeats the local POST.
        for attempt in range(3):
            try:self.exchange({'job_id':job['job_id'],'claim':claim,'response':response});return
            except HTTPError as error:
                if error.code in {403,404,410}:return
            except (URLError,OSError,ValueError):pass
            time.sleep(1)


def main():
    worker=Worker()
    with ThreadPoolExecutor(max_workers=4) as pool:
        pending=[]
        while True:
            pending=[future for future in pending if not future.done()]
            try:
                if len(pending)>=4:time.sleep(.2);continue
                result=worker.exchange()
                if result.get('job'):
                    pending.append(pool.submit(worker.run_job,result['job'],result['claim']));time.sleep(.1)
                else:time.sleep(2)
            except (URLError,OSError,ValueError,KeyError):time.sleep(5)


if __name__=='__main__':main()
