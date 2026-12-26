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


def test_day_log_links_accounts_items_staff_and_keeps_voids_out_of_totals():
    from pathlib import Path
    from turnover_reports import day_log
    db=sqlite3.connect(':memory:');db.row_factory=sqlite3.Row
    db.executescript((Path(__file__).resolve().parents[1]/'schema.sql').read_text(encoding='utf-8'))
    db.executescript("""alter table transactions add column staff_name_snapshot text;
        insert into sites(id,name,code) values(1,'One','ONE'),(2,'Two','TWO');
        insert into terminals(id,site_id,name) values(1,1,'Front desk');
        insert into staff_users(id,name,pin_code,role) values(1,'Renamed staff','1111','owner');
        insert into customers(id,customer_number,account_number,first_name,last_name) values(1,'C1','1004','Disposable','Report');
        insert into transactions(id,transaction_number,customer_id,site_id,terminal_id,staff_user_id,staff_name_snapshot,transaction_type,total_amount,payment_method,status,notes,created_at) values
        (1,'LOG-1',1,1,1,1,'Original staff','tanning_sale',0,'package_minutes','completed','Used 6 account mins','2026-12-26 09:00:00'),
        (2,'LOG-2',1,1,1,1,'Original staff','retail_sale',5,'card','completed','Lotion','2026-12-26 10:00:00'),
        (3,'LOG-VOID',1,1,1,1,'Original staff','retail_sale',99,'cash','void','Voided duplicate','2026-12-26 11:00:00'),
        (4,'OTHER-SITE',1,2,1,1,'Original staff','retail_sale',7,'card','completed','','2026-12-26 12:00:00');
        insert into transaction_lines(transaction_id,line_type,description,quantity,unit_price,line_total,minutes) values(1,'tanning_sale','Bed 1',1,0,0,6);
        insert into till_sessions(site_id,terminal_id,opened_by_user_id,opened_at,closed_at) values(1,1,1,'2026-12-25 20:00:00','2026-12-27 08:00:00');""")
    log=day_log(db,'2026-12-26','1');assert len(log['rows'])==3 and log['total']==5 and log['completed']==2 and log['other_statuses']==1
    first=log['rows'][0];assert first['customer_record_id']==1 and first['account']=='1004'
    assert first['staff_name']=='Original staff' and first['tanning_minutes']==6 and first['course_minutes']==6 and first['used_course']
    assert first['items'][0]['description']=='Bed 1' and len(log['shifts'])==1
    assert log['previous_day']=='2026-12-25' and log['next_day']=='2026-12-27'
    assert day_log(db,'2026-12-27','1')['rows']==[]


def test_day_log_customer_links_and_receipt_details_are_tenant_scoped(platform,salons):
    app,p=platform;a,b=salons
    with app.app_context():
        row=p.platform_query_one("select id,payload_json from cloud_sync_events where business_account_public_id=? and event_type='transaction.completed' order by id limit 1",(a['business'],))
        body=json.loads(row['payload_json']);body.update(transaction_type='tanning_sale',device_name='REPORT TEST BED',minutes=6,account_minutes_used=6,staff_name='REPORT STAFF',payment_method='package_minutes',notes='Used 6 account mins',total_amount=0)
        p.platform_execute('update cloud_sync_events set payload_json=? where id=?',(json.dumps(body),row['id']))
    path='/'+a['slug']+'/cloud/reports?selected_day=2026-11-10'
    page=a['owner'].get(path);assert page.status_code==200
    assert 'REPORT STAFF' in page.text and 'REPORT TEST BED' in page.text and '6 min tanning' in page.text
    link=re.search('href="([^\"]+)" class="day-log-customer"',page.text).group(1)
    assert link.startswith('/'+a['slug']+'/cloud/customers/') and a['owner'].get(link).status_code==200
    assert b['owner'].get(link).status_code in (302,303,403)
    assert b['owner'].get(path).status_code in (302,303,403)
    assert 'PRIVATE_1_' not in page.text and 'Chronological till log' in page.text
    assert a['customer'].get(path).status_code in (302,303,403)
    for period,title in [('week','Week comparisons'),('month','Month comparisons')]:
        view=a['owner'].get(path+'&report_period='+period)
        assert view.status_code==200 and title in view.text
        assert 'Revenue' in view.text and 'Existing-course visits' in view.text
        assert 'report_period='+period in view.text


