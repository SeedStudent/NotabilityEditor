"""Editable sticky notes with native-text and image compatibility paths.

Rich-text notes use official CreateBlock, InsertString, ModifyStyle and
ModifyParagraphStyle events so the desktop app can display and continue editing
them. Plain legacy notes retain the verified PNG fallback metadata.
"""
import copy
import hashlib
import json
import math
import re
from zipfile import ZipFile

MANIFEST='NotabilityEditor/sticky-notes.json'
MAX_TEXT=12000
DEFAULT=dict(text='',background='#fff2a8',color='#202124',size=18.,bold=False,
             italic=False,underline=False,alignment='left',arrow=[])
ARROWS=('none','right','left','up','down','right-up','right-down','left-up','left-down')
MAX_ARROWS=32


def arrow_records(value):
    """Read legacy single-arrow notes as well as ordered multi-arrow notes."""
    if isinstance(value,str):
        if value not in ARROWS:raise ValueError('便签箭头无效')
        return [] if value=='none' else [value]
    if not isinstance(value,list) or len(value)>MAX_ARROWS:
        raise ValueError('每张便签最多添加 32 个有效箭头')
    for record in value:
        if isinstance(record,str) and record in ARROWS[1:]:continue
        if (isinstance(record,dict) and {'direction','x','y'}<=set(record)
                and record['direction'] in ARROWS[1:]
                and all(type(record[k]) in (int,float) and math.isfinite(record[k]) and abs(record[k])<=1e6 for k in ('x','y'))):
            from images.ne_connector_model import validate_extra
            validate_extra(record);continue
        raise ValueError('便签箭头或端点无效')
    return copy.deepcopy(value)


def directions(value):
    return [r['direction'] if isinstance(r,dict) else r for r in arrow_records(value)]


def validate(style):
    if not isinstance(style,dict) or set(style)-{'rich','markdown'}!=set(DEFAULT):raise ValueError('便签样式字段无效')
    if not isinstance(style['text'],str) or len(style['text'])>MAX_TEXT:raise ValueError('便签文字最多 12,000 字')
    for key in ('background','color'):
        if not isinstance(style[key],str) or not re.fullmatch(r'#[0-9a-fA-F]{6}',style[key]):raise ValueError('便签颜色无效')
    if type(style['size']) not in (int,float) or not math.isfinite(style['size']) or not 8<=style['size']<=72:raise ValueError('便签字号无效')
    if any(type(style[k]) is not bool for k in ('bold','italic','underline')):raise ValueError('便签文字格式无效')
    if style['alignment'] not in ('left','center','right'):raise ValueError('便签对齐方式无效')
    directions(style['arrow'])
    if 'markdown' in style:
        meta=style['markdown']
        if not isinstance(meta,dict) or not {'source','rich_hash'}<=set(meta) or set(meta)-{'source','rich_hash','html','blocks'} or not isinstance(meta['source'],str) or len(meta['source'])>60000 or not isinstance(meta['rich_hash'],str) or not re.fullmatch(r'[0-9a-f]{64}',meta['rich_hash']):raise ValueError('Markdown 源码无效')
        if 'html' in meta and (not isinstance(meta['html'],str) or len(meta['html'])>2000000):raise ValueError('富文本布局过大')
        if 'blocks' in meta:
            from images.ne_markdown_render import PROPERTIES
            if not isinstance(meta['blocks'],list) or len(meta['blocks'])>2000:raise ValueError('段落布局无效')
            for block in meta['blocks']:
                if not isinstance(block,dict) or set(block)-set(PROPERTIES) or any(not isinstance(v,(str,int,bool,float)) or len(str(v))>200 for v in block.values()):raise ValueError('段落布局无效')
    if 'rich' in style:
        from images.ne_rich_text import validate as validate_rich,plain
        validate_rich(style['rich'])
        if plain(style['rich'])!=style['text']:raise ValueError('富文本与正文不一致')


