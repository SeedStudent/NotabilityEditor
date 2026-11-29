"""Per-connector appearance, official-style routing, hit testing and attachments."""
import copy,json,math,re
from PyQt6.QtCore import QPointF,Qt
from PyQt6.QtGui import QPainterPath,QPainterPathStroker,QPen,QColor,QPolygonF

PATHS=('straight','elbow','curve')
DASHES=('solid','dash','dot')
CAPS=('none','arrow')
SIDES=('left','right','up','down')
EXTRA={'path','color','width','dash','start_cap','end_cap','target_id','target_side','target_pos','bends','start_pos'}
STUB_LENGTH=24.
CURVE_SEGMENTS=32
EPSILON=1e-7
SNAP_ANCHOR_DISTANCE=20.
SNAP_EDGE_DISTANCE=16.
HIT_ENDPOINT_DISTANCE=18.
HIT_SEGMENT_DISTANCE=14.

STYLE_KEYS=('path','color','width','dash','start_cap','end_cap')
DEFAULT_STYLE={'path':'elbow','color':None,'width':2.,'dash':'solid','start_cap':'none','end_cap':'arrow'}

def validate_style(record):
    for key,values in [('path',PATHS),('dash',DASHES),('start_cap',CAPS),('end_cap',CAPS)]:
        if key in record and record[key] not in values:raise ValueError('连接线样式无效')
    if record.get('color') is not None and (not isinstance(record['color'],str) or not re.fullmatch(r'#[0-9a-fA-F]{6}',record['color'])):raise ValueError('连接线颜色无效')
    if 'width' in record and (type(record['width']) not in (int,float) or not math.isfinite(record['width']) or not .5<=record['width']<=20):raise ValueError('连接线粗细应为 0.5–20')

def validate_bends(value):
    if value is None:return []
    if not isinstance(value,list) or len(value)>64:raise ValueError('连接线拐点无效')
    result=[]
    for bend in value:
        if isinstance(bend,(list,tuple)) and len(bend)==2:pin,offset=bend
        elif isinstance(bend,dict) and set(bend)=={'pin','offset'}:pin,offset=bend['pin'],bend['offset']
        else:raise ValueError('连接线拐点无效')
        if pin not in (0,1) or type(offset) not in (int,float) or not math.isfinite(offset) or abs(offset)>1e6:raise ValueError('连接线拐点无效')
        result.append({'pin':int(pin),'offset':float(offset)})
    return result

def load_defaults():
    from PyQt6.QtCore import QSettings
    try:
        raw=json.loads(QSettings('NotabilityEditor','Desktop').value('connector/default-style','{}'))
        style={key:raw[key] for key in STYLE_KEYS if key in raw}
        validate_style(style)
        return dict(DEFAULT_STYLE,**style)
    except (ValueError,TypeError,KeyError):return dict(DEFAULT_STYLE)

def remember_defaults(style):
    from PyQt6.QtCore import QSettings
    validate_style(style)
    QSettings('NotabilityEditor','Desktop').setValue('connector/default-style',json.dumps({key:style[key] for key in STYLE_KEYS if key in style}))

def reset_defaults():
    from PyQt6.QtCore import QSettings
    QSettings('NotabilityEditor','Desktop').remove('connector/default-style')

def validate_extra(record):
    if set(record)-{'direction','x','y'}-EXTRA:raise ValueError('连接线字段无效')
    validate_style(record)
    validate_bends(record.get('bends'))
    if 'start_pos' in record and (type(record['start_pos']) not in (int,float) or not math.isfinite(record['start_pos']) or not 0<=record['start_pos']<=1):raise ValueError('连接起点位置无效')
    if ('target_id' in record)!=('target_side' in record):raise ValueError('连接目标不完整')
    if 'target_id' in record and (not isinstance(record['target_id'],str) or not 1<=len(record['target_id'])<=128 or record['target_side'] not in SIDES):raise ValueError('连接目标无效')
    if 'target_pos' in record and (type(record['target_pos']) not in (int,float) or not math.isfinite(record['target_pos']) or not 0<=record['target_pos']<=1):raise ValueError('连接目标位置无效')

def body(item):
    return item['x'],item['y'],item['width'],item['height']

