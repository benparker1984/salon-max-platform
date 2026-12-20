"""Privacy revision signal for the original Pi back-office templates."""
import hashlib
import sqlite3
from pathlib import Path


def install(app):
    if app.extensions.get('salonmax_privacy_web'):return
    app.extensions['salonmax_privacy_web']=True
    @app.context_processor
    def privacy_context():
        path=Path.home()/'till-build/till_backoffice.db'
        try:
            with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=2) as db:
                if not db.execute("select 1 from sqlite_master where name='local_customer_erasures'").fetchone():return {'privacy_revision':''}
                stamp=db.execute('select max(version) from local_customer_erasures').fetchone()[0]
            return {'privacy_revision':hashlib.sha256(stamp.encode()).hexdigest() if stamp else ''}
        except (OSError,sqlite3.Error):return {'privacy_revision':'unavailable'}
