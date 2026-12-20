"""Owner-authenticated access to the original paired back office over its outbound link.

Only existing salon HTTP controls are reachable. No shell, arbitrary destinations,
platform-manager routes or native hardware endpoints are exposed.
"""
import base64
import hashlib
import hmac
from html import escape
from html.parser import HTMLParser
import json
import re
import secrets
import time
from urllib.parse import unquote, urlsplit
from flask import Blueprint, Response, abort, g, jsonify, redirect, request, session, url_for
import provider as p
import salon_web as web

bp=Blueprint('backoffice_relay',__name__)
from backoffice_relay_protocol import LIMIT,ROOTS,allowed
SECTIONS={'dashboard':'','settings':'business-settings','sunbeds':'sunbed-settings','customers':'customers',
          'staff':'staff','pricing':'pricing','packages':'packages','store':'store','transactions':'transactions',
          'tills':'till-sessions','reports':'reports','course-orders':'course-orders','awaiting-payments':'awaiting-payments'}


def init_schema():
    db=p.get_platform_db()
    db.executescript('''create table if not exists backoffice_relay_devices (
        tenant text not null,device text not null,last_seen text not null,version text not null,
        primary key(tenant,device));
        create table if not exists backoffice_relay_jobs (
        job_id text primary key,tenant text not null,device text not null,viewer text not null,
        owner_id text not null,owner_proof text not null,privacy_revision text not null,
        method text not null,path text not null,content_type text not null,body text not null,
        expires text not null,state text not null,claim text not null,response text not null);
        create index if not exists relay_jobs_device on backoffice_relay_jobs(tenant,device,state);
    ''');db.commit()


def available(tenant):
    from backoffice import paired_tills
    live={r['device'] for r in p.platform_query_all('select device from backoffice_relay_devices where tenant=? and last_seen>?',
                                                  (tenant,web.stamp(-25)))}
    return [row for row in paired_tills(tenant) if row['terminal_id'] in live]


def configured(tenant):
    return bool(p.platform_query_one('select 1 from backoffice_relay_devices where tenant=?',(tenant,)))


def viewer_id(tenant,account):
    nonce=session.setdefault('backoffice_viewer',secrets.token_urlsafe(32))
    return hashlib.sha256((nonce+':'+tenant+':'+account['account_id']).encode()).hexdigest()


def owner(slug):
    from backoffice import resolve
    tenant,salon=resolve(slug)
    account=web.member(tenant,{'owner'})
    return tenant,salon,account


def revision(tenant):
    from customer_privacy import revision as value
    return value(tenant)


def entry(slug,section):
    return redirect(url_for('cloud_office.page',slug=slug,path=SECTIONS[section]),code=303)


@bp.route('/<slug>/office/',defaults={'path':''},methods=['GET','POST'])
@bp.route('/<slug>/office/<path:path>',methods=['GET','POST'])
def open_page(slug,path):
    # Existing bookmarks now open the independent cloud UI. The old relay no
    # longer determines availability of normal owner controls.
    return redirect(url_for('cloud_office.page',slug=slug,path=path,**{k:v for k,v in request.args.items() if k not in {'slug','path'}}),307 if request.method=='POST' else 303)

def legacy_live_page(slug,path):
    tenant,salon,account=owner(slug)
    target='/'+path
    if request.query_string:target+='?'+request.query_string.decode('ascii')
    if not allowed(target):abort(404)
    token=session.setdefault('salon_csrf',secrets.token_urlsafe(32))
    body=request.get_data()
    if request.method=='POST':
        if not hmac.compare_digest(token,request.form.get('_office_csrf','')):abort(400)
    devices=available(tenant)
    if not devices:
        return unavailable(slug,'The paired till is offline. Open the local Pi back office at the salon, or wait for it to reconnect.'),503
    selected=request.args.get('_till') or session.get('backoffice_selected_till',{}).get(tenant)
    terminal=next((row for row in devices if row['terminal_id']==selected),devices[0])
    selections=dict(session.get('backoffice_selected_till',{}));selections[tenant]=terminal['terminal_id'];session['backoffice_selected_till']=selections
    viewer=viewer_id(tenant,account)
    db=p.get_platform_db()
    db.execute('delete from backoffice_relay_jobs where expires<?',(web.stamp(),))
    pending=db.execute("select count(*) as n from backoffice_relay_jobs where tenant=? and viewer=? and state!='done'",(tenant,viewer)).fetchone()
    if pending['n']>=4:db.rollback();abort(429,'Wait for the current back-office request to complete.')
    if len(body)>LIMIT:abort(413)
    job=secrets.token_hex(24)
    db.execute('insert into backoffice_relay_jobs values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(
        job,tenant,terminal['terminal_id'],viewer,account['account_id'],web.digest(account['password_hash']) if account['password_hash'] else '',
        revision(tenant),request.method,target,request.content_type or '',base64.b64encode(body).decode(),
        web.stamp(75),'pending','',''))
    db.commit()
    if path.startswith('static/'):
        # Images/scripts need an actual resource response, not an HTML loading page.
        # Gunicorn's threaded workers leave capacity for the outbound Pi poll/reply.
        until=time.monotonic()+12
        while time.monotonic()<until:
            row=db.execute('select state from backoffice_relay_jobs where job_id=?',(job,)).fetchone()
            if row and row['state']=='done':return result(slug,job)
            time.sleep(.15)
        abort(504)
    return redirect(url_for('backoffice_relay.result',slug=slug,job_id=job),code=303)