def page_points(c,page,item,index):
    """Resolve both endpoints in page coordinates on every paint/hit test."""
    from images import ne_sticky as notes
    records=notes.arrow_records(item['sticky']['arrow']);raw=records[index];r=options(item,index)
    if isinstance(raw,str):
        _,paths=notes.layout(records,item['width'],item['height']);path=paths[index]
        return (item['x']+path[0][0],item['y']+path[0][1]),(item['x']+path[-1][0],item['y']+path[-1][1])
    start=edge_point(item,r['direction'],r.get('start_pos',.5))
    target=next((value for value in page_items(c,page) if value['id']==r.get('target_id')),None) if r.get('target_id') else None
    if target is not None:
        end=edge_point(target,r['target_side'],r.get('target_pos',.5))
    else:
        end=(item['x']+r['x']*item['width'],item['y']+r['y']*item['height'])
    return start,end

def options(item,index):
    from images import ne_sticky as notes
    records=notes.arrow_records(item['sticky']['arrow']);raw=records[index]
    direction=notes.directions(records)[index];pos=.5
    if isinstance(raw,dict):pos=float(raw.get('start_pos',.5))
    end={'left':(0.,pos),'right':(1.,pos),'up':(pos,0.),'down':(pos,1.)}[direction.split('-')[0]]
    r=dict(direction=direction,x=end[0],y=end[1],
           path='straight' if isinstance(raw,str) else 'elbow',color=item['sticky']['color'],width=2.,dash='solid',
           start_cap='none',end_cap='arrow',start_pos=.5,bends=[])
    if isinstance(raw,dict):r.update(raw)
    r['bends']=validate_bends(r.get('bends'))
    return r

def _pt(value):return (float(value[0]),float(value[1]))
def _base_side(side):
    if not isinstance(side,str):return None
    base=side.split('-')[0]
    return base if base in SIDES else None
def _horizontal(side):return _base_side(side) in ('left','right')
def _normal(side):
    return {'left':(-1.,0.),'right':(1.,0.),'up':(0.,-1.),'down':(0.,1.)}.get(_base_side(side),(0.,0.))
def _stub(point,side):
    point=_pt(point);side=_base_side(side)
    if side is None:return point
    nx,ny=_normal(side)
    return point[0]+nx*STUB_LENGTH,point[1]+ny*STUB_LENGTH
def _outside(point,side,value):
    side=_base_side(side)
    if side is None:return False
    nx,ny=_normal(side)
    return ((value-point[0])*nx if _horizontal(side) else (value-point[1])*ny)>=0
def _midpoint_fallback(first,second,low=None,high=None):
    if low is not None and high is not None:
        return low-STUB_LENGTH if (first+second)/2 < (low+high)/2 else high+STUB_LENGTH
    return first+STUB_LENGTH if abs(first-second)<=EPSILON else (first+second)/2
def _same(a,b):return abs(a[0]-b[0])<=EPSILON and abs(a[1]-b[1])<=EPSILON
def _simplify(points):
    out=[]
    for point in points:
        point=_pt(point)
        if not out or not _same(point,out[-1]):out.append(point)
    index=1
    while index<len(out)-1:
        a,b,c=out[index-1],out[index],out[index+1]
        if ((abs(a[0]-b[0])<=EPSILON and abs(b[0]-c[0])<=EPSILON)
                or (abs(a[1]-b[1])<=EPSILON and abs(b[1]-c[1])<=EPSILON)):
            out.pop(index)
        else:index+=1
    return out

def _bends_points(start,end,start_side,end_side,bends):
    start,end=_pt(start),_pt(end)
    start_stub=_stub(start,start_side);end_stub=_stub(end,end_side)
    middle=((start[0]+end[0])/2,(start[1]+end[1])/2)
    current=start_stub;points=[start,start_stub]
    for bend in validate_bends(bends):
        if bend['pin']==0:current=(middle[0]+bend['offset'],current[1])
        else:current=(current[0],middle[1]+bend['offset'])
        points.append(current)
    last=validate_bends(bends)[-1]
    points.append((current[0],end_stub[1]) if last['pin']==0 else (end_stub[0],current[1]))
    points.extend([end_stub,end])
    return _simplify(points)

