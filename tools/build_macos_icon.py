"""Render the existing SVG at native macOS icon sizes; no extra image library."""
import os
from pathlib import Path
import sys

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QGuiApplication, QImage, QPainter
from PyQt6.QtSvg import QSvgRenderer


def main():
    destination = Path(sys.argv[1])
    destination.mkdir(parents=True, exist_ok=True)
    app = QGuiApplication([])
    renderer = QSvgRenderer(str(Path(__file__).resolve().parents[1] / 'assets' / 'notability-viewer.svg'))
    if not renderer.isValid():
        raise RuntimeError('Cannot load the project SVG icon')
    for size in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            pixels = size * scale
            image = QImage(pixels, pixels, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(Qt.GlobalColor.transparent)
            painter = QPainter(image)
            renderer.render(painter, QRectF(0, 0, pixels, pixels))
            painter.end()
            suffix = '@2x' if scale == 2 else ''
            if not image.save(str(destination / f'icon_{size}x{size}{suffix}.png')):
                raise RuntimeError('Cannot write icon PNG')
    app.quit()


if __name__ == '__main__':
    main()
