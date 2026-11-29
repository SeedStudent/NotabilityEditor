"""Selection actions above a sticky note in normal and fullscreen editing."""
from PyQt6 import sip
from PyQt6.QtGui import QIcon
from PyQt6.QtCore import QEvent,QPoint,QRectF,QSize,QTimer,Qt
from PyQt6.QtWidgets import QFrame,QHBoxLayout,QLabel,QToolButton,QMessageBox
from ui.ne_image_actions import ImageActions
from ui.ne_toolbar import tool_icon
from images import ne_sticky as notes
from ui.ne_sticky_connector import ConnectorHandle,ConnectorPreview


class StickyActions(ImageActions):
    def __init__(self,view):
        self.view=view;self.owner=view.owner
        QFrame.__init__(self,self.owner.scroll.viewport())
        self.canvas=None;self.buttons={};self.edge_buttons={}
        self.connector_preview=ConnectorPreview(self.owner.scroll.viewport())
        from ui.ne_connector_actions import ConnectorActions
        self.connector_actions=ConnectorActions(self.owner,self.owner.scroll.viewport())
        self.setObjectName('stickySelectionActions');self.setAccessibleName('便签快捷操作')
        self.setStyleSheet('''QFrame#stickySelectionActions{background:#fff;border:1px solid #cbd5e1;border-radius:10px;}
            QToolButton{background:transparent;border:0;border-radius:6px;padding:0;}
            QToolButton:hover{background:#eff6ff;} QToolButton:checked{background:#dbeafe;}
            QToolButton:focus{border:1px solid #2563eb;}''')
        row=QHBoxLayout(self);row.setContentsMargins(2,5,6,5);row.setSpacing(3)
        self.grip=QToolButton(self);self.grip.setObjectName('stickyDragHandle')
        self.grip.setFixedSize(18,32);self.grip.setIcon(tool_icon('drag','#475569'));self.grip.setIconSize(QSize(16,16))
        self.grip.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.grip.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.grip.setAccessibleName('拖动便签快捷栏');self.grip.setToolTip('按住拖动，调整快捷栏位置')
        self.grip.setCursor(Qt.CursorShape.OpenHandCursor);self.grip.installEventFilter(self)
        row.addWidget(self.grip)
        self._drag_origin=None;self._drag_start=None;self._drag_selection=None;self._drag_moved=False
        self.manual_position=None;self.manual_selection=None
        for key,label in [('edit','编辑'),('background','底色'),('color','字色'),('arrows','箭头'),('delete','删除'),('lock','锁定便签'),('more','更多'),('up','向上箭头'),('down','向下箭头'),('left','向左箭头'),('right','向右箭头')]:
            button=ConnectorHandle(self,key) if key in ('up','down','left','right') else QToolButton(self)
            button.setFixedSize(32,32);button.setIconSize(QSize(22,22))
            
            if key=='more':button.setText('...')
            elif key in ('edit','background','color','arrows','delete'):
                button.setText(label)
                button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
                button.setIcon(tool_icon({'edit':'text','background':'sticky','color':'palette',
                                          'arrows':'connector','delete':'delete'}[key]))
                button.setIconSize(QSize(16,16))
                minimum=64 if key in ('edit','delete') else 68
                button.setFixedWidth(max(minimum,button.sizeHint().width()))
                if key=='delete':button.setToolTip('删除当前便签，可用撤销恢复')
            else:button.setIcon(tool_icon('lock' if key=='lock' else 'arrow_'+key))
            button.setAccessibleName(label)
            if key not in ('up','down','left','right'):
                button.setToolTip(label);button.clicked.connect(lambda checked=False,k=key:self.activate(k))
            self.buttons[key]=button
            if key in ('up','down','left','right'):
                button.setParent(self.owner.scroll.viewport());button.setFixedSize(30,30)
                button.setIconSize(QSize(0,0));button.setIcon(QIcon())
                button.setText({'up':'↑','down':'↓','left':'←','right':'→'}[key])
                button.setStyleSheet('QToolButton{background:#4378ff;color:white;border:2px solid white;border-radius:15px;font-size:22px;font-weight:bold;padding:0;}QToolButton:hover{background:#245ee8;}QToolButton:disabled{background:#a9b8dc;}')
                self.edge_buttons[key]=button;button.hide()
            elif key in ('edit','delete','lock','more'):row.addWidget(button)
            else:button.hide()
        self.setFixedSize(row.sizeHint())
        self.timer=QTimer(self);self.timer.setSingleShot(True);self.timer.timeout.connect(self.sync)
        self.owner.scroll.viewport().installEventFilter(self)
        for bar in (self.owner.scroll.horizontalScrollBar(),self.owner.scroll.verticalScrollBar()):bar.valueChanged.connect(self.schedule_sync)
        for key in ('sticky','image'):self.owner.tools[key].toggled.connect(self.schedule_sync)
        self.hide()

    def activate(self,key):
        c=self.canvas;item=notes.selected(c) if c else None
        if not item:return
        controls=self.owner.editor_panel.sticky_controls
        if key=='more':
            menu=self.build_more_menu(item)
            menu.exec(self.mapToGlobal(self.rect().bottomLeft()))
        elif key=='edit':controls.edit_text()
        elif key=='background':
            from PyQt6.QtWidgets import QMenu
            menu=QMenu(self)
            for i in range(controls.background.count()):
                action=menu.addAction(controls.background.itemText(i))
                action.triggered.connect(lambda checked=False,n=i:controls.apply(background=controls.background.itemData(n)))
            menu.exec(self.mapToGlobal(self.rect().bottomLeft()))
        elif key=='color':controls.choose_color()
        elif key=='arrows':
            controls.open_connector_settings()
        elif key=='delete':controls.action('delete')
        elif key=='lock':c.updateImageAction('toggle_lock')
        self.owner.editor_panel.sticky_controls.sync();self.sync()

    def build_more_menu(self,item):
        from PyQt6.QtWidgets import QMenu
        controls=self.owner.editor_panel.sticky_controls
        menu=QMenu(self);controls.sync();menu.addMenu(controls.layers_menu);menu.addSeparator()
        for action_key,label in [('background','底色'),('color','字色'),('arrows','管理箭头')]:
            action=menu.addAction(label);action.setEnabled(not item['locked'])
            action.triggered.connect(lambda checked=False,k=action_key:self.activate(k))
        return menu

    def clamp_bar_position(self,position):
        bounds=self.parentWidget().rect().adjusted(6,6,-6,-6)
        return QPoint(max(bounds.left(),min(position.x(),bounds.right()-self.width()+1)),
                      max(bounds.top(),min(position.y(),bounds.bottom()-self.height()+1)))

    def eventFilter(self,obj,event):
        if obj is self.grip:
            kind=event.type()
            if kind==QEvent.Type.MouseButtonPress and event.button()==Qt.MouseButton.LeftButton:
                self._drag_origin=event.globalPosition().toPoint();self._drag_start=self.pos()
                self._drag_selection=tuple(self.canvas.selected_image) if self.canvas and self.canvas.selected_image else None
                self._drag_moved=False
                self.grip.setCursor(Qt.CursorShape.ClosedHandCursor);return True
            if kind==QEvent.Type.MouseMove and self._drag_origin is not None:
                delta=event.globalPosition().toPoint()-self._drag_origin
                position=self.clamp_bar_position(self._drag_start+delta)
                self._drag_moved=True;self.move(position);self.manual_position=position;self.manual_selection=self._drag_selection
                self.raise_();return True
            if kind==QEvent.Type.MouseButtonRelease and self._drag_origin is not None:
                if self._drag_moved:
                    self.manual_position=self.clamp_bar_position(self.pos());self.manual_selection=self._drag_selection
                self._drag_origin=None;self._drag_start=None;self._drag_selection=None;self._drag_moved=False
                self.grip.setCursor(Qt.CursorShape.OpenHandCursor);return True
        return super().eventFilter(obj,event)

    def sync(self):
        c=self.canvas;viewport=self.parentWidget()
        try:
            editor=getattr(c,'_sticky_inline',None) if c is not None else None
        except RuntimeError:
            editor=None
        editing=bool(editor is not None and not sip.isdeleted(editor)
                     and editor.isVisible() and not getattr(editor,'done',False))
        if (c is None or sip.isdeleted(c) or c is not self.owner.canvas or not c.isVisible()
                or c.edit_tool!='sticky' or (self.view.busy_gesture() and not editing)
                or (self.view.saved is not None and not self.view.fullscreen_toolbar.popup.isHidden())
                or not self.owner.editor_panel.settings.isEnabled()):
            self.hide();return
        from images.ne_connector_model import selected as selected_connector
        if selected_connector(c):
            QFrame.hide(self)
            for button in self.edge_buttons.values():button.cancel();button.hide()
            self.connector_actions.sync(c);return
        self.connector_actions.hide()
        item=notes.selected(c)
        if item is None:self.hide();return
        selection=tuple(c.selected_image) if c.selected_image else None
        if selection!=self.manual_selection:
            self.manual_position=None;self.manual_selection=None
        page=c.selected_image[0];dw,dh=c.draw_sizes[page];nw,nh=c.editPageSize(page)
        offset=c.mapTo(viewport,QPoint())
        (bx,by,bw,bh),_=notes.layout(item['sticky']['arrow'],item['width'],item['height'])
        rect=QRectF(offset.x()+(c.width()-dw)/2+(item['x']+bx)*dw/nw,
                    offset.y()+c.pageTop(page)+(item['y']+by)*dh/nh,bw*dw/nw,bh*dh/nh)
        bounds=viewport.rect().adjusted(6,6,-6,-6);visible=rect.intersected(QRectF(bounds))
        if visible.isEmpty() or bounds.width()<self.width() or bounds.height()<self.height():self.hide();return
        x=max(bounds.left(),min(round(visible.center().x()-self.width()/2),bounds.right()-self.width()+1))
        y=max(bounds.top(),min(round(visible.top()-self.height()-48),bounds.bottom()-self.height()+1))
        if visible.top()-self.height()-48<bounds.top():y=min(bounds.bottom()-self.height()+1,round(visible.bottom()+48))
        if self.manual_position is not None:
            manual=self.clamp_bar_position(self.manual_position);x,y=manual.x(),manual.y()
        locked=item['locked'];lock=self.buttons['lock'];label='解锁便签' if locked else '锁定便签'
        lock.setIcon(tool_icon('unlock' if locked else 'lock'));lock.setAccessibleName(label);lock.setToolTip(label)
        for key,button in self.buttons.items():
            if key in ('lock','more'):continue
            button.setEnabled(not locked and (key in ('edit','background','color','arrows','delete') or len(notes.directions(item['sticky']['arrow']))<notes.MAX_ARROWS))
        self.move(x,y);self.show();self.raise_()
        anchors={'up':(rect.center().x(),rect.top()-24),
                 'down':(rect.center().x(),rect.bottom()+24),
                 'left':(rect.left()-24,rect.center().y()),
                 'right':(rect.right()+24,rect.center().y())}
        for key,button in self.edge_buttons.items():
            ax,ay=anchors[key]
            button.move(round(ax-15),round(ay-15))
            button.setVisible(not locked and bounds.contains(button.geometry()))
            if not button.isHidden():button.raise_()

    def hide(self):
        if hasattr(self,'connector_actions'):self.connector_actions.hide()
        for button in getattr(self,'edge_buttons',{}).values():button.cancel();button.hide()
        super().hide()



