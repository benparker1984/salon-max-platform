import os,sys
from pathlib import Path
from dataclasses import asdict
os.environ['QT_QPA_PLATFORM']='offscreen'
root=Path(__file__).resolve().parents[1];sys.path.insert(0,str(root/'pi/till-source'))
from native_till_app import app as ui
from native_till_app.styles import APP_STYLESHEET
app=ui.QApplication([])
from PySide6.QtGui import QFontDatabase,QFont
for f in Path('C:/Windows/Fonts').glob('segoeui*.ttf'):QFontDatabase.addApplicationFont(str(f))
app.setFont(QFont('Segoe UI',10));app.setStyleSheet(APP_STYLESHEET)
class DemoRepository:
 def branding_settings(self):return {'logo_path':''}
 def sunbed_status_rows(self,session):return [dict(display_name=f'Bed {n}',custom_name=f'Room {n}',bed_number=n,bed_type='lay_down' if n<7 else 'stand_up',image_path='') for n in range(1,9)]
repo=DemoRepository();state={'prep_minutes':2,'cooldown_minutes':2}
board=ui.SunbedBoardPage(repo,ui.AppSession(staff_row={'name':'Demo Manager','role':'manager'}),state,lambda:None,lambda:None,lambda:None,lambda:None)
board.timer.stop()
for n,phase,left,total in [(1,'tanning',384,600),(2,'prep',70,120),(3,'cooldown',90,120),(5,'tanning',180,720)]:
 st=board.bed_runtime(n);st.update(current_phase=phase,time_left=left,phase_total_seconds=total,phase_elapsed_seconds=total-left,active_customer_name=f'Demo Visitor {n:02}',active_payment_method='Course',active_minutes=10,cooldown_seconds_remaining=120 if phase!='cooldown' else 0,tanning_seconds_remaining=600 if phase=='prep' else 0)
for number,(bed,mins) in enumerate([(1,8),(1,10),(2,6),(4,9),(5,12),(7,8)],1):
 pending=ui.PendingSale(100+number,f'Demo Customer {number:02}',str(1000+number),mins,'Course',0,f'Room {bed}',target_bed_number=bed)
 board.bed_queue(bed).append(board.queue_item_from_pending(pending))
board.refresh_view()
from PySide6.QtCore import QCoreApplication,QEvent
QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
board.resize(1600,1080);board.show();app.processEvents();board.queue_table.selectRow(0);app.processEvents()
p=root/'static/website/screenshots';p.mkdir(exist_ok=True)
assert board.grab().save(str(p/'till-queue.png'))
queue_panel=board.queue_table.parentWidget();queue_panel.setFixedHeight(430);app.processEvents()
assert queue_panel.grab().save(str(p/'queue-detail.png'))
board.close();print('Captured actual SunbedBoardPage with synthetic session/queue data; no database, GPIO, network or uploaded images used.')
