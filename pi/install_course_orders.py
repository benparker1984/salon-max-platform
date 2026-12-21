"""Add course orders without replacing the existing Pi controls or restarting the till."""
import argparse
import hashlib
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from install_privacy_sync import restart_backoffice


def patch_application(source):
    if '_install_course_orders' in source:return source
    marker='if __name__ == "__main__":'
    if source.count(marker)!=1:raise ValueError('Inspect the back-office entry point before patching')
    return source.replace(marker,'from course_orders_web import install as _install_course_orders\n_install_course_orders(app, get_db)\n\n'+marker,1)


def patch_navigation(source):
    if 'data-stripe-payments' not in source:
        marker='<a href="{{ url_for(\'packages\') }}">Packages</a>'
        if source.count(marker)!=1:raise ValueError('Inspect package navigation before adding Payments')
        source=source.replace(marker,marker+'\n<a data-stripe-payments href="{{ url_for(\'course_orders.payments\') }}">Payments</a>',1)
    if 'data-course-orders' in source:
        return source.replace('data-course-orders href="{{ url_for(\'course_orders.index\') }}"',
                              'data-course-orders href="{{ url_for(\'course_orders.index\',awaiting=False) }}"')
    marker='<a href="{{ url_for(\'packages\') }}">Packages</a>'
    if source.count(marker)!=1:raise ValueError('Inspect the original package navigation before patching')
    return source.replace(marker,marker+'''
            <a data-course-orders href="{{ url_for('course_orders.index',awaiting=False) }}">Course Orders</a>
            <a data-awaiting-payments href="{{ url_for('course_orders.index',awaiting=True) }}">Awaiting Payments</a>''',1)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--stage-root',type=Path,required=True);args=parser.parse_args()
    root=Path.home()/'Salon-Max'
    application=root/'app.py';base=root/'templates/base.html'
    original=application.read_text();navigation=base.read_text()
    updated=patch_application(original);new_navigation=patch_navigation(navigation)
    compile(updated,str(application),'exec')
    compile((args.stage_root/'course_orders_web.py').read_text(),'course_orders_web.py','exec')
    # Existing code and every existing navigation target must survive the addition.
    assert updated.replace('from course_orders_web import install as _install_course_orders\n_install_course_orders(app, get_db)\n\n','')==original.replace('from course_orders_web import install as _install_course_orders\n_install_course_orders(app, get_db)\n\n','')
    import re
    existing_links={link for link in re.findall(r'href="([^"]+)"',navigation) if 'course_orders.' not in link}
    assert existing_links<=set(re.findall(r'href="([^"]+)"',new_navigation))
    version=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    backup=root/'ops'/'course-orders-rollback'/version;backup.mkdir(parents=True,exist_ok=False)
    sources={application:updated,base:new_navigation,
             root/'course_orders_web.py':(args.stage_root/'course_orders_web.py').read_text(),
             root/'templates/course_orders.html':(args.stage_root/'course_orders.html').read_text(),
             root/'templates/stripe_payments_local.html':(args.stage_root/'stripe_payments_local.html').read_text()}
    manifest={}
    for destination,text in sources.items():
        if destination.exists():
            previous=backup/destination.relative_to(root);previous.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(destination,previous)
        temporary=destination.with_name(destination.name+'.course-next');temporary.write_text(text);os.replace(temporary,destination)
        manifest[str(destination.relative_to(root))]=hashlib.sha256(destination.read_bytes()).hexdigest()
    import json
    (backup/'installed.json').write_text(json.dumps(manifest,indent=2))
    restart_backoffice(application)
    print('Course Orders and Awaiting Payments installed. Existing controls preserved; native till left running.')


if __name__=='__main__':main()
