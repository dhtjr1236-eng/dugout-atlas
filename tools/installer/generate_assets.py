"""Build code-drawn installer artwork; no external fonts or user images shipped."""
from pathlib import Path
import os
import sys
from io import BytesIO
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent / 'assets'


def cong_art() -> Image.Image:
    """Render the actual app mascot at a fixed pose and brand palette."""
    sys.path.insert(0, str(ROOT))
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PyQt6.QtCore import QBuffer, QIODevice, QPoint, Qt
    from PyQt6.QtGui import QPainter, QPixmap, QRegion
    from PyQt6.QtWidgets import QApplication, QWidget
    from ui import scorebook

    app = QApplication.instance() or QApplication([])
    get_theme = scorebook.active_theme
    try:
        scorebook.active_theme = lambda: 'light'
        mascot = scorebook.LoadingCompanion()
        mascot.resize(480, 480)
        mascot.phase = .10
        pixmap = QPixmap(mascot.size())
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        try:
            mascot.render(painter, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
        finally:
            painter.end()
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if not pixmap.save(buffer, 'PNG'):
            raise RuntimeError('Could not render Cong')
        return Image.open(BytesIO(bytes(buffer.data()))).convert('RGBA')
    finally:
        scorebook.active_theme = get_theme


def generate(version: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    accent = '#00E5FF'
    icon = Image.new('RGBA', (256, 256), '#081322')
    draw = ImageDraw.Draw(icon)
    draw.line([(128, 26), (230, 128), (128, 230), (26, 128), (128, 26)], fill=accent, width=12)
    draw.ellipse((87, 87, 169, 169), outline='white', width=5)
    draw.arc((95, 88, 121, 168), -90, 90, fill=accent, width=4)
    draw.arc((135, 88, 161, 168), 90, 270, fill=accent, width=4)
    icon.save(OUT / 'app.ico', sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    hero = Image.new('RGB', (704, 1068), '#0B1734')
    d = ImageDraw.Draw(hero)
    for y in range(1068):
        t = y / 1067
        color = tuple(round(a + (b - a) * t) for a, b in zip((13, 26, 57), (19, 49, 110)))
        d.line((0, y, 703, y), fill=color)
    for r in (174, 205, 236):
        d.ellipse((352-r, 608-r, 352+r, 608+r), outline='#2C4B85', width=2)
    font_dir = Path('C:/Windows/Fonts')

    def font(size, bold=False):
        return ImageFont.truetype(str(font_dir / ('segoeuib.ttf' if bold else 'segoeui.ttf')), size)

    d.text((52, 58), 'WINDOWS SETUP', font=font(24, True), fill='#AFC6FF')
    d.text((48, 111), 'Dugout', font=font(88, True), fill='#F7FAFF')
    d.text((48, 204), 'Atlas', font=font(88, True), fill='#F7FAFF')
    version_font = font(36, True)
    badge_w = int(d.textlength(version, font=version_font)) + 40
    d.rounded_rectangle((54, 333, 54 + badge_w, 389), radius=14, fill='#284C9A')
    d.text((74, 336), version, font=version_font, fill='#FFFFFF')
    mascot = cong_art().resize((416, 416), Image.Resampling.LANCZOS)
    hero.paste(mascot, (144, 388), mascot)
    d.line((52, 884, 652, 884), fill='#567CB7', width=2)
    d.text((52, 922), 'YOUR BASEBALL SCOREBOOK', font=font(27, True), fill='#F7FAFF')
    d.text((52, 972), 'GAME DAY  /  PLAYER ANALYSIS', font=font(23), fill='#BDD1F7')
    hero.save(OUT / 'hero.bmp')


if __name__ == '__main__':
    generate(sys.argv[1])
