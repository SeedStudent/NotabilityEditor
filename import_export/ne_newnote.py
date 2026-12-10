"""Create new native-paper NTB notes and show the creation dialog."""
from __future__ import annotations

from dataclasses import dataclass
import os
import json
import math
import struct
import time
import uuid
from zipfile import ZipFile, ZIP_DEFLATED
from pathlib import Path
import tempfile

from core.ne_paper_patterns import dotted_centres, ruled_segments


@dataclass(frozen=True)
class PaperPreset:
    key: str
    label: str
    width: float
    height: float


PAPER_PRESETS = (
    PaperPreset('a4', 'A4（210 × 297 mm）', 595.27649, 841.89105),
    PaperPreset('envelope', 'US Letter 信纸（216 × 279 mm）', 612., 792.),
    PaperPreset('a5', 'A5（148 × 210 mm）', 419.52756, 595.27559),
    PaperPreset('b5', 'B5 ISO（176 × 250 mm）', 498.89764, 708.66142),
    PaperPreset('legal', 'US Legal（216 × 356 mm）', 612., 1008.),
    PaperPreset('a3', 'A3（297 × 420 mm）', 841.88976, 1190.55118),
    PaperPreset('dl', 'DL 信封（110 × 220 mm）', 311.81102, 623.62205),
    PaperPreset('c5', 'C5 信封（162 × 229 mm）', 459.21260, 649.13386),
)

BACKGROUNDS = (
    ('blank', '空白'),
    ('ruled', '横线'),
    ('dotted', '点状'),
)


def paper_preset(key):
    for preset in PAPER_PRESETS:
        if preset.key == key:
            return preset
    raise ValueError('未知的纸张尺寸')


def oriented_preset(preset, landscape=False):
    width, height = sorted((preset.width, preset.height))
    if landscape:
        width, height = height, width
    return PaperPreset(preset.key, preset.label, width, height)


