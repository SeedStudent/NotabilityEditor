"""Bounded viewport layers for whiteboards; native coordinates stay unbounded."""
import math

from PyQt6.QtCore import QPoint, QRectF, Qt
from PyQt6.QtGui import QImage, QPainter

from rendering import ne_mixed_layers as layers


class BoardContentCache:
    BUDGET = 32*1024*1024

    def __init__(self):
        self.key = None
        self.images = None
        self.strokes = ()
        self.revision = None

    def clear(self):
        self.key = self.images = self.revision = None
        self.strokes = ()

    @staticmethod
    def _bounds(strokes):
        result = QRectF()
        for stroke in strokes:
            x0, y0, x1, y1 = stroke.bounds
            pad = max(2., stroke.width*2)
            box = QRectF(x0-pad, y0-pad, x1-x0+2*pad, y1-y0+2*pad)
            result = box if result.isEmpty() else result.united(box)
        return result

    def paint(self, canvas, painter, pixels, origin, scale):
        core = getattr(canvas.edits, 'core', canvas.edits)
        if (canvas.selectionMovingOnPage(0) or getattr(canvas, '_image_drag', None)
                or getattr(canvas, '_image_resize_drag', None) or core.erasing_pages):
            self.key = None
            return False
        scroll = canvas._board_scroll
        if scroll is not None:
            top_left = canvas.mapFrom(scroll.viewport(), QPoint(0, 0))
            rect = QRectF(top_left.x(), top_left.y(),
                          scroll.viewport().width(), scroll.viewport().height())
        else:
            rect = QRectF(pixels).toAlignedRect().toRectF()
        dpr = painter.device().devicePixelRatioF()
        width, height = math.ceil(rect.width()*dpr), math.ceil(rect.height()*dpr)
        if width*height*8 > self.BUDGET or width <= 0 or height <= 0:
            self.key = None
            self.images = None
            return False
        key = (rect.getRect(), origin.x(), origin.y(), scale, dpr,
               canvas.content_cache.epoch, canvas.show_ink, canvas.ink_smoothing,
               canvas.tape_revealed)
        revision = (core.token, core.cursor)
        damage = None
        if self.key == key and self.revision != revision:
            token, cursor = self.revision
            operations = core.history[cursor:core.cursor]
            append = (cursor < core.cursor
                      and (core.history[cursor-1][0] if cursor else None) == token
                      and all(op['kind'] in ('draw', 'erase')
                              or (op['kind'] == 'compound' and op.get('_append_draws'))
                              for _, op in operations))
            if append:
                current = core.state(0)[0]
                old_ids = {id(stroke) for stroke in self.strokes}
                new_ids = {id(stroke) for stroke in current}
                changed = [stroke for stroke in self.strokes if id(stroke) not in new_ids]
                changed.extend(stroke for stroke in current if id(stroke) not in old_ids)
                native = self._bounds(changed)
                damage = QRectF(origin.x()+native.x()*scale,
                                origin.y()+native.y()*scale,
                                native.width()*scale, native.height()*scale)
                damage = damage.adjusted(-3, -3, 3, 3).toAlignedRect().toRectF().intersected(rect)
            else:
                self.key = None
        if self.key != key:
            self.images = []
            for _ in range(2):
                image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
                image.setDevicePixelRatio(dpr)
                image.fill(0)
                self.images.append(image)
            damage = rect
        target = QRectF(origin.x(), origin.y(),
                        canvas.note_width*scale, canvas.note_height*scale)
        if damage is not None and not damage.isEmpty():
            previous_box = canvas._board_paint_rect
            canvas._board_paint_rect = QRectF(
                (damage.x()-origin.x())/scale, (damage.y()-origin.y())/scale,
                damage.width()/scale, damage.height()/scale)
            try:
                entries = layers.scene(canvas, 0, include_ink=canvas.show_ink,
                                       static=True, stable_svg=True)
                for front, image in enumerate(self.images):
                    raster = QPainter(image)
                    try:
                        raster.translate(-rect.x(), -rect.y())
                        raster.setClipRect(damage)
                        raster.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
                        raster.fillRect(damage, Qt.GlobalColor.transparent)
                        raster.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
                        if not front:
                            canvas.paintInsertedImages(raster, 0, target, front=False)
                            layers.paint_native_scene(canvas, raster, 0, target, entries=entries,
                                                      reveal_tape=canvas.tape_revealed)
                        else:
                            canvas.paintInsertedImages(raster, 0, target, front=True)
                    finally:
                        raster.end()
            finally:
                canvas._board_paint_rect = previous_box
        if self.key != key or self.revision != revision:
            self.strokes = tuple(core.state(0)[0])
        self.key, self.revision = key, revision
        operation = core.pending
        back = self.images[0]
        if (canvas.show_ink and operation and operation['kind'] == 'draw'
                and operation.get('_shape_paths')):
            # Match committed ink's raster sampling and alpha composition.
            from editing.ne_shape_tools import paint_shape_preview
            back = back.copy()
            raster = QPainter(back)
            try:
                raster.translate(-rect.x(), -rect.y())
                paint_shape_preview(canvas, raster, 0, target)
            finally:
                raster.end()
        painter.drawImage(rect.topLeft(), back)
        if (canvas.show_ink and operation and operation['kind'] == 'draw'
                and not operation.get('_shape_paths')):
            clip = QRectF(pixels).intersected(rect).toAlignedRect()
            if not clip.isEmpty():
                live = QImage(math.ceil(clip.width()*dpr), math.ceil(clip.height()*dpr),
                              QImage.Format.Format_ARGB32_Premultiplied)
                live.setDevicePixelRatio(dpr)
                live.fill(0)
                raster = QPainter(live)
                try:
                    raster.translate(origin.x()-clip.x(), origin.y()-clip.y())
                    raster.scale(scale, scale)
                    raster.setClipRect(QRectF((clip.x()-origin.x())/scale,
                                             (clip.y()-origin.y())/scale,
                                             clip.width()/scale, clip.height()/scale))
                    canvas.content_cache.live.paint(raster, operation, canvas.ink_smoothing)
                finally:
                    raster.end()
                painter.drawImage(QPoint(clip.x(), clip.y()), live)
        painter.drawImage(rect.topLeft(), self.images[1])
        return True
