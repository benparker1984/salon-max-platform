"""Vetted built-in room pictures and safe upload preparation."""
import io,warnings
from pathlib import Path
UPLOAD_LIMIT=20*1024*1024
LIBRARY={'megasun-k7':('megaSun K7','website/megasun-k7.webp'),
         'megasun-k9s':('megaSun K9S','website/megasun-k9s.webp')}
def library_image(choice):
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
                image=image.convert('RGBA' if 'A' in image.getbands() else 'RGB')
                out=io.BytesIO();image.save(out,format='WEBP',quality=82,method=4)
                if out.tell()>2*1024*1024:raise ValueError('This photo is still too large. Choose a smaller image.')
                return out.getvalue()
    except (UnidentifiedImageError,OSError,Image.DecompressionBombError,Image.DecompressionBombWarning):
        raise ValueError('This image cannot be read safely. Choose a JPEG, PNG or WebP photo.') from None
