"""Append stable curves once; rebuild only the capture filter's mutable tail."""
import math
from PyQt6.QtCore import QPointF,QRect,QRectF,Qt
from PyQt6.QtGui import QImage,QPainter,QPainterPath,QColor,QPen
from editing.ne_edits import Stroke


class LiveStroke:
    def __init__(self):
        self.operation=None
        self.prefix=QPainterPath()
        self.next_index=1
        self.curves_built=0
        self.mode=None
        self.result_key=None;self.result=None
        self.outline_key=None;self.outline=None
        self.path_hits=0;self.outline_hits=0
        self.raster_key=None;self.raster=None
        self.raster_builds=0;self.raster_hits=0
        self.chunks=None;self.chunk_count=0

    def clear_raster(self):
        self.raster_key=None;self.raster=None

    def paint_sampled(self,painter,op,smooth,target,size,page_size):
        """Use the committed ink's rasterizer and pixel grid on both backends.

        Only the damaged visible tile is allocated, with two source pixels of
        padding for image filtering. Painting the full page on each sample
        would defeat the existing incremental input and redraw paths.
        """
        if not op['points']:return
        clip=target.intersected(painter.clipBoundingRect()) if painter.hasClipping() else target
        if clip.isEmpty():return
        sx,sy=size.width()/target.width(),size.height()/target.height()
        left=math.floor((clip.left()-target.left())*sx)-2
        top=math.floor((clip.top()-target.top())*sy)-2
        right=math.ceil((clip.right()-target.left())*sx)+2
        bottom=math.ceil((clip.bottom()-target.top())*sy)+2
        tile=QRect(left,top,right-left,bottom-top).intersected(QRect(0,0,size.width(),size.height()))
        if tile.isEmpty():return
        self.prepare(op,smooth)
        key=(self.result_key,op['color'],op.get('opacity',1.),size.width(),size.height(),tile.getRect())
        if self.raster_key==key and self.raster is not None:
            self.raster_hits+=1
        else:
            image=QImage(tile.size(),QImage.Format.Format_ARGB32_Premultiplied);image.fill(0)
            raster=QPainter(image)
            try:
                raster.translate(-tile.left(),-tile.top())
                raster.scale(size.width()/page_size[0],size.height()/page_size[1])
                # QImage's implicit device clip is not reported by
                # hasClipping(). Expose this tile in native page coordinates
                # so the real pen raster path also uses the spatial index.
                raster.setClipRect(QRectF(tile.left()*page_size[0]/size.width(),
                    tile.top()*page_size[1]/size.height(),
                    tile.width()*page_size[0]/size.width(),
                    tile.height()*page_size[1]/size.height()))
                self.paint(raster,op,smooth)
            finally:raster.end()
            self.raster=image;self.raster_key=key;self.raster_builds+=1
        destination=QRectF(target.left()+tile.left()/sx,target.top()+tile.top()/sy,
                           tile.width()/sx,tile.height()/sy)
        painter.drawImage(destination,self.raster)

    def _curve(self,path,points,index,width):
        from editing.ne_inkcurve import append_curve
        append_curve(path,points,index,width)
        self.curves_built+=1

    def _smart_curve(self,path,points,index,width):
        from editing.ne_smartink import append_smart_segment
        append_smart_segment(path,points,index,width)
        self.curves_built+=1

    def path(self,op,smooth=True):
        self.prepare(op,smooth)
        if self.chunks is not None and self.result is None:
            self.result=self.chunks.path()
        return self.result

    def prepare(self,op,smooth=True):
        points=op['points']
        if not points:
            self.chunks=None;self.result=QPainterPath();return self.result
        linear=bool(op.get('geometry_is_linear'))
        smart=bool(op.get('smart_interpolation'))
        mode=(smooth,bool(op.get('capture_smoothing')),smart,op['width'],linear)
        # Drag-defined shapes replace every vertex; an append-only prefix and
        # tail-only cache key are valid only for sampled freehand strokes.
        key=(id(op),mode,len(points),tuple(points if linear else points[-4:]))
        if self.operation is op and self.result_key==key:
            self.path_hits+=1;return self.result
        if not linear and op.get('capture_smoothing'):
            from rendering.ne_livechunks import LiveChunks
            if self.operation is not op or self.mode!=mode or len(points)<self.chunk_count:
                append=(lambda p,pts,i:self._smart_curve(p,pts,i,op['width'])) if smooth and smart else (
                    (lambda p,pts,i:self._curve(p,pts,i,op['width'])) if smooth else
                    (lambda p,pts,i:p.lineTo(*pts[i])))
                self.chunks=LiveChunks(points,append)
            self.operation=op;self.mode=mode;self.chunk_count=len(points)
            self.chunks.update(points);self.result_key=key;self.result=None
            return None
        self.chunks=None
        if linear:
            self.operation=op;self.mode=mode
            self.prefix=QPainterPath();self.next_index=1
            self.result=Stroke(tuple(points),op['color'],op['width'],geometry_is_linear=True).render_path
            self.result_key=key
            return self.result
        if self.operation is not op or self.mode!=mode or len(points)<self.next_index+1:
            self.operation=op;self.prefix=QPainterPath(QPointF(*points[0]));self.next_index=1
            self.mode=mode
        if smooth and not op.get('capture_smoothing'):
            self.result=Stroke(tuple(points),op['color'],op['width']).render_path
            self.result_key=key
            return self.result
        # Capture stabilization can still move points[-2]. Its neighbouring
        # segment is kept out of the permanent prefix until the next sample.
        if smooth and smart:
            while self.next_index<=len(points)-3:
                self._smart_curve(self.prefix,points,self.next_index,op['width'])
                self.next_index+=1
            result=QPainterPath(self.prefix)
            for index in range(self.next_index,len(points)):
                self._smart_curve(result,points,index,op['width'])
        elif smooth:
            while self.next_index<=len(points)-4:
                self._curve(self.prefix,points,self.next_index,op['width']);self.next_index+=1
            result=QPainterPath(self.prefix)
            for index in range(self.next_index,len(points)):self._curve(result,points,index,op['width'])
        else:
            while self.next_index<len(points)-1:
                self.prefix.lineTo(*points[self.next_index]);self.next_index+=1
            result=QPainterPath(self.prefix)
        if not smooth and len(points)>1:result.lineTo(*points[-1])
        self.result_key=key;self.result=result
        return result

    def paint(self,painter,op,smooth=True):
        points=op['points']
        if not points:return
        painter.save()
        try:
            painter.setRenderHint(painter.RenderHint.Antialiasing,True)
            painter.setOpacity(op.get('opacity',1.))
            if op.get('tool')=='tape':
                from editing.ne_eraser import tape_outline
                from rendering.ne_tape_patterns import paint_tape
                path=self.path(op,smooth)
                if self.outline_key==self.result_key and self.outline is not None:
                    self.outline_hits+=1
                else:
                    self.outline=tape_outline(path,op['width']);self.outline_key=self.result_key
                outline=self.outline
                paint_tape(painter,outline,op['color'],op['width'],op.get('tape_pattern',3))
                return
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(op['color']),op['width'],Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap,Qt.PenJoinStyle.RoundJoin))
            if len(points)==1:painter.drawPoint(QPointF(*points[0]))
            else:
                self.prepare(op,smooth)
                if self.chunks is not None and painter.hasClipping():
                    margin=abs(op['width'])+2.
                    clip=painter.clipBoundingRect().adjusted(-margin,-margin,margin,margin)
                    # One draw call keeps translucent self-intersections and
                    # highlighter joins at the same opacity as a whole stroke.
                    painter.drawPath(self.chunks.path(clip))
                else:painter.drawPath(self.path(op,smooth))
        finally:painter.restore()
