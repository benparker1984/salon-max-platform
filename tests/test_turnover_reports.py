import sqlite3,json,re
from test_salon_isolation import platform,tenant,other_tenant,salons

def test_series_matches_completed_sales_and_preserves_sites_and_negative_values():
    from turnover_reports import series
    db=sqlite3.connect(':memory:');db.row_factory=sqlite3.Row
    db.executescript("create table sites(id integer,name text);insert into sites values(1,'One'),(2,'Two');create table transactions(site_id integer,created_at text,status text,total_amount real,payment_method text,transaction_type text,customer_id integer,notes text);")
    db.executemany('insert into transactions(site_id,created_at,status,total_amount,payment_method,transaction_type) values(?,?,?,?,?,?)',[(1,'2026-12-01 12:00:00','completed',10.1,'cash','package_sale'),(1,'2026-12-01 13:00:00','completed',2.2,'card','retail_sale'),(2,'2026-12-01 14:00:00','completed',5,'card','tanning_sale'),(1,'2026-12-02 12:00:00','void',99,'cash','package_sale'),(1,'2026-12-02 13:00:00','pending',88,'card','retail_sale'),(1,'2026-12-03 12:00:00','completed',-1,'card','retail_sale')])
    result=series(db);assert len(result['rows'])==3
    first=result['rows'][0];assert first==dict(day='2026-12-01',site='1',transactions=2,sales=1230,cash=1010,card=220,courses=1010,retail=220,tanning=0)
    assert result['rows'][1]['sales']==500 and result['rows'][2]['sales']==-100
    assert sum(r['sales'] for r in result['rows'])==1630

def test_visual_reports_remain_private_to_each_salon(platform,salons):
    app,p=platform;a,b=salons
    with app.app_context():
        for salon,amount in ((a,'12.34'),(b,'8765.43')):
            rows=p.platform_query_all("select id,payload_json from cloud_sync_events where business_account_public_id=? and event_type='transaction.completed'",(salon['business'],))
            for row in rows:
                body=json.loads(row['payload_json']);body['total_amount']=amount
                p.platform_execute('update cloud_sync_events set payload_json=? where id=?',(json.dumps(body),row['id']))
    path='/'+a['slug']+'/cloud/reports';page=a['owner'].get(path)
    assert page.status_code==200
    data=json.loads(re.search('<script type="application/json" id="turnover-report-data">(.*?)</script>',page.text,re.S).group(1))
    assert data['rows'] and all(row['sales']%1234==0 for row in data['rows'])
    assert 'PRIVATE_1_' not in page.text and '876543' not in json.dumps(data)
    assert a['customer'].get(path).status_code in (302,303,403)
    assert b['owner'].get(path).status_code in (302,303,403)
    assert 'no-store' in page.headers['Cache-Control']


def test_daily_unique_customers_and_course_usage_do_not_confuse_free_sales():
    from turnover_reports import series
    db=sqlite3.connect(':memory:');db.row_factory=sqlite3.Row
    db.executescript("create table sites(id integer,name text);insert into sites values(1,'One'),(2,'Two');create table transactions(site_id integer,created_at text,status text,total_amount real,payment_method text,transaction_type text,customer_id integer,notes text);")
    rows=[(1,10,'cash','retail_sale',7,''),(1,0,'package_minutes','tanning_sale',7,''),(2,0,'cash','tanning_sale',7,'Used 6 account mins'),(1,0,'cash','package_sale',8,'Free promotion'),(1,5,'card','retail_sale',None,'')]
    db.executemany("insert into transactions(site_id,total_amount,payment_method,transaction_type,customer_id,notes,created_at,status) values(?,?,?,?,?,?,'2026-12-26 12:00:00','completed')",rows)
    result=series(db);all_sites=next(r for r in result['daily'] if r['site']=='*')
    assert all_sites['sales']==1500 and all_sites['cash']==1000 and all_sites['card']==500
    assert all_sites['customers']==2 and all_sites['walkins']==1
    assert all_sites['course_visits']==2 and all_sites['course_customers']==1
    assert next(r for r in result['daily'] if r['site']=='1')['course_visits']==1