def paper_color(value):
    import re
    if not isinstance(value, str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', value):
        raise ValueError('底页颜色必须是 #RRGGBB 格式')
    return value.lower()


def _native_paper_bundle(title, preset, background, color='#ffffff', *, whiteboard=False):
    """Native paper history: schema 20 for notes, schema 24 for whiteboards."""
    from formats.ne_native import Builder
    builder = Builder()
    builder.data = bytearray(4)
    now = struct.pack('<Q', int(time.time()*1000))
    root, fields = builder.table(8, {
        0: (uuid.uuid4().bytes, 8), 3: (bytes(4), 4), 4: (now, 8),
        5: (bytes(4), 4), 6: (bytes(4), 4), 7: (struct.pack('<H', 24 if whiteboard else 20), 2),
    })
    struct.pack_into('<I', builder.data, 0, root)
    namespace = ('_'+uuid.uuid4().hex).encode('ascii')
    namespace_at = builder.vector(namespace+b'\0', len(namespace))
    for slot in (3, 5):builder.uoffset(fields[slot], namespace_at)
    vector = builder.vector(bytes(16), 4)
    builder.uoffset(fields[6], vector)
    payload_fields = []
    for sequence, kind in enumerate((1, 3, 1, 1)):
        event, event_fields = builder.table(6, {
            0: (struct.pack('<II', 0, sequence), 4),
            1: (now, 8), 2: (bytes(8), 8),
            4: (bytes((kind,)), 1), 5: (bytes(4), 4),
        })
        builder.uoffset(vector+4+sequence*4, event)
        payload_fields.append(event_fields[5])

    def string(value):
        encoded = value.encode('utf-8')
        return builder.vector(encoded+b'\0', len(encoded))

    def metadata(target, *, size=None, style='blank', layout=None, name=None):
        values = {}
        if name is not None:
            values[0] = (bytes(4), 4)
        if size is not None:
            values[1] = (bytes(4), 4)
        if layout is not None:
            values[6] = (bytes((layout,)), 1)
        table, slots = builder.table(11, values)
        builder.uoffset(target, table)
        if name is not None:
            wrapper, wrapped = builder.table(1, {0: (bytes(4), 4)})
            builder.uoffset(slots[0], wrapper)
            builder.uoffset(wrapped[0], string(name))
        if size is not None:
            wrapper, wrapped = builder.table(1, {0: (bytes(4), 4)})
            builder.uoffset(slots[1], wrapper)
            margins = (36.,)*4 if style == 'blank' else (0., 0., 36., 36.)
            page, page_fields = builder.table(5, {
                0: (bytes(4), 4), 3: (struct.pack('<ff', *size), 4),
                4: (struct.pack('<ffff', *margins), 4),
            })
            builder.uoffset(wrapped[0], page)
            # Use the modern Paper fields alone. legacyPaperIndex is nullable;
            # even an explicit zero is a legacy value, not an absent setting.
            paper_fields = {4: (bytes.fromhex(paper_color(color)[1:])+b'\xff', 4)}
            if style != 'blank':
                paper_fields.update({
                    0: (bytes((0 if style == 'ruled' else 1,)), 1),
                    1: (struct.pack('<f', 36.), 4),
                    2: (b'\0', 1), 3: (b'\0', 1),
                })
            paper, _ = builder.table(6, paper_fields)
            builder.uoffset(page_fields[0], paper)

    metadata(payload_fields[0], size=(612., 792.), layout=2 if whiteboard else 1, name=title)
    create, _ = builder.table(4, {2: (struct.pack('<I', 1 if whiteboard else 2), 4)})
    builder.uoffset(payload_fields[1], create)
    metadata(payload_fields[2], layout=2 if whiteboard else 0)
    metadata(payload_fields[3], size=(preset.width, preset.height), style=background)
    return bytes(builder.data)


def create_newnote_ntb(target, preset, background, *, color='#ffffff', overwrite=False,
                       progress=lambda _value:None,
                       cancelled=lambda:False, whiteboard=False, title=None, template=None):
    """Create an atomic NTB with native paper; no PDF or ink background."""
    target = Path(target).resolve()
    if target.suffix.lower() != '.ntb':
        raise ValueError('新建笔记必须保存为 .ntb 文件')
    if not target.parent.is_dir():
        raise FileNotFoundError('保存目录不存在')
    if target.exists() and not overwrite:
        raise FileExistsError('目标 NTB 已存在')
    if background not in dict(BACKGROUNDS):
        raise ValueError('未知的底页类型')
    if not all(math.isfinite(v) and 0 < v <= 10000
               for v in (preset.width, preset.height)):
        raise ValueError('无效的纸张尺寸')
    if cancelled():
        raise InterruptedError('新建笔记已取消')
    if template is not None:
        if whiteboard:
            raise ValueError('白板不使用纸张模板')
        from core.ne_paper_templates import render_template_pdf
        from import_export.ne_official_pdf import pdf_to_official_template_ntb
        color = paper_color(color)
        with tempfile.TemporaryDirectory(prefix='.nv-template-', dir=target.parent) as folder:
            pdf = Path(folder) / 'template.pdf'
            render_template_pdf(template, pdf, preset.width, preset.height, color)
            return pdf_to_official_template_ntb(
                pdf, target, progress, cancelled, reusable_background=True)
    progress(2)
    color = paper_color(color)
    bundle = _native_paper_bundle(title or target.stem, preset, background, color,
                                  whiteboard=whiteboard)
    with tempfile.TemporaryDirectory(
            prefix='.nv-new-note-build-',dir=target.parent) as folder:
        staged = Path(folder)/target.name
        import pymupdf as fitz
        thumbnail = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 1, 1), False)
        thumbnail.set_pixel(0, 0, tuple(bytes.fromhex(color[1:])))
        with ZipFile(staged, 'w', compression=ZIP_DEFLATED) as archive:
            archive.writestr('version', b'1')
            archive.writestr('noteBundle', bundle)
            archive.writestr('manifest.json', json.dumps({'appVersion': 'NotabilityViewer'}))
            archive.writestr('thumbnail.png', thumbnail.tobytes('png'))
        progress(85)
        from formats.ne_native import read_structure
        from formats.ne_bundle_identity import bundle_namespaces
        from formats.ne_ntb import document_page_size, document_paper_template
        with ZipFile(staged) as archive:
            if archive.testzip() is not None:
                raise ValueError('新建笔记 ZIP 校验失败')
            saved_bundle = archive.read('noteBundle')
            bundle_namespaces(saved_bundle)
            if whiteboard:
                from formats.ne_whiteboard import layout_mode, WHITEBOARD
                if layout_mode(saved_bundle) != WHITEBOARD:
                    raise ValueError('白板原生布局校验失败')
            buf, _, events = read_structure(saved_bundle)
            size = document_page_size(events, buf)
            template = document_paper_template(events, buf)
            if (size is None or template is None or template['kind'] != background
                    or template.get('background','#ffffff') != color
                    or any(abs(a-b) > .02 for a,b in zip(size,(preset.width,preset.height)))):
                raise ValueError('新建笔记纸张元数据校验失败')
        if cancelled():
            raise InterruptedError('新建笔记已取消')
        with open(staged, 'r+b') as stream:
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(staged, target)
    progress(100)
    return target


