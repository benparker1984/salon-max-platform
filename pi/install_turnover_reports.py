"""Install read-only visual reports; restart only the back-office web service."""
import argparse,shutil
from pathlib import Path
from datetime import datetime,timezone
from install_privacy_sync import restart_backoffice

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--stage-root',type=Path,required=True);args=parser.parse_args()
    root=Path.home()/'Salon-Max';stage=args.stage_root
    files=['unified_backoffice_web.py','turnover_reports.py','templates/turnover_chart.html','static/turnover-chart.js','static/turnover-chart.css']
    for name in files:
        if not (stage/name).is_file():raise ValueError('Missing staged file: '+name)
    backup=root/'ops/turnover-reports-rollback'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    for name in files:
        target=root/name
        if target.exists():
            saved=backup/name;saved.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(target,saved)
        target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(stage/name,target)
    template=root/'templates/reports.html';text=template.read_text(encoding='utf-8')
    if 'turnover_chart.html' not in text:
        backup.mkdir(parents=True,exist_ok=True);shutil.copy2(template,backup/'reports.html')
        text=text.replace('<div class="stack">','<div class="stack">\n{% if turnover_chart %}{% include "turnover_chart.html" %}{% endif %}',1)
        template.write_bytes(text.encode('utf-8'))
    restart_backoffice(root/'app.py');print('Visual reports installed; native till left running.')
if __name__=='__main__':main()
