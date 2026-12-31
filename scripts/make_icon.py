from PIL import Image, ImageDraw, ImageFont
from pathlib import Path

SIZE = 256
img = Image.new('RGBA', (SIZE, SIZE), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle((4, 4, SIZE - 4, SIZE - 4), radius=58, fill=(164, 58, 43, 255))
d.rounded_rectangle((14, 14, SIZE - 14, SIZE - 14), radius=48, outline=(255, 248, 239, 54), width=3)

font = None
for candidate in [
    r'C:\Windows\Fonts\simsun.ttc',
    r'C:\Windows\Fonts\msyh.ttc',
    r'C:\Windows\Fonts\msyhbd.ttc',
]:
    try:
        font = ImageFont.truetype(candidate, 170)
        print('using', candidate)
        break
    except OSError:
        continue
if font is None:
    raise SystemExit('No CJK font found')

d.text((SIZE / 2, SIZE / 2 - 2), '哲', font=font, fill=(255, 248, 239, 255), anchor='mm')
out = Path(__file__).resolve().parent.parent / 'static' / 'favicon.ico'
img.save(out, format='ICO', sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
print(out, out.stat().st_size)
