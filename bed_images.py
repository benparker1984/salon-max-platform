"""Vetted built-in room pictures and safe upload preparation."""
import io,warnings,json
from pathlib import Path
UPLOAD_LIMIT=20*1024*1024
LIBRARY={
 'megasun-k7':('megaSun K7','bed-library/megasun-k7.webp'),
 'megasun-k9s':('megaSun K9S','website/megasun-k9s.webp'),
 'megasun-7900-alpha-deluxe':('megaSun 7900 Alpha Deluxe','bed-library/megasun-7900-alpha-deluxe.webp'),
 'megasun-smartsun-tower':('megaSun smartSun tower','bed-library/megasun-smartsun-tower.webp')}
MODELS={'megasun-k7':'K7','megasun-k9s':'K9S','megasun-7900-alpha-deluxe':'7900 Alpha Deluxe','megasun-smartsun-tower':'smartSun'}
# Curated manufacturer downloads; provenance is kept with the checked-in catalogue.
MANUFACTURERS={key:'megaSun / KBL' for key in LIBRARY}
CATALOGUE_ENTRIES=[]
for name in ('kbl-catalogue.json','ergoline-catalogue.json'):
    path=Path(__file__).parent/'static/bed-library'/name
    if path.exists():CATALOGUE_ENTRIES.extend(json.loads(path.read_text(encoding='utf-8')))
for entry in CATALOGUE_ENTRIES:
    LIBRARY[entry['id']]=(entry['title'],entry['file'])
    MODELS[entry['id']]=entry['model']
    MANUFACTURERS[entry['id']]=entry['manufacturer']

def builtin_entries():
    return [dict(id=key,manufacturer=MANUFACTURERS[key],model=MODELS[key],title=value[0],preview='/static/'+value[1],scope='Salon Max library') for key,value in LIBRARY.items()]
def library_image(choice):
    if choice.startswith('library:'):
        from room_library_client import content
        return content(choice[8:])
    if choice not in LIBRARY:raise ValueError('Choose a picture from the image library.')
    return (Path(__file__).parent/'static'/LIBRARY[choice][1]).read_bytes()

def prepare(data):
    if not data or len(data)>UPLOAD_LIMIT:raise ValueError('Choose a photo no larger than 20 MB.')
    from PIL import Image,ImageOps,UnidentifiedImageError
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error',Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as image:
                if image.format not in {'JPEG','PNG','WEBP'}:raise ValueError('Choose a JPEG, PNG or WebP photo.')
                if image.width*image.height>40000000:raise ValueError('Choose a photo under 40 megapixels.')
                image=ImageOps.exif_transpose(image)
                image.thumbnail((1600,1600))
                image=image.convert('RGBA' if 'A' in image.getbands() or 'transparency' in image.info else 'RGB')
                out=io.BytesIO();image.save(out,format='WEBP',quality=82,method=4)
                if out.tell()>2*1024*1024:raise ValueError('This photo is still too large. Choose a smaller image.')
                return out.getvalue()
    except (UnidentifiedImageError,OSError,Image.DecompressionBombError,Image.DecompressionBombWarning):
        raise ValueError('This image cannot be read safely. Choose a JPEG, PNG or WebP photo.') from None
