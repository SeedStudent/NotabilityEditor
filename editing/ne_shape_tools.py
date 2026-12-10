"""Drag-defined geometry stored as precise, editable native ink paths."""
import math
import uuid

from PyQt6.QtCore import Qt, QEvent
from PyQt6.QtGui import QGuiApplication


SHAPES = (
    ('line', '直线'),
    ('dashed_line', '虚线'),
    ('wavy_line', '波浪线'),
    ('arc', '弧线'),
    ('arrow', '箭头'),
    ('double_arrow', '双向箭头'),
    ('curved_arrow', '曲线箭头'),
    ('four_way_arrow', '四向箭头'),
    ('rectangle', '矩形'),
    ('rounded_rectangle', '圆角矩形'),
    ('ellipse', '椭圆'),
    ('triangle', '三角形'),
    ('right_triangle', '直角三角形'),
    ('trapezoid', '梯形'),
    ('parallelogram', '平行四边形'),
    ('diamond', '菱形'),
    ('pentagon', '正五边形'),
    ('hexagon', '正六边形'),
    ('octagon', '正八边形'),
    ('star', '五角星'),
    ('axes', '坐标轴（带刻度）'),
    ('axes_simple', '坐标轴（简洁）'),
    ('parabola', '抛物线'),
    ('hyperbola', '双曲线'),
    ('cube', '长方体'),
    ('sphere', '球体'),
    ('cylinder', '圆柱'),
    ('cone', '圆锥'),
    ('pyramid', '四棱锥'),
    ('triangular_prism', '三棱柱'),
)

_ENDPOINT_SHAPES = frozenset((
    'line', 'arrow', 'dashed_line', 'double_arrow',
    'wavy_line', 'arc', 'curved_arrow',
))


def _closed(points):
    return tuple(points) + (tuple(points[0]),) if points else ()


def _ellipse(cx, cy, rx, ry, segments=96):
    return tuple((cx+rx*math.cos(i*math.tau/segments),
                  cy+ry*math.sin(i*math.tau/segments))
                 for i in range(segments))


def _ellipse_arc(cx, cy, rx, ry, start, end, segments=64):
    return tuple(
        (cx+rx*math.cos(start+(end-start)*i/segments),
         cy+ry*math.sin(start+(end-start)*i/segments))
        for i in range(segments+1)
    )


def _polygon(cx, cy, rx, ry, sides, start_angle=-math.pi/2):
    return _closed(tuple(
        (cx+rx*math.cos(start_angle+i*math.tau/sides),
         cy+ry*math.sin(start_angle+i*math.tau/sides))
        for i in range(sides)
    ))


def _rounded_rectangle(left, top, right, bottom, segments=12):
    radius = min(right-left, bottom-top)*.18
    centers = (
        (right-radius, top+radius, -math.pi/2, 0),
        (right-radius, bottom-radius, 0, math.pi/2),
        (left+radius, bottom-radius, math.pi/2, math.pi),
        (left+radius, top+radius, math.pi, 3*math.pi/2),
    )
    points = []
    for cx, cy, start, end in centers:
        points.extend(
            (cx+radius*math.cos(start+(end-start)*i/segments),
             cy+radius*math.sin(start+(end-start)*i/segments))
            for i in range(segments+1)
        )
    return _closed(points)


def _quadratic(start, control, end, segments=56):
    return tuple(
        ((1-t)**2*start[0]+2*(1-t)*t*control[0]+t*t*end[0],
         (1-t)**2*start[1]+2*(1-t)*t*control[1]+t*t*end[1])
        for t in (i/segments for i in range(segments+1))
    )


