"""Drag a connector from a note edge; commit exactly once on release."""
import math
from PyQt6.QtCore import Qt,QPoint,QPointF,QEvent
from PyQt6.QtGui import QPainter,QPen,QColor,QPolygonF
from PyQt6.QtWidgets import QWidget,QToolButton,QApplication,QMessageBox
from images import ne_sticky as notes


class ConnectorPreview(QWidget):
    def __init__(self,parent):
        super().__init__(parent);self.points=None
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.hide()

    def paintEvent(self,event):
        if not self.points:return
        start,end,color,snapped,edge,handles,active,vertices=self.points
        painter=QPainter(self);painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if edge:
            highlight=QColor('#8ab4f8');highlight.setAlpha(150)
            painter.setPen(QPen(highlight,6,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap))
            painter.drawLine(edge[0],edge[1])
        painter.setPen(QPen(QColor(color),2,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap))
        painter.drawPolyline(QPolygonF(vertices))
        angle=math.atan2(vertices[-1].y()-vertices[-2].y(),vertices[-1].x()-vertices[-2].x())
        for offset in (-math.pi/5,math.pi/5):
            painter.drawLine(vertices[-1],QPointF(vertices[-1].x()-10*math.cos(angle+offset),vertices[-1].y()-10*math.sin(angle+offset)))
        for index,handle in enumerate(handles or ()):
            if index==active:
                painter.setBrush(QColor('#4f8ef7'));painter.setPen(QPen(QColor('white'),2))
                painter.drawEllipse(handle,8,8)
            else:
                painter.setBrush(QColor('white'));painter.setPen(QPen(QColor('#5b7fc7'),1.5))
                painter.drawEllipse(handle,6,6)
        if snapped and active is None:
            painter.setBrush(QColor('#4f8ef7'));painter.setPen(QPen(QColor('white'),2))
            painter.drawEllipse(end,7,7)
        painter.end()


class ConnectorHandle(QToolButton):
    def __init__(self,actions,direction):
        super().__init__(actions);self.actions=actions;self.direction=direction;self.drag=None
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setToolTip('按住并拖到目标位置添加箭头；轻点不添加，Esc 取消')

    def cancel(self):
        self.drag=None;self.setDown(False)
        self.actions.connector_preview.hide()
        if QWidget.mouseGrabber() is self:self.releaseMouse()

    def valid_canvas(self):
        c=self.actions.canvas
        if self.drag is None or c is None:return None
        if c is not self.actions.owner.canvas or c.selected_image!=self.drag['selection'] or c.edit_tool!='sticky':return None
        item=notes.selected(c)
        return c if item and not item['locked'] else None

    def mousePressEvent(self,event):
        if event.button()!=Qt.MouseButton.LeftButton:return
        c=self.actions.canvas;item=notes.selected(c) if c else None
        if not item or item['locked'] or len(notes.directions(item['sticky']['arrow']))>=notes.MAX_ARROWS:return
        self.drag=dict(selection=c.selected_image,origin=event.globalPosition().toPoint())
        self.setFocus();self.setDown(True);self.grabMouse();event.accept()

    def point(self,c,global_point):
        page=self.drag['selection'][0]
        ex,ey=c.imagePagePoint(page,QPointF(c.mapFromGlobal(global_point)))
        pw,ph=c.editPageSize(page)
        return max(1.,min(pw-1.,ex)),max(1.,min(ph-1.,ey))

    def mouseMoveEvent(self,event):
        c=self.valid_canvas()
        if c is None:self.cancel();return
        position=event.globalPosition().toPoint()
        if (position-self.drag['origin']).manhattanLength()<QApplication.startDragDistance():return
        page=self.drag['selection'][0];item=notes.selected(c)
        (bx,by,bw,bh),_=notes.layout(item['sticky']['arrow'],item['width'],item['height'])
        ax,ay={'left':(0.,.5),'right':(1.,.5),'up':(.5,0.),'down':(.5,1.)}[self.direction]
        from images.ne_connector_model import snap_target,page_items,body as note_body,route_points,load_defaults
        start=(item['x']+bx+bw*ax,item['y']+by+bh*ay);end=self.point(c,position)
        snap=snap_target(c,page,item['id'],end);edge=None;handles=[];active=None
        if snap:
            end=snap[2]
            target=next((i for i in page_items(c,page) if i['id']==snap[0]),None)
            if target is not None:
                tx,ty,tw,th=note_body(target)
                pairs={'left':((tx,ty),(tx,ty+th)),'right':((tx+tw,ty),(tx+tw,ty+th)),
                       'up':((tx,ty),(tx+tw,ty)),'down':((tx,ty+th),(tx+tw,ty+th))}
                edge=pairs[snap[1]]
                centres={'left':(tx,ty+th/2),'right':(tx+tw,ty+th/2),
                         'up':(tx+tw/2,ty),'down':(tx+tw/2,ty+th)}
                handles=[centres[name] for name in ('left','right','up','down')]
                if snap[3]==.5:active=('left','right','up','down').index(snap[1])
        route_style=load_defaults()
        vertices=route_points(start,end,route_style['path'],self.direction,snap[1] if snap else None)
        viewport=self.actions.parentWidget();offset=c.mapTo(viewport,QPoint())
        dw,dh=c.draw_sizes[page];nw,nh=c.editPageSize(page)
        def screen(p):return QPointF(offset.x()+c.pageLeft(page)+p[0]*dw/nw,offset.y()+c.pageTop(page)+p[1]*dh/nh)
        preview=self.actions.connector_preview;preview.setGeometry(viewport.rect())
        preview.points=(screen(start),screen(end),item['sticky']['color'],bool(snap),
                        (screen(edge[0]),screen(edge[1])) if edge else None,
                        [screen(handle) for handle in handles],active,[screen(point) for point in vertices])
        preview.show();preview.raise_();preview.update();event.accept()

    def mouseReleaseEvent(self,event):
        if event.button()!=Qt.MouseButton.LeftButton:return
        c=self.valid_canvas();position=event.globalPosition().toPoint()
        commit=c is not None and (position-self.drag['origin']).manhattanLength()>=QApplication.startDragDistance()
        point=self.point(c,position) if commit else None
        self.cancel()
        if commit:
            try:notes.add_drag_arrow(c,self.direction,point)
            except ValueError as exc:QMessageBox.information(self.actions.owner,'便签',str(exc))
        self.actions.owner.editor_panel.sticky_controls.sync();self.actions.sync();event.accept()

    def keyPressEvent(self,event):
        if event.key()==Qt.Key.Key_Escape:self.cancel();event.accept();return
        super().keyPressEvent(event)

    def event(self,event):
        if event.type() in (QEvent.Type.UngrabMouse,QEvent.Type.WindowDeactivate,QEvent.Type.Hide) and getattr(self,'drag',None) is not None:self.cancel()
        return super().event(event)
