"""Paired-device access to the shared room catalogue, with durable upload retries."""
import base64,json,uuid
from urllib.request import Request,urlopen
from pathlib import Path

def api(path,body=None):
    from backoffice_relay_worker import Worker
    base,headers=Worker().credentials();base=base.rsplit('/backoffice/relay',1)[0]
    with urlopen(Request(base+path,headers=headers,data=json.dumps(body).encode() if body is not None else None),timeout=4) as response:
        raw=response.read(5*1024*1024)
        return raw if path.startswith('/room-images/') else json.loads(raw)

def install(db):
    db.execute('create table if not exists room_library_outbox(operation_id text primary key,payload text not null)')

def enqueue(db,data,manufacturer,model,share,rights):
    if not manufacturer or not model:raise ValueError('Choose a manufacturer and model before uploading.')
    if share and not rights:raise ValueError('Confirm permission before sharing a photo with all salons.')
    install(db)
    body=dict(content=base64.b64encode(data).decode(),manufacturer=manufacturer,model=model,share=share,rights=rights)
    db.execute('insert into room_library_outbox values(?,?)',(uuid.uuid4().hex,json.dumps(body)))
    db.commit()

def flush(db):
    install(db)
    row=db.execute('select * from room_library_outbox limit 1').fetchone()
    if row:
        result=api('/room-images',json.loads(row['payload']))
        if result.get('ok'):
            db.execute('delete from room_library_outbox where operation_id=?',(row['operation_id'],));db.commit()

def entries(db):
    import bed_images
    try:
        flush(db);return api('/room-images')['entries']
    except Exception:return bed_images.builtin_entries()

def content(identifier):return api('/room-images/'+identifier)