def _dotted_path(points,width):
    """Sample a polyline by arc length into round-cap native dot segments."""
    points = tuple(points)
    if len(points) < 2:
        return ()
    lengths = [
        math.hypot(b[0]-a[0], b[1]-a[1])
        for a, b in zip(points, points[1:])
    ]
    total = sum(lengths)
    if total < 1e-9:
        return ()
    cumulative = [0.]
    for length in lengths:
        cumulative.append(cumulative[-1]+length)
    intervals=max(1,min(2000,math.ceil(total/max(3.,width*2.5)-1e-10)))
    dot_length=min(.01,width*.005,total*.001)
    result=[]
    segment = 0
    for index in range(intervals+1):
        distance=total*index/intervals
        left=max(0.,min(total-dot_length,distance-dot_length/2))
        dot=[]
        for target in (left,left+dot_length):
            while segment<len(lengths)-1 and cumulative[segment+1]<target:
                segment+=1
            length=lengths[segment]
            fraction=0. if length<1e-12 else (target-cumulative[segment])/length
            fraction=max(0.,min(1.,fraction))
            a,b=points[segment],points[segment+1]
            dot.append((a[0]+(b[0]-a[0])*fraction,a[1]+(b[1]-a[1])*fraction))
        if index==0:dot[0]=points[0]
        if index==intervals:dot[-1]=points[-1]
        result.append(tuple(dot))
    return tuple(result)


def _arrow_path(end, wing, angle, bounds=None):
    points = []
    for side in (-1, 1):
        point = (end[0]-wing*math.cos(angle+side*.45),
                 end[1]-wing*math.sin(angle+side*.45))
        if bounds:
            point = (max(0., min(bounds[0], point[0])),
                     max(0., min(bounds[1], point[1])))
        points.append(point)
    return (points[0], end, points[1])


def shape_points(kind, start, end, width=2., constrained=False, bounds=None):
    paths = shape_paths(kind, start, end, width, constrained, bounds)
    return paths[0] if paths else ()