def _layout_core(records,width,height,margins):
    """Return the full note body; connectors are painted as page overlays."""
    arrows=directions(records);paths=[]
    for ordinal,arrow in enumerate(arrows):
        side=arrow.split('-')[0]
        record=records[ordinal]
        pos=float(record.get('start_pos',.5)) if isinstance(record,dict) else .5
        pos=max(0.,min(1.,pos))
        start={'left':(0.,height*pos),'right':(width,height*pos),
               'up':(width*pos,0.),'down':(width*pos,height)}[side]
        if isinstance(record,dict):
            paths.append([start,(record['x']*width,record['y']*height)])
            continue
        distance=max(72.,min(width,height)*.4)
        if side=='left':end=(-distance,height*.5)
        elif side=='right':end=(width+distance,height*.5)
        elif side=='up':end=(width*.5,-distance)
        else:end=(width*.5,height+distance)
        if '-' in arrow:end=(width+distance if side=='right' else -distance if side=='left' else end[0],
                             4. if arrow.endswith('-up') else height-4.) if side in ('left','right') else end
        paths.append([start,end])
    return (0.,0.,float(width),float(height)),paths


def _arrowhead_overflow(records,paths,width,height):
    """How far arrowheads/caps extend past the image, per side."""
    from PyQt6.QtCore import QPointF
    dirs=directions(records);extra=[0.,0.,0.,0.]
    def include(points,pad):
        for px,py in points:
            if px<pad:extra[0]=max(extra[0],pad-px)
            if px>width-pad:extra[1]=max(extra[1],px-(width-pad))
            if py<pad:extra[2]=max(extra[2],pad-py)
            if py>height-pad:extra[3]=max(extra[3],py-(height-pad))
    for index,(raw,vertices) in enumerate(zip(records,paths)):
        if isinstance(raw,str):
            tip=vertices[-1];prev=vertices[-2];stroke=2.
            head=min(8.,math.dist(tip,prev)*.3)
            if head<=0:continue
            angle=math.atan2(tip[1]-prev[1],tip[0]-prev[0])
            include([tip]+[(tip[0]-head*math.cos(angle+d),tip[1]-head*math.sin(angle+d))
                           for d in (-math.pi/5,math.pi/5)],stroke/2+2.)
            continue
        stroke=float(raw.get('width',2.));head=max(8.,stroke*2.5)
        from images.ne_connector_model import route,route_points
        path=route(vertices[0],vertices[-1],raw.get('path','straight'),dirs[index],
                   raw.get('target_side'),raw.get('bends'))
        include(route_points(vertices[0],vertices[-1],raw.get('path','straight'),dirs[index],
                             raw.get('target_side'),raw.get('bends')),stroke/2+2.)
        for cap,at,near in ((raw.get('start_cap','none'),0.,.01),
                            (raw.get('end_cap','arrow'),1.,.99)):
            if cap!='arrow':continue
            tip=path.pointAtPercent(at);previous=path.pointAtPercent(near)
            angle=math.atan2(tip.y()-previous.y(),tip.x()-previous.x())
            include([(tip.x(),tip.y())]+[(tip.x()-head*math.cos(angle+d),
                                          tip.y()-head*math.sin(angle+d))
                                         for d in (-math.pi/5,math.pi/5)],stroke/2+2.)
    return extra


def _resolve_margins(records,width,height,start=(0.,0.,0.,0.)):
    margins=tuple(float(v) for v in start)
    if not records:return (0.,0.,0.,0.)
    # Iterate because reserving room moves the body and its arrowheads.
    for _ in range(5):
        _,paths=_layout_core(records,width,height,margins)
        extra=_arrowhead_overflow(records,paths,width,height)
        change=(margins[0]+extra[0],margins[1]+extra[1],
                margins[2]+extra[2],margins[3]+extra[3])
        if all(abs(a-b)<.01 for a,b in zip(change,margins)):break
        margins=change
    return margins