def own_job(slug,job_id):
    tenant,_,account=owner(slug)
    job=p.platform_query_one('select * from backoffice_relay_jobs where job_id=? and tenant=? and viewer=? and owner_id=?',
                             (job_id,tenant,viewer_id(tenant,account),account['account_id']))
    if not job or job['expires']<web.stamp() or job['privacy_revision']!=revision(tenant):abort(410)
    return job


@bp.get('/<slug>/office-result/<job_id>/status')
def status(slug,job_id):
    job=own_job(slug,job_id)
    response=jsonify(ready=job['state']=='done')
    response.headers['Cache-Control']='no-store'
    return response


def unavailable(slug,message):
    return Response('<!doctype html><meta name="viewport" content="width=device-width"><link rel="stylesheet" href="/static/backoffice.css">'
        '<main><section class="panel"><h1>Salon Max Back Office</h1><p>'+escape(message)+
        '</p><p>A submitted change may have completed. Check the current record before repeating a payment or adjustment.</p><a href="'+
        escape(url_for('backoffice.workspace',slug=slug))+'">Return to back office</a></section></main>',mimetype='text/html',headers={'Cache-Control':'no-store'})


class Rewrite(HTMLParser):
    def __init__(self,prefix,csrf,owner_controls='',assets=None):
        super().__init__(convert_charrefs=False);self.prefix=prefix;self.csrf=csrf;self.output=[];self.owner_controls=owner_controls;self.assets=assets or {}
    def url(self,value):
        if value in self.assets:
            asset=self.assets[value]
            return 'data:'+asset['content_type']+';base64,'+asset['body']
        # This file is identical in both installations. Avoid tying up a relay
        # request for the shared refresh script while images are loading.
        if value and urlsplit(value).path=='/static/customer-live.js':return value
        if value and value.startswith('/') and not value.startswith('//') and allowed(value):return self.prefix+value
        return value
    def handle_starttag(self,tag,attrs):
        changed=[]
        for key,value in attrs:
            if key in {'href','src','action'}:value=self.url(value)
            changed.append(key if value is None else key+'="'+escape(value,quote=True)+'"')
        self.output.append('<'+tag+(' '+' '.join(changed) if changed else '')+'>')
        if tag=='form' and dict(attrs).get('method','get').lower()=='post':self.output.append('<input type="hidden" name="_office_csrf" value="'+escape(self.csrf,quote=True)+'">')
    def handle_startendtag(self,tag,attrs):self.handle_starttag(tag,attrs)
    def handle_endtag(self,tag):
        if tag=='nav' and self.owner_controls:
            self.output.append(self.owner_controls);self.owner_controls=''
        self.output.append('</'+tag+'>')
    def handle_data(self,data):self.output.append(data)
    def handle_entityref(self,name):self.output.append('&'+name+';')
    def handle_charref(self,name):self.output.append('&#'+name+';')
    def handle_comment(self,data):self.output.append('<!--'+data+'-->')
    def handle_decl(self,data):self.output.append('<!'+data+'>')