def shape_paths(kind, start, end, width=2., constrained=False, bounds=None):
    """Return disjoint editable stroke paths for one shape gesture."""
    if kind not in dict(SHAPES):
        raise ValueError('未知图形')
    if not all(math.isfinite(v) for v in (*start, *end, width)) or width <= 0:
        raise ValueError('图形坐标或线宽无效')
    ax, ay = start
    dx, dy = end[0]-ax, end[1]-ay
    if constrained:
        if kind in _ENDPOINT_SHAPES:
            angle = round(math.atan2(dy, dx)/(math.pi/4))*(math.pi/4)
            length = math.hypot(dx, dy)
            dx, dy = length*math.cos(angle), length*math.sin(angle)
            if bounds:
                fraction = 1.
                for origin, delta, limit in ((ax, dx, bounds[0]),
                                             (ay, dy, bounds[1])):
                    if delta > 1e-10:
                        fraction = min(fraction, (limit-origin)/delta)
                    elif delta < -1e-10:
                        fraction = min(fraction, -origin/delta)
                dx, dy = dx*max(0., fraction), dy*max(0., fraction)
        else:
            side = max(abs(dx), abs(dy))
            if bounds:
                side = min(side, bounds[0]-ax if dx >= 0 else ax,
                           bounds[1]-ay if dy >= 0 else ay)
            dx, dy = math.copysign(side, dx), math.copysign(side, dy)
    end = (ax+dx, ay+dy)
    if kind in _ENDPOINT_SHAPES:
        length = math.hypot(dx, dy)
        if length < .01:
            return ()
        if kind == 'line':
            return ((start, end),)
        if kind == 'dashed_line':
            return _dotted_path((start,end),width)
        angle = math.atan2(dy, dx)
        wing = min(length*.4, max(5., width*5))
        if kind == 'double_arrow':
            wing = min(length*.24, max(5., width*5))
            return (
                _arrow_path(start, wing, angle+math.pi, bounds),
                (start, end),
                _arrow_path(end, wing, angle, bounds),
            )
        if kind == 'wavy_line':
            amplitude = min(length*.04, max(3., width*2))
            points = []
            for i in range(97):
                t = i/96
                wave = amplitude*math.sin(t*math.tau*3)
                x, y = ax+dx*t+dy/length*wave, ay+dy*t-dx/length*wave
                if bounds:
                    x, y = max(0., min(bounds[0], x)), max(0., min(bounds[1], y))
                points.append((x, y))
            points[0], points[-1] = start, end
            return (tuple(points),)
        if kind in ('arc', 'curved_arrow'):
            control = ((ax+end[0])/2+dy*.5, (ay+end[1])/2-dx*.5)
            if bounds:
                control = (max(0., min(bounds[0], control[0])),
                           max(0., min(bounds[1], control[1])))
            curve = _quadratic(start, control, end)
            if kind == 'arc':
                return (curve,)
            tangent = math.atan2(end[1]-control[1], end[0]-control[0])
            return (curve, _arrow_path(end, min(length*.24, wing), tangent, bounds))
        wings = [(end[0]-wing*math.cos(angle+s*.45),
                  end[1]-wing*math.sin(angle+s*.45)) for s in (-1, 1)]
        if bounds:
            wings = [(max(0., min(bounds[0], x)),
                      max(0., min(bounds[1], y))) for x, y in wings]
        return ((start, end, wings[0], end, wings[1]),)
    left, right = sorted((ax, end[0]))
    top, bottom = sorted((ay, end[1]))
    if min(right-left, bottom-top) < .01:
        return ()
    cx, cy = (left+right)/2, (top+bottom)/2
    if kind == 'rectangle':
        points = ((left, top), (right, top), (right, bottom), (left, bottom))
    elif kind == 'rounded_rectangle':
        return (_rounded_rectangle(left, top, right, bottom),)
    elif kind == 'triangle':
        points = ((cx, top), (right, bottom), (left, bottom))
    elif kind == 'right_triangle':
        points = ((left, top), (left, bottom), (right, bottom))
    elif kind == 'trapezoid':
        inset = (right-left)*.18
        points = ((left+inset, top), (right-inset, top),
                  (right, bottom), (left, bottom))
    elif kind == 'parallelogram':
        inset = (right-left)*.20
        points = ((left+inset, top), (right, top),
                  (right-inset, bottom), (left, bottom))
    elif kind == 'diamond':
        points = ((cx, top), (right, cy), (cx, bottom), (left, cy))
    elif kind == 'ellipse':
        points = _ellipse(cx, cy, (right-left)/2, (bottom-top)/2, 128)
    elif kind == 'four_way_arrow':
        span_x, span_y = (right-left)*.47, (bottom-top)*.47
        wing = min(span_x, span_y)*.30
        tips = (
            ((cx-span_x, cy), math.pi),
            ((cx+span_x, cy), 0.),
            ((cx, cy-span_y), -math.pi/2),
            ((cx, cy+span_y), math.pi/2),
        )
        return (
            ((cx-span_x, cy), (cx+span_x, cy)),
            ((cx, cy-span_y), (cx, cy+span_y)),
            *(_arrow_path(tip, wing, angle, bounds) for tip, angle in tips),
        )
    elif kind == 'pentagon':
        return (_polygon(cx, cy, (right-left)/2, (bottom-top)/2, 5),)
    elif kind == 'hexagon':
        return (_polygon(cx, cy, (right-left)/2, (bottom-top)/2, 6, 0.),)
    elif kind == 'octagon':
        return (_polygon(cx, cy, (right-left)/2, (bottom-top)/2,
                         8, math.pi/8),)
    elif kind == 'star':
        rx, ry = (right-left)/2, (bottom-top)/2
        points = []
        for i in range(10):
            scale = 1. if i % 2 == 0 else .40
            angle = -math.pi/2+i*math.pi/5
            points.append((cx+rx*scale*math.cos(angle),
                           cy+ry*scale*math.sin(angle)))
        points = _closed(points)
    elif kind == 'axes':
        return _axes_paths(left, top, right, bottom, width, bounds)
    elif kind == 'axes_simple':
        return _simple_axes_paths(left, top, right, bottom, width, bounds)
    elif kind == 'parabola':
        return (tuple(
            (cx+(right-left)*.5*t, bottom-(bottom-top)*t*t)
            for t in (i/64-1. for i in range(129))
        ),)
    elif kind == 'hyperbola':
        return tuple(tuple(
            (cx+side*(right-left)*.5*math.sqrt(.32**2+(1.-.32**2)*t*t),
             cy+(bottom-top)*.5*t)
            for t in (i/64-1. for i in range(129))
        ) for side in (-1., 1.))
    elif kind == 'cube':
        return _cuboid_paths(left, top, right, bottom, width)
    elif kind == 'sphere':
        radius_x, radius_y = (right-left)/2, (bottom-top)/2
        hidden = _ellipse_arc(
            cx, cy, radius_x, radius_y*.22,
            math.pi, math.tau, 64
        )
        return (
            _closed(_ellipse(cx, cy, radius_x, radius_y, 160)),
            *_dotted_path(hidden, width),
        )
    elif kind == 'cylinder':
        rx = (right-left)/2
        ry = min(rx*.32, (bottom-top)*.16)
        top_cy, bottom_cy = top+ry, bottom-ry
        bottom_arc = _ellipse_arc(cx, bottom_cy, rx, ry, math.pi, 0.)
        hidden_arc = _ellipse_arc(cx, bottom_cy, rx, ry, math.pi, math.tau)
        return (
            _closed(_ellipse(cx, top_cy, rx, ry, 80)),
            ((cx-rx, top_cy), (cx-rx, bottom_cy)),
            ((cx+rx, top_cy), (cx+rx, bottom_cy)),
            bottom_arc,
            *_dotted_path(hidden_arc, width),
        )
    elif kind == 'cone':
        rx = (right-left)/2
        ry = min(rx*.32, (bottom-top)*.16)
        base_cy, apex = bottom-ry, (cx, top)
        # The silhouette meets the base at tangency, above its widest points.
        tangent = math.asin(ry/(base_cy-top))
        front_arc = _ellipse_arc(cx, base_cy, rx, ry, math.pi+tangent, -tangent)
        hidden_arc = _ellipse_arc(cx, base_cy, rx, ry,
                                  math.pi+tangent, math.tau-tangent)
        return (
            (apex, front_arc[0]),
            (apex, front_arc[-1]),
            front_arc,
            *_dotted_path(hidden_arc, width),
        )
    elif kind == 'pyramid':
        apex = (cx, top)
        left_base = (left, top+(bottom-top)*.72)
        front = (left+(right-left)*.34, bottom)
        right_base = (right, top+(bottom-top)*.72)
        back = (left+(right-left)*.66, top+(bottom-top)*.44)
        return (
            (apex, left_base),
            (apex, front),
            (apex, right_base),
            (left_base, front),
            (front, right_base),
            *_dotted_path((apex, back), width),
            *_dotted_path((left_base, back), width),
            *_dotted_path((back, right_base), width),
        )
    elif kind == 'triangular_prism':
        front = (
            (left, bottom),
            (left+(right-left)*.35, top+(bottom-top)*.30),
            (left+(right-left)*.70, bottom),
        )
        offset = ((right-left)*.30, -(bottom-top)*.30)
        back = tuple((x+offset[0], y+offset[1]) for x, y in front)
        return (
            _closed(front),
            (front[1], back[1]),
            (front[2], back[2]),
            (back[1], back[2]),
            *_dotted_path((front[0], back[0]), width),
            *_dotted_path((back[0], back[1]), width),
            *_dotted_path((back[0], back[2]), width),
        )
    else:
        raise ValueError('图形生成器未实现')
    return (_closed(points),)