def _default_points(start,end,start_side,end_side):
    start,end=_pt(start),_pt(end)
    start_side,end_side=_base_side(start_side),_base_side(end_side)
    start_stub=_stub(start,start_side);end_stub=_stub(end,end_side)
    if start_side is not None and end_side is not None:
        if _horizontal(start_side) and _horizontal(end_side):
            x=(start_stub[0]+end_stub[0])/2
            if _outside(start_stub,start_side,x) and _outside(end_stub,end_side,x):
                points=[start,start_stub,(x,start_stub[1]),(x,end_stub[1]),end_stub,end]
            else:
                y=_midpoint_fallback(start_stub[1],end_stub[1])
                points=[start,start_stub,(start_stub[0],y),(end_stub[0],y),end_stub,end]
        elif not _horizontal(start_side) and not _horizontal(end_side):
            y=(start_stub[1]+end_stub[1])/2
            if _outside(start_stub,start_side,y) and _outside(end_stub,end_side,y):
                points=[start,start_stub,(start_stub[0],y),(end_stub[0],y),end_stub,end]
            else:
                x=_midpoint_fallback(start_stub[0],end_stub[0])
                points=[start,start_stub,(x,start_stub[1]),(x,end_stub[1]),end_stub,end]
        elif _horizontal(start_side):
            if _outside(start_stub,start_side,end_stub[0]) and _outside(end_stub,end_side,start_stub[1]):
                points=[start,start_stub,(end_stub[0],start_stub[1]),end_stub,end]
            else:
                points=[start,start_stub,(start_stub[0],end_stub[1]),end_stub,end]
        else:
            if _outside(start_stub,start_side,end_stub[1]) and _outside(end_stub,end_side,start_stub[0]):
                points=[start,start_stub,(start_stub[0],end_stub[1]),end_stub,end]
            else:
                points=[start,start_stub,(end_stub[0],start_stub[1]),end_stub,end]
    elif start_side is None and end_side is None:
        points=[start,(end[0],start[1]),end]
    elif start_side is None:
        if _horizontal(end_side):points=[start,(start[0],end_stub[1]),end_stub,end]
        else:points=[start,(end_stub[0],start[1]),end_stub,end]
    else:
        if _horizontal(start_side):points=[start,start_stub,(end[0],start_stub[1]),end]
        else:points=[start,start_stub,(start_stub[0],end[1]),end]
    return _simplify(points)

def _curve_path(start,end,start_side,end_side,bends):
    start,end=_pt(start),_pt(end)
    path=QPainterPath(QPointF(*start))
    bends=validate_bends(bends)
    if bends:
        x=y=0.
        for bend in bends:
            if bend['pin']==0:x=bend['offset']
            else:y=bend['offset']
        middle=((start[0]+end[0])/2,(start[1]+end[1])/2)
        path.quadTo(QPointF(middle[0]+2*x,middle[1]+2*y),QPointF(*end))
        return path
    length=math.dist(start,end)
    def control(point,side,target):
        side=_base_side(side)
        if side is None or length<=0:return point
        nx,ny=_normal(side)
        reach=length*.4
        return point[0]+nx*reach,point[1]+ny*reach
    first=control(start,start_side,end);second=control(end,end_side,start)
    path.cubicTo(QPointF(*first),QPointF(*second),QPointF(*end))
    return path

def route(start,end,kind,side,end_side=None,bends=None):
    start,end=_pt(start),_pt(end)
    path=QPainterPath(QPointF(*start))
    if kind=='straight':
        path.lineTo(QPointF(*end));return path
    if kind=='curve':return _curve_path(start,end,side,end_side,bends)
    points=_bends_points(start,end,side,end_side,bends) if validate_bends(bends) else _default_points(start,end,side,end_side)
    for point in points[1:]:path.lineTo(QPointF(*point))
    return path

def route_points(start,end,kind,side,end_side=None,bends=None):
    start,end=_pt(start),_pt(end)
    bends=validate_bends(bends)
    if kind=='straight':return [start,end]
    if kind=='elbow':return _bends_points(start,end,side,end_side,bends) if bends else _default_points(start,end,side,end_side)
    path=_curve_path(start,end,side,end_side,bends)
    return [(path.pointAtPercent(i/CURVE_SEGMENTS).x(),path.pointAtPercent(i/CURVE_SEGMENTS).y()) for i in range(CURVE_SEGMENTS+1)]