@bp.get('/<slug>/office-result/<job_id>')
def result(slug,job_id):
    job=own_job(slug,job_id)
    if job['state']!='done':
        poll=url_for('backoffice_relay.status',slug=slug,job_id=job_id)
        retry=url_for('backoffice.workspace',slug=slug)
        html='''<!doctype html><meta name="viewport" content="width=device-width"><link rel="stylesheet" href="/static/backoffice.css">
        <main><section class="panel"><h1>Salon Max Back Office</h1><p id="status">Opening your salon back office…</p>
        <a href="'''+escape(retry)+'''">Back to dashboard</a></section></main><script>
        const started=Date.now();async function poll(){try{const r=await fetch('''+json.dumps(poll)+''',{cache:'no-store'});
        if(!r.ok)throw Error();const d=await r.json();if(d.ready){location.reload();return;}
        if(Date.now()-started>65000)throw Error();setTimeout(poll,700);}catch(e){document.getElementById('status').textContent=
        'The till did not reply. A submitted change may have completed. Check the record before repeating a payment or adjustment.';}}poll();</script>'''
        return Response(html,mimetype='text/html',headers={'Cache-Control':'no-store','X-SalonMax-Office-Pending':poll})
    data=json.loads(job['response']);prefix='/'+slug+'/office'
    p.platform_execute('delete from backoffice_relay_jobs where job_id=?',(job_id,))
    if data.get('error'):return unavailable(slug,'The paired till could not complete this request.'),502
    location=data.get('location')
    if location:
        if not allowed(location):abort(502)
        return redirect(prefix+location,code=303)
    body=base64.b64decode(data['body']);content_type=data['content_type']
    if content_type.split(';')[0]=='text/html':
        csrf=escape(session['salon_csrf'],quote=True)
        controls='<form method="post" action="'+escape(url_for('backoffice.sign_out',slug=slug),quote=True)+'"><input type="hidden" name="csrf" value="'+csrf+'"><button>Sign out</button></form>'
        devices=available(job['tenant'])
        if len(devices)>1:
            options=''.join('<option value="'+escape(row['terminal_id'],quote=True)+'"'+(' selected' if row['terminal_id']==job['device'] else '')+'>'+escape(row['site_name']+' / '+row['terminal_name'])+'</option>' for row in devices)
            controls+='<form method="get" action="'+escape(prefix+'/',quote=True)+'"><label>Till <select name="_till">'+options+'</select></label><button>Open till</button></form>'
        parser=Rewrite(prefix,session['salon_csrf'],controls,data.get('inline_assets'));parser.feed(body.decode('utf-8'))
        canonical=prefix+job['path']
        body=(''.join(parser.output)+'<script>history.replaceState(null,"",'+json.dumps(canonical)+');</script>').encode()
    response=Response(body,status=data['status'],content_type=content_type,
                    headers={'Cache-Control':'no-store, private','X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer','X-SalonMax-Office-Response':'1'})
    disposition=data.get('disposition','')
    if disposition.startswith('attachment') and '\r' not in disposition and '\n' not in disposition:
        response.headers['Content-Disposition']=disposition
    return response


@bp.route('/v1/backoffice/relay',methods=['GET','POST'])
def exchange():
    terminal=g.device_terminal;tenant=terminal['business_account_public_id'];device=terminal['terminal_device_public_id']
    db=p.get_platform_db();db.execute('delete from backoffice_relay_jobs where expires<?',(web.stamp(),))
    db.execute('insert into backoffice_relay_devices values(?,?,?,?) on conflict(tenant,device) do update set last_seen=excluded.last_seen,version=excluded.version',
               (tenant,device,web.stamp(),'1'))
    if request.method=='POST':
        data=request.get_json(silent=True) or {};job=db.execute('select * from backoffice_relay_jobs where job_id=? and tenant=? and device=?',
             (data.get('job_id',''),tenant,device)).fetchone()
        if not job or job['state']!='running' or not hmac.compare_digest(job['claim'],str(data.get('claim',''))):abort(404)
        result=data.get('response')
        if not isinstance(result,dict) or len(json.dumps(result))>12*1024*1024:abort(400)
        if not result.get('error'):
            if type(result.get('status')) is not int or not 200<=result['status']<=599:abort(400)
            for key in ('content_type','location','disposition'):
                if not isinstance(result.get(key,''),str) or len(result.get(key,''))>4096 or any(c in result.get(key,'') for c in ('\r','\n')):abort(400)
            if result.get('location') and not allowed(result['location']):abort(400)
            try:
                if len(base64.b64decode(result['body'],validate=True))>LIMIT:abort(400)
            except (ValueError,KeyError,TypeError):abort(400)
            assets=result.get('inline_assets',{})
            if not isinstance(assets,dict) or len(assets)>32:abort(400)
            try:
                for path,asset in assets.items():
                    if not path.startswith('/static/') or not allowed(path) or asset['content_type'] not in {'image/png','image/jpeg','image/webp','image/gif'}:abort(400)
                    if len(base64.b64decode(asset['body'],validate=True))>LIMIT:abort(400)
            except (ValueError,KeyError,TypeError,AttributeError):abort(400)
        if job['privacy_revision']!=revision(tenant):abort(410)
        db.execute("update backoffice_relay_jobs set state='done',response=? where job_id=?",(json.dumps(result),job['job_id']))
        db.commit();return jsonify(ok=True)
    if p.postgres():db.raw.execute('select pg_advisory_xact_lock(hashtextextended(%s,0))',('relay:'+device,))
    job=db.execute("select * from backoffice_relay_jobs where tenant=? and device=? and state='pending' order by expires limit 1",(tenant,device)).fetchone()
    if not job:db.commit();return jsonify(ok=True,job=None)
    account=db.execute("select * from web_accounts where tenant=? and account_id=? and role='owner' and disabled=0",(tenant,job['owner_id'])).fetchone()
    proof=web.digest(account['password_hash']) if account and account['password_hash'] else ''
    if not account or not hmac.compare_digest(proof,job['owner_proof']) or job['privacy_revision']!=revision(tenant):
        db.execute('delete from backoffice_relay_jobs where job_id=?',(job['job_id'],));db.commit();return jsonify(ok=True,job=None)
    claim=secrets.token_urlsafe(32)
    db.execute("update backoffice_relay_jobs set state='running',claim=? where job_id=?",(claim,job['job_id']));db.commit()
    return jsonify(ok=True,job={key:job[key] for key in ('job_id','viewer','method','path','content_type','body')},claim=claim)
