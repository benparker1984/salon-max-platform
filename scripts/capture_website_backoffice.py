import os,sys
from pathlib import Path
os.environ['QT_QPA_PLATFORM']='offscreen'
os.environ['QTWEBENGINE_CHROMIUM_FLAGS']='--disable-gpu'
from flask import Flask,render_template
root=Path(__file__).resolve().parents[1]
f=Flask(__name__,template_folder=str(root/'templates'),static_folder=str(root/'static'))
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer,QUrl
from PySide6.QtGui import QFontDatabase
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWebEngineCore import QWebEngineSettings
app=QApplication([])
for font in Path('C:/Windows/Fonts').glob('segoeui*.ttf'):QFontDatabase.addApplicationFont(str(font))
totals=dict(customer_count=248,archived_customer_count=0,active_staff_count=4,site_count=1,device_count=8,terminal_count=1,open_till_count=1,transaction_count=42,sales_total=684.5,account_balance_total=0,package_minutes_total=8240,active_product_count=12,stock_units_total=86,extra_open_session_count=0)
with f.test_request_context('/'):
 html=render_template('independent/dashboard.html',totals=totals,sites=[{'name':'Demonstration Salon','code':'DEMO'}],staff=[{'name':'Demo Owner','role':'owner'},{'name':'Demo Manager','role':'manager'},{'name':'Demo Team','role':'staff'}],salon_tenant='demo',cloud_office={'slug':'demo','csrf':'demo','tills':[{'site_name':'Demonstration Salon','terminal_name':'Front Desk','online':True,'observed_at':'Demonstration'}]},url_for=lambda endpoint,**kw:'#demo',privacy_revision='',notice='')
view=QWebEngineView();view.settings().setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled,False);view.resize(1440,1150)
def capture():
 p=root/'static/website/screenshots/back-office.png';assert view.grab().save(str(p));print('Captured actual back-office dashboard template with synthetic demonstration totals.');app.quit()
view.loadFinished.connect(lambda ok:QTimer.singleShot(1500,capture) if ok else app.exit(2))
view.setHtml(html,QUrl('about:blank'));view.show();QTimer.singleShot(20000,lambda:app.exit(3));sys.exit(app.exec())
