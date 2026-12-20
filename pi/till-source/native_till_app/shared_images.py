"""Content-addressed salon logos and bed images; local paths never cross tills."""
import base64
import hashlib
import json
import os
import re
from pathlib import Path
from urllib.request import Request,urlopen

MAPPING={"business_settings":{"logo_asset":"till_logo_path"},
         "sunbeds":{"bed_image_asset":"customer_display_image_path","catalogue_asset":"default_catalogue_image_file"}}
MAX_BYTES=2*1024*1024


def content_type(data):
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if data.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if data.startswith(b'RIFF') and data[8:12]==b'WEBP':
        return 'image/webp'
    raise ValueError('Shared images must be PNG, JPEG or WebP.')


def cache():
    root=Path(os.environ.get('SALONMAX_SHARED_ROOT') or Path.home()/'Salon-Max')
    path=Path(os.environ.get('SALONMAX_ASSET_CACHE') or root/'static/shared-images')
    path.mkdir(mode=0o700,parents=True,exist_ok=True)
    return path


def save(data,digest=None):
    if not data or len(data)>MAX_BYTES:
        raise ValueError('Shared images must be at most 2 MB.')
    mime=content_type(data)
    actual=hashlib.sha256(data).hexdigest()
    if digest is not None and actual!=digest:
        raise ValueError('Shared image checksum does not match.')
    path=cache()/actual
    if not path.exists():
        try:
            with path.open('xb') as target:
                target.write(data)
            path.chmod(0o600)
        except FileExistsError:
            pass
    if hashlib.sha256(path.read_bytes()).hexdigest()!=actual:
        raise ValueError('The cached shared image needs repair.')
    web_path=cache()/(actual+{'image/png':'.png','image/jpeg':'.jpg','image/webp':'.webp'}[mime])
    if not web_path.exists():
        try:
            with web_path.open('xb') as target:
                target.write(data)
            web_path.chmod(0o600)
        except FileExistsError:
            pass
    if hashlib.sha256(web_path.read_bytes()).hexdigest()!=actual:
        raise ValueError('The displayed shared image needs repair.')
    return actual


def capture(kind,row):
    if not any(column in row.keys() for column in MAPPING.get(kind,{}).values()):
        return {}
    root=Path(os.environ.get('SALONMAX_SHARED_ROOT') or Path.home()/'Salon-Max')
    roots=[root/'static',root/'native_till_app/assets',Path.home()/'till-build/static',cache()]
    result={}
    for virtual,column in MAPPING.get(kind,{}).items():
        if column not in row.keys():
            continue
        value=str(row[column] or '').replace('\\','/').strip()
        if not value:
            result[virtual]=''
            if virtual=='catalogue_asset':
                result['catalogue_name']=''
            continue
        candidates=[Path(value),root/value.lstrip('/')]
        for folder in roots:
            candidates.extend([folder/value.lstrip('/'),folder/Path(value).name,
                               folder/'uploads'/Path(value).name,folder/'sunbed-catalogue'/value.lstrip('/')])
        source=None
        for candidate in candidates:
            resolved=candidate.resolve()
            if any(resolved.is_relative_to(folder.resolve()) for folder in roots) and resolved.is_file():
                source=resolved
                break
        if source is None:
            if virtual=='catalogue_asset':
                result[virtual]=''
                result['catalogue_name']=Path(value).name
                continue
            raise ValueError('A configured salon image is missing. Restore the file before synchronising its settings.')
        if source.stat().st_size>MAX_BYTES:
            raise ValueError('Resize the configured salon image to at most 2 MB.')
        data=source.read_bytes()
        if source.resolve().is_relative_to(cache().resolve()) and re.fullmatch(r'[a-f0-9]{64}(\.[a-z]+)?',source.name):
            if hashlib.sha256(data).hexdigest()!=source.name[:64]:
                raise ValueError('A cached salon image is damaged; restore it before synchronising.')
        result[virtual]=save(data)
        if virtual=='catalogue_asset':
            result['catalogue_name']=''
    return result


def digests(records):
    return {value for item in records for field,value in item.items() if field in {'logo_asset','bed_image_asset','catalogue_asset'} and value}


def upload(db,tenant,base,headers,edits):
    db.execute('create table if not exists replica_uploaded_assets(tenant text,digest text,primary key(tenant,digest))')
    db.commit()
    for digest in digests([e['after'] for e in edits]):
        if db.execute('select 1 from replica_uploaded_assets where tenant=? and digest=?',(tenant,digest)).fetchone():
            continue
        data=(cache()/digest).read_bytes()
        if hashlib.sha256(data).hexdigest()!=digest:
            raise ValueError('The shared image cache needs repair.')
        body=json.dumps({'content':base64.b64encode(data).decode()}).encode()
        with urlopen(Request(base+'/sync/assets/'+digest,data=body,headers=headers),timeout=15) as response:
            if json.load(response).get('ok') is not True:
                raise ValueError('Image upload was not acknowledged.')
        db.execute('insert into replica_uploaded_assets values(?,?) on conflict do nothing',(tenant,digest))
        db.commit()


def download(base,headers,entries):
    for digest in digests([e['payload'] for e in entries]):
        if not re.fullmatch(r'[a-f0-9]{64}',digest):
            raise ValueError('Invalid shared image identity.')
        path=cache()/digest
        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest()==digest:
            continue
        with urlopen(Request(base+'/sync/assets/'+digest,headers=headers),timeout=15) as response:
            data=response.read(MAX_BYTES+1)
        save(data,digest)


def local_values(kind,payload,columns):
    result={}
    for virtual,column in MAPPING.get(kind,{}).items():
        if virtual in payload and column in columns:
            digest=payload[virtual]
            if digest and (not re.fullmatch(r'[a-f0-9]{64}',digest) or not (cache()/digest).is_file()):
                raise ValueError('Download the shared image before applying these settings.')
            if digest:
                data=(cache()/digest).read_bytes()
                if hashlib.sha256(data).hexdigest()!=digest:
                    raise ValueError('The cached shared image checksum does not match.')
                mime=content_type(data)
                filename=digest+{'image/png':'.png','image/jpeg':'.jpg','image/webp':'.webp'}[mime]
                if column=='default_catalogue_image_file':
                    root=Path(os.environ.get('SALONMAX_SHARED_ROOT') or Path.home()/'Salon-Max')
                    destination=root/'static/sunbed-catalogue'/filename
                    destination.parent.mkdir(parents=True,exist_ok=True)
                    if not destination.exists():
                        try:
                            with destination.open('xb') as target:
                                target.write(data)
                            destination.chmod(0o600)
                        except FileExistsError:
                            pass
                    if hashlib.sha256(destination.read_bytes()).hexdigest()!=digest:
                        raise ValueError('The catalogue image cache needs repair.')
                    result[column]=filename
                else:
                    result[column]='/static/shared-images/'+filename
            else:
                result[column]=Path(payload.get('catalogue_name') or '').name if column=='default_catalogue_image_file' else ''
    return result
