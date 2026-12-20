"""Narrow HTTP path contract shared by the hosted and Pi back-office relay."""
from urllib.parse import unquote,urlsplit
LIMIT=8*1024*1024
ROOTS={'business-settings','sunbed-settings','customers','customer-packages','staff','pricing','packages',
       'store','transactions','till-sessions','reports','course-orders','awaiting-payments','static'}


def allowed(path):
    if not isinstance(path,str) or len(path)>4096:return False
    parsed=urlsplit(path);decoded=path
    for _ in range(3):decoded=unquote(decoded)
    return (not parsed.scheme and not parsed.netloc and path.startswith('/') and not path.startswith('//')
            and '\\' not in decoded and not any(c in decoded for c in ('\r','\n','\0'))
            and '..' not in urlsplit(decoded).path.split('/')
            and (parsed.path=='/' or parsed.path.strip('/').split('/')[0] in ROOTS))
