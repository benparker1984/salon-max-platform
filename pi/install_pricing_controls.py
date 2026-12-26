"""Install consolidated pricing on the separately installed Pi back office."""
import argparse,shutil,sqlite3
from datetime import datetime,timezone
from pathlib import Path
from install_privacy_sync import restart_backoffice

def patch_business(text):
    text='\n'.join(line for line in text.split('\n') if not any('<strong>'+label in line for label in ['Peak Price:','Happy Hour Price:','Happy Hour 1:','Happy Hour 2:']))
    if 'name="peak_price_per_minute"' not in text:return text
    pos=text.index('Peak Price Per Minute')
    start=text.rfind('            <div class="row">',0,pos)
    end=text.index('            <div class="row">\n                <button type="submit">Save Business Settings',pos)
    if start<0:raise ValueError('Business settings pricing section needs review')
    return text[:start]+"            <p>Minute prices and happy hours are managed in <a href=\"{{ url_for('pricing') }}\">Pricing</a>.</p>\n\n"+text[end:]

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--stage-root',type=Path,required=True);args=parser.parse_args()
    root=Path.home()/'Salon-Max';stage=args.stage_root
    backup=root/'ops/pricing-rollback'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ');backup.mkdir(parents=True)
    files={root/'unified_backoffice_web.py':(stage/'unified_backoffice_web.py').read_text(encoding='utf-8'),
           root/'pricing_policy.py':(stage/'pricing.py').read_text(encoding='utf-8'),
           root/'templates/pricing.html':(stage/'pricing.html').read_text(encoding='utf-8'),
           root/'templates/business_settings.html':patch_business((root/'templates/business_settings.html').read_text(encoding='utf-8'))}
    for dest,text in files.items():
        if dest.suffix=='.py':compile(text,str(dest),'exec')
        if dest.exists():
            saved=backup/dest.relative_to(root);saved.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(dest,saved)
        dest.write_text(text,encoding='utf-8')
    with sqlite3.connect(Path.home()/'till-build/till_backoffice.db') as db:
        if 'happy_hour_enabled' not in {r[1] for r in db.execute('pragma table_info(business_settings)')}:
            db.execute('alter table business_settings add column happy_hour_enabled integer not null default 0')
    restart_backoffice(root/'app.py')
    print('Consolidated pricing installed; existing rates and balances preserved.')

if __name__=='__main__':main()
