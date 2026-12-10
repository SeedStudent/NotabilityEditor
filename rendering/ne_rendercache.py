"""Bounded screen-only stable layers. Vector export keeps its original path."""
from collections import OrderedDict
import math
from PyQt6.QtCore import QRectF,QSize,Qt
from PyQt6.QtGui import QImage,QPainter,QPainterPath
from rendering.ne_livestroke import LiveStroke
from rendering.ne_mixed_layers import scene,paint_native_scene,paint_content,NEW_INK_LAYER
from images.ne_imagedrag import ImageDragLayers
from editing.ne_edits import Stroke


class ContentCache:
    BUDGET=96*1024*1024

    def __init__(self):
        self.entries=OrderedDict();self.bytes=0;self.live=LiveStroke()
        self.hits=0;self.misses=0
        self.image_drag=ImageDragLayers()
        self.incremental_hits=0
        self.epoch=0
        self.ink_states={}

    def key_for(self,c,page,target,dpr=1.):
        core=c.edits.core if hasattr(c.edits,'core') else c.edits
        width,height=max(1,round(target.width()*dpr)),max(1,round(target.height()*dpr))
        factor=min(1.,math.sqrt(c.MAX_RENDER_PIXELS/(width*height)))
        return (page,max(1,round(width*factor)),max(1,round(height*factor)),core.token,core.cursor,
                c.show_ink,c.ink_smoothing,(NEW_INK_LAYER+1,0),c.tape_revealed)

    def store(self,key,pair):
        if key in self.entries:return
        cost=sum(i.sizeInBytes() for i in pair)
        if cost+self.image_drag.bytes>self.BUDGET:return
        self.entries[key]=pair;self.bytes+=cost
        while self.bytes+self.image_drag.bytes>self.BUDGET:
            old_key,old=self.entries.popitem(last=False);self.bytes-=sum(i.sizeInBytes() for i in old)
            self.ink_states.pop(old_key,None)

    def _repair_erase(self,c,key,core):
        """Repaint the changed native region over the same raster sampling."""
        page=key[0]
        source=c.edits.page_key(page) if hasattr(c.edits,'page_key') else page
        if c.spill_ink.get(source):return None
        for old_key in reversed(self.entries):
            if old_key[:3]!=key[:3] or old_key[5:]!=key[5:]:continue
            cursor=old_key[4]
            if cursor>=core.cursor or (core.history[cursor-1][0] if cursor else None)!=old_key[3]:continue
            added=core.history[cursor:core.cursor]
            if not all(op['kind']=='erase' and op['page']==source for _,op in added):continue
            previous=self.ink_states.get(old_key)
            if previous is None:continue
            if not c.show_ink:return self.entries[old_key]
            current=core.state(source)[0]
            old_ids={id(s) for s in previous};new_ids={id(s) for s in current}
            changed=[s for s in previous if id(s) not in new_ids]
            changed.extend(s for s in current if id(s) not in old_ids)
            native=QRectF()
            for stroke in changed:
                x0,y0,x1,y1=stroke.bounds;pad=max(2.,stroke.width*2)
                box=QRectF(x0-pad,y0-pad,x1-x0+2*pad,y1-y0+2*pad)
                native=box if native.isEmpty() else native.united(box)
            nw,nh=c.editPageSize(page)
            sx,sy=key[1]/nw,key[2]/nh
            damage=QRectF(native.x()*sx,native.y()*sy,native.width()*sx,native.height()*sy)
            damage=damage.adjusted(-3,-3,3,3).toAlignedRect().intersected(
                self.entries[old_key][0].rect())
            visible=QRectF(damage.x()/sx,damage.y()/sy,damage.width()/sx,damage.height()/sy)
            records=[]
            for entry in scene(c,page,include_ink=True,static=True):
                if entry[2]=='stroke':
                    stroke=entry[3];x0,y0,x1,y1=stroke.bounds;pad=max(2.,stroke.width*2)
                    if not visible.intersects(QRectF(x0-pad,y0-pad,x1-x0+2*pad,y1-y0+2*pad)):continue
                records.append(entry)
            pair=[image.copy() for image in self.entries[old_key]]
            boundary=key[7]
            target=QRectF(pair[0].rect())
            for before,image in ((True,pair[0]),(False,pair[1])):
                painter=QPainter(image)
                try:
                    painter.setClipRect(damage)
                    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
                    painter.fillRect(damage,Qt.GlobalColor.transparent)
                    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
                    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform,True)
                    if before:c.paintInsertedImages(painter,page,target,front=False)
                    entries=[e for e in records if ((e[0],e[1])<=boundary)==before]
                    paint_native_scene(c,painter,page,target,entries=entries,reveal_tape=c.tape_revealed)
                    if not before:c.paintInsertedImages(painter,page,target,front=True)
                finally:painter.end()
            self.incremental_hits+=1
            return pair
        return None

    def _append_draws(self,c,key,core):
        """Composite new ink over stable layers, including completed gestures."""
        for old_key in reversed(self.entries):
            if old_key[:3]!=key[:3] or old_key[5:]!=key[5:]:continue
            cursor=old_key[4]
            if cursor>core.cursor or (core.history[cursor-1][0] if cursor else None)!=old_key[3]:continue
            added=core.history[cursor:core.cursor]
            if not added:continue
            source=c.edits.page_key(key[0]) if hasattr(c.edits,'page_key') else key[0]
            owners={source}|{owner for owner,_ in c.spill_ink.get(source,())}
            added_draws=[];valid=True
            for _,op in added:
                affected=core.document_index.owners(op)
                # Keep cached pages when an erasure/move only affects another
                # stable owner. Unknown/global operations remain conservative.
                if affected is not None and not owners.intersection(affected):continue
                if op['kind']=='draw':added_draws.append(op)
                elif op['kind']=='compound' and op.get('_append_draws'):
                    added_draws.extend(op['_append_draws'])
                else:
                    valid=False;break
            if not valid:continue
            source=c.edits.page_key(key[0]) if hasattr(c.edits,'page_key') else key[0]
            # New pen fragments are confined to their native page. Existing
            # incoming ink remains in the unchanged cached background.
            records=[op for op in added_draws if op['page']==source]
            pair=list(self.entries[old_key])
            if records and c.show_ink:
                pair[0]=pair[0].copy();painter=QPainter(pair[0])
                try:
                    entries=[(NEW_INK_LAYER,i,'stroke',self.completed_stroke(op,c.ink_smoothing))
                             for i,op in enumerate(records)]
                    paint_native_scene(c,painter,key[0],QRectF(pair[0].rect()),entries=entries,reveal_tape=c.tape_revealed)
                finally:painter.end()
            self.incremental_hits+=1
            return pair
        return None

    def completed_stroke(self,op,smooth):
        stroke=Stroke(tuple(op['points']),op['color'],op['width'],op.get('opacity',1.),
                      tool=op.get('tool','pen'),geometry_is_smoothed=bool(op.get('capture_smoothing')),
                      outline=op.get('outline'),geometry_is_linear=bool(op.get('geometry_is_linear')),
                      tape_pattern=op.get('tape_pattern',3),smart_interpolation=bool(op.get('smart_interpolation')))
        if (smooth and self.live.operation is op and op.get('capture_smoothing')
                and not op.get('outline') and not op.get('geometry_is_linear')):
            # The final forced endpoint may change the tail. Extend the same
            # incremental path before freezing it, rather than rebuilding all
            # curves on the GUI thread when a very long stroke is released.
            stroke.__dict__['render_path']=QPainterPath(self.live.path(op,smooth))
        return stroke

    def clear(self):
        self.epoch+=1
        self.entries.clear();self.bytes=0
        self.ink_states.clear()
        self.image_drag.clear()
        self.live.clear_raster()

    def invalidate_pages(self,pages):
        self.epoch+=1
        for key in list(self.entries):
            if key[0] in pages:
                old=self.entries.pop(key);self.bytes-=sum(i.sizeInBytes() for i in old)
                self.ink_states.pop(key,None)

    def paint(self,c,painter,page,target,dpr=1.):
        core=c.edits.core if hasattr(c.edits,'core') else c.edits
        if core.pending is None:self.live.clear_raster()
        source=c.edits.page_key(page) if hasattr(c.edits,'page_key') else page
        op=c.edits.pending
        active=op and op['page']==page
        image_gesture=getattr(c,'_image_drag',None) or getattr(c,'_image_resize_drag',None)
        if image_gesture and self.image_drag.paint(c,painter,page,target,dpr,self.BUDGET):
            while self.entries and self.bytes+self.image_drag.bytes>self.BUDGET:
                old_key,old=self.entries.popitem(last=False);self.bytes-=sum(i.sizeInBytes() for i in old)
                self.ink_states.pop(old_key,None)
            return
        # Erasing must use the same raster dimensions and image sampling as
        # the resting page. Painting directly to the viewport changes the
        # downsampling of slide images at large zoom/high DPI. Render mutable
        # content into a transient pair; never cache an unfinished erasure.
        deferred_erase=bool(active and op and op['kind']=='erase'
                            and op.get('_deferred_erase'))
        erasing=bool((active and op['kind']=='erase' and not deferred_erase)
                     or source in core.erasing_pages)
        if not erasing and ((active and op['kind'] not in ('draw','erase')) or
                            c.selectionMovingOnPage(page)):
            paint_content(c,painter,page,target,include_ink=c.show_ink,reveal_tape=c.tape_revealed);return
        # Pens and highlighters share the same top insertion boundary. A
        # behind-content highlighter cache would cover its live path with images.
        boundary=(NEW_INK_LAYER+1,0)
        key=self.key_for(c,page,target,dpr)
        size=QSize(key[1],key[2])
        pair=None if erasing else self.entries.get(key)
        if pair is None:
            self.misses+=1
            if not erasing:pair=self._append_draws(c,key,core)
            if not erasing and pair is None:pair=self._repair_erase(c,key,core)
        if pair is None:
            entries=scene(c,page,include_ink=c.show_ink,static=not erasing)
            back=[e for e in entries if (e[0],e[1])<=boundary]
            front=[e for e in entries if (e[0],e[1])>boundary]
            target_image=QRectF(0,0,size.width(),size.height())
            pair=[]
            for before,records in ((True,back),(False,front)):
                image=QImage(size,QImage.Format.Format_ARGB32_Premultiplied);image.fill(0)
                p=QPainter(image)
                try:
                    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform,True)
                    if before:c.paintInsertedImages(p,page,target_image,front=False)
                    paint_native_scene(c,p,page,target_image,entries=records,reveal_tape=c.tape_revealed)
                    if not before:c.paintInsertedImages(p,page,target_image,front=True)
                finally:p.end()
                pair.append(image)
        # Also warm an existing reading cache when switching to the pen. Never
        # do speculative parsing in the middle of a pointer gesture.
        if (c.seamless_pages and c.edit_tool in ('draw','highlight','tape','erase') and not core.pending
                and getattr(c,'_continuous_draw',None) is None and getattr(c,'page_warmup',None) is None):
            c.edits.state(page)
        if not erasing:
            if key not in self.entries:
                self.store(key,pair)
                if key in self.entries and source in core.edited_pages():
                    self.ink_states[key]=tuple(core.state(source)[0])
            else:self.hits+=1
            if key in self.entries:self.entries.move_to_end(key)
        back=pair[0]
        shape_preview=bool(active and op['kind']=='draw' and c.show_ink and op.get('_shape_paths'))
        if shape_preview:
            from editing.ne_shape_tools import paint_shape_preview
            back=back.copy();raster=QPainter(back)
            try:
                paint_shape_preview(c,raster,page,QRectF(back.rect()))
            finally:raster.end()
        painter.drawImage(target,back)
        if active and op['kind']=='draw' and c.show_ink and not shape_preview:
            nw,nh=c.editPageSize(page)
            painter.save()
            try:
                painter.setClipRect(target,Qt.ClipOperation.IntersectClip)
                # PageEdits.pending is a display-page wrapper created on each
                # access; the core operation retains identity across samples.
                if op.get('tool','pen')=='pen':
                    self.live.paint_sampled(painter,core.pending,c.ink_smoothing,target,size,(nw,nh))
                else:
                    painter.translate(target.x(),target.y());painter.scale(target.width()/nw,target.height()/nh)
                    self.live.paint(painter,core.pending,c.ink_smoothing)
            finally:painter.restore()
        painter.drawImage(target,pair[1])