def fit_margins(records,span_width,span_height,start=(0.,0.,0.,0.)):
    """Margins for an image whose un-margined body span is exactly requested."""
    margins=tuple(float(v) for v in start)
    if not records:return (0.,0.,0.,0.)
    for _ in range(5):
        width=span_width+margins[0]+margins[1]
        height=span_height+margins[2]+margins[3]
        change=_resolve_margins(records,width,height,margins)
        if all(abs(a-b)<.01 for a,b in zip(change,margins)):return change
        margins=change
    return margins


def layout(arrows,width,height,auto_margin=False):
    """The note image is body-only; connector paths live in page coordinates."""
    return _layout_core(arrow_records(arrows),width,height,(0.,0.,0.,0.))


def render(style,width,height,*,include_arrows=False):
    """Render only plain text, with no HTML URLs, local files or external loads."""
    validate(style)
    if not all(isinstance(v,(int,float)) and math.isfinite(v) and v>=32 for v in (width,height)):
        raise ValueError('便签尺寸过小或无效')
    from PyQt6.QtCore import Qt,QByteArray,QBuffer,QIODevice,QRectF
    from PyQt6.QtGui import QImage,QPainter,QColor,QTextDocument,QFont,QTextOption
    scale=min(3.,2000/max(width,height),math.sqrt(4_000_000/(width*height)))
    image=QImage(max(1,round(width*scale)),max(1,round(height*scale)),QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    (bx,by,bw,bh),paths=layout(style['arrow'],width,height)
    doc=QTextDocument();font=QFont();font.setPointSizeF(style['size']*72/96)
    font.setBold(style['bold']);font.setItalic(style['italic']);font.setUnderline(style['underline'])
    doc.setDefaultFont(font);doc.setDocumentMargin(0);doc.setPlainText(style['text'])
    option=doc.defaultTextOption();option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    option.setAlignment({'left':Qt.AlignmentFlag.AlignLeft,'center':Qt.AlignmentFlag.AlignHCenter,'right':Qt.AlignmentFlag.AlignRight}[style['alignment']]);doc.setDefaultTextOption(option)
    if 'rich' in style:
        from images.ne_rich_text import document
        from images.ne_markdown_render import restore_document
        doc=restore_document(style) or document(style)
    doc.setDefaultStyleSheet('body {color:'+style['color']+';}')
    from PyQt6.QtGui import QTextCursor,QTextCharFormat
    cursor=QTextCursor(doc);cursor.select(QTextCursor.SelectionType.Document)
    if 'rich' not in style:
        fmt=QTextCharFormat();fmt.setForeground(QColor(style['color']));cursor.mergeCharFormat(fmt)
    margin=12.;doc.setTextWidth(max(12.,bw-2*margin))
    if doc.size().height()>bh-2*margin+1:raise ValueError('文字超出便签高度，请增大便签、减小字号或减少文字')
    painter=QPainter(image)
    try:
        painter.scale(scale,scale);painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(QRectF(bx,by,bw,bh),QColor(style['background']))
        for index,vertices in enumerate(paths if include_arrows else ()):
            raw=arrow_records(style['arrow'])[index]
            if isinstance(raw,dict):
                from images.ne_connector_model import draw
                draw(painter,vertices[0],vertices[-1],dict({'color':style['color']},**raw))
                continue
            from PyQt6.QtGui import QPen,QPainterPath
            from PyQt6.QtCore import QPointF
            path=QPainterPath(QPointF(*vertices[0]))
            if len(vertices)==3:
                a,b,c=vertices;radius=min(10.,math.dist(a,b)/2,math.dist(b,c)/2)
                before=(b[0]+math.copysign(radius,a[0]-b[0]),b[1])
                after=(b[0],b[1]+math.copysign(radius,c[1]-b[1]))
                path.lineTo(*before);path.quadTo(QPointF(*b),QPointF(*after));path.lineTo(*c)
            else:path.lineTo(*vertices[-1])
            tip=vertices[-1];prev=vertices[-2];angle=math.atan2(tip[1]-prev[1],tip[0]-prev[0])
            head=min(8.,math.dist(tip,prev)*.3)
            for offset in (-math.pi/5,math.pi/5):
                path.moveTo(*tip);path.lineTo(tip[0]-head*math.cos(angle+offset),tip[1]-head*math.sin(angle+offset))
            painter.setPen(QPen(QColor(style['color']),2.,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap,Qt.PenJoinStyle.RoundJoin))
            painter.drawPath(path)
        painter.translate(bx+margin,by+margin)
        doc.drawContents(painter,QRectF(0,0,bw-2*margin,bh-2*margin))
    finally:painter.end()
    data=QByteArray();device=QBuffer(data);device.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(device,'PNG'):raise ValueError('便签预览生成失败')
    return bytes(data)


def metadata(promoted,assets,pages,connector_ids=None):
    sides={identifier:('back' if index<page['stack'].index('ink') else 'front')
           for page in pages for index,identifier in enumerate(page['stack']) if identifier!='ink'}
    records=[]
    for ident,item in promoted:
        if 'sticky' not in item:continue
        blob=assets[item['asset']]
        source=item.get('_sticky_source',item)
        records.append(dict(event=ident,id=item['id'],
                            asset='assets/'+hashlib.sha512(blob).hexdigest()+'.png',
                            digest=item['asset'],style=item['sticky'],side=sides[item['id']],
                            geometry={key:float(source[key]) for key in ('x','y','width','height')},
                            connectors=list((connector_ids or {}).get(item['id'],()))))
    version=3 if any(isinstance(a,dict) and set(a)-{'direction','x','y'} for rec in records for a in arrow_records(rec['style']['arrow'])) else 2 if any(isinstance(a,dict) for rec in records for a in arrow_records(rec['style']['arrow'])) else 1
    return json.dumps(dict(version=version,records=records),ensure_ascii=False,separators=(',',':')).encode('utf8')


def restore(canvas):
    """Replace verified fallback blocks in the live view; baseline stays intact."""
    canvas.sticky_fallback_ids=set()
    if not canvas.archive_path or not canvas.archive_path.lower().endswith('.ntb'):return
    with ZipFile(canvas.archive_path) as archive:
        if MANIFEST not in archive.namelist():return
        if archive.getinfo(MANIFEST).file_size>8*1024*1024:raise ValueError('便签清单过大')
        payload=json.loads(archive.read(MANIFEST))
        if not isinstance(payload,dict) or payload.get('version') not in (1,2,3) or not isinstance(payload.get('records'),list) or len(payload['records'])>500:raise ValueError('便签清单版本或数量无效')
        seen=set();pending=[]
        for rec in payload['records']:
            required={'event','id','asset','digest','style','side'}
            extras={'geometry','connectors'}
            if not isinstance(rec,dict) or not required<=set(rec) or set(rec)-required-extras or rec['side'] not in ('back','front'):raise ValueError('便签记录无效')
            if type(rec['event']) is not int or rec['event'] in seen:raise ValueError('便签事件编号重复或无效')
            seen.add(rec['event']);validate(rec['style'])
            info=canvas.official_image_edits.items.get(rec['event'])
            if info is None:continue  # An official reader may have removed the block.
            if not re.fullmatch(r'assets/[0-9a-f]{128}\.png',rec['asset']):raise ValueError('便签素材路径无效')
            if info['raw'].get('data-asset')!=rec['asset']:continue # Changed externally: retain native image.
            if archive.getinfo(rec['asset']).file_size>20*1024*1024:raise ValueError('便签素材过大')
            blob=archive.read(rec['asset'])
            if hashlib.sha256(blob).hexdigest()!=rec['digest'] or hashlib.sha512(blob).hexdigest()!=rec['asset'][7:-4]:raise ValueError('便签素材校验失败')
            body={key:float(info['raw']['data-'+key]) for key in ('x','y','width','height')}
            if min(body['width'],body['height'])<=0:
                raise ValueError('便签几何信息无效')
            # Migrate every earlier local composite to the official body-only
            # image. Connectors are independent page overlays, so note moves
            # and target moves can never crop, duplicate or shift a line.
            style=copy.deepcopy(rec['style'])
            blob=render(style,body['width'],body['height'])
            digest=hashlib.sha256(blob).hexdigest()
            item=dict(id=rec['id'],asset=digest,locked=info['locked'],sticky=style,**body)
            from images.ne_inserted_images import _valid_item
            _valid_item(item);pending.append((info,item,blob,rec['side'],rec.get('connectors',[])))
        ids={item['id'] for page in canvas.image_layers.pages.values() for item in page['images']}
        for _,item,_,_,_ in pending:
            if item['id'] in ids:raise ValueError('便签编号重复')
            ids.add(item['id'])
        canvas.sticky_connector_ids=set()
        connector_events={}
        from formats.ne_native import read_structure
        with ZipFile(canvas.archive_path) as source:
            bundle=source.read('noteBundle')
        b,_,events=read_structure(bundle)
        for _,event in events:
            ref,kind=event.field(0),event.field(4)
            if ref and kind and b.valid(ref,8) and bundle[kind]==32:
                connector_events[b.u32(ref+4)]=True
        for info,item,blob,side,connectors in sorted(pending,key=lambda x:int(x[0]['raw'].get('data-z-index',0))):
            page=canvas.image_layers._page(info['page'])
            page['images'].append(item)
            if side=='back':page['stack'].insert(page['stack'].index('ink'),item['id'])
            else:page['stack'].append(item['id'])
            canvas.image_layers.assets[item['asset']]=blob
            # Saves append visibility edits for this old fallback, then promote
            # current editable notes. Undo keeps the immutable baseline mapping.
            info['deleted']=True
            canvas.sticky_fallback_ids.add(int(info['raw']['data-event-id']))
            if (not isinstance(connectors,list) or len(connectors)>MAX_ARROWS
                    or any(type(value) is not int or value not in connector_events for value in connectors)):
                raise ValueError('便签原生箭头记录无效')
            canvas.sticky_connector_ids.update(connectors)
    canvas.official_image_edits.mark_saved();canvas.image_layers.mark_saved()


def selected(canvas):
    selection=getattr(canvas,'selected_image',None)
    item=canvas.editableImageItem(*selection) if selection else None
    return item if item and 'sticky' in item else None


def add(canvas,page,style=None,point=None,size=None):
    style=copy.deepcopy(style if style is not None else load_defaults());canvas.finishGesture();before=canvas.imageState()
    nw,nh=canvas.editPageSize(page)
    if size is None:width=min(240.,nw*.65);height=min(200.,nh*.55)
    else:width,height=size
    width=max(48.,min(float(width),10000. if getattr(canvas,'is_whiteboard',False) else nw))
    height=max(36.,min(float(height),10000. if getattr(canvas,'is_whiteboard',False) else nh))
    x,y=point or ((nw-width)/2,(nh-height)/2)
    if not getattr(canvas,'is_whiteboard',False):
        x=max(0.,min(x,nw-width));y=max(0.,min(y,nh-height))
    blob=render(style,width,height)
    key=canvas.edits.page_key(page) if hasattr(canvas.edits,'page_key') else page
    ident=canvas.image_layers.insert(key,blob,x,y,width,height)
    item=canvas.image_layers.item(key,ident);item['sticky']=style
    canvas.image_layers.layer(key,ident,'front')
    canvas.edits.record_external(before,canvas.imageState(),canvas.restoreImageState)
    canvas.selected_image=(page,ident);canvas.clearCache();canvas.editsChanged.emit();canvas.update()
    return ident


def change(canvas,**changes):
    item=selected(canvas)
    if item is None or item['locked']:return False
    style=dict(item['sticky'],**changes)
    if style==item['sticky']:return False
    blob=render(style,item['width'],item['height'])
    before=canvas.imageState();digest=hashlib.sha256(blob).hexdigest()
    canvas.image_layers.assets[digest]=blob;item.update(sticky=style,asset=digest)
    from images.ne_connector_model import refresh
    refresh(canvas)
    canvas.edits.record_external(before,canvas.imageState(),canvas.restoreImageState)
    canvas.clearCache();canvas.editsChanged.emit();canvas.update();return True


def add_arrow(canvas,direction):
    item=selected(canvas)
    if item is None or item['locked']:return False
    return change(canvas,arrow=arrow_records(item['sticky']['arrow'])+[direction])


def add_drag_arrow(canvas,direction,point):
    item=selected(canvas)
    if item is None or item['locked']:return False
    if direction not in ('left','right','up','down'):raise ValueError('便签箭头方向无效')
    pw,ph=canvas.editPageSize(canvas.selected_image[0])
    ex,ey=point
    if not all(math.isfinite(v) for v in (ex,ey)):raise ValueError('便签箭头端点无效')
    ex=max(1.,min(pw-1.,ex));ey=max(1.,min(ph-1.,ey))
    x,y=item['x'],item['y'];bw,bh=item['width'],item['height']
    from images.ne_connector_model import snap_target
    target=snap_target(canvas,canvas.selected_image[0],item['id'],(ex,ey))
    if target:ex,ey=target[2]
    from images.ne_connector_model import load_defaults
    record=dict(direction=direction,x=(ex-x)/bw,y=(ey-y)/bh,start_pos=.5,bends=[])
    record.update({key:value for key,value in load_defaults().items() if value is not None})
    if target:record.update(target_id=target[0],target_side=target[1],target_pos=target[3])
    return change(canvas,arrow=arrow_records(item['sticky']['arrow'])+[record])


def edit_arrow(canvas,index,direction=None):
    item=selected(canvas)
    if item is None or item['locked']:return False
    arrows=arrow_records(item['sticky']['arrow'])
    if type(index) is not int or not 0<=index<len(arrows):return False
    if direction is None:arrows.pop(index)
    elif isinstance(arrows[index],dict):arrows[index]=dict(arrows[index],direction=direction)
    else:arrows[index]=direction
    return change(canvas,arrow=arrows)

def _migrate_buggy_default():
    """One-time cleanup for presets overwritten by the old note-edit path."""
    from PyQt6.QtCore import QSettings
    settings=QSettings('NotabilityEditor','Desktop')
    if settings.value('sticky/default-style-migrated','')=='1':return
    settings.setValue('sticky/default-style-migrated','1')
    try:style=json.loads(settings.value('sticky/default-style','{}'))
    except (ValueError,TypeError):return
    # Light orange was the reported corrupted value; keep every other preset.
    if isinstance(style,dict) and str(style.get('background','')).lower()=='#ffb376':
        settings.remove('sticky/default-style')


def load_defaults():
    from PyQt6.QtCore import QSettings
    _migrate_buggy_default()
    try:
        style=json.loads(QSettings('NotabilityEditor','Desktop').value('sticky/default-style','{}'))
        validate(style)
        return dict(style,text='',arrow=[])
    except (ValueError,TypeError):return copy.deepcopy(DEFAULT)

def remember_defaults(style):
    from PyQt6.QtCore import QSettings
    QSettings('NotabilityEditor','Desktop').setValue('sticky/default-style',json.dumps(dict({k:style[k] for k in DEFAULT},text='',arrow=[])))

def reset_defaults():
    from PyQt6.QtCore import QSettings
    QSettings('NotabilityEditor','Desktop').remove('sticky/default-style')
