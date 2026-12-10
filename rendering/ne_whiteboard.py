"""Viewport-only whiteboard drawing over the native, single-page edit model.

The scroll surface is geometry, never a full-canvas bitmap. Expansion changes
the screen origin; native coordinates and paper size remain unchanged.
"""
from __future__ import annotations
import math
from PyQt6.QtCore import Qt, QRectF, QPointF, QTimer, QByteArray, QBuffer, QIODevice
from PyQt6.QtGui import QPainter, QColor, QImage
from rendering.ne_pdfview import PdfNoteCanvas
from rendering.ne_mixed_layers import paint_content
from formats.ne_whiteboard import COORDINATE_LIMIT


class WhiteboardCanvas(PdfNoteCanvas):
    is_whiteboard = True
    MIN_ZOOM = .1
    MAX_ZOOM = 5.
    COORDINATE_LIMIT = COORDINATE_LIMIT

    def __init__(self,*args,**kwargs):
        self._board_bounds=QRectF(-5500.,-4500.,11612.,9792.)
        self._board_scroll=None
        self._board_changing=False
        self._board_paint_rect=None
        from rendering.ne_boardcache import BoardContentCache
        self._board_content=BoardContentCache()
        super().__init__(*args,**kwargs)
        core=self.edits.core if hasattr(self.edits,'core') else self.edits
        core.coordinate_limit=self.COORDINATE_LIMIT
        if self.document is not None or self.page_count != 1:
            raise ValueError('白板必须为不含 PDF 背景的单一原生画布')
        self.editsChanged.connect(self._scheduleExtent)
        self._extent_timer=QTimer(self)
        self._extent_timer.setSingleShot(True)
        self._extent_timer.timeout.connect(self.ensureExtent)

    def stopRendering(self):
        self._board_content.clear()
        super().stopRendering()

    def pageLeft(self,page):
        return -self._board_bounds.left()*self.zoom

    def pageTop(self,page):
        return -self._board_bounds.top()*self.zoom

    def pageAt(self,y):
        return 0

    def setZoom(self,zoom):
        if hasattr(self,'edits'):self.finishGesture()
        value=float(zoom)
        if not math.isfinite(value):raise ValueError('缩放比例无效')
        self.zoom=max(self.MIN_ZOOM,min(self.MAX_ZOOM,value))
        self.draw_sizes=[(self.sizes[0][0]*self.zoom,self.sizes[0][1]*self.zoom)]
        self.tops=[self.pageTop(0)]
        self.setFixedSize(max(1,math.ceil(self._board_bounds.width()*self.zoom)),
                          max(1,math.ceil(self._board_bounds.height()*self.zoom)))
        self.clearCache()
        editor=getattr(self,'_sticky_inline',None)
        if editor is not None:editor.sync_geometry()
        self.update()

    def setSeamlessPages(self,enabled):
        self.seamless_pages=False

    def enablePageWarmup(self):
        pass

    def enableViewTiles(self):
        pass

    def pointOnPage(self,point,page=None):
        x=(point.x()-self.pageLeft(0))/self.zoom
        y=(point.y()-self.pageTop(0))/self.zoom
        if not all(math.isfinite(v) and abs(v)<=self.COORDINATE_LIMIT for v in (x,y)):
            return None
        return 0,(x,y)

    def initializeViewport(self,scroll):
        self._board_scroll=scroll
        scroll.horizontalScrollBar().valueChanged.connect(self._scheduleExtent)
        scroll.verticalScrollBar().valueChanged.connect(self._scheduleExtent)
        self.ensureExtent()

    def _scheduleExtent(self,*args):
        if not self._board_changing and hasattr(self,'_extent_timer'):
            self._extent_timer.start(50)

    def contentRect(self):
        rect=None
        def include(box):
            nonlocal rect
            if box.isValid() and all(math.isfinite(v) for v in (box.x(),box.y(),box.width(),box.height())):
                rect=box if rect is None else rect.united(box)
        for stroke in self.edits.state(0)[0]:
            x0,y0,x1,y1=stroke.bounds
            margin=max(1.,stroke.width)
            include(QRectF(x0-margin,y0-margin,max(.01,x1-x0)+2*margin,max(.01,y1-y0)+2*margin))
        for item in self.image_layers.items(0):
            include(QRectF(item['x'],item['y'],item['width'],item['height']))
        for item in self.official_image_edits.items.values():
            if not item['deleted']:
                r=item['raw']
                include(QRectF(*(float(r['data-'+k]) for k in ('x','y','width','height'))))
        for r in self.native_text.get(0,()):
            include(QRectF(r['x'],r['y'],r['width'],r['height']))
        from images.ne_connector_model import snapshot, route_points
        for spec in snapshot(self,0):
            points=spec[1] if spec[0]=='vertices' else route_points(spec[1],spec[2],spec[3]['path'],
                spec[3]['direction'],spec[3].get('target_side'),spec[3].get('bends'))
            for x,y in points:include(QRectF(x-8,y-8,16,16))
        return rect if rect is not None else QRectF(0,0,612,792)

    def _nativeCenter(self,scroll):
        return QPointF((scroll.horizontalScrollBar().value()+scroll.viewport().width()/2-self.pageLeft(0))/self.zoom,
                       (scroll.verticalScrollBar().value()+scroll.viewport().height()/2-self.pageTop(0))/self.zoom)

    def _centerOn(self,scroll,point):
        scroll.horizontalScrollBar().setValue(round(self.pageLeft(0)+point.x()*self.zoom-scroll.viewport().width()/2))
        scroll.verticalScrollBar().setValue(round(self.pageTop(0)+point.y()*self.zoom-scroll.viewport().height()/2))

    def ensureExtent(self):
        scroll=self._board_scroll
        if scroll is None or self._board_changing:return
        # Rebase only between pointer gestures; a gesture keeps one mapping.
        if (self.edits.pending or self.selection_drag or self._reading_pan is not None
                or getattr(self,'_image_drag',None) or getattr(self,'_image_resize_drag',None)
                or getattr(self,'_sticky_create_drag',None)):
            self._extent_timer.start(100)
            return
        self._board_changing=True
        try:
            center=self._nativeCenter(scroll)
            vw,vh=scroll.viewport().width()/self.zoom,scroll.viewport().height()/self.zoom
            visible=QRectF(center.x()-vw/2,center.y()-vh/2,vw,vh)
            margin=1000/self.zoom
            required=self.contentRect().united(visible).adjusted(-margin,-margin,margin,margin)
            required=required.intersected(QRectF(-self.COORDINATE_LIMIT,-self.COORDINATE_LIMIT,
                                                self.COORDINATE_LIMIT*2,self.COORDINATE_LIMIT*2))
            enlarged=self._board_bounds.united(required)
            if enlarged != self._board_bounds:
                self._board_bounds=enlarged
                self.setZoom(self.zoom)
                self._centerOn(scroll,center)
        finally:self._board_changing=False

    def zoomViewport(self,scroll,zoom):
        center=self._nativeCenter(scroll)
        self._board_changing=True
        try:
            self.setZoom(zoom)
            self._centerOn(scroll,center)
        finally:self._board_changing=False
        self.ensureExtent()

    def fitContent(self,scroll):
        self.finishGesture()
        box=self.contentRect().adjusted(-48,-48,48,48)
        zoom=min((scroll.viewport().width()-48)/box.width(),
                 (scroll.viewport().height()-48)/box.height(),1.)
        self._board_bounds=self._board_bounds.united(box.adjusted(-1000,-1000,1000,1000))
        self._board_changing=True
        try:
            self.setZoom(zoom)
            self._centerOn(scroll,box.center())
        finally:self._board_changing=False

    def whiteboardVisibleRect(self):
        return self._board_paint_rect or self._board_bounds

    def _paintBoard(self,painter,pixels,origin,scale,grid=True,thumbnail=False):
        painter.fillRect(pixels,QColor((self.paper_template or {}).get('background','#ffffff')))
        painter.save()
        try:
            painter.setClipRect(pixels,Qt.ClipOperation.IntersectClip)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing,True)
            box=QRectF((pixels.left()-origin.x())/scale,(pixels.top()-origin.y())/scale,
                       pixels.width()/scale,pixels.height()/scale)
            self._board_paint_rect=box
            if grid:
                pitch=34.
                while pitch*scale<14:pitch*=2
                while pitch*scale>100:pitch/=2
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor('#c8cfdb'))
                first_x=math.floor(box.left()/pitch)
                first_y=math.floor(box.top()/pitch)
                for col in range(first_x,math.ceil(box.right()/pitch)+1):
                    for row in range(first_y,math.ceil(box.bottom()/pitch)+1):
                        painter.drawEllipse(QPointF(origin.x()+col*pitch*scale,origin.y()+row*pitch*scale),1.,1.)
            target=QRectF(origin.x(),origin.y(),self.note_width*scale,self.note_height*scale)
            cached = not thumbnail and self._board_content.paint(self,painter,pixels,origin,scale)
            if not cached:
                paint_content(self,painter,0,target,include_ink=True if thumbnail else self.show_ink,
                              reveal_tape=False if thumbnail else self.tape_revealed)
            if not thumbnail and not cached:
                from editing.ne_shape_tools import paint_shape_preview
                paint_shape_preview(self,painter,0,target)
            self.paintConnectors(painter,0,target)
            if not thumbnail:
                self.paintSelectionOverlay(painter,0,target)
                self.paintImageSelection(painter,0,target)
        finally:
            self._board_paint_rect=None
            painter.restore()

    def paintVisible(self,painter,rect,dpr,*,strict=False):
        try:
            self._paintBoard(painter,QRectF(rect),QPointF(self.pageLeft(0),self.pageTop(0)),self.zoom)
            self.paintEraserCursor(painter)
            self.paintBrushCursor(painter)
            self.paintStickyCreatePreview(painter)
            if not self._first_paint_ready:
                self._first_paint_ready=True
                self.firstPaintReady.emit()
        except Exception as exc:
            from infrastructure.ne_diagnostics import exception
            exception('whiteboard paint',exc)
            if strict:raise

    def _boundedSelectionScale(self,bounds,anchor,requested):
        if not math.isfinite(requested) or requested<=0:raise ValueError('缩放比例应大于零')
        widths=[s.width for i,s in enumerate(self.edits.state(0)[0]) if i in self.selected_indices]
        maximum=min(20.,1000/max(widths)) if widths else 20.
        for edge,origin in ((bounds.left(),anchor[0]),(bounds.right(),anchor[0]),
                            (bounds.top(),anchor[1]),(bounds.bottom(),anchor[1])):
            delta=edge-origin
            if delta>1e-10:maximum=min(maximum,(self.COORDINATE_LIMIT-origin)/delta)
            elif delta<-1e-10:maximum=min(maximum,(-self.COORDINATE_LIMIT-origin)/delta)
        return max(.01,min(maximum,requested))

    def resizeImageCorner(self,original,corner,point,page):
        from images.ne_image_resize import resize_corner
        offset=self.COORDINATE_LIMIT
        x,y,w,h=original
        box=resize_corner((x+offset,y+offset,w,h),corner,
                          (point[0]+offset,point[1]+offset),(offset*2,offset*2))
        return box[0]-offset,box[1]-offset,box[2],box[3]

    def thumbnailBytes(self):
        box=self.contentRect().adjusted(-32,-32,32,32)
        scale=min(600/box.width(),600/box.height())
        image=QImage(max(1,round(box.width()*scale)),max(1,round(box.height()*scale)),
                     QImage.Format.Format_ARGB32_Premultiplied)
        painter=QPainter(image)
        try:self._paintBoard(painter,QRectF(image.rect()),QPointF(-box.x()*scale,-box.y()*scale),scale,grid=False,thumbnail=True)
        finally:painter.end()
        data=QByteArray()
        stream=QBuffer(data)
        stream.open(QIODevice.OpenModeFlag.WriteOnly)
        try:
            if not image.save(stream,'PNG'):raise OSError('无法生成白板封面')
        finally:stream.close()
        return bytes(data)