def _axes_paths(left, top, right, bottom, width, bounds):
    width_px, height_px = right-left, bottom-top
    origin = (left+width_px*.14, bottom-height_px*.14)
    x_end = (right-width_px*.03, origin[1])
    y_end = (origin[0], top+height_px*.03)
    short = min(width_px, height_px)
    wing = min(max(5., width*4.5), short*.06)
    tick = short*.028
    paths = [
        (origin, x_end),
        (origin, y_end),
        _arrow_path(x_end, wing, 0., bounds),
        _arrow_path(y_end, wing, -math.pi/2, bounds),
    ]
    for fraction in (1/3, 2/3):
        x = origin[0]+(x_end[0]-origin[0])*fraction
        paths.append(((x, origin[1]-tick), (x, origin[1]+tick)))
        y = origin[1]-(origin[1]-y_end[1])*fraction
        paths.append(((origin[0]-tick, y), (origin[0]+tick, y)))
    label = short*.045
    x_label = (x_end[0]-label*2.1, origin[1]+label*1.15)
    paths.extend((
        ((x_label[0], x_label[1]), (x_label[0]+label, x_label[1]+label)),
        ((x_label[0], x_label[1]+label), (x_label[0]+label, x_label[1])),
    ))
    y_label = (origin[0]-label*2.25, y_end[1]+label*.35)
    y_joint = (y_label[0]+label*.55, y_label[1]+label*.68)
    paths.extend((
        ((y_label[0], y_label[1]), y_joint, (y_label[0]+label, y_label[1])),
        (y_joint, (y_joint[0], y_label[1]+label*1.35)),
    ))
    return tuple(paths)