def test_day_comparisons_dates_totals_sites_and_leap_year():
    from pathlib import Path
    from turnover_reports import day_log
    db=sqlite3.connect(':memory:');db.row_factory=sqlite3.Row
    db.executescript((Path(__file__).resolve().parents[1]/'schema.sql').read_text(encoding='utf-8'))
    db.execute('alter table transactions add column staff_name_snapshot text')
    rows=[('2026-12-26',1,5,'cash','retail_sale',1,'completed',''),
          ('2026-12-26',1,0,'package_minutes','tanning_sale',1,'completed',''),
          ('2026-12-19',1,3,'card','retail_sale',1,'completed',''),
          ('2026-12-19',1,0,'cash','tanning_sale',1,'completed','Used 6 account mins'),
          ('2025-12-26',1,7,'cash','retail_sale',1,'completed',''),
          ('2025-12-26',1,8,'card','retail_sale',2,'completed',''),
          ('2025-12-26',1,99,'cash','retail_sale',3,'void',''),
          ('2026-12-26',2,100,'cash','retail_sale',4,'completed',''),
          ('2023-02-28',1,9,'card','retail_sale',1,'completed','')]
    for i,(day,site,total,payment,kind,customer,status,notes) in enumerate(rows):
        db.execute("insert into transactions(transaction_number,created_at,site_id,total_amount,payment_method,transaction_type,customer_id,status,notes) values(?,?,?,?,?,?,?,?,?)",(str(i),day+' 12:00:00',site,total,payment,kind,customer,status,notes))
    result=day_log(db,'2026-12-26','1')['comparisons']
    assert [r['day'] for r in result]==['2026-12-26','2026-12-19','2025-12-26']
    assert [(r['revenue'],r['customers'],r['course_visits']) for r in result]==[(5,1,1),(3,1,1),(15,2,0)]
    assert result[1]['changes']['revenue']==dict(label='Up 66.7%',direction='up')
    assert result[2]['changes']['revenue']==dict(label='Down 66.7%',direction='down')
    assert result[1]['changes']['customers']['label']=='No change (0%)'
    assert result[2]['changes']['course_visits']['label']=='New activity (from 0)'
    assert result[2]['changes']['customers']['label']=='Down 50.0%'
    assert day_log(db,'2026-12-26')['comparisons'][0]['revenue']==105
    leap=day_log(db,'2024-02-29','1')['comparisons']
    assert leap[2]['day']=='2023-02-28' and leap[2]['revenue']==9
    assert leap[0]['transactions']==0 and leap[0]['revenue']==0
    assert leap[2]['changes']['revenue']['label']=='Down 100.0%'
    assert leap[1]['changes']['revenue']['label']=='No recorded baseline'


def test_weekly_monthly_comparisons_ranges_unique_customers_and_boundaries():
    from pathlib import Path
    from turnover_reports import day_log
    db=sqlite3.connect(':memory:');db.row_factory=sqlite3.Row
    db.executescript((Path(__file__).resolve().parents[1]/'schema.sql').read_text(encoding='utf-8'))
    db.execute('alter table transactions add column staff_name_snapshot text')
    rows=[('2026-12-21',1,2,'retail_sale','cash',1,'completed'),
          ('2026-12-26',1,3,'retail_sale','card',1,'completed'),
          ('2026-12-27',1,0,'tanning_sale','package_minutes',1,'completed'),
          ('2026-12-28',1,100,'retail_sale','cash',2,'completed'),
          ('2026-12-20',1,10,'retail_sale','cash',1,'completed'),
          ('2025-12-22',1,20,'retail_sale','cash',1,'completed'),
          ('2026-11-01',1,4,'retail_sale','card',1,'completed'),
          ('2026-11-30',1,6,'retail_sale','card',1,'completed'),
          ('2026-12-26',1,99,'retail_sale','cash',1,'void'),
          ('2026-12-26',2,500,'retail_sale','cash',3,'completed')]
    for i,(day,site,total,kind,payment,customer,status) in enumerate(rows):
        db.execute('insert into transactions(transaction_number,created_at,site_id,total_amount,transaction_type,payment_method,customer_id,status) values(?,?,?,?,?,?,?,?)',(str(i),day+' 12:00:00',site,total,kind,payment,customer,status))
    week=day_log(db,'2026-12-26','1','week')['comparisons']
    assert [(r['day'],r['end']) for r in week]==[('2026-12-21','2026-12-27'),('2026-12-14','2026-12-20'),('2025-12-22','2025-12-28')]
    assert [(r['revenue'],r['customers'],r['course_visits']) for r in week]==[(5,1,1),(10,1,0),(20,1,0)]
    assert week[1]['changes']['revenue']['label']=='Down 50.0%'
    month=day_log(db,'2026-12-26','1','month')['comparisons']
    assert [(r['day'],r['end']) for r in month]==[('2026-12-01','2026-12-31'),('2026-11-01','2026-11-30'),('2025-12-01','2025-12-31')]
    assert [(r['revenue'],r['customers'],r['course_visits']) for r in month]==[(115,2,1),(10,1,0),(20,1,0)]
    assert month[1]['changes']['customers']['label']=='Up 100.0%'
    jan=day_log(db,'2027-01-01','1','month')['comparisons']
    assert jan[1]['day']=='2026-12-01' and jan[1]['end']=='2026-12-31'
    feb=day_log(db,'2024-02-15','1','month')['comparisons']
    assert feb[0]['end']=='2024-02-29' and feb[2]['end']=='2023-02-28'
    week53=day_log(db,'2027-01-01','1','week')['comparisons']
    assert week53[0]['day']=='2026-12-28' and week53[2]['day']=='2025-12-22'
    assert day_log(db,'2026-12-26','1','invalid')['period']=='day'
