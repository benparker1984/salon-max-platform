"""Install read-only visual reports; restart only the back-office web service."""
import argparse,shutil
from pathlib import Path
from datetime import datetime,timezone
from install_privacy_sync import restart_backoffice

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--stage-root',type=Path,required=True);args=parser.parse_args()
    root=Path.home()/'Salon-Max';stage=args.stage_root
    files=['email_delivery.py','management_email_client.py','unified_backoffice_web.py','turnover_reports.py','templates/turnover_chart.html','static/turnover-chart.js','static/turnover-chart.css','templates/day_till_log.html','static/day-till-log.js']
    for name in files:
        if not (stage/name).is_file():raise ValueError('Missing staged file: '+name)
    backup=root/'ops/turnover-reports-rollback'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    for name in files:
        target=root/name
        if target.exists():
            saved=backup/name;saved.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(target,saved)
        target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(stage/name,target)
    template=root/'templates/reports.html';text=template.read_text(encoding='utf-8')
    if 'turnover_chart.html' not in text or 'day_till_log.html' not in text:
        backup.mkdir(parents=True,exist_ok=True);shutil.copy2(template,backup/'reports.html')
        if 'turnover_chart.html' not in text:
            text=text.replace('<div class="stack">','<div class="stack">\n{% if turnover_chart %}{% include "turnover_chart.html" %}{% endif %}',1)
        text=text.replace('{% if turnover_chart %}{% include "turnover_chart.html" %}{% endif %}','{% if turnover_chart %}{% include "turnover_chart.html" %}{% endif %}\n{% if day_till_log %}{% include "day_till_log.html" %}{% endif %}',1)
        marker='    <div class="panel">\n        <h2>Transactions For {{ selected_day }}</h2>'
        if marker in text:
            start=text.index(marker);end=text.index('\n    </div>',start)+len('\n    </div>')
            text=text[:start]+'{% if not day_till_log %}\n'+text[start:end]+'\n{% endif %}'+text[end:]
        template.write_bytes(text.encode('utf-8'))
    business=root/'templates/business_settings.html'
    content=business.read_text(encoding='utf-8')
    if 'email-settings' not in content:
        shutil.copy2(business,backup/'business_settings.html')
        content=content.replace('<h2 style="margin-bottom:8px;">Management Report Emails</h2>','<h2 style="margin-bottom:8px;">Management Report Emails</h2><p><a href="https://www.salonmax.co.uk/salon/{{ salon_tenant }}/email-settings">Email delivery tests and history</a></p>')
    content=content.replace('Use an email account or app password here. Shift reports send automatically after cash up. Daily reports can be sent from Reports now and scheduled later.','Paired tills use the verified Salon Max sender without an SMTP password. Cash-up reports send after sync; daily reports cover the previous trading day, checked from 00:10 UK time.')
    content=content.replace('value="{{ settings.smtp_password }}"','value="" autocomplete="new-password"').replace('Auto email daily reports (scheduler later)','Auto email daily reports')
    business.write_bytes(content.encode('utf-8'))
    restart_backoffice(root/'app.py');print('Visual reports installed; native till left running.')
if __name__=='__main__':main()