def _rounded_path(points,radius=10.):
    points=[_pt(point) for point in points]
    path=QPainterPath(QPointF(*points[0]))
    if len(points)==2:
        path.lineTo(QPointF(*points[1]));return path
    for index in range(1,len(points)-1):
        previous,current,following=points[index-1],points[index],points[index+1]
        before_length=math.dist(previous,current);after_length=math.dist(following,current)
        if before_length<=EPSILON or after_length<=EPSILON:
            path.lineTo(QPointF(*current));continue
        corner=min(radius,before_length/2,after_length/2)
        before=(current[0]+(previous[0]-current[0])*corner/before_length,
                current[1]+(previous[1]-current[1])*corner/before_length)
        after=(current[0]+(following[0]-current[0])*corner/after_length,
               current[1]+(following[1]-current[1])*corner/after_length)
        path.lineTo(QPointF(*before));path.quadTo(QPointF(*current),QPointF(*after))
    path.lineTo(QPointF(*points[-1]))
    return path

def _arrow_cap(painter,tip,previous,color,width):
    angle=math.atan2(tip[1]-previous[1],tip[0]-previous[0]);head=max(9.,width*3.2)
    base=(tip[0]-head*math.cos(angle),tip[1]-head*math.sin(angle))
    spread=math.pi/6
    left=(base[0]-head*.42*math.sin(angle),base[1]+head*.42*math.cos(angle))
    right=(base[0]+head*.42*math.sin(angle),base[1]-head*.42*math.cos(angle))
    polygon=QPolygonF([QPointF(*tip),QPointF(*left),QPointF(*right)])
    painter.save();painter.setPen(Qt.PenStyle.NoPen);painter.setBrush(color)
    painter.drawPolygon(polygon);painter.restore()

def draw_vertices(painter,vertices,record):
    vertices=[_pt(point) for point in vertices]
    if len(vertices)<2:return QPainterPath()
    color=QColor(record.get('color') or '#202124');width=float(record.get('width',2.))
    pen=QPen(color,width,{'solid':Qt.PenStyle.SolidLine,'dash':Qt.PenStyle.DashLine,'dot':Qt.PenStyle.DotLine}[record.get('dash','solid')],Qt.PenCapStyle.RoundCap,Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen);painter.setBrush(Qt.BrushStyle.NoBrush)
    path=_rounded_path(vertices)
    painter.drawPath(path)
    if record.get('end_cap','arrow')=='arrow':_arrow_cap(painter,vertices[-1],vertices[-2],color,width)
    if record.get('start_cap','none')=='arrow':_arrow_cap(painter,vertices[0],vertices[1],color,width)
    return path

def draw(painter,start,end,record):
    vertices=route_points(start,end,record.get('path','straight'),record.get('direction'),record.get('target_side'),record.get('bends'))
    return draw_vertices(painter,vertices,record)

def page_items(c,page):
    key=c.edits.page_key(page) if hasattr(c.edits,'page_key') else page
    layer=c.image_layers._page(key);byid={i['id']:i for i in layer['images']}
    return [byid[ident] for ident in layer['stack'] if ident in byid and 'sticky' in byid[ident]]

def snapshot(c,page):
    """Concrete connector draw data captured on the GUI thread.

    Thumbnail, tile and PDF painters run on other threads or after the view has
    moved. Resolve note targets, edge positions and styles once, then paint the
    frozen values without touching the live note model.
    """
    from images import ne_sticky as notes
    specs=[]
    for item in page_items(c,page):
        records=notes.arrow_records(item['sticky']['arrow'])
        for index,raw in enumerate(records):
            if isinstance(raw,str):
                _,paths=notes.layout(records,item['width'],item['height'])
                vertices=[(item['x']+x,item['y']+y) for x,y in paths[index]]
                specs.append(('vertices',vertices,
                              {'color':item['sticky']['color'],'width':2.,'end_cap':'arrow'}))
                continue
            start,end=page_points(c,page,item,index)
            specs.append(('line',start,end,dict(options(item,index))))
    return tuple(specs)

def paint_snapshot(painter,specs):
    """Paint frozen connector specs in page coordinates."""
    for spec in specs:
        if spec[0]=='vertices':
            draw_vertices(painter,spec[1],spec[2])
        else:
            draw(painter,spec[1],spec[2],spec[3])

def selected(c):
    from images import ne_sticky as notes
    item=notes.selected(c);selection=getattr(c,'selected_connector',None)
    if not item or not selection or selection[0]!=item['id']:return None
    try:return item,selection[1],options(item,selection[1])
    except (IndexError,ValueError,TypeError):return None

