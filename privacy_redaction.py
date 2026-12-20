"""Shared, deliberately small redaction vocabulary for erased customer events."""
import re

FINANCIAL_FIELDS = {
    'customer_public_id','customer_number','customer_id','transaction_id','transaction_number',
    'transaction_type','total_amount','payment_method','minutes_included','minutes_added',
    'minutes_delta','account_minutes_used','account_balance_used','cash_or_card_amount',
    'balance_delta','account_credit','amount','minutes','package_product_id','redemption_id',
    'site_id','terminal_id','staff_user_id','staff_shared_id','device_id','device_number',
}

def financial_payload(payload, customer_id):
    if not isinstance(payload,dict):return {'customer_public_id':customer_id}
    result={k:v for k,v in payload.items() if k in FINANCIAL_FIELDS and isinstance(v,(str,int,float,bool))}
    if payload.get('transaction_type')=='minutes_topup' and not (payload.get('minutes') or payload.get('minutes_included')):
        match=re.fullmatch(r'Back office minutes top-up: (-?[0-9]{1,9}) mins',str(payload.get('notes') or '').strip())
        if match:result['minutes']=int(match[1])
    result['customer_public_id']=customer_id
    return result
