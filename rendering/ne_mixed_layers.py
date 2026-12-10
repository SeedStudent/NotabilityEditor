"""One native z-order for pictures, text blocks and ink, shared by screen/PDF."""
from dataclasses import replace
from collections import OrderedDict
from copy import deepcopy
import json
from PyQt6.QtCore import QRectF
from zipfile import ZipFile
from lxml import etree
from PyQt6.QtCore import QRectF,Qt
from PyQt6.QtGui import QImage,QFont,QColor
from PyQt6.QtSvg import QSvgRenderer
from editing.ne_edits import paint_strokes,Stroke,svg_paths
from editing.ne_inksmooth import smooth_svg_path

# Unsaved annotations sit above every persisted uint64 native layer.
NEW_INK_LAYER=2**64
BOARD_SVG_CHUNK_SIZE=16
BOARD_SVG_RENDERER_BYTES=48*1024*1024
BOARD_SVG_RENDERER_ENTRIES=1024


def _whiteboard_svg_metadata(c,data):
    """Index immutable source paths without decoding them on every frame."""
    cache=getattr(c,'_board_svg_metadata',None)
    if cache is None:c._board_svg_metadata=cache={}
    value=cache.get(data)
    if value is not None:return value
    node=etree.fromstring(data)
    bounds=c._ink_render_bounds.get(data)
    if bounds is None:
        prepared=node.get('data-prepared-bounds')
        if prepared:control,_=json.loads(prepared)
        else:
            _,path=next(svg_paths((data,),0,c.note_height))
            rect=path.controlPointRect()
            control=(rect.left(),rect.top(),rect.right(),rect.bottom())
        pad=max(2.,float(node.get('stroke-width',2))*2)
        bounds=(control[0]-pad,control[1]-pad,control[2]+pad,control[3]+pad)
        c._ink_render_bounds[data]=bounds
    value=(int(node.get('data-event-id',0)),int(node.get('data-z-index',0)),
           bounds,node.get('data-tool'))
    cache[data]=value
    return value


def _whiteboard_svg_run(c,painter,paths,box):
    """Stable z-ordered chunks survive pans/zooms within a bounded cache."""
    cache=getattr(c,'_board_svg_renderers',None)
    if cache is None:c._board_svg_renderers=cache=OrderedDict()
    if not cache:c._board_svg_renderer_bytes=0
    for start in range(0,len(paths),BOARD_SVG_CHUNK_SIZE):
        chunk=tuple(paths[start:start+BOARD_SVG_CHUNK_SIZE])
        key=(c.ink_smoothing,chunk)
        stored=cache.get(key)
        if stored is None:
            boxes=[_whiteboard_svg_metadata(c,data)[2] for data in chunk]
            bounds=(min(b[0] for b in boxes),min(b[1] for b in boxes),
                    max(b[2] for b in boxes),max(b[3] for b in boxes))
        else:bounds=stored[2]
        if (bounds[2]<box.left() or bounds[0]>box.right()
                or bounds[3]<box.top() or bounds[1]>box.bottom()):continue
        if stored is None:
            root=etree.Element('svg',xmlns='http://www.w3.org/2000/svg',
                               viewBox='0 0 612 792',width='612',height='792')
            for data in chunk:root.append(deepcopy(_whiteboard_svg_node(c,data)))
            encoded=etree.tostring(root)
            renderer=QSvgRenderer(encoded)
            cost=len(encoded)
            if cost<=BOARD_SVG_RENDERER_BYTES:
                cache[key]=(renderer,cost,bounds)
                c._board_svg_renderer_bytes+=cost
                while (c._board_svg_renderer_bytes>BOARD_SVG_RENDERER_BYTES
                       or len(cache)>BOARD_SVG_RENDERER_ENTRIES):
                    _,old=cache.popitem(last=False)
                    c._board_svg_renderer_bytes-=old[1]
        else:
            renderer=stored[0]
            cache.move_to_end(key)
        renderer.setViewBox(box)
        renderer.render(painter,box)


