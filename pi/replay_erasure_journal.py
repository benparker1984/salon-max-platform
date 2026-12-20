"""Replay CURRENT privacy journal on quarantined SQLite recovery files only.

Never points at the live till. Financial outbox items stay pending and must be
reconciled with the restored cloud before trading resumes.
"""
import argparse
import json
import sqlite3
import sys
from datetime import datetime,timezone,timedelta
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from privacy_sync import scrub,scrub_platform,columns


def replay(root,packet,tenant):
    root=root.resolve()
    if not (root/'READ-BEFORE-RESTORE.txt').is_file():
        raise ValueError('Use a quarantined recovery extraction, never the live till directory')
    metadata=root/'snapshot-retention.json' if (root/'snapshot-retention.json').exists() else root/'manifest.json'
    created=datetime.fromisoformat(json.loads(metadata.read_text(encoding='utf-8-sig'))['created_at'].replace('Z','+00:00'))
    if created.tzinfo is None or created <= datetime.now(timezone.utc)-timedelta(days=90):
        raise ValueError('Recovery copy expired under the 90-day retention policy')
    if packet.get('format')!='salonmax-erasure-journal' or packet.get('version')!=1:
        raise ValueError('Current independent deletion journal is required')
    jobs=[row for row in packet['erasures'] if row['tenant']==tenant]
    pending=0;processed=0
    for name in ('till_backoffice.db','legacy_backoffice.db','local_platform.db'):
        path=root/'databases'/name
        if not path.exists():continue
        if path.is_symlink() or root not in path.resolve().parents:raise ValueError('Unsafe restore path')
        with sqlite3.connect(path,timeout=15) as db:
            db.row_factory=sqlite3.Row
            if columns(db,'local_device_identity'):
                identity=db.execute('select business_account_public_id from local_device_identity order by id desc limit 1').fetchone()
                if identity and identity[0]!=tenant:raise ValueError('Recovery journal business does not match the database')
            for job in jobs:
                scrub(db,job,restored_copy=True);scrub_platform(db,job)
            if columns(db,'local_sync_outbox'):
                pending+=db.execute("select count(*) from local_sync_outbox where status!='acknowledged'").fetchone()[0]
            processed+=1
    if not processed:raise ValueError('No recovery databases found')
    result={'journal_created_at':packet['created_at'],'business':tenant,'databases':processed,
            'pending_financial_events':pending,'trading_may_resume':False,
            'next_step':'Reconcile pending writes and verify current cloud state before starting the till.'}
    (root/'privacy-replay.json').write_text(json.dumps(result,indent=2))
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--recovery-root',type=Path,required=True)
    parser.add_argument('--journal',type=Path,required=True)
    parser.add_argument('--business',required=True)
    args=parser.parse_args()
    result=replay(args.recovery_root,json.loads(args.journal.read_text(encoding='utf-8-sig')),args.business)
    print(json.dumps(result))