def _simple_axes_paths(left, top, right, bottom, width, bounds):
    width_px, height_px = right-left, bottom-top
    origin = (left+width_px*.08, bottom-height_px*.08)
    x_end = (right-width_px*.03, origin[1])
    y_end = (origin[0], top+height_px*.03)
    short = min(width_px, height_px)
    wing = min(max(5., width*4.5), short*.08)
    return (
        (origin, x_end),
        _arrow_path(x_end, wing, 0., bounds),
        (origin, y_end),
        _arrow_path(y_end, wing, -math.pi/2, bounds),
    )


def _cuboid_paths(left, top, right, bottom, width):
    """Oblique cuboid with a fixed depth direction and a complete silhouette."""
    width_px, height_px = right-left, bottom-top
    depth = min(width_px, height_px)*.26
    offset = (depth, -depth*.65)
    front_left = left
    front_top = top-offset[1]
    front_width = width_px-offset[0]
    front_height = height_px+offset[1]
    front_right = front_left+front_width
    front_bottom = front_top+front_height
    front = (
        (front_left, front_top),
        (front_right, front_top),
        (front_right, front_bottom),
        (front_left, front_bottom),
    )
    back_top_left = (front[0][0]+offset[0], front[0][1]+offset[1])
    back_top_right = (front[1][0]+offset[0], front[1][1]+offset[1])
    back_bottom_right = (front[2][0]+offset[0], front[2][1]+offset[1])
    back_bottom_left = (front[3][0]+offset[0], front[3][1]+offset[1])
    return (
        _closed(front),
        (back_top_left, back_top_right),
        (back_top_right, back_bottom_right),
        (front[0], back_top_left),
        (front[1], back_top_right),
        (front[2], back_bottom_right),
        *_dotted_path((back_top_left, back_bottom_left), width),
        *_dotted_path((back_bottom_left, back_bottom_right), width),
        *_dotted_path((front[3], back_bottom_left), width),
    )


def paint_shape_preview(canvas, painter, page, target):
    if not getattr(canvas, 'show_ink', True):
        return False
    core = getattr(canvas.edits, 'core', canvas.edits)
    operation = core.pending
    paths = operation.get('_shape_paths') if operation else None
    if not paths or operation.get('page') != page or operation.get('kind') != 'draw':
        return False
    from editing.ne_edits import Stroke, paint_strokes
    strokes = [
        Stroke(tuple(path), operation['color'], operation['width'],
               operation.get('opacity', 1.0), geometry_is_linear=True)
        for path in paths if path
    ]
    if not strokes:
        return False
    page_width, page_height = canvas.editPageSize(page)
    painter.save()
    try:
        if not getattr(canvas, 'is_whiteboard', False):
            painter.setClipRect(target, Qt.ClipOperation.IntersectClip)
        painter.translate(target.x(), target.y())
        painter.scale(target.width()/page_width, target.height()/page_height)
        paint_strokes(painter, strokes, smooth=False)
    finally:
        painter.restore()
    return True


