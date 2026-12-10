"""Mouse/tablet editing in page coordinates, independent of zoom and DPI."""
from infrastructure.ne_diagnostics import operation as diagnostic_operation
from infrastructure.ne_diagnostics import gesture as diagnostic_gesture
from collections import OrderedDict
from dataclasses import replace
from time import monotonic
from PyQt6.QtCore import Qt,QRectF,QEvent,QByteArray,QBuffer,QIODevice,QSize,QTimer,QPoint,QPointF
from PyQt6.QtGui import QPainter,QPainterPath,QPen,QColor,QImage,QCursor
from PyQt6.QtWidgets import QApplication
from editing.ne_edits import EditModel,Stroke,HIGHLIGHT_COLORS,svg_strokes,paint_strokes
from editing.ne_selection import SelectionMixin
from editing.ne_brushmetrics import brush_preview_radii
from images.ne_image_resize import resize_corner
from editing.ne_continuous_ink import ContinuousInkMixin
from editing.ne_shape_tools import ShapeDrawingMixin

# A pen tap or a shaky hand loses a few pixels between presses, so the wake
# window and the "did not drag" radius stay generous on purpose.
STICKY_CLICK_MS=800
STICKY_REACH=24


class _TabletPointerEvent:
    """Expose a tablet event through the mouse-event surface used by editing."""
    def __init__(self,kind,position,global_position,modifiers,timestamp):
        self._kind=kind;self._position=position;self._global_position=global_position
        self._modifiers=modifiers;self._timestamp=timestamp;self.accepted=False

    def type(self):return self._kind
    def position(self):return self._position
    def globalPosition(self):return self._global_position
    def button(self):
        return (Qt.MouseButton.NoButton if self._kind==QEvent.Type.MouseMove
                else Qt.MouseButton.LeftButton)
    def buttons(self):
        return (Qt.MouseButton.NoButton if self._kind==QEvent.Type.MouseButtonRelease
                else Qt.MouseButton.LeftButton)
    def modifiers(self):return self._modifiers
    def timestamp(self):return self._timestamp
    def accept(self):self.accepted=True
    def ignore(self):self.accepted=False


