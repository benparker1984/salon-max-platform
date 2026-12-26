"""Install the shared room image picker without restarting the native till."""
import argparse,shutil
from pathlib import Path
from datetime import datetime,timezone
from install_privacy_sync import restart_backoffice

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--stage-root',type=Path,required=True);args=parser.parse_args()
    root=Path.home()/'Salon-Max';stage=args.stage_root
    files=['unified_backoffice_web.py','bed_images.py','room_library_client.py','templates/sunbed_settings.html',
           'templates/room_image_picker.html','static/room-library.js','docs/sunbed-manufacturer-model-catalogue-starter.csv']
    files += [str(path.relative_to(stage)).replace('\\','/') for path in (stage/'static/bed-library').glob('*') if path.is_file()]
    backup=root/'ops/room-library-rollback'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    for name in files:
        if not (stage/name).is_file():raise ValueError('Missing staged file: '+name)
    for name in files:
        target=root/name
        if target.exists():
            saved=backup/name;saved.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(target,saved)
        target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(stage/name,target)
    restart_backoffice(root/'app.py');print('Room image library installed; native till left running.')
if __name__=='__main__':main()
