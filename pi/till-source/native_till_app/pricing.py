"""Minute pricing policy shared by the till and back-office controls."""
import math
import re
from datetime import datetime
from zoneinfo import ZoneInfo
FIELDS=('peak_price_per_minute','happy_hour_enabled','happy_hour_price_per_minute','happy_hour_1_start','happy_hour_1_end','happy_hour_2_start','happy_hour_2_end')
DEFAULTS=dict(peak_price_per_minute=0.65,happy_hour_enabled=0,happy_hour_price_per_minute=0.55,happy_hour_1_start='10:00',happy_hour_1_end='11:00',happy_hour_2_start='20:00',happy_hour_2_end='21:00')
def form_values(form):
    result={}
    for key in FIELDS:
        value=form.get(key,'')
        if key=='happy_hour_enabled':
            if value not in ('0','1'):raise ValueError('Choose whether happy hours are on or off.')
            value=int(value)
        elif key.endswith('price_per_minute'):
            try:value=float(value)
            except (TypeError,ValueError):raise ValueError('Enter a valid price per minute.') from None
            if not math.isfinite(value) or value<0:raise ValueError('Prices must be zero or more.')
        elif not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]',str(value)):
            raise ValueError('Enter happy-hour times in HH:MM format.')
        result[key]=value
    return result

def current_price(settings, standard, now=None):
    settings=dict(settings or {})
    if not settings.get('happy_hour_enabled'):return standard
    local=now or datetime.now(ZoneInfo('Europe/London'))
    if local.tzinfo is not None:local=local.astimezone(ZoneInfo('Europe/London'))
    clock=local.strftime('%H:%M')
    for n in (1,2):
        start=settings.get(f'happy_hour_{n}_start','');end=settings.get(f'happy_hour_{n}_end','')
        if start and end and start!=end and (start<=clock<end if start<end else clock>=start or clock<end):
            return float(settings.get('happy_hour_price_per_minute',standard))
    return standard