class EditingMixin(ShapeDrawingMixin,ContinuousInkMixin,SelectionMixin):
    def initEditing(self):
        self.original_edit_cache=OrderedDict()
        self.edits=EditModel(self.originalStrokes)
        self.edit_tool='read';self.pen_color='#e53935';self.pen_width=2.0
        self.shape_kind='rectangle';self.shape_color='#e53935';self.shape_width=2.0
        self.highlight_color=HIGHLIGHT_COLORS['黄'];self.highlight_width=16.0;self.highlight_opacity=.42
        self.tape_color='#d5ebf5';self.tape_width=24.;self.tape_pattern=0;self.tape_revealed=False
        self.eraser_width=18.;self.eraser_mode='partial';self.hover_point=None
        self.initSelection()
        self._continuous_draw=None
        self.sampling_precision=.05
        self.smart_interpolation=True
        (self.edits.core if hasattr(self.edits,'core') else self.edits).smart_interpolation=True
        self._drag_scroll_timer=QTimer(self);self._drag_scroll_timer.setInterval(30)
        self._drag_scroll_timer.timeout.connect(self._scrollWhileDragging)
        self._reading_pan=None;self._reading_pan_momentum=(0.,0.)
        self._connector_bend_drag=None
        self._connector_endpoint_drag=None
        self._sticky_click=None;self._sticky_pending_edit=None
        self._reading_pan_timer=QTimer(self);self._reading_pan_timer.setInterval(16)
        self._reading_pan_timer.timeout.connect(self._advanceReadingPanMomentum)
        self.setMouseTracking(True);self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def originalStrokes(self,page):
        if page not in self.original_edit_cache:
            self.original_edit_cache[page]=svg_strokes(self.ink.get(page,[]),0 if self.local_ink else page,self.note_height)
            while len(self.original_edit_cache)>8:self.original_edit_cache.popitem(last=False)
        self.original_edit_cache.move_to_end(page)
        return self.original_edit_cache[page]

    def editPageSize(self,page):
        if self.page_layout:return self.sizes[page]
        return (self.note_width,self.note_height) if self.archive_path or self.ink else self.sizes[page]

    def resizeImageCorner(self,original,corner,point,page):
        return resize_corner(original,corner,point,self.editPageSize(page))

    def setSamplingPrecision(self,value):
        import math
        try:value=float(value)
        except (ValueError,TypeError):value=.05
        if not math.isfinite(value):value=.05
        self.finishGesture()
        self.sampling_precision=max(.01,min(2.,value))
        core=self.edits.core if hasattr(self.edits,'core') else self.edits
        core.sample_spacing=self.sampling_precision

    def setSmartInterpolation(self,enabled):
        self.finishGesture()
        self.smart_interpolation=bool(enabled)
        core=self.edits.core if hasattr(self.edits,'core') else self.edits
        core.smart_interpolation=self.smart_interpolation

    def setEditTool(self,tool):
        if getattr(self,'read_only',False):
            tool='read'
        self.finishGesture()
        self._cancelReadingPan()
        if tool!='select':self.clearSelection()
        image_selection_cleared=tool not in ('image','sticky') and bool(getattr(self,'selected_image',None))
        if tool not in ('image','sticky') and hasattr(self,'selected_image'):self.selected_image=None
        self.edit_tool=tool
        if image_selection_cleared:self.selectionChanged.emit(len(self.selected_indices))
        self._updatePointerHover(self.hover_point)
        self.update()

    def _updatePointerHover(self, fallback=None):
        view = getattr(self.window(), 'editor_view', None)
        if view is not None and view.owner.canvas is self:
            view.sync_cursor()
        else:
            self._moveHover(fallback)

    def _syncBrushCursor(self):
        resize_cursor=self._selectionResizeCursor(self.hover_point)
        is_brush = self.edit_tool in ('draw', 'highlight', 'tape', 'erase')
        inside_page = (is_brush and self.show_ink and self.hover_point is not None
                       and self.pointOnPage(self.hover_point) is not None)
        if getattr(self, '_navigation_drag', False):
            shape = Qt.CursorShape.ClosedHandCursor
        elif resize_cursor is not None:
            shape = resize_cursor
        elif inside_page:
            shape = Qt.CursorShape.BlankCursor
        elif self._reading_pan is not None:
            shape = Qt.CursorShape.ClosedHandCursor
        elif self.edit_tool == 'read' or (self.hover_point is not None and self.pointOnPage(self.hover_point) is None):
            shape = Qt.CursorShape.OpenHandCursor
        elif self.edit_tool in ('erase', 'select', 'image', 'shape', 'sticky'):
            shape = Qt.CursorShape.CrossCursor
        else:
            shape = Qt.CursorShape.ArrowCursor
        if self.cursor().shape() != shape:
            self.setCursor(shape)

    def _readingScrollArea(self):
        scroll=getattr(self.window(),'scroll',None)
        if scroll is None:
            return None
        vbar=scroll.verticalScrollBar();hbar=scroll.horizontalScrollBar()
        if vbar.maximum()<=vbar.minimum() and hbar.maximum()<=hbar.minimum():
            return None
        return scroll

    def _cancelReadingPan(self):
        if hasattr(self,'_reading_pan_timer'):self._reading_pan_timer.stop()
        self._reading_pan=None;self._reading_pan_momentum=(0.,0.)

    def beginReadingPan(self,position,global_position=None):
        if self.edit_tool!='read':
            return False
        scroll=self._readingScrollArea()
        if scroll is None:
            return False
        self._cancelReadingPan()
        vbar=scroll.verticalScrollBar();hbar=scroll.horizontalScrollBar()
        point=global_position if global_position is not None else position
        self._reading_pan={
            'start':(point.x(),point.y()),
            'vertical':vbar.value(),
            'horizontal':hbar.value(),
            'samples':[(monotonic(),point.x(),point.y())],
        }
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        return True

    def extendReadingPan(self,position,global_position=None):
        pan=self._reading_pan
        if pan is None:
            return False
        scroll=self._readingScrollArea()
        if scroll is None:
            self._cancelReadingPan();self._syncBrushCursor()
            return False
        point=global_position if global_position is not None else position
        start_x,start_y=pan['start']
        dx=point.x()-start_x;dy=point.y()-start_y
        scroll.horizontalScrollBar().setValue(round(pan['horizontal']-dx))
        scroll.verticalScrollBar().setValue(round(pan['vertical']-dy))
        now=monotonic();samples=pan['samples']
        if (abs(point.x()-samples[-1][1])>.01 or
                abs(point.y()-samples[-1][2])>.01):
            samples.append((now,point.x(),point.y()))
        while len(samples)>4 or (len(samples)>2 and now-samples[0][0]>.12):
            samples.pop(0)
        return True

    def finishReadingPan(self,position=None,global_position=None):
        pan=self._reading_pan
        if pan is None:
            return False
        if position is not None:
            self.extendReadingPan(position,global_position)
        samples=pan['samples']
        self._reading_pan=None
        if len(samples)>=2:
            first=samples[-2];last=samples[-1];elapsed=last[0]-first[0]
            if 0.001<elapsed<.08:
                vx=-(last[1]-first[1])/elapsed
                vy=-(last[2]-first[2])/elapsed
                if vx*vx+vy*vy>=400:
                    self._reading_pan_momentum=(vx,vy)
                    self._reading_pan_timer.start()
        self._syncBrushCursor()
        return True

    def _advanceReadingPanMomentum(self):
        scroll=self._readingScrollArea()
        if scroll is None or self.edit_tool!='read':
            self._cancelReadingPan();self._syncBrushCursor();return
        vx,vy=self._reading_pan_momentum
        if vx*vx+vy*vy<400:
            self._cancelReadingPan();self._syncBrushCursor();return
        vbar=scroll.verticalScrollBar();hbar=scroll.horizontalScrollBar()
        old_v=vbar.value();old_h=hbar.value()
        hbar.setValue(round(old_h+vx/60))
        vbar.setValue(round(old_v+vy/60))
        if hbar.value()==old_h and (old_h<=hbar.minimum() or old_h>=hbar.maximum()):vx=0.
        if vbar.value()==old_v and (old_v<=vbar.minimum() or old_v>=vbar.maximum()):vy=0.
        vx*=.88;vy*=.88
        self._reading_pan_momentum=(vx,vy)

    def brushPreviewRect(self):
        """On-screen footprint of a pen/highlighter nib, in logical widget pixels."""
        if self.edit_tool not in ('draw', 'highlight', 'tape') or not self.show_ink or self.hover_point is None:
            return None
        hit = self.pointOnPage(self.hover_point)
        if hit is None:
            return None
        page, _ = hit
        page_width, page_height = self.editPageSize(page)
        draw_width, draw_height = self.draw_sizes[page]
        width = self.pen_width if self.edit_tool == 'draw' else self.tape_width if self.edit_tool == 'tape' else self.highlight_width
        rx, ry = brush_preview_radii(width, draw_width, draw_height, page_width, page_height)
        point = self.hover_point
        return (page, QRectF(point.x()-rx, point.y()-ry, rx*2, ry*2))

    def paintBrushCursor(self, painter):
        geometry = self.brushPreviewRect()
        if geometry is None:
            return
        page, bounds = geometry
        draw_width, draw_height = self.draw_sizes[page]
        left = self.pageLeft(page)
        top = self.pageTop(page)
        color = QColor(self.pen_color if self.edit_tool == 'draw' else self.tape_color if self.edit_tool == 'tape' else self.highlight_color)
        # A semi-transparent fill helps assess the area without obscuring text.
        color.setAlphaF(.25 if self.edit_tool == 'draw' else self.highlight_opacity)
        outline = QColor(self.pen_color if self.edit_tool == 'draw' else self.tape_color if self.edit_tool == 'tape' else self.highlight_color)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if not getattr(self,'is_whiteboard',False):
            painter.setClipRect(QRectF(left, top, draw_width, draw_height),Qt.ClipOperation.IntersectClip)
        # At subpixel widths the actual circular footprint may be hard to spot.
        # Draw a separate, nonfilled locator ring; the central painted nib remains
        # at exactly the chosen page-unit width (independent of the locator size).
        if bounds.width() < 5 or bounds.height() < 5:
            center = bounds.center()
            ring = QRectF(center.x()-4, center.y()-4, 8, 8)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(255,255,255,220), 2))
            painter.drawEllipse(ring)
            painter.setPen(QPen(outline, 1))
            painter.drawEllipse(ring)
            painter.setBrush(color)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(bounds)
            painter.restore()
            return
        painter.setBrush(color)
        painter.setPen(QPen(QColor(255,255,255,220),2))
        painter.drawEllipse(bounds)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(outline,1))
        painter.drawEllipse(bounds)
        painter.restore()

    def setPenColor(self,color):self.pen_color=color

    def setTapeRevealed(self, revealed):
        self.finishGesture()
        self.tape_revealed=bool(revealed)
        self.content_cache.clear()
        self.update()

    def pointOnPage(self,point,page=None):
        page=self.pageAt(point.y()) if page is None else page
        w,h=self.draw_sizes[page];left=self.pageLeft(page);top=self.pageTop(page)
        if not QRectF(left,top,w,h).contains(point):return None
        nw,nh=self.editPageSize(page)
        return page,((point.x()-left)*nw/w,(point.y()-top)*nh/h)

    def finishStickyCreate(self,position):
        """Commit a diagonal sticky drag; a tap or tiny drag never creates."""
        drag=getattr(self,'_sticky_create_drag',None)
        style=getattr(self,'_sticky_create_style',None)
        self._sticky_create_drag=None
        self._sticky_create_style=None
        if drag is None:return
        page,x0,y0,x1,y1=drag
        hit=self.pointOnPage(position)
        if hit and hit[0]==page:x1,y1=hit[1]
        page_width,page_height=self.editPageSize(page)
        x=min(x0,x1);y=min(y0,y1);width=abs(x1-x0);height=abs(y1-y0)
        if not getattr(self,'is_whiteboard',False):
            x=max(0.,min(x,page_width));y=max(0.,min(y,page_height))
            width=min(width,page_width-x);height=min(height,page_height-y)
        self.update()
        if width<36 or height<28:
            window=self.window()
            if hasattr(window,'statusBar'):
                window.statusBar().showMessage('便签未创建：请按住一个角拖到对角，画出便签范围后再松开',6000)
            return
        from images.ne_sticky import add
        try:
            add(self,page,style=style,point=(x,y),size=(width,height))
            from ui.ne_sticky_inline import begin_edit
            begin_edit(self)
        except ValueError as exc:
            window=self.window()
            if hasattr(window,'statusBar'):window.statusBar().showMessage(str(exc),6000)

    def stickyCreatePreviewRect(self):
        drag=getattr(self,'_sticky_create_drag',None)
        if drag is None:return None
        page,x0,y0,x1,y1=drag
        return page,QRectF(min(x0,x1),min(y0,y1),abs(x1-x0),abs(y1-y0))

    def paintStickyCreatePreview(self,painter):
        geometry=self.stickyCreatePreviewRect()
        if geometry is None:return
        page,rect=geometry
        draw_width,draw_height=self.draw_sizes[page]
        page_width,page_height=self.editPageSize(page)
        left=self.pageLeft(page);top=self.pageTop(page)
        target=QRectF(left+rect.x()*draw_width/page_width,
                      top+rect.y()*draw_height/page_height,
                      rect.width()*draw_width/page_width,
                      rect.height()*draw_height/page_height)
        style=getattr(self,'_sticky_create_style',None) or {}
        fill=QColor(style.get('background','#fff2a8'));fill.setAlpha(196)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing,True)
        painter.setBrush(fill)
        painter.setPen(QPen(QColor('#94a3b8'),1.2))
        painter.drawRoundedRect(target,6,6)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor('#2563eb'),1,Qt.PenStyle.DashLine))
        painter.drawRoundedRect(target.adjusted(1.5,1.5,-1.5,-1.5),5,5)
        painter.restore()

    @diagnostic_gesture('begin')
    def beginGesture(self,position,modifiers=Qt.KeyboardModifier.NoModifier):
        if self._continuous_draw is not None:self.finishGesture()
        hit=self.pointOnPage(position)
        if self.edit_tool in ('read','image','sticky') or not self.show_ink:return False
        if self.edit_tool=='select':return self.beginSelection(position,modifiers)
        if hit is None:return False
        page,point=hit;kind='erase' if self.edit_tool=='erase' else 'draw'
        if self.edit_tool=='shape':
            self._beginShapeGesture(page,point,modifiers)
            self.setFocus();self.update();return True
        if getattr(self,'seamless_pages',False) and self.edit_tool in ('draw','highlight','tape','erase'):
            self._beginContinuousDraw(page,point,position)
            self.setFocus();self.update();return True
        capture_smooth=bool(getattr(self,'ink_smoothing',True))
        if self.edit_tool=='tape':
            self.edits.begin(page,point,'draw',self.tape_width,self.tape_color,
                             'partial',1.,capture_smooth,'tape',tape_pattern=self.tape_pattern)
        elif self.edit_tool=='highlight':
            self.edits.begin(page,point,'draw',self.highlight_width,
                             self.highlight_color,'partial',self.highlight_opacity,
                             capture_smooth,'highlighter')
        else:
            self.edits.begin(page,point,kind,
                             self.eraser_width if kind=='erase' else self.pen_width,
                             self.pen_color,self.eraser_mode,1.0,
                             capture_smooth if kind=='draw' else False,'pen',capture_smooth)
        self.setFocus();self.update();return True

    def _strokeDamageBounds(self,op):
        from editing.ne_inkcurve import tail_bounds
        bounds=tail_bounds(op['points'],op['width'],op.get('capture_smoothing',False),
                           op.get('smart_interpolation',False))
        if op.get('tool')=='tape':
            # Simplifying a swept tape outline can also change the rasterized
            # edge of its prefix. Repaint this stroke's extent, not just its
            # tail, without walking every captured point on every input event.
            core=self.edits.core if hasattr(self.edits,'core') else self.edits
            if getattr(self,'_tape_damage_operation',None) is not core.pending:
                self._tape_damage_operation=core.pending;self._tape_damage_bounds=bounds
            else:self._tape_damage_bounds=self._tape_damage_bounds.united(bounds)
            return self._tape_damage_bounds
        return bounds

    @diagnostic_gesture('extend')
    def extendGesture(self,position,modifiers=None):
        if self._extendShapeGesture(position,modifiers):return
        if self.selection_drag:self.extendSelection(position);return
        if self._continuous_draw is not None:
            self._extendContinuousDraw(position);return
        if not self.edits.pending:return
        hit=self.pointOnPage(position,self.edits.pending['page'])
        if hit is None:
            if self.edits.pending['kind']=='erase':
                # A fast final sample may land outside the paper. Erase the
                # crossed strip through the edge before closing this gesture.
                page=self.edits.pending['page'];w,h=self.draw_sizes[page]
                nw,nh=self.editPageSize(page)
                end=((position.x()-self.pageLeft(page))*nw/w,
                     (position.y()-self.pageTop(page))*nh/h)
                start=self.edits.pending['points'][-1];fraction=1.
                for lo,hi,p,q in ((0.,nw,start[0],end[0]),(0.,nh,start[1],end[1])):
                    if q<lo:fraction=min(fraction,(lo-p)/(q-p))
                    elif q>hi:fraction=min(fraction,(hi-p)/(q-p))
                self.edits.extend(tuple(p+(q-p)*fraction for p,q in zip(start,end)))
            self.finishGesture();return
        op=self.edits.pending
        previous_bounds=self._strokeDamageBounds(op)
        self.edits.extend(hit[1],force=getattr(self,'_force_endpoint',False),timestamp=getattr(self,'_input_time',None))
        if op['kind'] in ('draw','erase'):
            page=op['page'];nw,nh=self.editPageSize(page);dw,dh=self.draw_sizes[page]
            bounds=previous_bounds.united(self._strokeDamageBounds(op))
            rect=QRectF(self.pageLeft(page)+bounds.left()*dw/nw,
                        self.pageTop(page)+bounds.top()*dh/nh,
                        bounds.width()*dw/nw,bounds.height()*dh/nh)
            self.update(rect.adjusted(-3,-3,3,3).toAlignedRect())
        else:self.update()

    def _cursorDamage(self):
        if self.hover_point is None or self.edit_tool not in ('draw','highlight','tape','erase') or not self.show_ink:return None
        hit=self.pointOnPage(self.hover_point)
        if hit is None:return None
        page=hit[0];nw,nh=self.editPageSize(page);dw,dh=self.draw_sizes[page]
        width={'draw':self.pen_width,'highlight':self.highlight_width,'tape':self.tape_width,'erase':self.eraser_width}[self.edit_tool]
        rx=max(6.,width*dw/nw/2+3);ry=max(6.,width*dh/nh/2+3)
        return QRectF(self.hover_point.x()-rx,self.hover_point.y()-ry,rx*2,ry*2).toAlignedRect()

    def _moveHover(self,position):
        if getattr(self, '_navigation_drag', False):position=None
        if self.hover_point == position:
            self._syncBrushCursor();return
        old=self._cursorDamage();self.hover_point=position;self._syncBrushCursor();new=self._cursorDamage()
        if old is not None:self.update(old)
        if new is not None:self.update(new)

    @diagnostic_gesture('end')
    def finishGesture(self):
        if hasattr(self,'_drag_scroll_timer'):self._drag_scroll_timer.stop()
        if hasattr(self,'edits'):self._finishShapeGesture()
        if getattr(self,'_image_history_before',None) is not None:self.finishImageGesture()
        if hasattr(self,'selection_drag') and self.selection_drag:self.finishSelection()
        continuous=self._finishContinuousDraw()
        if hasattr(self,'edits') and (self.edits.finish() or continuous):self.editsChanged.emit()
        self.update()

    def undoEdit(self):
        self.finishGesture()
        self.clearSelection();self.edits.undo();self.editsChanged.emit();self.update()

    def redoEdit(self):
        self.finishGesture()
        self.clearSelection();self.edits.redo();self.editsChanged.emit();self.update()

    def _stickyClickPress(self,event):
        """Open the editor on a second click even when Qt did not classify it as a double-click."""
        hit=self.stickyHitImage(event.position(),STICKY_REACH)
        if not hit:return False
        page,identifier,_=hit
        stamp=event.timestamp() if hasattr(event,'timestamp') else 0
        now=stamp or int(monotonic()*1000)
        previous=getattr(self,'_sticky_click',None)
        if self.hitImageResizeHandle(event.position()):
            self._sticky_click=None
            return False
        if (previous and previous[0]==page and previous[1]==identifier
                and 0<=now-previous[2]<=STICKY_CLICK_MS
                and (event.position()-previous[3]).manhattanLength()<=STICKY_REACH):
            self._sticky_click=None
            # Do not open on press: a click-then-drag must still move the
            # note. The release opens the editor only when the pointer stayed.
            self._sticky_pending_edit=(page,identifier,QPointF(event.position()))
            return False
        selected=getattr(self,'selected_image',None)
        if selected and selected[0]==page and selected[1]==identifier:
            # The note is already selected, so this press can only move or
            # edit it. No timing window: slow double taps and pen taps that
            # Qt never classifies as a double-click still wake the editor.
            self._sticky_click=None
            self._sticky_pending_edit=(page,identifier,QPointF(event.position()))
            return False
        self._sticky_pending_edit=None
        self._sticky_click=(page,identifier,now,QPointF(event.position()))
        return False

    def mouseDoubleClickEvent(self,event):
        if self.edit_tool=='sticky' and event.button()==Qt.MouseButton.LeftButton:
            hit=self.stickyHitImage(event.position(),STICKY_REACH)
            if not hit:
                # Qt may deliver the double-click a few pixels off the painted
                # body; fall back to the note that started this click pair.
                pending=getattr(self,'_sticky_pending_edit',None) or getattr(self,'_sticky_click',None)
                if pending and self.editableImageItem(pending[0],pending[1]):
                    hit=(pending[0],pending[1],None)
            if hit:
                self._sticky_click=None;self._sticky_pending_edit=None
                item=self.editableImageItem(hit[0],hit[1])
                if item and item.get('locked'):
                    window=self.window()
                    if hasattr(window,'statusBar'):
                        window.statusBar().showMessage('便签已锁定：先解除锁定再编辑',4000)
                    event.accept();return
                self.finishGesture();self.selected_image=(hit[0],hit[1])
                from ui.ne_sticky_inline import begin_edit
                begin_edit(self);event.accept();return
        super().mouseDoubleClickEvent(event)

    def commitStickyPendingEdit(self,position):
        """Open the editor after a second click that did not become a drag."""
        pending=getattr(self,'_sticky_pending_edit',None)
        self._sticky_pending_edit=None
        if pending is None:return False
        page,identifier,origin=pending
        item=self.editableImageItem(page,identifier)
        if item and item.get('locked'):
            window=self.window()
            if hasattr(window,'statusBar'):
                window.statusBar().showMessage('便签已锁定：先解除锁定再编辑',4000)
        elif (position-origin).manhattanLength()<STICKY_REACH:
            self.selected_image=(page,identifier)
            from ui.ne_sticky_inline import begin_edit
            begin_edit(self)
        return True

    def mousePressEvent(self,event):
        stamp=event.timestamp() if hasattr(event,'timestamp') else 0
        self._input_time=stamp/1000 if stamp else None
        if event.button()==Qt.MouseButton.LeftButton and self.edit_tool=='read':
            if self.beginReadingPan(event.position(),event.globalPosition()):
                event.accept();return
        if event.button()==Qt.MouseButton.LeftButton and self.edit_tool in ('image','sticky') and hasattr(self,'hitImage'):
            if self.edit_tool=='sticky':
                from images import ne_connector_model as connectors
                from images import ne_sticky as notes
                point=self.pointOnPage(event.position())
                detail=connectors.hit_detail(self,point[0],point[1]) if point else None
                if detail:
                    self.finishGesture();self.clearSelection()
                    self.selected_image=(point[0],detail[0]);self.selected_connector=(detail[0],detail[1])
                    item=next((value for value in connectors.page_items(self,point[0]) if value['id']==detail[0]),None)
                    records=notes.arrow_records(item['sticky']['arrow']) if item else []
                    if detail[3] is not None and 0<=detail[1]<len(records) and isinstance(records[detail[1]],dict):
                        self._connector_endpoint_drag={'page':point[0],'id':detail[0],'index':detail[1],
                                                       'endpoint':detail[3],'before':self.imageState(),'changed':False}
                    elif detail[2] is not None and item is not None:
                        option=connectors.options(item,detail[1])
                        if option.get('path')!='straight':
                            start,end=connectors.page_points(self,point[0],item,detail[1])
                            local_start=(start[0]-item['x'],start[1]-item['y'])
                            local_end=(end[0]-item['x'],end[1]-item['y'])
                            points=connectors.route_points(local_start,local_end,option['path'],option['direction'],
                                                           option.get('target_side'),option.get('bends'))
                            self._connector_bend_drag={'page':point[0],'id':detail[0],'index':detail[1],
                                                       'segment':detail[2],'points':points,'before':self.imageState(),'changed':False}
                    self.editsChanged.emit();self.update();event.accept();return
            self.selected_connector=None
            if self.edit_tool=='sticky' and self._stickyClickPress(event):
                event.accept();return
            handle=self.hitImageResizeHandle(event.position())
            if handle:
                page,identifier,corner=handle
                item=self.editableImageItem(page,identifier)
                self.beginImageGesture()
                self._image_drag=None
                self._image_resize_drag=(page,identifier,corner,
                                          tuple(item[k] for k in ('x','y','width','height')))
                event.accept();return
            hit=self.hitImage(event.position())
            if hit:
                page,identifier,point=hit
                self.clearSelection()
                self.selected_image=(page,identifier)
                item=self.editableImageItem(page,identifier)
                if item and not item['locked']:self.beginImageGesture()
                self._image_drag=(page,identifier,point,item['x'],item['y']) if item and not item['locked'] else None
                self._sticky_drag_body=None
                self._sticky_tap_origin=None
                if self._image_drag and 'sticky' in item:
                    from images.ne_connector_model import body
                    self._sticky_drag_body=(identifier,body(item)[:2])
                    if self.edit_tool=='sticky':self._sticky_tap_origin=QPointF(event.position())
                if self._image_drag:self._drag_scroll_timer.start()
                if identifier.startswith('native:'):
                    window=self.window()
                    if hasattr(window,'statusBar'):
                        if item and item['locked']:
                            if item.get('lock_editable'):
                                notice='官方图片已锁定：点击上方“解除锁定”，然后即可拖动或等比例缩放'
                            else:
                                notice='该图片结构不支持安全锁定切换'
                        elif item and item.get('lock_source')=='unmarked':
                            notice='官方图片无锁定记录：可以移动、缩放，也可以点击“锁定图片”'
                        else:
                            notice='官方图片未锁定：可以拖动移动，四角等比例缩放'
                        window.statusBar().showMessage(notice,7000)
                self.editsChanged.emit();self.update();event.accept();return
            self.selected_image=None
            if self.edit_tool=='sticky':
                hit=self.pointOnPage(event.position())
                if hit:
                    # A note is defined by its diagonal drag: press on one
                    # corner, drag to the opposite corner, release to create.
                    from images.ne_sticky import load_defaults
                    self.finishGesture()
                    self._sticky_create_drag=(hit[0],hit[1][0],hit[1][1],hit[1][0],hit[1][1])
                    self._sticky_create_style=load_defaults()
                    self.update()
                event.accept();return
            if self.edit_tool=='image':
                self.clearSelection()
                self.editsChanged.emit();self.update();event.accept();return
        self.hover_point=event.position()
        self._syncBrushCursor()
        if event.button()==Qt.MouseButton.LeftButton and self.beginGesture(event.position(),event.modifiers()):
            if self.selection_drag and self.selection_drag['kind']=='move':self._drag_scroll_timer.start()
            event.accept()
        else:super().mousePressEvent(event)

    def mouseMoveEvent(self,event):
        stamp=event.timestamp() if hasattr(event,'timestamp') else 0
        self._input_time=stamp/1000 if stamp else None
        if self._reading_pan is not None:
            self.extendReadingPan(event.position(),event.globalPosition());event.accept();return
        if getattr(self,'_sticky_create_drag',None):
            hit=self.pointOnPage(event.position())
            if hit:
                page,x0,y0,_,_=self._sticky_create_drag
                if hit[0]==page:
                    self._sticky_create_drag=(page,x0,y0,hit[1][0],hit[1][1]);self.update()
            event.accept();return
        if getattr(self,'_image_resize_drag',None):
            page,identifier,corner,original=self._image_resize_drag
            key=self.edits.page_key(page) if hasattr(self.edits,'page_key') else page
            try:
                point=self.imagePagePoint(page,event.position())
                item=self.editableImageItem(page,identifier)
                if item and 'sticky' in item:
                    from images.ne_sticky import layout
                    (bx,by,bw,bh),_=layout(item['sticky']['arrow'],original[2],original[3])
                    body=(original[0]+bx,original[1]+by,bw,bh)
                    rx,ry,rw,rh=self.resizeImageCorner(body,corner,point,page)
                    sx,sy=rw/bw,rh/bh
                    box=(rx-bx*sx,ry-by*sy,original[2]*sx,original[3]*sy)
                else:box=self.resizeImageCorner(original,corner,point,page)
                self.resizeEditableImage(page,identifier,box)
            except ValueError:
                pass  # Bad geometry must never abort Qt's event handler.
            event.accept();return
        if getattr(self,'_connector_endpoint_drag',None):
            self._dragConnectorEndpoint(event.position());event.accept();return
        if getattr(self,'_connector_bend_drag',None):
            self._dragConnectorBend(event.position());event.accept();return
        if getattr(self,'_image_drag',None):
            self._moveImageDrag(event.position())
            event.accept();return
        self._updatePointerHover(event.position());self.extendGesture(event.position(),event.modifiers())
        if self.edits.pending or self.selection_drag or self._continuous_draw is not None:event.accept()
        else:super().mouseMoveEvent(event)

    def mouseReleaseEvent(self,event):
        stamp=event.timestamp() if hasattr(event,'timestamp') else 0
        self._input_time=stamp/1000 if stamp else None
        if event.button()==Qt.MouseButton.LeftButton:self._drag_scroll_timer.stop()
        if event.button()==Qt.MouseButton.LeftButton and self._reading_pan is not None:
            self.finishReadingPan(event.position(),event.globalPosition());event.accept();return
        if event.button()==Qt.MouseButton.LeftButton and getattr(self,'_sticky_create_drag',None):
            self.finishStickyCreate(event.position());event.accept();return
        if event.button()==Qt.MouseButton.LeftButton and getattr(self,'_image_resize_drag',None):
            self.finishImageGesture()
            self.editsChanged.emit();self.update();event.accept();return
        if event.button()==Qt.MouseButton.LeftButton and getattr(self,'_connector_endpoint_drag',None):
            self._finishConnectorEndpoint();event.accept();return
        if event.button()==Qt.MouseButton.LeftButton and getattr(self,'_connector_bend_drag',None):
            self._finishConnectorBend();event.accept();return
        if (event.button()==Qt.MouseButton.LeftButton
                and getattr(self,'_sticky_pending_edit',None) is not None
                and not getattr(self,'_image_drag',None)):
            self.commitStickyPendingEdit(event.position())
            event.accept();return
        if event.button()==Qt.MouseButton.LeftButton and getattr(self,'_image_drag',None):
            self._moveImageDrag(event.position())
            # A single click only selects and arms move/resize; the floating
            # bar appears from the selection, and text editing waits for a
            # double-click. A second click opens only if it did not drag.
            pending=getattr(self,'_sticky_pending_edit',None)
            self._sticky_tap_origin=None
            self.finishImageGesture()
            if pending is not None:
                self._sticky_pending_edit=pending
                self.commitStickyPendingEdit(event.position())
            self.editsChanged.emit();self.update();event.accept();return
        if event.button()==Qt.MouseButton.LeftButton and (self.edits.pending or self.selection_drag or self._continuous_draw is not None):
            self._force_endpoint=True
            try:self.extendGesture(event.position(),event.modifiers());self.finishGesture();event.accept()
            finally:self._force_endpoint=False
        else:super().mouseReleaseEvent(event)

    def _connector_preview_widget(self):
        view=getattr(self.window(),'editor_view',None)
        toolbar=getattr(view,'sticky_toolbar',None)
        return getattr(toolbar,'connector_preview',None)

    def _hideConnectorEndpointPreview(self):
        preview=self._connector_preview_widget()
        if preview is not None:preview.hide()

    def _previewConnectorEndpoint(self,drag,record):
        from images import ne_connector_model as connectors
        preview=self._connector_preview_widget()
        scroll=getattr(self.window(),'scroll',None)
        viewport=scroll.viewport() if scroll is not None else None
        if preview is None or viewport is None:return
        page=drag['page']
        item=next((value for value in connectors.page_items(self,page) if value['id']==drag['id']),None)
        if item is None:return
        x,y,w,h=connectors.body(item)
        item_id=item['id'];start_pos=float(record.get('start_pos',.5))
        start={'left':(x,y+h*start_pos),'right':(x+w,y+h*start_pos),
               'up':(x+w*start_pos,y),'down':(x+w*start_pos,y+h)}[record['direction'].split('-')[0]]
        end=(x+w*record['x'],y+h*record['y'])
        handles=[];active=None;edge=None;snapped=False
        if drag['endpoint']=='start':
            handles=[connectors.edge_point(item,name,.5) for name in ('left','right','up','down')]
            if start_pos==.5:active=('left','right','up','down').index(record['direction'].split('-')[0])
            edge=connectors.edge_point(item,record['direction'].split('-')[0],0.),connectors.edge_point(item,record['direction'].split('-')[0],1.)
            snapped=True
        elif record.get('target_id'):
            target=next((value for value in connectors.page_items(self,page) if value['id']==record['target_id']),None)
            if target is not None:
                tx,ty,tw,th=connectors.body(target);side=record['target_side']
                end=connectors.edge_point(target,side,record.get('target_pos',.5))
                handles=[connectors.edge_point(target,name,.5) for name in ('left','right','up','down')]
                edge=connectors.edge_point(target,side,0.),connectors.edge_point(target,side,1.)
                if record.get('target_pos',.5)==.5:active=('left','right','up','down').index(side)
                snapped=True
        offset=self.mapTo(viewport,QPoint())
        dw,dh=self.draw_sizes[page];nw,nh=self.editPageSize(page)
        def screen(point):
            return QPointF(offset.x()+self.pageLeft(page)+point[0]*dw/nw,
                           offset.y()+self.pageTop(page)+point[1]*dh/nh)
        preview.setGeometry(viewport.rect())
        options=connectors.options(item,drag['index'])
        vertices=connectors.route_points(start,end,options['path'],options['direction'],
                                         options.get('target_side'),options.get('bends'))
        preview.points=(screen(start),screen(end),item['sticky']['color'],snapped,
                        (screen(edge[0]),screen(edge[1])) if edge else None,
                        [screen(handle) for handle in handles],active,[screen(point) for point in vertices])
        preview.show();preview.raise_();preview.update()

    def _dragConnectorEndpoint(self,position):
        drag=getattr(self,'_connector_endpoint_drag',None)
        if drag is None:return
        hit=self.pointOnPage(position)
        if hit is None or hit[0]!=drag['page']:return
        from images import ne_connector_model as connectors
        from images import ne_sticky as notes
        item=next((value for value in connectors.page_items(self,drag['page']) if value['id']==drag['id']),None)
        if item is None or item['locked']:return
        records=notes.arrow_records(item['sticky']['arrow'])
        if not 0<=drag['index']<len(records) or not isinstance(records[drag['index']],dict):return
        updated=dict(records[drag['index']]);point=hit[1]
        if drag['endpoint']=='start':
            snap=connectors.snap_item(self,drag['page'],drag['id'],point)
            if snap is None:return
            updated['direction']=snap[1];updated['start_pos']=snap[3]
        else:
            snap=connectors.snap_target(self,drag['page'],drag['id'],point)
            x,y,w,h=connectors.body(item)
            if snap is not None:
                point=snap[2]
                updated.update(target_id=snap[0],target_side=snap[1],target_pos=snap[3])
            else:
                for key in ('target_id','target_side','target_pos'):updated.pop(key,None)
            updated['x']=(point[0]-x)/w;updated['y']=(point[1]-y)/h
        if updated==records[drag['index']]:return
        try:
            if not connectors.preview_arrow(self,drag['page'],drag['id'],drag['index'],updated):return
        except ValueError:
            return
        drag['changed']=True
        self._previewConnectorEndpoint(drag,updated)

    def _finishConnectorEndpoint(self,cancel=False):
        drag=getattr(self,'_connector_endpoint_drag',None);self._connector_endpoint_drag=None
        self._hideConnectorEndpointPreview()
        if drag is None:return
        if cancel:self.restoreImageState(drag['before'])
        elif drag.get('changed'):self.edits.record_external(drag['before'],self.imageState(),self.restoreImageState)
        self.editsChanged.emit();self.update()

    def _dragConnectorBend(self,position):
        drag=getattr(self,'_connector_bend_drag',None)
        if drag is None:return
        hit=self.pointOnPage(position)
        if hit is None or hit[0]!=drag['page']:return
        from images import ne_connector_model as connectors
        from images import ne_sticky as notes
        item=next((value for value in connectors.page_items(self,drag['page']) if value['id']==drag['id']),None)
        if item is None or item['locked']:return
        records=notes.arrow_records(item['sticky']['arrow'])
        if not 0<=drag['index']<len(records):return
        raw=records[drag['index']]
        if not isinstance(raw,dict):return
        option=connectors.options(item,drag['index'])
        points=drag['points']
        local=(hit[1][0]-item['x'],hit[1][1]-item['y'])
        if option['path']=='curve':
            bends=connectors.curve_handle_bends(local,points[0],points[-1])
        else:
            bends=connectors.bends_after_dragging(drag['segment'],points,local)
        changed=dict(raw,bends=bends)
        if changed==raw:return
        connectors.preview_arrow(self,drag['page'],drag['id'],drag['index'],changed)
        drag['changed']=True

    def _finishConnectorBend(self,cancel=False):
        drag=getattr(self,'_connector_bend_drag',None);self._connector_bend_drag=None
        if drag is None:return
        if cancel:self.restoreImageState(drag['before'])
        elif drag.get('changed'):self.edits.record_external(drag['before'],self.imageState(),self.restoreImageState)
        self.editsChanged.emit();self.update()

    def _moveImageDrag(self,position):
        tap=getattr(self,'_sticky_tap_origin',None)
        if tap is not None:
            if (position-tap).manhattanLength()<QApplication.startDragDistance():return
            self._sticky_tap_origin=None;self._sticky_tablet_tap=None;self._sticky_click=None
        pending=getattr(self,'_sticky_pending_edit',None)
        if (pending is not None
                and (position-pending[2]).manhattanLength()>=STICKY_REACH):
            self._sticky_pending_edit=None
        page,identifier,origin,x0,y0=self._image_drag
        hit=self.pointOnPage(position)
        if hit is None:return
        target,point=hit
        current=self.selected_image[0] if self.selected_image else page
        try:
            sticky_origin=getattr(self,'_sticky_drag_body',None)
            if target==current and sticky_origin and sticky_origin[0]==identifier:
                from images.ne_connector_model import move_body
                before=dict(self.editableImageItem(current,identifier))
                if move_body(self,current,identifier,point[0]-origin[0]+sticky_origin[1][0],point[1]-origin[1]+sticky_origin[1][1]):
                    self.imageGeometryChanged(current,current,before,self.editableImageItem(current,identifier));return
            self.moveEditableImageToPage(current,target,identifier,point[0]-origin[0]+x0,point[1]-origin[1]+y0)
        except ValueError as exc:
            window=self.window()
            if hasattr(window,'statusBar'):window.statusBar().showMessage(str(exc),5000)

    def _scrollWhileDragging(self):
        active=getattr(self,'_image_drag',None) or self._continuous_draw is not None or (self.selection_drag and self.selection_drag['kind']=='move')
        if not active:self._drag_scroll_timer.stop();return
        scroll=getattr(self.window(),'scroll',None)
        if scroll is None:return
        position=QCursor.pos();viewport=scroll.viewport();point=viewport.mapFromGlobal(position)
        if not -32<=point.x()<=viewport.width()+32:return
        dy=(-20 if point.y()<36 else 20 if point.y()>viewport.height()-36 else 0)
        if not dy:return
        bar=scroll.verticalScrollBar();before=bar.value();bar.setValue(before+dy)
        if before==bar.value():return
        local=QPointF(self.mapFromGlobal(position))
        if getattr(self,'_image_drag',None):self._moveImageDrag(local)
        elif self._continuous_draw is not None:self.extendGesture(local)
        else:self.extendSelection(local)

    def tabletEvent(self,event):
        stamp=event.timestamp() if hasattr(event,'timestamp') else 0
        self._input_time=stamp/1000 if stamp else None
        kind=event.type()
        if self.edit_tool in ('image','sticky') and kind in (
                QEvent.Type.TabletPress,QEvent.Type.TabletMove,QEvent.Type.TabletRelease):
            active=bool(getattr(self,'_image_drag',None) or getattr(self,'_image_resize_drag',None)
                        or getattr(self,'_connector_endpoint_drag',None) or getattr(self,'_connector_bend_drag',None)
                        or getattr(self,'_sticky_create_drag',None))
            if kind==QEvent.Type.TabletPress and self.edit_tool=='sticky':
                hit=self.stickyHitImage(event.position(),STICKY_REACH)
                previous=getattr(self,'_sticky_tablet_tap',None)
                if (hit and previous and previous[0]==hit[0] and previous[1]==hit[1]
                        and 0<=(stamp or int(monotonic()*1000))-previous[2]<=STICKY_CLICK_MS
                        and (event.position()-previous[3]).manhattanLength()<=STICKY_REACH):
                    self._sticky_tablet_tap=None;self._sticky_click=None;self._sticky_pending_edit=None
                    item=self.editableImageItem(hit[0],hit[1])
                    if item and item.get('locked'):
                        window=self.window()
                        if hasattr(window,'statusBar'):
                            window.statusBar().showMessage('便签已锁定：先解除锁定再编辑',4000)
                        event.accept();return
                    self.finishGesture();self.selected_image=(hit[0],hit[1])
                    from ui.ne_sticky_inline import begin_edit
                    begin_edit(self);event.accept();return
                self._sticky_tablet_tap=((hit[0],hit[1],stamp or int(monotonic()*1000),QPointF(event.position()))
                                         if hit else None)
            if kind==QEvent.Type.TabletPress or active:
                mouse_type={QEvent.Type.TabletPress:QEvent.Type.MouseButtonPress,
                            QEvent.Type.TabletMove:QEvent.Type.MouseMove,
                            QEvent.Type.TabletRelease:QEvent.Type.MouseButtonRelease}[kind]
                pointer=_TabletPointerEvent(mouse_type,event.position(),event.globalPosition(),
                                            event.modifiers(),stamp)
                if kind==QEvent.Type.TabletPress:self.mousePressEvent(pointer)
                elif kind==QEvent.Type.TabletMove:self.mouseMoveEvent(pointer)
                else:self.mouseReleaseEvent(pointer)
                event.accept();return
        if self.edit_tool=='read':
            global_position=(event.globalPosition()
                             if hasattr(event,'globalPosition') else event.position())
            if event.type()==QEvent.Type.TabletPress:
                if not self.beginReadingPan(event.position(),global_position):event.ignore();return
            elif event.type()==QEvent.Type.TabletMove:
                if not self.extendReadingPan(event.position(),global_position):event.ignore();return
            elif event.type()==QEvent.Type.TabletRelease:
                self.finishReadingPan(event.position(),global_position)
            event.accept();return
        self._moveHover(event.position())
        if event.type()==QEvent.Type.TabletPress:
            if not self.beginGesture(event.position(),event.modifiers()):event.ignore();return
        elif event.type()==QEvent.Type.TabletMove:self.extendGesture(event.position(),event.modifiers())
        elif event.type()==QEvent.Type.TabletRelease:
            self._force_endpoint=True
            try:self.extendGesture(event.position(),event.modifiers());self.finishGesture()
            finally:self._force_endpoint=False
        event.accept()

    def enterEvent(self,event):
        self._updatePointerHover(event.position());super().enterEvent(event)

    def leaveEvent(self,event):
        self._updatePointerHover();super().leaveEvent(event)

    def _shortcut_matches(self,name,event):
        manager=getattr(self.window(),'shortcut_manager',None)
        return manager.matches(name,event) if manager else False

    def keyPressEvent(self,event):
        if event.key()==Qt.Key.Key_Shift and self._shapeOperation() is not None:
            self._reshapeGesture(True);event.accept()
        elif event.key()==Qt.Key.Key_Escape:
            self._drag_scroll_timer.stop()
            if getattr(self,'_connector_endpoint_drag',None):self._finishConnectorEndpoint(cancel=True)
            if getattr(self,'_connector_bend_drag',None):self._finishConnectorBend(cancel=True)
            self._cancelReadingPan();self._syncBrushCursor()
            self._finishContinuousDraw(cancel=True)
            self.edits.cancel()
            if hasattr(self,'finishImageGesture'):self.finishImageGesture(cancel=True)
            self._sticky_create_drag=None
            self._sticky_create_style=None
            if hasattr(self,'selected_image'):self.selected_image=None
            self.clearSelection();self.update();event.accept()
        elif (event.key() in (Qt.Key.Key_Delete,Qt.Key.Key_Backspace)
              and self.edit_tool in ('image','sticky') and getattr(self,'selected_image',None)):
            from images.ne_connector_model import selected as selected_connector
            connection=selected_connector(self) if self.edit_tool=='sticky' else None
            if connection:
                from images.ne_sticky import edit_arrow
                edit_arrow(self,connection[1],None);self.selected_connector=None
                self.editsChanged.emit();self.update();event.accept();return
            self.updateImageAction('delete');event.accept()
        elif self.edit_tool=='select' and self._shortcut_matches('ink_copy',event):
            self.copySelectedInk();event.accept()
        elif self.edit_tool=='select' and self._shortcut_matches('ink_paste',event):
            self.pasteSelectedInk();event.accept()
        elif self.edit_tool=='select' and (self._shortcut_matches('ink_delete',event) or event.key()==Qt.Key.Key_Backspace):
            self.deleteSelection();event.accept()
        elif self.edit_tool=='select' and self._shortcut_matches('ink_select_all',event):
            self.selectAllInk();event.accept()
        else:super().keyPressEvent(event)

    def paintEditableInk(self,painter,page,target):
        """Draw exactly what belongs on this paper, including cross-page ink.

        The source NTB can own a continuous stroke on page N even when its tip
        reaches page N+1. This clipping/continuation path is shared by the
        on-screen viewer and PDF export to keep both representations aligned.
        """
        active=self.edits.pending and self.edits.pending['page']==page
        moving=self.selectionMovingOnPage(page)
        edited=page in self.edits.edited_pages()
        painter.save()
        # Native NTB paths are rendered by QSvgRenderer. The viewport painter
        # may have inherited default (aliased) hints, so enable AA here too.
        # This also covers thumbnails, PDF export and edited cross-page ink.
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if not getattr(self,'is_whiteboard',False):
            painter.setClipRect(target,Qt.ClipOperation.IntersectClip)
        try:
            if not edited and not active and not moving:
                renderer=self._ink_renderer(page)
                if renderer:renderer.render(painter,target)
            else:
                # The current page has editable pen strokes, but incoming ink
                # from unedited source pages must not disappear as a side effect.
                incoming=self._ink_renderer(page,spill_only=True)
                if incoming:incoming.render(painter,target)
                nw,nh=self.editPageSize(page)
                painter.save()
                painter.translate(target.left(),target.top())
                painter.scale(target.width()/nw,target.height()/nh)
                paint_strokes(painter,self.selectedPreview(page,self.edits.state(page)[0]),smooth=getattr(self,'ink_smoothing',True))
                if active and self.edits.pending['kind']=='draw' and self.edits.pending['points']:
                    op=self.edits.pending
                    paint_strokes(painter,[Stroke(tuple(op['points']),op['color'],op['width'],
                        op.get('opacity',1.0),tool=op.get('tool','pen'),tape_pattern=op.get('tape_pattern',3),
                        geometry_is_smoothed=bool(op.get('capture_smoothing')),
                        geometry_is_linear=bool(op.get('geometry_is_linear')),
                        smart_interpolation=bool(op.get('smart_interpolation')))],
                        smooth=getattr(self,'ink_smoothing',True))
                painter.restore()

            # A neighboring original stroke that was edited must use the edited
            # geometry rather than its stale SVG data. Shift its local page
            # coordinates to the target paper's local coordinate system.
            source=self.edits.page_key(page) if hasattr(self.edits,'page_key') else page
            core=self.edits.core if hasattr(self.edits,'core') else self.edits
            edited_sources=core.edited_pages()
            allowed=set(self.edits.order) if hasattr(self.edits,'order') else set(range(self.page_count))
            owners={owner for owner,_ in self.spill_ink.get(source,())
                    if owner in allowed and owner in edited_sources}
            if owners:
                nw,nh=self.editPageSize(page)
                painter.save()
                painter.translate(target.left(),target.top())
                painter.scale(target.width()/nw,target.height()/nh)
                for owner in owners:
                    delta=(owner-source)*self.note_height
                    strokes=core.state(owner)[0]
                    incoming=[]
                    for stroke in strokes:
                        if stroke.bounds[3]+delta < 0 or stroke.bounds[1]+delta > nh:
                            continue
                        incoming.append(replace(stroke,points=tuple((x,y+delta) for x,y in stroke.points)))
                    if incoming:paint_strokes(painter,incoming,smooth=getattr(self,'ink_smoothing',True))
                painter.restore()
        finally:
            painter.restore()

    def paintEraserCursor(self,painter):
        if self.edit_tool!='erase' or not self.show_ink or self.hover_point is None:return
        hit=self.pointOnPage(self.hover_point)
        if not hit:return
        page,_=hit;nw,nh=self.editPageSize(page);w,h=self.draw_sizes[page]
        op=self.edits.pending
        rx=self.eraser_width*w/nw/2;ry=self.eraser_width*h/nh/2
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing,True)
        if (op and op['kind']=='erase' and op.get('_deferred_erase')
                and len(op['points'])>1):
            target=QRectF(self.pageLeft(page),self.pageTop(page),w,h)
            path=QPainterPath(QPointF(*op['points'][0]))
            for point in op['points'][1:]:path.lineTo(QPointF(*point))
            painter.save()
            try:
                painter.setClipRect(target,Qt.ClipOperation.IntersectClip)
                painter.translate(target.left(),target.top())
                painter.scale(w/nw,h/nh)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor(80,110,160,90),self.eraser_width,
                                    Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap,
                                    Qt.PenJoinStyle.RoundJoin))
                painter.drawPath(path)
            finally:painter.restore()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor('white'),3));painter.drawEllipse(self.hover_point,rx,ry)
        painter.setPen(QPen(QColor('#333333'),1));painter.drawEllipse(self.hover_point,rx,ry)
        painter.restore()

    def thumbnailBytes(self):
        w,h=self.sizes[0];size=QSize(600,max(1,round(600*h/w)))
        image=self._render_page(0,size,background_only=True).copy();painter=QPainter(image)
        from rendering.ne_mixed_layers import paint_content
        paint_content(self,painter,0,QRectF(image.rect()))
        painter.end()
        data=QByteArray();buffer=QBuffer(data);buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer,'PNG');buffer.close();return bytes(data)