def _whiteboard_svg_node(c, data, node=None):
    """Immutable paths are decoded/smoothed once, outside repeated frames."""
    cache=getattr(c,'_board_svg_nodes',None)
    if cache is None:
        c._board_svg_nodes=cache=OrderedDict()
        c._board_svg_node_bytes=0
    key=(data,c.ink_smoothing)
    node=cache.get(key)
    if node is not None:
        cache.move_to_end(key)
        return node
    if node is None:node=etree.fromstring(data)
    if c.ink_smoothing and node.get('data-tool')!='tape' and node.get('data-render-smoothed')!='1':
        node.set('d',smooth_svg_path(node.get('d',''),float(node.get('stroke-width',2))))
        node.set('data-render-smoothed','1')
    cost=len(data)+len(node.get('d',''))*2
    if cost<=24*1024*1024:
        cache[key]=node;c._board_svg_node_bytes+=cost
        while c._board_svg_node_bytes>24*1024*1024:
            old_key,old=cache.popitem(last=False)
            c._board_svg_node_bytes-=len(old_key[0])+len(old.get('d',''))*2
    return node


def collect_layers(ink,native_text,local_ink,note_height,cancelled=lambda:False):
    """Pure geometry preparation; safe on the file-loading thread."""
    records=[]
    path_bounds={}
    render_bounds={}
    for page in ink:
        if cancelled():
            from formats.ne_loader import LoadCancelled
            raise LoadCancelled()
        bounds={}
        z_indexes={}
        # Register exact Bezier bounds and layers now; flatten into editable
        # polylines only when that page is edited or a gesture needs it.
        offset=0 if local_ink else page*note_height
        for raw in ink[page]:
            element=etree.fromstring(raw)
            prepared=element.get('data-prepared-bounds')
            if prepared:
                control_values, exact_values=json.loads(prepared)
                control=QRectF(control_values[0],control_values[1],
                               control_values[2]-control_values[0],control_values[3]-control_values[1])
                box=QRectF(exact_values[0],exact_values[1],
                           exact_values[2]-exact_values[0],exact_values[3]-exact_values[1])
            else:
                _,path=next(svg_paths((raw,),0 if local_ink else page,note_height))
                control=path.controlPointRect();box=path.boundingRect()
            path_bounds[raw]=(control.top()+offset,control.bottom()+offset)
            margin=max(2.,float(element.get('stroke-width',2))*2)
            render_bounds[raw]=(control.left()-margin,control.top()+offset-margin,
                                control.right()+margin,control.bottom()+offset+margin)
            event_id=element.get('data-event-id')
            if event_id is None:continue
            ident=int(event_id)
            z_indexes[ident]=int(element.get('data-z-index',0))
            rect=(box.left(),box.top(),box.right(),box.bottom())
            current=bounds.get(ident)
            bounds[ident]=(rect if current is None else
                (min(current[0],rect[0]),min(current[1],rect[1]),
                 max(current[2],rect[2]),max(current[3],rect[3])))
        for ident,rect in bounds.items():
            z=z_indexes.get(ident,0)
            records.append((page,ident,z,'ink',rect))
    for page,texts in native_text.items():
        for text in texts:
            records.append((
                page,int(text['event_id']),int(text.get('z_index',0)),'text',
                (float(text['x']),float(text['y']),
                 float(text['x'])+float(text['width']),
                 float(text['y'])+float(text['height'])),
            ))
    return records,path_bounds,render_bounds


def register_layers(c):
    records,path_bounds,c._ink_render_bounds=collect_layers(c.ink,c.native_text,c.local_ink,c.note_height)
    c.official_image_edits.register_layers(records)
    return path_bounds


def z_value(c,ident,fallback=0):
    item=c.official_image_edits.layer_items.get(ident)
    return int(item['raw'].get('data-z-index',fallback)) if item else fallback