def _point_segment_distance(point,a,b):
    dx,dy=b[0]-a[0],b[1]-a[1]
    length=dx*dx+dy*dy
    if length<=EPSILON:return math.dist(point,a)
    t=max(0.,min(1.,((point[0]-a[0])*dx+(point[1]-a[1])*dy)/length))
    return math.dist(point,(a[0]+t*dx,a[1]+t*dy))

def hit_detail(c,page,point):
    from images import ne_sticky as notes
    dw,_=c.draw_sizes[page];nw,_=c.editPageSize(page)
    scale=nw/dw
    for item in reversed(page_items(c,page)):
        x,y,w,h=body(item)
        inside=x<=point[0]<=x+w and y<=point[1]<=y+h
        records=notes.arrow_records(item['sticky']['arrow'])
        local=(point[0]-item['x'],point[1]-item['y'])
        for index in range(len(records)-1,-1,-1):
            r=options(item,index)
            start,end=page_points(c,page,item,index)
            points=route_points(start,end,r['path'],r['direction'],r.get('target_side'),r.get('bends'))
            points=[(px-item['x'],py-item['y']) for px,py in points]
            endpoint_limit=HIT_ENDPOINT_DISTANCE*scale
            start_distance=math.dist(local,points[0]);end_distance=math.dist(local,points[-1])
            if start_distance<=endpoint_limit or end_distance<=endpoint_limit:
                return item['id'],index,None,('start' if start_distance<=end_distance else 'end')
            if inside:continue
            nearest=None
            for segment,(a,b) in enumerate(zip(points,points[1:])):
                distance=_point_segment_distance(local,a,b)
                if distance<=HIT_SEGMENT_DISTANCE*scale and (nearest is None or distance<nearest[0]):nearest=(distance,segment)
            if nearest is not None:return item['id'],index,nearest[1],None
    return None

def hit(c,page,point):
    detail=hit_detail(c,page,point)
    return (detail[0],detail[1]) if detail else None

def edge_point(item,side,pos=.5):
    """Point on one side at `pos` along it; 0/1 are the corners, .5 the centre."""
    x,y,w,h=body(item);pos=max(0.,min(1.,pos))
    if side=='left':return x,y+h*pos
    if side=='right':return x+w,y+h*pos
    if side=='up':return x+w*pos,y
    return x+w*pos,y+h

def anchor(item,side):
    return edge_point(item,side,.5)

def uv_point(side,pos=.5):
    """Normalised point inside a note image, the form native NTB connectors store."""
    pos=max(0.,min(1.,pos))
    return {'up':(pos,0.),'down':(pos,1.),'left':(0.,pos),'right':(1.,pos)}[side]

def _nearest_outline(item,point):
    x,y,w,h=body(item);px,py=point
    candidates=[]
    for side in SIDES:
        if side=='left':cx,cy=x,max(y,min(y+h,py));pos=(cy-y)/h
        elif side=='right':cx,cy=x+w,max(y,min(y+h,py));pos=(cy-y)/h
        elif side=='up':cx,cy=max(x,min(x+w,px)),y;pos=(cx-x)/w
        else:cx,cy=max(x,min(x+w,px)),y+h;pos=(cx-x)/w
        candidates.append((math.hypot(px-cx,py-cy),side,max(0.,min(1.,pos)),(cx,cy)))
    return min(candidates,key=lambda value:value[0])