class NewNoteDialog:
    """Qt dialog kept behind a local import so the writer stays Qt-free."""
    def __init__(self, owner=None):
        from PyQt6.QtCore import QSize, Qt
        from PyQt6.QtGui import QIcon, QImage, QPainter, QColor, QPen
        from PyQt6.QtWidgets import (
            QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout,
            QLabel, QToolButton, QVBoxLayout, QWidget, QFrame, QSizePolicy,
            QStackedWidget, QTabBar,
        )
        self._Qt = Qt
        self._QImage = QImage
        self._QPainter = QPainter
        self._QColor = QColor
        self._QPen = QPen
        self._paper_color = '#ffffff'
        self._template_preview = None
        self.dialog = QDialog(owner)
        font=self.dialog.font()
        font.setFamilies(['Microsoft YaHei UI','PingFang SC','Noto Sans CJK SC','sans-serif'])
        self.dialog.setFont(font)
        self.dialog.setWindowTitle('新建笔记')
        self.dialog.setObjectName('newNoteDialog')
        self.dialog.setMinimumSize(740, 600)
        self.dialog.resize(860, 650)
        self.dialog.setStyleSheet("""
            QDialog#newNoteDialog { background:#ffffff; }
            QDialog#newNoteDialog QLabel { color:#29343b; font-size:13px; }
            QDialog#newNoteDialog QLabel#newNoteTitle { font-size:24px; font-weight:600; }
            QDialog#newNoteDialog QLabel#sectionLabel { font-size:12px; color:#68777e; font-weight:600; }
            QDialog#newNoteDialog QComboBox { min-height:34px; padding:0 10px; border:1px solid #dce2e5; border-radius:6px; background:white; }
            QDialog#newNoteDialog QComboBox:focus { border-color:#2563eb; }
            QDialog#newNoteDialog QToolButton { border:1px solid #dce2e5; border-radius:6px; background:white; padding:5px; }
            QDialog#newNoteDialog QToolButton:hover { border-color:#9aaebd; background:#f5f8fa; }
            QDialog#newNoteDialog QToolButton:checked { border:2px solid #2563eb; background:#eef4ff; padding:4px; color:#1d4ed8; }
            QDialog#newNoteDialog QToolButton:disabled { color:#abb4bc; border-color:#edf0f2; background:#f8fafb; }
            QDialog#newNoteDialog QLabel#paperPreview { background:#f0f3f4; border:1px solid #e6eaed; border-radius:8px; }
            QDialog#newNoteDialog QLabel#previewDetail { font-size:12px; color:#68777e; }
            QDialog#newNoteDialog QTabBar::tab { padding:10px 20px; border-bottom:2px solid #e6eaed; color:#68777e; }
            QDialog#newNoteDialog QTabBar::tab:selected { color:#1d4ed8; border-bottom-color:#2563eb; }
            QDialog#newNoteDialog QTabBar::tab:focus { background:#eef4ff; }
            QDialog#newNoteDialog QPushButton { min-height:34px; padding:0 18px; border:1px solid #dce2e5; border-radius:6px; }
            QDialog#newNoteDialog QPushButton#primaryAction { background:#2563eb; border-color:#2563eb; color:white; }
            QDialog#newNoteDialog QPushButton#primaryAction:disabled { background:#e6eaed; border-color:#e6eaed; color:#68777e; }
        """)
        layout = QVBoxLayout(self.dialog)
        layout.setContentsMargins(28, 24, 28, 20)
        layout.setSpacing(20)
        heading = QLabel('新建笔记')
        heading.setObjectName('newNoteTitle')
        layout.addWidget(heading)
        body = QHBoxLayout()
        body.setSpacing(28)
        settings = QVBoxLayout()
        settings.setSpacing(10)
        self.template_tabs = QTabBar()
        self.template_tabs.setAccessibleName('模板类型')
        self.template_tabs.setExpanding(True)
        self.template_tabs.setDrawBase(False)
        self.template_tabs.addTab('标准模板')
        self.template_tabs.addTab('自定义模板')
        settings.addWidget(self.template_tabs)
        settings.addSpacing(8)
        def label(text, parent=settings):
            item = QLabel(text)
            item.setObjectName('sectionLabel')
            parent.addWidget(item)
        label('纸张尺寸')
        self.size_combo = QComboBox()
        self.size_combo.setAccessibleName('纸张尺寸')
        for preset in PAPER_PRESETS:
            self.size_combo.addItem(preset.label, preset.key)
        settings.addWidget(self.size_combo)
        settings.addSpacing(8)
        label('方向')
        self.orientation_combo = QComboBox()
        self.orientation_combo.setParent(self.dialog)
        self.orientation_combo.hide()
        self.orientation_combo.addItem('竖向', False)
        self.orientation_combo.addItem('横向', True)
        direction_row=QHBoxLayout()
        direction_row.setSpacing(8)
        self.direction_group=QButtonGroup(self.dialog)
        self.direction_buttons=[]
        for index,text in enumerate(('竖向','横向')):
            button=QToolButton()
            button.setText(text)
            button.setCheckable(True)
            button.setMinimumHeight(32)
            button.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
            button.clicked.connect(lambda checked=False,i=index:self.orientation_combo.setCurrentIndex(i))
            self.direction_group.addButton(button,index)
            self.direction_buttons.append(button)
            direction_row.addWidget(button)
        self.direction_buttons[0].setChecked(True)
        settings.addLayout(direction_row)
        settings.addSpacing(8)
        self.options_stack = QStackedWidget()
        self.standard_options = QWidget()
        standard = QVBoxLayout(self.standard_options)
        standard.setContentsMargins(0, 0, 0, 0)
        standard.setSpacing(10)
        label('背景类型', standard)
        from ui.ne_toolbar import tool_icon
        choices = QHBoxLayout()
        choices.setSpacing(8)
        self.group = QButtonGroup(self.dialog)
        self.buttons = {}
        for key, text in BACKGROUNDS:
            button = QToolButton()
            button.setText(text)
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            button.setIconSize(QSize(64, 78))
            button.setMinimumHeight(108)
            button.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
            choices.addWidget(button, 1)
            self.group.addButton(button)
            self.buttons[key] = button
        self.buttons['blank'].setChecked(True)
        standard.addLayout(choices)
        standard.addSpacing(8)
        label('纸张颜色', standard)
        color_row = QHBoxLayout()
        color_row.setSpacing(8)
        self.swatches={}
        for color_name, rgb in (('白色','#ffffff'),('暖白','#faf7ef'),('浅黄','#fff5bd'),
                               ('浅蓝','#dfeef3'),('浅绿','#e7f1e8'),('深灰','#25282e')):
            button = QToolButton()
            button.setFixedSize(28,28)
            button.setAccessibleName('底页颜色：'+color_name)
            button.setToolTip(color_name)
            button.clicked.connect(lambda checked=False, c=rgb:self.set_paper_color(c))
            color_row.addWidget(button)
            self.swatches[rgb]=button
        self.color_button = QToolButton()
        self.color_button.setIcon(tool_icon('palette'))
        self.color_button.setFixedSize(28,28)
        self.color_button.setAccessibleName('自定义底页颜色')
        self.color_button.setToolTip('自定义底页颜色')
        self.color_button.clicked.connect(self.choose_paper_color)
        color_row.addWidget(self.color_button)
        color_row.addStretch()
        standard.addLayout(color_row)
        standard.addStretch()
        self.options_stack.addWidget(self.standard_options)
        self.custom_options = QWidget()
        custom = QVBoxLayout(self.custom_options)
        custom.setContentsMargins(0, 0, 0, 0)
        custom.setSpacing(10)
        label('自定义模板', custom)
        self.import_button = QToolButton()
        self.import_button.setIcon(tool_icon('open'))
        self.import_button.setText('导入 PDF 或图片')
        self.import_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.import_button.setMinimumHeight(40)
        self.import_button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.import_button.setToolTip('导入单页 PDF 或图片；多页 PDF 可选择一页')
        self.import_button.setAccessibleName('导入 PDF 或图片模板')
        self.import_button.clicked.connect(self.import_template)
        custom.addWidget(self.import_button)
        template_row = QHBoxLayout()
        self.template_combo = QComboBox()
        self.template_combo.setAccessibleName('已导入的自定义模板')
        self.template_combo.setMinimumContentsLength(16)
        self.template_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        template_row.addWidget(self.template_combo, 1)
        self.remove_button = QToolButton()
        self.remove_button.setIcon(tool_icon('delete'))
        self.remove_button.setToolTip('移除此模板')
        self.remove_button.setAccessibleName('移除此模板')
        self.remove_button.setFixedSize(36, 36)
        self.remove_button.clicked.connect(self.remove_template)
        template_row.addWidget(self.remove_button)
        custom.addLayout(template_row)
        self.template_status = QLabel()
        self.template_status.setWordWrap(True)
        custom.addWidget(self.template_status)
        custom.addStretch()
        self.options_stack.addWidget(self.custom_options)
        self.reload_templates()
        settings.addWidget(self.options_stack)
        settings.addStretch()
        body.addLayout(settings, 4)
        preview_column=QVBoxLayout()
        preview_column.setSpacing(10)
        self.preview = QLabel()
        self.preview.setAccessibleName('纸张预览')
        self.preview.setObjectName('paperPreview')
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumSize(300,360)
        self.preview.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Expanding)
        preview_column.addWidget(self.preview,1)
        self.preview_detail=QLabel()
        self.preview_detail.setObjectName('previewDetail')
        self.preview_detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_detail.setWordWrap(True)
        preview_column.addWidget(self.preview_detail)
        body.addLayout(preview_column,5)
        layout.addLayout(body,1)
        divider=QFrame()
        divider.setFrameShape(QFrame.Shape.HLine)
        divider.setStyleSheet('color:#e6eaed;')
        layout.addWidget(divider)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        self.create_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.create_button.setText('创建笔记')
        self.create_button.setObjectName('primaryAction')
        self.create_button.setDefault(True)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        buttons.accepted.connect(self.dialog.accept)
        buttons.rejected.connect(self.dialog.reject)
        layout.addWidget(buttons)
        self.size_combo.currentIndexChanged.connect(self.refresh)
        self.orientation_combo.currentIndexChanged.connect(self.refresh)
        self.template_combo.currentIndexChanged.connect(self.refresh)
        self.template_tabs.currentChanged.connect(self.refresh)
        self.group.buttonToggled.connect(lambda *_args:self.refresh())
        self.refresh()

    def background(self):
        if self.template_tabs.currentIndex() == 1:
            return 'blank'
        for key, button in self.buttons.items():
            if button.isChecked():
                return key
        return 'blank'

    def preset(self):
        return oriented_preset(paper_preset(self.size_combo.currentData()),
                               self.orientation_combo.currentData())

    def template(self):
        return self.template_combo.currentData() if self.template_tabs.currentIndex() == 1 else None

    @property
    def paper_color(self):
        return self._paper_color if self.template_tabs.currentIndex() == 0 else '#ffffff'

    def reload_templates(self, selected=None):
        from core.ne_paper_templates import templates, template_label
        self.template_combo.blockSignals(True)
        self.template_combo.clear()
        for path in templates():
            self.template_combo.addItem(template_label(path), str(path))
        if not self.template_combo.count():
            self.template_combo.addItem('暂无自定义模板', None)
        if selected is not None:
            self.template_combo.setCurrentIndex(max(0, self.template_combo.findData(str(selected))))
        self.template_combo.blockSignals(False)
        if hasattr(self, 'create_button'):
            self.refresh()

    def import_template(self):
        from PyQt6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
        from core.ne_paper_templates import import_template
        path, _ = QFileDialog.getOpenFileName(self.dialog, '导入底页模板', '',
            '底页模板 (*.pdf *.png *.jpg *.jpeg *.webp *.bmp)')
        if not path:
            return
        try:
            page = 0
            if Path(path).suffix.lower() == '.pdf':
                import pymupdf
                with pymupdf.open(path) as document:
                    if document.needs_pass:
                        raise ValueError('请先解除 PDF 密码')
                    count = document.page_count
                if count > 1:
                    number, accepted = QInputDialog.getInt(self.dialog, '选择模板页', '页码', 1, 1, count)
                    if not accepted:
                        return
                    page = number - 1
            self.reload_templates(import_template(path, page=page))
            self.refresh()
        except (OSError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self.dialog, '无法导入模板', str(exc))

    def remove_template(self):
        from PyQt6.QtWidgets import QMessageBox
        from core.ne_paper_templates import remove_template
        path = self.template()
        if not path:
            return
        if QMessageBox.question(self.dialog, '移除模板', '从模板列表中移除此模板？已有笔记保持不变。',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        try:
            remove_template(path)
            self.reload_templates()
            self.refresh()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self.dialog, '无法移除模板', str(exc))

    def refresh(self):
        standard = self.template_tabs.currentIndex() == 0
        self.options_stack.setCurrentIndex(0 if standard else 1)
        self.standard_options.setEnabled(standard)
        self.color_button.setToolTip('自定义底页颜色 · '+self.paper_color.upper())
        for rgb,button in self.swatches.items():
            border='2px solid #2563eb' if rgb==self.paper_color else '1px solid #cdd5da'
            button.setStyleSheet('background:'+rgb+';border:'+border+';border-radius:6px;padding:0;')
        self.direction_buttons[self.orientation_combo.currentIndex()].setChecked(True)
        preset = self.preset()
        background = self.background()
        custom = self.template()
        self.remove_button.setEnabled(bool(custom))
        self.create_button.setEnabled(standard)
        self.template_status.setText('' if custom else '暂无自定义模板')
        if standard:
            for key, button in self.buttons.items():
                button.setIcon(self._icon(preset, key, 64, 78))
        self.preview_detail.setText(
            f'{round(preset.width*25.4/72)} × {round(preset.height*25.4/72)} mm  ·  '
            +('横向' if preset.width>preset.height else '竖向'))
        width = 270
        height = max(1, round(width*preset.height/preset.width))
        if height > 340:
            height = 340
            width = max(1, round(height*preset.width/preset.height))
        if custom:
            import pymupdf
            from core.ne_paper_templates import render_template_pdf
            try:
                stat = Path(custom).stat()
                key = (custom, stat.st_mtime_ns, stat.st_size, preset.width, preset.height)
                if self._template_preview is None or self._template_preview[0] != key:
                    with tempfile.TemporaryDirectory(prefix='nv-template-preview-') as folder:
                        pdf = Path(folder) / 'preview.pdf'
                        render_template_pdf(custom, pdf, preset.width, preset.height, '#ffffff')
                        with pymupdf.open(pdf) as document:
                            pix = document[0].get_pixmap(matrix=pymupdf.Matrix(width/preset.width, height/preset.height))
                            image = self._QImage.fromData(pix.tobytes('png'))
                    self._template_preview = (key, image)
                image = self._template_preview[1]
                self.create_button.setEnabled(True)
            except (OSError, ValueError, RuntimeError):
                self.preview.clear()
                self.preview.setText('模板预览不可用')
                self.template_status.setText('无法读取模板，请重新导入。')
                return
        elif not standard:
            self.preview.clear()
            self.preview.setText('暂无自定义模板')
            return
        else:
            image = self._preview_image(preset, background, width, height)
        from PyQt6.QtGui import QPixmap
        self.preview.setPixmap(QPixmap.fromImage(image))

    def _preview_image(self, preset, background, width, height):
        image = self._QImage(width, height, self._QImage.Format.Format_ARGB32)
        image.fill(self._QColor(self.paper_color))
        painter = self._QPainter(image)
        painter.setRenderHint(self._QPainter.RenderHint.Antialiasing, True)
        pen = self._QPen(self._QColor('#a3b7d3'))
        pen.setWidthF(.7)
        painter.setPen(pen)
        sx = width/preset.width
        sy = height/preset.height
        if background == 'ruled':
            for x0, y0, x1, y1 in ruled_segments(
                    preset.width, preset.height, 36., 36.):
                painter.drawLine(
                    round(x0*sx), round(y0*sy),
                    round(x1*sx), round(y1*sy))
        elif background == 'dotted':
            painter.setPen(self._Qt.PenStyle.NoPen)
            painter.setBrush(self._QColor('#a3b7d3'))
            for x, y in dotted_centres(preset.width, preset.height, 36.):
                painter.drawEllipse(
                    round(x*sx)-1, round(y*sy)-1, 2, 2)
        painter.end()
        return image

    def _icon(self, preset, background, width, height):
        from PyQt6.QtGui import QIcon, QPixmap
        return QIcon(QPixmap.fromImage(
            self._preview_image(preset, background, width, height)))

    def values(self):
        return self.preset(), self.background()

    def set_paper_color(self, color):
        self._paper_color = paper_color(color)
        self.refresh()

    def choose_paper_color(self):
        from PyQt6.QtWidgets import QColorDialog
        color = QColorDialog.getColor(self._QColor(self.paper_color), self.dialog, '自定义底页颜色')
        if color.isValid():
            self.set_paper_color(color.name())

    def exec(self):
        return self.dialog.exec()