class ShapeDrawingMixin:
    def event(self, event):
        if (event.type() in (QEvent.Type.UngrabMouse, QEvent.Type.WindowDeactivate,
                             QEvent.Type.Hide, QEvent.Type.EnabledChange)
                and hasattr(self, 'edits') and self._shapeOperation() is not None
                and (event.type() != QEvent.Type.EnabledChange or not self.isEnabled())):
            self.edits.cancel()
            self.update()
        return super().event(event)

    def _shapeOperation(self):
        core = getattr(self.edits, 'core', self.edits)
        pending = core.pending
        return pending if pending is not None and '_shape_anchor' in pending else None

    def _beginShapeGesture(self, page, point, modifiers):
        self.edits.begin(page, point, 'draw', self.shape_width, self.shape_color, 'partial')
        core = getattr(self.edits, 'core', self.edits)
        core.pending.update(_shape_anchor=point, _shape_end=point,
                            _shape_kind=self.shape_kind, geometry_is_linear=True,
                            _shape_paths=((point,),))
        self._reshapeGesture(bool(modifiers & Qt.KeyboardModifier.ShiftModifier))

    def _reshapeGesture(self, constrained):
        op = self._shapeOperation()
        if op is None:
            return
        page = self.edits.pending['page']
        paths = shape_paths(op['_shape_kind'], op['_shape_anchor'], op['_shape_end'],
                            op['width'], constrained,
                            None if getattr(self, 'is_whiteboard', False)
                            else self.editPageSize(page))
        op['_shape_paths'] = paths
        op['points'] = list(paths[0]) if paths else []
        self.update()

    def _extendShapeGesture(self, position, modifiers=None):
        op = self._shapeOperation()
        if op is None:
            return False
        page = self.edits.pending['page']
        dw, dh = self.draw_sizes[page]
        nw, nh = self.editPageSize(page)
        point = ((position.x()-self.pageLeft(page))*nw/dw,
                 (position.y()-self.pageTop(page))*nh/dh)
        op['_shape_end'] = (max(0., min(nw, point[0])),
                            max(0., min(nh, point[1])))
        if getattr(self, 'is_whiteboard', False):
            op['_shape_end'] = point
        if modifiers is None:
            modifiers = QGuiApplication.keyboardModifiers()
        self._reshapeGesture(bool(modifiers & Qt.KeyboardModifier.ShiftModifier))
        return True

    def _finishShapeGesture(self):
        op = self._shapeOperation()
        if op is None:
            return False
        paths = op.get('_shape_paths') or ((tuple(op['points']),) if op['points'] else ())
        page, color, shape_width = op['page'], op['color'], op['width']
        opacity = op.get('opacity', 1.)
        if not paths or not any(paths):
            self.edits.cancel()
            return False
        if len(paths) == 1:
            op.pop('_shape_paths', None)
            for key in ('_shape_anchor', '_shape_end', '_shape_kind'):
                op.pop(key, None)
            return False
        self.edits.cancel()
        self.edits.begin_compound()
        group = uuid.uuid4().hex
        for path in paths:
            if len(path) < 1:
                continue
            self.edits.begin(page, path[0], 'draw', shape_width, color, 'partial', opacity)
            core = getattr(self.edits, 'core', self.edits)
            core.pending['points'] = list(path)
            core.pending['geometry_is_linear'] = True
            core.pending['shape_group'] = group
            self.edits.finish()
        return self.edits.finish_compound()

    def focusOutEvent(self, event):
        if hasattr(self, 'edits') and self._shapeOperation() is not None:
            self.edits.cancel()
            self.update()
        super().focusOutEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key.Key_Shift and self._shapeOperation() is not None:
            self._reshapeGesture(False)
            event.accept()
        else:
            super().keyReleaseEvent(event)
