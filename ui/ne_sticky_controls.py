"""Sticky-note operations live in the shared secondary tool row."""
from PyQt6.QtCore import Qt,QSignalBlocker,QSize,QRectF
from PyQt6.QtGui import QColor,QIcon,QPainter,QPen,QPixmap
from PyQt6.QtWidgets import (QToolButton,QComboBox,QSpinBox,QLabel,QDialog,QVBoxLayout,
                             QPlainTextEdit,QDialogButtonBox,QMessageBox,QColorDialog,QMenu,
                             QWidget,QHBoxLayout)
from images import ne_sticky as notes


def color_icon(color,size=16):
    """A filled swatch used as the 字色 button's own icon."""
    pixmap=QPixmap(size,size);pixmap.fill(Qt.GlobalColor.transparent)
    painter=QPainter(pixmap);painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor('#94a3b8'),1));painter.setBrush(QColor(color))
    painter.drawEllipse(QRectF(1.5,1.5,size-3,size-3));painter.end()
    return QIcon(pixmap)


class StickyControls:
    def __init__(self,owner,row):
        self.owner=owner;self.editable=[]
        def button(label,callback,checkable=False,icon=None):
            b=QToolButton();b.setText(label);b.setAccessibleName(label);b.setToolTip(label)
            b.setCheckable(checkable);b.clicked.connect(callback)
            if icon:
                from ui.ne_toolbar import tool_icon
                b.setIcon(tool_icon(icon));b.setIconSize(QSize(16,16))
                b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            row.addWidget(b);return b
        from ui.ne_toolbar import icon_label
        self.manage=icon_label('sticky','便签管理');row.addWidget(self.manage)
        self.text=button('编辑文字',self.edit_text);self.editable.append(self.text)
        self.background=QComboBox();self.background.setAccessibleName('便签底色')
        from PyQt6.QtGui import QPixmap,QColor,QIcon
        for label,color in [('浅黄','#fff2a8'),('薄荷','#99e5df'),('浅橙','#ffb376'),('浅蓝','#b6ddff'),('浅粉','#ffd0dc'),('淡紫','#dfd3ff')]:
            swatch=QPixmap(16,16);swatch.fill(QColor(color));self.background.addItem(QIcon(swatch),label,color)
        self.background.setToolTip('便签底色；未选中时设置下一张便签');self.background.setFixedWidth(96)
        row.addWidget(self.background);self.background.activated.connect(lambda:self.apply(background=self.background.currentData()));self.editable.append(self.background)
        self.color=button('字色',self.choose_color);self.editable.append(self.color)
        self.color.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.color.setIconSize(QSize(16,16))
        self.color.setIcon(color_icon(notes.load_defaults()['color']))
        self.color.setToolTip('便签文字颜色；点击修改')
        self.size=QSpinBox();self.size.setRange(8,72);self.size.setSuffix(' 号');self.size.setFixedWidth(76);self.size.setAccessibleName('便签字号')
        from ui.ne_toolbar import icon_label
        row.addWidget(icon_label('text','字号'));row.addWidget(self.size);self.size.editingFinished.connect(lambda:self.apply(size=float(self.size.value())));self.editable.append(self.size)
        self.formats={}
        for key,label in [('bold','B'),('italic','I'),('underline','U')]:
            b=button(label,lambda checked,k=key:self.apply(**{k:checked}),True);self.formats[key]=b;self.editable.append(b)
            b.setAccessibleName({'bold':'粗体','italic':'斜体','underline':'下划线'}[key]);b.setToolTip(b.accessibleName())
        from ui.ne_toolbar import tool_icon
        self.align=QComboBox();self.align.setAccessibleName('便签对齐')
        for label,value,icon in [('左对齐','left','align_left'),('居中','center','align_center'),('右对齐','right','align_right')]:self.align.addItem(tool_icon(icon),label,value)
        self.align.setFixedWidth(112);row.addWidget(self.align);self.align.activated.connect(lambda:self.apply(alignment=self.align.currentData()));self.editable.append(self.align)
        self.arrow=QToolButton();self.arrow.setAccessibleName('管理便签箭头');self.arrow.setToolTip('添加多个箭头，或选择其中一个修改、删除；随便签移动、缩放和锁定')
        self.arrow_labels={'right':'向右 →','left':'向左 ←','up':'向上 ↑','down':'向下 ↓','right-up':'右侧向上','right-down':'右侧向下','left-up':'左侧向上','left-down':'左侧向下'}
        self.arrow_menu=QMenu(self.arrow);self.arrow.setMenu(self.arrow_menu)
        self.arrow.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.arrow_menu.aboutToShow.connect(self.build_arrow_menu)
        row.addWidget(self.arrow);self.editable.append(self.arrow)
        self.lock=button('锁定',lambda:self.action('toggle_lock'),icon='lock')
        self.delete=button('删除',lambda:self.action('delete'),icon='delete');self.editable.append(self.delete)
        self.delete.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.delete.setIconSize(QSize(16,16))
        self.delete.setMinimumWidth(max(68,self.delete.sizeHint().width()))
        self.arrow_menu.setTitle('管理箭头')
        self.layers=button('层级',lambda:None,icon='layers')
        self.layers.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.layers_menu=QMenu('层级',self.layers);self.layers.setMenu(self.layers_menu)
        self.layer_actions={}
        for operation,label in [('front','置于顶层'),('back','置于底层'),('up','上移一层'),('down','下移一层')]:
            a=self.layers_menu.addAction(label);a.triggered.connect(lambda checked=False,op=operation:self.layer(op));self.layer_actions[operation]=a
        # Connector settings stay available without a selected connector and act
        # as the preset for the next one; editing and deleting sit next to it.
        self.connection=QToolButton();self.connection.setText('连接线')
        self.connection.setAccessibleName('连接线设置')
        self.connection.setToolTip('连接线类型、端点、粗细、样式与颜色；未选中连接线时保存为新建默认样式')
        from ui.ne_toolbar import tool_icon
        self.connection.setIcon(tool_icon('connector'));self.connection.setIconSize(QSize(16,16))
        self.connection.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.connection.clicked.connect(self.open_connector_settings)
        for widget in (self.connection,self.lock,self.text,self.delete):row.removeWidget(widget)
        position=row.indexOf(self.align)+1
        row.insertWidget(position,self.connection)
        row.insertWidget(position+1,self.lock)
        row.insertWidget(position+2,self.text);row.insertWidget(position+3,self.delete)
        self.text.hide();self.delete.hide()
        self.delete.setToolTip('删除当前便签，可用撤销恢复')
        row.removeWidget(self.arrow);self.arrow.hide()
        self.status=QLabel('新建样式');row.addWidget(self.status);row.addStretch()
        self.style_widgets=[self.background,self.color,self.size,self.align,*self.formats.values()]
        self.sync()

    def prepare(self):
        c=self.canvas()
        if not c:return
        editor=getattr(c,'_sticky_inline',None)
        if editor is not None and not editor.commit():return
        c.finishGesture();c.clearSelection();c.selected_image=None
        c.editsChanged.emit();c.update();self.sync()

    def reset_style(self):
        notes.reset_defaults()
        self.sync()

    def canvas(self):
        c=getattr(self.owner,'canvas',None)
        return c if hasattr(c,'image_layers') and self.owner.tools['sticky'].isEnabled() else None

    def sync(self):
        c=self.canvas();item=notes.selected(c) if c else None
        style=item['sticky'] if item else notes.load_defaults()
        for widget in self.editable:widget.setEnabled(bool(item and not item['locked']))
        for widget in self.style_widgets:widget.setEnabled(bool(c and (not item or not item['locked'])))
        from images.ne_connector_model import selected as connector_selected
        connection=connector_selected(c) if c else None
        if connection:
            for widget in self.style_widgets:widget.setEnabled(False)
        self.connection.setEnabled(c is not None)
        for widget in (self.text,self.delete):widget.setVisible(item is not None)
        self.arrow_menu.setEnabled(bool(item and not item['locked']))
        from images.ne_image_toolbar_state import action_states
        states,_=action_states(c,bool(item))
        for operation,a in self.layer_actions.items():a.setEnabled(states[operation])
        self.layers.setEnabled(bool(item and not item['locked']))
        self.layers_menu.setEnabled(bool(item and not item['locked']))
        locked=bool(item and item['locked'])
        from ui.ne_toolbar import tool_icon
        self.lock.setEnabled(item is not None)
        self.lock.setText('解锁' if locked else '锁定')
        self.lock.setIcon(tool_icon('unlock' if locked else 'lock'))
        self.lock.setAccessibleName('解锁便签' if locked else '锁定便签')
        self.lock.setToolTip('解除当前便签锁定' if locked else '锁定当前便签的位置、大小和内容')
        editor=getattr(c,'_sticky_inline',None) if c else None
        editing=bool(editor and editor.isVisible() and not getattr(editor,'done',False))
        self.status.setText('正在编辑' if editing else '点击正文继续输入' if editor else '已锁定' if item and item['locked'] else '当前连接线' if connection else '当前便签' if item else '拖动页面绘制')
        self.status.setToolTip('选中时修改当前便签并沿用样式；未选中时预设新建样式，在页面按住一个角拖到对角即可添加。富文本便签写入官方原生文字事件，可在官方 Notability 中显示并继续编辑。')
        self.color.setIcon(color_icon(style['color']))
        self.color.setToolTip('便签文字颜色 '+style['color']+'；点击修改')
        controls=[self.background,self.size,self.align,*self.formats.values()]
        blockers=[QSignalBlocker(x) for x in controls]
        self.background.setCurrentIndex(self.background.findData(style['background']))
        self.size.setValue(round(style['size']));self.align.setCurrentIndex(self.align.findData(style['alignment']))
        self.arrow.setText('箭头 ('+str(len(notes.directions(style['arrow'])))+')')
        for key,b in self.formats.items():b.setChecked(style[key])
        del blockers

    def build_arrow_menu(self):
        self.arrow_menu.clear()
        c=self.canvas();item=notes.selected(c) if c else None
        if not item or item['locked']:return
        arrows=notes.directions(item['sticky']['arrow'])
        add=self.arrow_menu.addMenu('添加箭头')
        add.setEnabled(len(arrows)<notes.MAX_ARROWS)
        for direction,label in self.arrow_labels.items():
            action=add.addAction(label);action.setData(('add',direction))
            action.triggered.connect(lambda checked=False,d=direction:self.arrow_action('add',direction=d))
        if arrows:self.arrow_menu.addSeparator()
        for index,direction in enumerate(arrows):
            menu=self.arrow_menu.addMenu(f'{index+1}. {self.arrow_labels[direction]}')
            for value,label in self.arrow_labels.items():
                action=menu.addAction(label);action.setCheckable(True);action.setChecked(value==direction)
                action.setData(('edit',index,value))
                action.triggered.connect(lambda checked=False,i=index,d=value:self.arrow_action('edit',i,d))
            menu.addSeparator();action=menu.addAction('删除此箭头');action.setData(('delete',index))
            action.triggered.connect(lambda checked=False,i=index:self.arrow_action('delete',i))
        if arrows:
            self.arrow_menu.addSeparator();action=self.arrow_menu.addAction('清除全部箭头');action.setData(('clear',))
            action.triggered.connect(lambda:self.arrow_action('clear'))

    def open_connector_settings(self):
        c=self.canvas();item=notes.selected(c) if c else None
        if not c or (item and item['locked']):return
        from images.ne_connector_model import selected
        floating=self.owner.editor_view.sticky_toolbar
        current=selected(c)
        if current:
            floating.sync();floating.connector_actions.open_panel('path');return
        floating.connector_actions.open_panel('all',preset=True,anchor=self.connection)

    def arrow_action(self,operation,index=None,direction=None):
        c=self.canvas()
        if c:
            try:
                if operation=='add':notes.add_arrow(c,direction)
                elif operation=='clear':notes.change(c,arrow=[])
                else:notes.edit_arrow(c,index,None if operation=='delete' else direction)
            except ValueError as exc:QMessageBox.information(self.owner,'便签',str(exc))
        self.sync()
        self.owner.editor_view.fullscreen_toolbar.complete_settings()

    def apply(self,**changes):
        c=self.canvas()
        if c:
            try:
                item=notes.selected(c)
                if item:notes.change(c,**changes)
                else:
                    style=dict(notes.load_defaults(),**changes)
                    notes.validate(style);notes.remember_defaults(style)
            except ValueError as exc:QMessageBox.information(self.owner,'便签',str(exc))
        self.sync()

    def add(self):
        c=self.canvas()
        if c:
            try:notes.add(c,max(0,min(c.page_count-1,self.owner.page.value()-1)))
            except ValueError as exc:QMessageBox.information(self.owner,'便签',str(exc))
        self.sync()
        if c:
            from ui.ne_sticky_inline import begin_edit
            begin_edit(c)

    def action(self,name):
        c=self.canvas()
        if c and notes.selected(c):c.updateImageAction(name)
        self.sync()

    def layer(self,operation):
        self.action(operation)
        self.owner.editor_view.fullscreen_toolbar.complete_settings()

    def choose_color(self):
        c=self.canvas();item=notes.selected(c) if c else None
        if not c or (item and item['locked']):return
        from PyQt6.QtGui import QColor
        style=item['sticky'] if item else notes.load_defaults()
        color=QColorDialog.getColor(QColor(style['color']),self.owner,'便签文字颜色')
        if color.isValid():self.apply(color=color.name())

    def edit_text(self):
        c=self.canvas();item=notes.selected(c) if c else None
        if not item or item['locked']:return
        from ui.ne_rich_editor import edit
        edit(c)
