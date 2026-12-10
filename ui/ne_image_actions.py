"""Fullscreen image actions anchored to the visible selected picture."""
from PyQt6 import sip
from PyQt6.QtCore import QEvent,QPoint,QRectF,QSize,Qt,QTimer
from PyQt6.QtWidgets import QFrame,QHBoxLayout,QToolButton


class ImageActions(QFrame):
    def __init__(self,view):
        self.view=view;self.owner=view.owner
        super().__init__(self.owner.scroll.viewport())
        self.canvas=None
        self.setObjectName('selectedImageActions')
        self.setAccessibleName('选中图片操作')
        self.setStyleSheet('''
            QFrame#selectedImageActions{background:#fff;border:1px solid #cbd5e1;border-radius:10px;}
            QToolButton{background:transparent;border:0;border-radius:6px;padding:0;}
            QToolButton:hover{background:#e8f0ff;}
            QToolButton:pressed{background:#dbeafe;}
            QToolButton:focus{border:1px solid #2563eb;}
            QToolButton#deleteImage:hover{background:#fee2e2;}
        ''')
        row=QHBoxLayout(self);row.setContentsMargins(6,5,6,5);row.setSpacing(3)
        self.buttons={}
        for key in ('toggle_lock','up','down','front','back','delete'):
            button=QToolButton(self)
            button.setDefaultAction(self.owner.image_actions[key])
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
            button.setIconSize(QSize(22,22));button.setFixedSize(34,34)
            if key=='delete':button.setObjectName('deleteImage')
            row.addWidget(button);self.buttons[key]=button
            self.owner.image_actions[key].changed.connect(self.schedule_sync)
        self.setFixedSize(row.sizeHint())
        self.timer=QTimer(self);self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.sync)
        self.owner.scroll.viewport().installEventFilter(self)
        for scrollbar in (self.owner.scroll.horizontalScrollBar(),self.owner.scroll.verticalScrollBar()):
            scrollbar.valueChanged.connect(self.schedule_sync)
        self.owner.tools['image'].toggled.connect(self.schedule_sync)
        self.hide()

    def attach(self,canvas):
        old=self.canvas
        if old is not None and not sip.isdeleted(old):
            old.removeEventFilter(self)
            for name in ('editsChanged','selectionChanged','pagesChanged'):
                signal=getattr(old,name,None)
                if signal is not None:signal.disconnect(self.schedule_sync)
        self.canvas=canvas
        if canvas is not None:
            canvas.installEventFilter(self)
            for name in ('editsChanged','selectionChanged','pagesChanged'):
                signal=getattr(canvas,name,None)
                if signal is not None:signal.connect(self.schedule_sync)
        self.hide();self.schedule_sync()

    def schedule_sync(self,*args):
        if not self.timer.isActive():self.timer.start(0)

    def sync(self):
        c=self.canvas;viewport=self.parentWidget()
        if (self.view.saved is None or c is None or sip.isdeleted(c)
                or c is not self.owner.canvas or not c.isVisible()
                or getattr(c,'edit_tool',None)!='image'
                or not self.owner.editor_panel.settings.isEnabled()
                or self.view.busy_gesture()):
            self.hide();return
        selection=getattr(c,'selected_image',None)
        item=c.editableImageItem(*selection) if selection else None
        if item is None:
            self.hide();return
        page=selection[0]
        dw,dh=c.draw_sizes[page];nw,nh=c.editPageSize(page)
        offset=c.mapTo(viewport,QPoint())
        rect=QRectF(offset.x()+c.pageLeft(page)+item['x']*dw/nw,
                    offset.y()+c.pageTop(page)+item['y']*dh/nh,
                    item['width']*dw/nw,item['height']*dh/nh)
        bounds=viewport.rect().adjusted(6,6,-6,-6)
        visible=rect.intersected(QRectF(bounds))
        if visible.isEmpty() or bounds.width()<self.width() or bounds.height()<self.height():
            self.hide();return
        x=max(bounds.left(),min(round(visible.center().x()-self.width()/2),bounds.right()-self.width()+1))
        y=max(bounds.top(),min(round(visible.top()+10),bounds.bottom()-self.height()+1))
        for key,button in self.buttons.items():
            button.setAccessibleName(self.owner.image_actions[key].text())
        self.move(x,y);self.show();self.raise_()

    def eventFilter(self,obj,event):
        kind=event.type()
        if kind in (QEvent.Type.Resize,QEvent.Type.Move,QEvent.Type.Show,QEvent.Type.Hide,
                    QEvent.Type.MouseButtonRelease,QEvent.Type.TabletRelease,
                    QEvent.Type.TouchEnd,QEvent.Type.TouchCancel,QEvent.Type.KeyRelease):
            self.schedule_sync()
        elif obj is self.canvas and kind in (QEvent.Type.MouseButtonPress,QEvent.Type.TabletPress,QEvent.Type.TouchBegin):
            self.hide();self.schedule_sync()
        return False