def scene(c,page,include_ink=True,include_text=True,*,static=False,defer_svg=False,stable_svg=False):
    entries=[]
    source=c.edits.page_key(page) if hasattr(c.edits,'page_key') else page
    background=c.edits.specs[source].get('background_source') if hasattr(c.edits,'specs') else page
    for r in c.images.get(page,()):
        ident=int(r['data-event-id'])
        item=c.official_image_edits.items.get(ident) if c.nativeImagePage(page) is not None else None
        if item and item['deleted'] and c.nativeImagePage(page) is not None:continue
        current=item['raw'] if item else r
        entries.append((int(current.get('data-z-index',0)),ident,'image',current))
    if include_text:
        for r in c.native_text.get(background,()):
            ident=r['event_id'];entries.append((z_value(c,ident,int(r.get('z_index',0))),ident,'text',r))
    if include_ink:
        core=c.edits.core if hasattr(c.edits,'core') else c.edits
        edited=core.edited_pages()
        active=not static and c.edits.pending and c.edits.pending['page']==page
        moving=c.selectionMovingOnPage(page)
        owners={source}
        allowed=set(c.edits.order) if hasattr(c.edits,'order') else set(range(c.page_count))
        owners.update(owner for owner,_ in c.spill_ink.get(source,()) if owner in allowed)
        for owner in owners:
            copied=hasattr(c.edits,'specs') and c.edits.specs[owner].get('source') is None
            if copied or owner in edited or (owner==source and (active or moving)):
                strokes=core.state(owner)[0]
                if owner==source:strokes=c.selectedPreview(page,strokes)
                delta=(owner-source)*c.note_height if not c.local_ink else 0
                for index,stroke in enumerate(strokes):
                    ident=stroke.source_id
                    z=z_value(c,ident,NEW_INK_LAYER) if ident is not None else NEW_INK_LAYER
                    shifted=(stroke if not delta else
                             replace(stroke,points=tuple((x,y+delta) for x,y in stroke.points)))
                    if getattr(c,'is_whiteboard',False):
                        visible=c.whiteboardVisibleRect()
                        x0,y0,x1,y1=shifted.bounds
                        pad=max(2.,shifted.width*2)
                        if (x1+pad<visible.left() or x0-pad>visible.right()
                                or y1+pad<visible.top() or y0-pad>visible.bottom()):continue
                    entries.append((z,ident if ident is not None else index,'stroke',shifted))
            else:
                paths=c.ink.get(owner,()) if owner==source else [data for o,data in c.spill_ink.get(source,()) if o==owner]
                for data in paths:
                    if defer_svg:
                        # Original XML and its z metadata are immutable. Decode
                        # them on the raster worker, outside paintEvent.
                        entries.append((0,0,'svg-bytes',data))
                        continue
                    if getattr(c,'is_whiteboard',False):
                        ident,z,bounds,_=_whiteboard_svg_metadata(c,data)
                        if stable_svg:
                            entries.append((z_value(c,ident,z),ident,'board-svg',data))
                        else:
                            # Hit testing and existing scene consumers retain
                            # their public ('svg', XML element) contract.
                            visible=c.whiteboardVisibleRect()
                            if (bounds[2]<visible.left() or bounds[0]>visible.right()
                                    or bounds[3]<visible.top() or bounds[1]>visible.bottom()):continue
                            entries.append((z_value(c,ident,z),ident,'svg',_whiteboard_svg_node(c,data)))
                        continue
                    else:el=etree.fromstring(data)
                    ident=int(el.get('data-event-id',0))
                    z=z_value(c,ident,int(el.get('data-z-index',0)))
                    entries.append((z,ident,'svg',el))
        if (active and c.edits.pending['kind']=='draw' and c.edits.pending['points']
                and not c.edits.pending.get('_shape_paths')):
            op=c.edits.pending
            z=NEW_INK_LAYER+1
            entries.append((z,0,'stroke',Stroke(
                tuple(op['points']),op['color'],op['width'],
                op.get('opacity',1.0),tool=op.get('tool','pen'),
                geometry_is_smoothed=bool(op.get('capture_smoothing')),tape_pattern=op.get('tape_pattern',3),
                geometry_is_linear=bool(op.get('geometry_is_linear')),
                smart_interpolation=bool(op.get('smart_interpolation')))))
    return sorted(entries,key=lambda x:(x[0],x[1]))