def snap_target(c,page,source_id,point):
    """Official note attachment: centres/corners 20px, sliding edge 16px, then side centre."""
    dw,_=c.draw_sizes[page];nw,_=c.editPageSize(page)
    scale=nw/dw;query=24*scale
    source=next((value for value in page_items(c,page) if value['id']==source_id),None)
    best=None
    for order,item in enumerate(reversed(page_items(c,page))):
        if item['id']==source_id:continue
        x,y,w,h=body(item);px,py=point
        if px<x-query or px>x+w+query or py<y-query or py>y+h+query:continue
        side_node=None
        for side in SIDES:
            hx,hy=edge_point(item,side,.5);distance=math.hypot(px-hx,py-hy)
            if distance<=SNAP_ANCHOR_DISTANCE*scale and (side_node is None or distance<side_node[0]):
                side_node=(distance,side,.5,(hx,hy))
        corner_node=None
        for fx,fy,side,pos in ((0.,0.,'up',0.),(1.,0.,'up',1.),(0.,1.,'down',0.),(1.,1.,'down',1.)):
            cx,cy=x+w*fx,y+h*fy;distance=math.hypot(px-cx,py-cy)
            if distance<=SNAP_ANCHOR_DISTANCE*scale and (corner_node is None or distance<corner_node[0]):
                corner_node=(distance,side,pos,(cx,cy))
        outline_distance,outline_side,outline_pos,outline_point=_nearest_outline(item,point)
        node=None
        if corner_node is not None and (side_node is None or corner_node[0]<side_node[0]):node=corner_node
        elif side_node is not None:node=side_node
        elif outline_distance<=SNAP_EDGE_DISTANCE*scale:
            node=(outline_distance,outline_side,outline_pos,outline_point)
        elif x<=px<=x+w and y<=py<=y+h:
            if source is not None:
                sx,sy,sw,sh=body(source)
                dx=(sx+sw/2)-(x+w/2);dy=(sy+sh/2)-(y+h/2)
                side=('right' if dx>=0 else 'left') if abs(dx)>=abs(dy) else ('down' if dy>=0 else 'up')
            else:side=outline_side
            node=(outline_distance,side,.5,edge_point(item,side,.5))
        else:
            node=(outline_distance,outline_side,.5,edge_point(item,outline_side,.5))
        candidate=(node[0],order,item['id'],node[1],node[3],node[2])
        if best is None or candidate[:2]<best[:2]:best=candidate
    return best[2:] if best is not None else None

def snap_item(c,page,item_id,point):
    """Attach an endpoint to one known note, allowing corner and edge sliding."""
    dw,_=c.draw_sizes[page];nw,_=c.editPageSize(page)
    scale=nw/dw
    item=next((value for value in page_items(c,page) if value['id']==item_id),None)
    if item is None:return None
    x,y,w,h=body(item);px,py=point
    side_node=None
    for side in SIDES:
        hx,hy=edge_point(item,side,.5);distance=math.hypot(px-hx,py-hy)
        if distance<=SNAP_ANCHOR_DISTANCE*scale and (side_node is None or distance<side_node[0]):
            side_node=(distance,side,.5,(hx,hy))
    corner_node=None
    for fx,fy,side,pos in ((0.,0.,'up',0.),(1.,0.,'up',1.),(0.,1.,'down',0.),(1.,1.,'down',1.)):
        cx,cy=x+w*fx,y+h*fy;distance=math.hypot(px-cx,py-cy)
        if distance<=SNAP_ANCHOR_DISTANCE*scale and (corner_node is None or distance<corner_node[0]):
            corner_node=(distance,side,pos,(cx,cy))
    outline_distance,outline_side,outline_pos,outline_point=_nearest_outline(item,point)
    if corner_node is not None and (side_node is None or corner_node[0]<side_node[0]):node=corner_node
    elif side_node is not None:node=side_node
    elif outline_distance<=SNAP_EDGE_DISTANCE*scale:node=(outline_distance,outline_side,outline_pos,outline_point)
    elif x<=px<=x+w and y<=py<=y+h:node=(outline_distance,outline_side,.5,edge_point(item,outline_side,.5))
    else:node=(outline_distance,outline_side,.5,edge_point(item,outline_side,.5))
    return item['id'],node[1],node[3],node[2]

def _apply_style(c,page,item,style,record=True,emit=True):
    from images import ne_sticky as notes
    if style==item['sticky']:return False
    notes.validate(style)
    before=c.imageState() if record else None
    item['sticky']=style
    refresh(c)
    if record:c.edits.record_external(before,c.imageState(),c.restoreImageState)
    if emit:c.editsChanged.emit()
    c.update()
    return True

def change(c,**changes):
    from images import ne_sticky as notes
    current=selected(c)
    if not current:return False
    item,index,r=current
    if item['locked']:return False
    r.update(changes);validate_extra(r)
    records=notes.arrow_records(item['sticky']['arrow']);records[index]=r
    return _apply_style(c,c.selected_image[0],item,dict(item['sticky'],arrow=records))

def preview_arrow(c,page,identifier,index,record):
    from images import ne_sticky as notes
    item=next((value for value in page_items(c,page) if value['id']==identifier),None)
    if item is None or item['locked']:return False
    validate_extra(record)
    records=notes.arrow_records(item['sticky']['arrow'])
    if not 0<=index<len(records):return False
    records[index]=record
    return _apply_style(c,page,item,dict(item['sticky'],arrow=records),record=False,emit=False)

