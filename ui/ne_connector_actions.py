"""Contextual connector controls: geometry/endpoints and stroke appearance."""
from PyQt6.QtCore import Qt,QPoint,QSignalBlocker,QSize
from PyQt6.QtGui import QColor,QPixmap,QIcon,QPainter
from PyQt6.QtWidgets import (QFrame,QHBoxLayout,QVBoxLayout,QGridLayout,QToolButton,QLabel,
    QSlider,QDoubleSpinBox,QColorDialog,QComboBox)
from images import ne_connector_model as model


class ConnectorActions(QFrame):
    def __init__(self,owner,viewport):
        super().__init__(viewport);self.owner=owner;self.canvas=None;self.popup=None
        self.setObjectName('connectorActions');self.setAccessibleName('连接线快捷操作')
        self.setStyleSheet('QFrame#connectorActions{background:white;border:1px solid #cbd5e1;border-radius:12px;}QToolButton{padding:8px;border:0;border-radius:6px;}QToolButton:hover{background:#edf2ff;}')
        row=QHBoxLayout(self);row.setContentsMargins(5,4,5,4)
        from ui.ne_toolbar import tool_icon
        for label,tip,icon,callback in [('线型','类型与端点','connector',lambda:self.open_panel('path')),
                                        ('线条','粗细、样式与颜色','palette',lambda:self.open_panel('stroke')),
                                        ('删除','删除选中连接线','delete',self.delete)]:
            b=QToolButton();b.setText(label);b.setToolTip(tip);b.setIcon(tool_icon(icon));b.setIconSize(QSize(16,16))
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            b.clicked.connect(callback);row.addWidget(b)
        self.adjustSize();self.hide()

    def apply(self,**changes):
        if self.canvas:model.change(self.canvas,**changes)
        self.sync(self.canvas)

    def delete(self):
        from images import ne_sticky as notes
        current=model.selected(self.canvas) if self.canvas else None
        if current:
            notes.edit_arrow(self.canvas,current[1],None);self.canvas.selected_connector=None
            self.canvas.editsChanged.emit();self.canvas.update()
        self.hide()

    def sync(self,c):
        self.canvas=c;current=model.selected(c) if c else None
        if not current or c.edit_tool!='sticky':self.hide();return
        item,index,r=current
        if item['locked']:self.hide();return
        page=c.selected_image[0];x,y,w,h=model.body(item)
        dw,dh=c.draw_sizes[page];nw,nh=c.editPageSize(page);offset=c.mapTo(self.parentWidget(),QPoint())
        ex=x+r['x']*w;ey=y+r['y']*h
        px=offset.x()+c.pageLeft(page)+(x+w/2+ex)/2*dw/nw
        py=offset.y()+c.pageTop(page)+(y+h/2+ey)/2*dh/nh
        bounds=self.parentWidget().rect().adjusted(6,6,-6,-6)
        self.move(max(6,min(round(px-self.width()/2),bounds.right()-self.width())),max(6,min(round(py-self.height()-12),bounds.bottom()-self.height())))
        self.show();self.raise_()

    def hide(self):
        popup=getattr(self,'popup',None)
        if popup:popup.hide()
        super().hide()

    def open_panel(self,kind,preset=False,anchor=None):
        current=None if preset else (model.selected(self.canvas) if self.canvas else None)
        if not preset and not current:return
        if self.popup:self.popup.close();self.popup.deleteLater()
        base=anchor or self
        r=dict(model.load_defaults()) if preset else dict(current[2])
        if r.get('color') is None:r['color']='#202124'
        panel=QFrame(base,Qt.WindowType.Popup);self.popup=panel
        panel.setObjectName('connectorPanel');panel.setAccessibleName('连接线设置')
        panel.setStyleSheet('QFrame#connectorPanel{background:white;border:1px solid #cbd5e1;border-radius:14px;}QLabel{border:0;background:transparent;}QToolButton{border:1px solid #dbe2ed;border-radius:10px;padding:9px;background:#f4f6fa;}QToolButton:checked{background:#edf2ff;border:1px solid #4378ff;color:#2563eb;}')
        layout=QVBoxLayout(panel);layout.setContentsMargins(20,18,20,18);layout.setSpacing(14)
        def heading(text):
            label=QLabel(text);font=label.font();font.setBold(True);font.setPointSize(13);label.setFont(font);layout.addWidget(label)
        def apply(**changes):
            if preset:model.remember_defaults(dict(model.load_defaults(),**changes))
            else:self.apply(**changes)
        def group(options,value,key):
            row=QHBoxLayout();layout.addLayout(row)
            buttons=[]
            for text,option in options:
                b=QToolButton();b.setText(text);b.setCheckable(True);b.setChecked(option==value);row.addWidget(b);buttons.append((b,option))
                if key in ('path','dash'):
                    pixmap=QPixmap(48,28);pixmap.fill(Qt.GlobalColor.transparent);painter=QPainter(pixmap);painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                    model.draw(painter,(4.,22.),(42.,6.),dict(direction='right',path=option if key=='path' else 'curve',dash=option if key=='dash' else 'solid',color='#475569',width=2.,end_cap='arrow' if key=='path' else 'none'))
                    painter.end();b.setIcon(QIcon(pixmap));b.setIconSize(QSize(48,28));b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
                def activate(checked=False,v=option):
                    apply(**{key:v})
                    for widget,choice in buttons:widget.setChecked(choice==v)
                b.clicked.connect(activate)
            return buttons
        if kind in ('path','all'):
            heading('类型')
            group([('直线','straight'),('折线','elbow'),('曲线','curve')],r['path'],'path')
            heading('端点')
            group([('起点：无','none'),('起点：箭头','arrow')],r['start_cap'],'start_cap')
            group([('终点：无','none'),('终点：箭头','arrow')],r['end_cap'],'end_cap')
            if not preset:
                swap=QToolButton();swap.setText('交换起终点样式');layout.addWidget(swap)
                def exchange():
                    selected=model.selected(self.canvas)
                    if selected:
                        a=selected[2];self.apply(start_cap=a['end_cap'],end_cap=a['start_cap']);panel.hide();self.open_panel('path')
                swap.clicked.connect(exchange)
                heading('连接到便签')
                target=QComboBox();target.setAccessibleName('连接目标');target.addItem('自由端点',None)
                for number,item in enumerate(model.page_items(self.canvas,self.canvas.selected_image[0]),1):
                    if item['id']!=current[0]['id']:target.addItem('便签 '+str(number)+'：'+(item['sticky']['text'].strip().split('\n')[0] or '空白便签')[:20],item['id'])
                target.setCurrentIndex(max(0,target.findData(r.get('target_id'))));layout.addWidget(target)
                side=QComboBox();side.setAccessibleName('目标连接边')
                for text,value in [('左侧','left'),('右侧','right'),('顶部','up'),('底部','down')]:side.addItem(text,value)
                side.setCurrentIndex(max(0,side.findData(r.get('target_side','left'))));layout.addWidget(side)
                def connect():
                    model.set_target(self.canvas,target.currentData(),side.currentData());self.sync(self.canvas)
                target.activated.connect(connect);side.activated.connect(connect)
        if kind in ('stroke','all'):
            heading('粗细')
            row=QHBoxLayout();layout.addLayout(row)
            slider=QSlider(Qt.Orientation.Horizontal);slider.setRange(5,200);slider.setValue(round(r['width']*10));slider.setAccessibleName('连接线粗细')
            spin=QDoubleSpinBox();spin.setRange(.5,20);spin.setSingleStep(.5);spin.setValue(r['width']);spin.setSuffix(' pt');row.addWidget(slider);row.addWidget(spin)
            slider.valueChanged.connect(lambda v:spin.setValue(v/10));slider.sliderReleased.connect(lambda:apply(width=slider.value()/10))
            def width():
                slider.setValue(round(spin.value()*10));apply(width=spin.value())
            spin.editingFinished.connect(width)
            heading('样式');group([('实线','solid'),('虚线','dash'),('点线','dot')],r['dash'],'dash')
            heading('颜色');grid=QGridLayout();layout.addLayout(grid)
            swatches=[]
            def select_color(value):
                apply(color=value)
                for widget,choice in swatches:widget.setStyleSheet('QToolButton{background:'+choice+';border:2px solid '+('#4378ff' if choice==value else '#cbd5e1')+';border-radius:16px;padding:0;}')
            for index,color in enumerate(['#ef4444','#f59e0b','#fff176','#4caf50','#256d3c','#54bfd1','#438aff','#2525cd','#df2ed6','#9621c0','#60339b','#946b3b','#202124','#999999','#dddddd','#ffffff']):
                b=QToolButton();b.setFixedSize(32,32);b.setAccessibleName('连接线颜色 '+color);b.setStyleSheet('QToolButton{background:'+color+';border:2px solid '+('#4378ff' if color==r['color'] else '#cbd5e1')+';border-radius:16px;padding:0;}')
                b.clicked.connect(lambda checked=False,value=color:select_color(value));grid.addWidget(b,index//8,index%8);swatches.append((b,color))
            custom=QToolButton();custom.setText('自定义颜色');layout.addWidget(custom)
            def choose():
                color=QColorDialog.getColor(QColor(r['color']),panel,'连接线颜色')
                if color.isValid():select_color(color.name())
            custom.clicked.connect(choose)
        if preset:
            hint=QLabel('保存为新建连接线的默认样式；已存在的连接线不受影响。');hint.setWordWrap(True)
            hint.setStyleSheet('color:#64748b;border:0;background:transparent;');layout.addWidget(hint)
        panel.adjustSize();position=base.mapToGlobal(base.rect().bottomLeft())
        screen=base.screen().availableGeometry();panel.move(max(screen.left(),min(position.x(),screen.right()-panel.width())),max(screen.top(),min(position.y(),screen.bottom()-panel.height())))
        panel.show()