def paint_native_scene(c,painter,page,target,include_ink=True,include_text=True,*,entries=None,reveal_tape=False,source_page=None):
    if entries is None:entries=scene(c,page,include_ink,include_text,stable_svg=getattr(c,'is_whiteboard',False))
    if not entries:return
    nw,nh=c.editPageSize(page)
    source=(source_page if source_page is not None else
            c.edits.page_key(page) if hasattr(c.edits,'page_key') else page)
    painter.save()
    archive=None
    svg_root=None
    svg_nodes=[]
    def flush_svg():
        nonlocal svg_root
        if svg_root is not None or svg_nodes:
            painter.setRenderHint(painter.RenderHint.Antialiasing,True)
            box = c.whiteboardVisibleRect() if getattr(c,'is_whiteboard',False) else QRectF(0,0,nw,nh)
            if getattr(c,'is_whiteboard',False):
                _whiteboard_svg_run(c,painter,svg_nodes,box)
                svg_nodes.clear()
            else:QSvgRenderer(etree.tostring(svg_root)).render(painter,box)
            svg_root=None
    try:
        if not getattr(c,'is_whiteboard',False):
            painter.setClipRect(target,Qt.ClipOperation.IntersectClip)
        painter.translate(target.x(),target.y());painter.scale(target.width()/nw,target.height()/nh)
        for _,ident,kind,r in entries:
            if kind=='board-svg':
                _,_,bounds,tool=_whiteboard_svg_metadata(c,r)
                if tool!='tape':
                    svg_nodes.append(r)
                    continue
                flush_svg()
                box=c.whiteboardVisibleRect()
                if (bounds[2]<box.left() or bounds[0]>box.right()
                        or bounds[3]<box.top() or bounds[1]>box.bottom()):continue
                from rendering.ne_tape_patterns import svg_tape_strokes
                strokes=svg_tape_strokes(r,0 if c.local_ink else source,c.note_height)
                paint_strokes(painter,strokes,smooth=c.ink_smoothing,reveal_tape=reveal_tape)
                continue
            if kind=='svg' and r.get('data-tool')=='tape':
                flush_svg()
                from rendering.ne_tape_patterns import svg_tape_strokes
                strokes=svg_tape_strokes(etree.tostring(r),0 if c.local_ink else source,c.note_height)
                paint_strokes(painter,strokes,smooth=c.ink_smoothing,reveal_tape=reveal_tape)
                continue
            if kind!='svg':flush_svg()
            if kind=='image':
                if not c.archive_path:continue
                if not hasattr(c,'_native_bitmaps'):
                    c._native_bitmaps=OrderedDict();c._native_bitmap_bytes=0
                asset=(str(c.archive_path),r['data-asset'])
                bitmap=c._native_bitmaps.get(asset)
                if bitmap is None:
                    if archive is None:archive=ZipFile(c.archive_path)
                    bitmap=QImage.fromData(archive.read(r['data-asset']))
                    if bitmap.isNull():raise ValueError('原生图片无法解码')
                    if bitmap.sizeInBytes()<=32*1024*1024:
                        c._native_bitmaps[asset]=bitmap;c._native_bitmap_bytes+=bitmap.sizeInBytes()
                        while c._native_bitmap_bytes>32*1024*1024:
                            _,old=c._native_bitmaps.popitem(last=False);c._native_bitmap_bytes-=old.sizeInBytes()
                elif asset in c._native_bitmaps:c._native_bitmaps.move_to_end(asset)
                rect=QRectF(*(float(r['data-'+k]) for k in ('x','y','width','height')))
                crop=QRectF(*(float(r['data-crop-'+k]) for k in ('x','y','width','height'))) if 'data-crop-width' in r else QRectF(bitmap.rect())
                if r.get('data-note-image')=='1' and crop.width()>0 and crop.height()>0:
                    # Legacy notes contain large slide screenshots. Bilinear
                    # sampling alone aliases small text when zoomed out; Qt's
                    # smooth image scaler performs area filtering first.
                    device_rect=painter.deviceTransform().mapRect(rect)
                    factor=min(1.,max(device_rect.width()/crop.width(),device_rect.height()/crop.height()))
                    if factor<.5:
                        scaled_width=max(1,round(bitmap.width()*factor))
                        scaled_height=max(1,round(bitmap.height()*factor))
                        key=asset+(scaled_width,scaled_height)
                        reduced=c._native_bitmaps.get(key)
                        if reduced is None:
                            reduced=bitmap.scaled(scaled_width,scaled_height,Qt.AspectRatioMode.IgnoreAspectRatio,Qt.TransformationMode.SmoothTransformation)
                            c._native_bitmaps[key]=reduced;c._native_bitmap_bytes+=reduced.sizeInBytes()
                            while c._native_bitmap_bytes>32*1024*1024:
                                _,old=c._native_bitmaps.popitem(last=False);c._native_bitmap_bytes-=old.sizeInBytes()
                        else:c._native_bitmaps.move_to_end(key)
                        sx=reduced.width()/bitmap.width();sy=reduced.height()/bitmap.height()
                        crop=QRectF(crop.x()*sx,crop.y()*sy,crop.width()*sx,crop.height()*sy)
                        bitmap=reduced
                painter.setRenderHint(painter.RenderHint.Antialiasing,False)
                painter.setRenderHint(painter.RenderHint.SmoothPixmapTransform,True)
                rotation=float(r.get('data-rotation',0))
                flip_x=r.get('data-flip-x')=='1'
                flip_y=r.get('data-flip-y')=='1'
                if rotation and r.get('data-rotation-origin')=='1':
                    painter.save()
                    painter.translate(rect.topLeft());painter.rotate(rotation)
                    painter.drawImage(QRectF(0,0,rect.width(),rect.height()),bitmap,crop)
                    painter.restore()
                elif rotation or flip_x or flip_y:
                    painter.save()
                    painter.translate(rect.center())
                    painter.rotate(rotation)
                    painter.scale(-1 if flip_x else 1,-1 if flip_y else 1)
                    painter.drawImage(QRectF(-rect.width()/2,-rect.height()/2,rect.width(),rect.height()),bitmap,crop)
                    painter.restore()
                else:
                    painter.drawImage(rect,bitmap,crop)
            elif kind=='text':
                painter.setRenderHint(painter.RenderHint.Antialiasing,True)
                painter.setPen(QColor('black'))
                font=QFont(r.get('font_family','Arial'));font.setPixelSize(round(r.get('font_size',15)));painter.setFont(font)
                top,bottom,left,right=r.get('margins',(3.,10.,5.,5.))
                painter.drawText(QRectF(r['x']+left,r['y']+top,r['width']-left-right,r['height']-top-bottom),Qt.AlignmentFlag.AlignLeft|Qt.AlignmentFlag.AlignTop|Qt.TextFlag.TextWordWrap,r['text'])
            elif kind=='stroke':
                painter.setRenderHint(painter.RenderHint.Antialiasing,True)
                paint_strokes(painter,[r],smooth=c.ink_smoothing,reveal_tape=reveal_tape)
            else:
                if getattr(c,'is_whiteboard',False):
                    svg_nodes.append(etree.tostring(r))
                    continue
                if svg_root is None:
                    top=0 if c.local_ink else source*c.note_height
                    svg_root=etree.Element('svg',xmlns='http://www.w3.org/2000/svg',viewBox=f'0 {top} {nw} {nh}',width=str(nw),height=str(nh))
                r=etree.fromstring(etree.tostring(r))
                if c.ink_smoothing and r.get('data-render-smoothed')!='1':r.set('d',smooth_svg_path(r.get('d',''),float(r.get('stroke-width',2))))
                svg_root.append(r)
        flush_svg()
    finally:
        if archive is not None:archive.close()
        painter.restore()


def paint_content(c,painter,page,target,include_ink=True,*,reveal_tape=False):
    c.paintInsertedImages(painter,page,target,front=False)
    paint_native_scene(c,painter,page,target,include_ink=include_ink,reveal_tape=reveal_tape)
    c.paintInsertedImages(painter,page,target,front=True)