def set_arrow(c,page,identifier,records,record=True,emit=True):
    from images import ne_sticky as notes
    item=next((value for value in page_items(c,page) if value['id']==identifier),None)
    if item is None or item['locked']:return False
    return _apply_style(c,page,item,dict(item['sticky'],arrow=records),record=record,emit=emit)

def remove_for_entity(c,page,entity_id):
    from images import ne_sticky as notes
    changed=False
    for item in list(page_items(c,page)):
        if item['id']==entity_id:continue
        records=notes.arrow_records(item['sticky']['arrow'])
        kept=[r for r in records if not (isinstance(r,dict) and r.get('target_id')==entity_id)]
        if kept!=records:changed=set_arrow(c,page,item['id'],kept,record=False,emit=False) or changed
    return changed

def set_target(c,target_id,side='left'):
    from images import ne_sticky as notes
    current=selected(c)
    if not current or current[0]['locked']:return False
    item,index,r=current
    pos=r.get('target_pos',.5);r.pop('target_id',None);r.pop('target_side',None);r.pop('target_pos',None)
    if target_id:
        target=next((i for i in page_items(c,c.selected_image[0]) if i['id']==target_id and i is not item),None)
        if target is None:return False
        ex,ey=edge_point(target,side,pos);x,y,w,h=body(item)
        r.update(target_id=target_id,target_side=side,target_pos=pos,x=(ex-x)/w,y=(ey-y)/h)
    records=notes.arrow_records(item['sticky']['arrow']);records[index]=r
    return _apply_style(c,c.selected_image[0],item,dict(item['sticky'],arrow=records))

def refresh(c):
    """Keep stored attached endpoints current without touching the note image."""
    from images import ne_sticky as notes
    for page in range(c.page_count):
        items=page_items(c,page);byid={i['id']:i for i in items}
        for item in items:
            records=notes.arrow_records(item['sticky']['arrow']);updated=copy.deepcopy(records)
            changed=False;x,y,bw,bh=body(item)
            for r in updated:
                if not isinstance(r,dict) or 'target_id' not in r:continue
                target=byid.get(r['target_id'])
                if target is None or target is item:
                    r.pop('target_id',None);r.pop('target_side',None);r.pop('target_pos',None)
                    changed=True;continue
                ex,ey=edge_point(target,r['target_side'],r.get('target_pos',.5))
                nx,ny=(ex-x)/bw,(ey-y)/bh
                if abs(r['x']-nx)>1e-6 or abs(r['y']-ny)>1e-6:
                    r['x'],r['y']=nx,ny;changed=True
            if changed:item['sticky']=dict(item['sticky'],arrow=updated)

def bends_after_dragging(segment_index,points,drag_point):
    """Official segment drag: bend offsets stay relative to the endpoint midpoint."""
    points=[_pt(point) for point in points]
    if len(points)<2 or not 0<=segment_index<len(points)-1:return []
    segments=list(zip(points,points[1:]))
    middle=((points[0][0]+points[-1][0])/2,(points[0][1]+points[-1][1])/2)
    def to_bend(segment,anchor=None):
        first,second=segment;anchor=anchor if anchor is not None else first
        if abs(first[1]-second[1])<=EPSILON:return {'pin':1,'offset':anchor[1]-middle[1]}
        return {'pin':0,'offset':anchor[0]-middle[0]}
    bends=[to_bend(segment) for segment in segments[1:-1]]
    if segment_index==0:bends.insert(0,to_bend(segments[0],drag_point))
    elif segment_index==len(segments)-1:bends.append(to_bend(segments[-1],drag_point))
    else:bends[segment_index-1]=to_bend(segments[segment_index],drag_point)
    return bends

def curve_handle_bends(point,start,end):
    """Official curved-handle drag: one PinX and one PinY bend around the midpoint."""
    point,start,end=_pt(point),_pt(start),_pt(end)
    middle=((start[0]+end[0])/2,(start[1]+end[1])/2)
    return [{'pin':0,'offset':point[0]-middle[0]},
            {'pin':1,'offset':point[1]-middle[1]}]

def move_body(c,page,identifier,x,y):
    """Connectors no longer enlarge the note, so use the normal image move path."""
    return False
