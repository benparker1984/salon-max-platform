"""Install room picture controls and cloud-backed app reports on the Pi web UI."""
import argparse,shutil
from pathlib import Path
from datetime import datetime,timezone
from install_privacy_sync import restart_backoffice

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--stage-root',type=Path,required=True);args=parser.parse_args()
    root=Path.home()/'Salon-Max';stage=args.stage_root
    mapping={'unified_backoffice_web.py':'unified_backoffice_web.py','bed_images.py':'bed_images.py',
        'sunbed_settings.html':'templates/sunbed_settings.html','room_image_picker.html':'templates/room_image_picker.html',
        'app_report.html':'templates/app_report.html','sunbed-manufacturer-model-catalogue-starter.csv':'docs/sunbed-manufacturer-model-catalogue-starter.csv',
        'megasun-k7.webp':'static/website/megasun-k7.webp','megasun-k9s.webp':'static/website/megasun-k9s.webp'}
    backup=root/'ops/sunbed-reports-rollback'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ');backup.mkdir(parents=True)
    for name,dest in mapping.items():
        target=root/dest
        if target.exists():
            saved=backup/dest;saved.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(target,saved)
        target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(stage/name,target)
    reports=root/'templates/reports.html';text=reports.read_text(encoding='utf-8')
    if 'app_report.html' not in text:
        shutil.copy2(reports,backup/'reports.html')
        text=text.replace('<div class="stack">',"<div class=\"stack\">\n{% if app_report %}{% include 'app_report.html' %}{% elif app_report_unavailable %}<p>App and QR reports need a cloud connection. Your till reports remain available below.</p>{% endif %}",1)
        reports.write_text(text,encoding='utf-8')
    restart_backoffice(root/'app.py');print('Sunbed catalogue, image selection and app reports installed.')
if __name__=='__main__':main()
