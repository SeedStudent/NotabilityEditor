"""Everyday feedback and explicitly enabled developer tools."""
from PyQt6.QtCore import Qt, QTimer, QSettings, QSize
from PyQt6.QtGui import QActionGroup
from PyQt6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QMessageBox, QFileDialog, QComboBox, QCheckBox, QListWidget, QStackedWidget,
    QWidget, QPlainTextEdit, QTableWidget, QTableWidgetItem, QHeaderView, QScrollArea, QGridLayout,
    QStyledItemDelegate)
from infrastructure import ne_diagnostics as diagnostics

STYLE = '''
QDialog{background:#f5f7fb;color:#23324a;font-size:14px}
QLabel{background:transparent;color:#23324a}
QLabel[heading="true"]{font-size:24px;font-weight:600;color:#17243b}
QLabel[muted="true"]{color:#68788e}
QPushButton{background:white;border:1px solid #d5ddeb;border-radius:8px;padding:9px 18px;color:#243653;min-height:20px}
QPushButton:hover{background:#edf3ff;border-color:#8bacf1}
QPushButton[primary="true"]{background:#2862e9;color:white;border:1px solid #2862e9}
QPushButton:disabled{color:#a1a9b5;background:#edf0f5}
QComboBox,QPlainTextEdit,QTableWidget{background:white;color:#23324a;border:1px solid #d5ddeb;border-radius:7px;padding:7px}
QListWidget{background:#ebeff6;border:0;border-radius:10px;padding:8px;outline:0;min-width:130px;max-width:165px}
QListWidget::item{padding:0 12px;margin:2px;border-radius:7px;color:#23324a}
QListWidget::item:selected{background:#d9e6ff;color:#1d55c8}
QScrollArea{border:0;background:transparent} QScrollArea>QWidget>QWidget{background:transparent}
'''


class NavigationDelegate(QStyledItemDelegate):
    """Keep row layout and styled painting on the same font-aware geometry."""
    def sizeHint(self, option, index):
        self.initStyleOption(option, index)
        size = super().sizeHint(option, index)
        return QSize(size.width(), max(44, option.fontMetrics.height() + 24))


def label(text, *, heading=False, muted=False):
    widget = QLabel(text)
    widget.setWordWrap(True)
    if heading: widget.setProperty('heading', True)
    if muted: widget.setProperty('muted', True)
    return widget


def button(text, callback, *, primary=False):
    widget = QPushButton(text)
    widget.setProperty('primary', primary)
    widget.clicked.connect(callback)
    return widget


class FeedbackDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('userFeedbackDialog')
        self.setWindowTitle('帮助与反馈')
        self.setStyleSheet(STYLE)
        self.resize(560, 450)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 26, 28, 22)
        layout.setSpacing(16)
        layout.addWidget(label('遇到问题？告诉我们', heading=True))
        layout.addWidget(label('导出一份问题报告，方便开发者了解情况。', muted=True))
        layout.addWidget(label('问题说明（选填）'))
        self.description = QPlainTextEdit()
        self.description.setObjectName('feedbackDescription')
        self.description.setPlaceholderText('当时进行了什么操作？期望发生什么？\n请勿填写笔记正文、密码等私人信息。')
        self.description.setMaximumBlockCount(500)
        self.description.setMinimumHeight(100)
        layout.addWidget(self.description, 1)
        self.preview = label('包含：版本、系统类型、本次运行的常规事件与错误类型，以及你填写的问题说明。\n'
            '不包含：笔记、文件名、截图、函数调用跟踪、线程快照或开发者设置。\n'
            '报告仅保存到你选择的位置，不会自动发送。保存后可以解压检查。')
        self.preview.setVisible(False)
        self.expand = button('查看报告包含的内容（展开）', self.toggle_preview)
        layout.addWidget(self.expand)
        layout.addWidget(self.preview)
        layout.addWidget(label('只在本地保存，你可以自行决定是否分享。', muted=True))
        row = QHBoxLayout()
        row.addWidget(label('NotabilityEditor '+diagnostics.VERSION, muted=True))
        row.addStretch()
        row.addWidget(button('取消', self.reject))
        row.addWidget(button('导出问题报告…', self.export, primary=True))
        layout.addLayout(row)

    def toggle_preview(self):
        shown = self.preview.isHidden()
        self.preview.setVisible(shown)
        self.expand.setText('收起报告内容' if shown else '查看报告包含的内容（展开）')

    def export(self):
        path, _ = QFileDialog.getSaveFileName(self, '保存问题报告',
            'NotabilityEditor-problem-report.zip', 'ZIP (*.zip)')
        if path:
            try:
                diagnostics.export_problem_report(path, self.description.toPlainText())
                QMessageBox.information(self, '报告已保存', '问题报告已保存在所选位置。你可以检查内容后自行分享。')
            except (OSError, RuntimeError):
                QMessageBox.warning(self, '保存失败', '请检查保存位置的权限和剩余空间，然后重试。')


class DiagnosticDialog(QDialog):
    """Developer-only, modeless, resizable; closing does not own capture state."""
    def __init__(self, parent=None):
        diagnostics.require_developer()
        super().__init__(parent)
        self.setObjectName('developerToolsDialog')
        self.setWindowTitle('开发者工具')
        self.setStyleSheet(STYLE)
        self.resize(920, 650)
        self.setMinimumSize(700, 510)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 22, 24, 18)
        title = QHBoxLayout()
        title.addWidget(label('开发者工具', heading=True))
        title.addStretch()
        title.addWidget(label(diagnostics.VERSION, muted=True))
        outer.addLayout(title)
        body = QHBoxLayout()
        body.setSpacing(22)
        self.navigation = QListWidget()
        self.navigation.setObjectName('developerNavigation')
        self.navigation.setItemDelegate(NavigationDelegate(self.navigation))
        self.navigation.setUniformItemSizes(True)
        self.navigation.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.navigation.addItems(['概览', '日志', '调用跟踪', '线程快照', '报告导出', '存储管理'])
        body.addWidget(self.navigation)
        self.pages = QStackedWidget()
        body.addWidget(self.pages, 1)
        outer.addLayout(body, 1)
        self.navigation.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.navigation.currentRowChanged.connect(self.page_changed)
        page = self.page('运行概览', '常规日志持续运行。开发者模式本身不会开启函数跟踪。')
        self.state = label('')
        self.state.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        page.addWidget(self.state)
        self.recent_errors = label('')
        page.addWidget(self.recent_errors)
        page.addStretch()
        page.addWidget(label('诊断只覆盖已接入的应用 Python 代码及线程，可能存在限流、缓冲或截断缺口。', muted=True))
        page = self.page('日志', '采集阈值改变后续写入量；查看筛选只影响下面的列表。TRACE 事件由调用跟踪单独控制。')
        page.addWidget(label('采集阈值'))
        self.level = QComboBox()
        self.level.setObjectName('diagnosticsLevel')
        for value in diagnostics.LEVELS: self.level.addItem(value, value)
        self.level.setCurrentText(diagnostics.current_level())
        page.addWidget(self.level)
        page.addWidget(button('应用日志阈值', self.apply_level, primary=True))
        row = QHBoxLayout()
        row.addWidget(label('查看筛选'))
        self.view_level = QComboBox()
        self.view_level.addItems(['全部', *diagnostics.LEVELS])
        self.view_level.currentIndexChanged.connect(self.refresh_log)
        row.addWidget(self.view_level)
        self.view_module = QComboBox()
        self.view_module.addItems(['全部模块', 'ui', 'main', 'editing', 'rendering', 'formats', 'images'])
        self.view_module.currentIndexChanged.connect(self.refresh_log)
        row.addWidget(self.view_module)
        row.addWidget(button('刷新', self.refresh_log))
        page.addLayout(row)
        self.log_table = QTableWidget(0, 4)
        self.log_table.setHorizontalHeaderLabels(['级别', '事件', '模块 / 来源', '操作 ID'])
        self.log_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.log_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        page.addWidget(self.log_table, 1)
        page.addWidget(label('仅查看最新日志分卷的末尾，最多 300 条；完整事件请导出开发者报告。', muted=True))
        page = self.page('调用跟踪', '记录函数关系、线程和耗时，可能影响流畅度。不会记录参数、返回值或笔记正文。')
        page.addWidget(label('跟踪范围（不勾选表示全部应用模块）'))
        self.modules = {}
        module_grid = QGridLayout()
        for name, text in [('ui','笔记库与界面'),('main','编辑器'),('editing','编辑'),
                           ('rendering','渲染'),('formats','文件格式'),('images','图片')]:
            box = QCheckBox(text)
            box.setChecked(name in diagnostics.status().get('modules', []))
            self.modules[name] = box
            index = len(self.modules)-1
            module_grid.addWidget(box, index//2, index%2)
        page.addLayout(module_grid)
        self.duration = QComboBox()
        for text, value in [('5 分钟（推荐）',300),('1 分钟',60),('10 分钟',600)]:
            self.duration.addItem(text, value)
        page.addWidget(label('本次采集时长（到时自动停止）'))
        page.addWidget(self.duration)
        self.capture_state = label('')
        page.addWidget(self.capture_state)
        self.toggle = button('开始跟踪', self.toggle_detailed, primary=True)
        self.toggle.setObjectName('diagnosticsToggle')
        page.addWidget(self.toggle)
        page.addStretch()
        page.addWidget(label('关闭工具窗口后仍继续采集。主窗口会显示状态和停止按钮；下次启动不会恢复采集。', muted=True))
        page = self.page('线程快照', '在当前时刻记录已接入的应用线程位置，用于分析卡住的操作。')
        self.snapshot_result = label('尚未记录快照')
        page.addWidget(self.snapshot_result)
        page.addWidget(button('记录当前线程快照', self.snapshot, primary=True))
        page.addStretch()
        page.addWidget(label('快照写入开发者日志，可在开发者报告的 stacks.json 中查看。', muted=True))
        page = self.page('报告导出', '导出当前会话，便于开发者离线分析。不会自动上传。')
        page.addWidget(label('包含：常规与调试事件、已采集的函数关系、线程快照、操作汇总、采集配置及完整性统计。\n\n'
            'ZIP 内含 summary.html、events.jsonl、operations.json、stacks.json、manifest.json 和原始日志分卷。\n\n'
            '不包含：原始崩溃文件、笔记、截图、环境变量或问题说明。\n\n'
            '函数与线程信息可能反映使用过程。导出后请先检查，再自行反馈。'))
        page.addStretch()
        page.addWidget(button('导出开发者报告…', self.export, primary=True))
        page = self.page('存储管理', '日志按文件轮转，自动清理已退出实例的旧记录。')
        page.addWidget(label('单文件约 10 MiB；常规日志预算约 100 MiB。\n同时运行的其他实例受保护，总占用可能暂时超过预算。\n原始崩溃文件只保留在本机，不加入导出包。'))
        page.addWidget(button('打开日志文件夹', diagnostics.open_log_directory))
        page.addStretch()
        page.addWidget(button('清理日志…', self.clear))
        row = QHBoxLayout()
        self.remember = QCheckBox('下次启动保留开发者入口')
        settings = QSettings('NotabilityEditor', 'Display')
        self.remember.setChecked(settings.value('developer/remember', False, type=bool))
        self.remember.toggled.connect(self.remember_mode)
        row.addWidget(self.remember)
        row.addStretch()
        row.addWidget(button('关闭', self.close))
        outer.addLayout(row)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)
        self.navigation.setCurrentRow(0)
        self.refresh()

    def page(self, title, subtitle):
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(2, 8, 12, 10)
        layout.setSpacing(14)
        layout.addWidget(label(title, heading=True))
        layout.addWidget(label(subtitle, muted=True))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        self.pages.addWidget(scroll)
        return layout

    def remember_mode(self, checked):
        diagnostics.require_developer()
        settings = QSettings('NotabilityEditor', 'Display')
        settings.setValue('developer/remember', checked)
        settings.sync()

    def page_changed(self, index):
        if index == 1 and hasattr(self, 'log_table'): self.refresh_log()

    def apply_level(self):
        diagnostics.set_level(self.level.currentData())
        self.refresh()

    def refresh(self):
        if not diagnostics.developer_enabled():
            self.close()
            return
        data = diagnostics.status()
        enabled = diagnostics.detailed_enabled()
        self.toggle.setText('停止跟踪' if enabled else '开始跟踪')
        self.duration.setEnabled(not enabled)
        for box in self.modules.values(): box.setEnabled(not enabled)
        self.capture_state.setText(f"正在采集 · 已运行 {data['capture_elapsed']:.0f} 秒 · 剩余 {data['capture_remaining']:.0f} 秒"
                                  if enabled else '未采集 · 常规日志保持运行')
        self.state.setText(f"{'● 函数跟踪运行中' if enabled else '● 常规日志运行中'}\n\n"
            f"会话时长   {data.get('elapsed_seconds',0):.0f} 秒\n"
            f"日志体积   {data.get('bytes_written',0)/1048576:.2f} MiB\n"
            f"写入事件   {data.get('written',0)}\n"
            f"采集阈值   {diagnostics.current_level()}\n\n"
            f"溢出丢弃   {data.get('dropped',0)+data.get('control_dropped',0)}    "
            f"写入失败   {data.get('write_errors',0)}\n"
            f"主动限流   {data.get('sampled',0)}    按配置过滤   {data.get('filtered',0)}\n"
            f"重复合并   {data.get('coalesced',0)}    待写入   {data.get('pending',0)}")
        if self.navigation.currentRow() == 0:
            recent = [r for r in diagnostics.recent_events(100) if r.get('level') in {'ERROR','CRITICAL'}]
            self.recent_errors.setText('最新日志片段：'+('、'.join(r.get('error_type',r['event']) for r in recent[-3:]) if recent else '未见错误事件'))

    def toggle_detailed(self):
        try:
            if diagnostics.detailed_enabled(): diagnostics.stop_detailed()
            else:
                diagnostics.configure('troubleshoot', diagnostics.current_level(),
                    [name for name, box in self.modules.items() if box.isChecked()])
                diagnostics.start_detailed(self.duration.currentData())
            self.refresh()
        except (RuntimeError, PermissionError):
            QMessageBox.warning(self, '无法开始跟踪', '请确认开发者模式已开启，并关闭其他分析器后重试。')

    def snapshot(self):
        diagnostics.dump_stacks()
        self.snapshot_result.setText('已记录当前快照，可导出开发者报告查看。')

    def refresh_log(self):
        if not hasattr(self, 'log_table'): return
        records = diagnostics.recent_events()
        threshold = self.view_level.currentText()
        module = self.view_module.currentText()
        records = [r for r in records if (threshold == '全部' or diagnostics.LEVELS.get(r.get('level'),0) >= diagnostics.LEVELS[threshold])
            and (module == '全部模块' or str(r.get('module',r.get('source',''))).startswith(module))]
        self.log_table.setRowCount(len(records))
        for row, record in enumerate(records):
            for column, key in enumerate(['level','event','module','operation_id']):
                self.log_table.setItem(row,column,QTableWidgetItem(str(record.get(key,''))))

    def export(self):
        diagnostics.require_developer()
        path, _ = QFileDialog.getSaveFileName(self, '保存开发者报告', 'NotabilityEditor-developer-report.zip', 'ZIP (*.zip)')
        if path:
            try:
                diagnostics.export_bundle(path)
                QMessageBox.information(self, '报告已保存', '可以解压查看 summary.html。报告不会自动上传。')
            except (OSError, RuntimeError):
                QMessageBox.warning(self, '导出失败', '请检查目录权限和剩余空间，然后重试。')

    def clear(self):
        diagnostics.require_developer()
        if QMessageBox.question(self, '清理日志', '停止跟踪并清理本次及已退出实例的日志？其他运行实例和原始崩溃文件会保留。') == QMessageBox.StandardButton.Yes:
            try:
                diagnostics.clear_logs()
                self.refresh()
            except OSError:
                QMessageBox.warning(self, '清理失败', '部分日志无法删除，请检查目录权限。')

    def closeEvent(self, event):
        self.timer.stop()
        super().closeEvent(event)

    def done(self, result):
        self.timer.stop()
        super().done(result)

    def showEvent(self, event):
        self.timer.start(1000)
        super().showEvent(event)


def show_diagnostics(owner):
    diagnostics.require_developer()
    dialog = getattr(owner, '_developer_dialog', None)
    if dialog is None:
        dialog = owner._developer_dialog = DiagnosticDialog(owner)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()


def install_settings(owner, menu):
    settings = owner.color_settings
    diagnostics.restore_user_level(settings)
    diagnostics.restore_developer(settings)
    levels = menu.addMenu('日志等级')
    group = QActionGroup(owner)
    group.setExclusive(True)
    owner.user_log_level_actions = {}
    for value in diagnostics.LEVELS:
        action = levels.addAction(value+'（默认）' if value == 'INFO' else value)
        action.setCheckable(True)
        action.setChecked(value == diagnostics.user_level())
        action.setToolTip('控制常规日志等级，不会开启开发者模式或函数跟踪。')
        group.addAction(action)
        owner.user_log_level_actions[value] = action
        action.triggered.connect(lambda checked=False, level=value: diagnostics.set_user_level(level, settings))
    owner.feedback_action = owner.action(menu, '帮助与反馈…', lambda: FeedbackDialog(owner).exec())
    owner.developer_action = owner.action(menu, '开发者模式', lambda checked=False: change_mode())
    owner.developer_action.setCheckable(True)
    owner.developer_action.setChecked(diagnostics.developer_enabled())
    owner.developer_tools_action = owner.action(menu, '开发者工具…', lambda: show_diagnostics(owner))
    owner.developer_tools_action.setVisible(diagnostics.developer_enabled())
    # Keep the stop control visible even when full screen hides the status bar.
    owner._diagnostic_indicator = QWidget(owner)
    owner._diagnostic_indicator.setObjectName('diagnosticCaptureIndicator')
    owner._diagnostic_indicator.setStyleSheet('QWidget#diagnosticCaptureIndicator{background:#eaf1ff;border:1px solid #a8bff5;border-radius:8px} QLabel{color:#244a91} QPushButton{padding:4px 10px}')
    row = QHBoxLayout(owner._diagnostic_indicator)
    row.setContentsMargins(12, 5, 8, 5)
    text = QLabel()
    row.addWidget(text)
    row.addWidget(button('停止', diagnostics.stop_detailed))
    owner._diagnostic_indicator.hide()
    def refresh():
        active = diagnostics.detailed_enabled()
        owner.developer_tools_action.setVisible(diagnostics.developer_enabled())
        owner.developer_action.setChecked(diagnostics.developer_enabled())
        indicator = owner._diagnostic_indicator
        indicator.setVisible(active)
        if active:
            state = diagnostics.status()
            text.setText(f"开发者采集中 · {state['capture_elapsed']:.0f} 秒")
            indicator.adjustSize()
            indicator.move(max(8, owner.width()-indicator.width()-18), max(8, owner.height()-indicator.height()-28))
            indicator.raise_()
    def change_mode():
        enabled = owner.developer_action.isChecked()
        if enabled:
            answer = QMessageBox.question(owner, '开启开发者模式',
                '将显示日志、调用跟踪和存储管理工具。开启模式不会开始采集；详细跟踪需单独启动，可能影响性能。\n这是本机功能开关，不是账户权限。',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel)
            if answer != QMessageBox.StandardButton.Yes:
                owner.developer_action.setChecked(False)
                return
        diagnostics.set_developer(enabled, settings=settings)
        if not enabled:
            dialog = getattr(owner, '_developer_dialog', None)
            if dialog:
                dialog.close()
                dialog.deleteLater()
                owner._developer_dialog = None
        refresh()
    owner._diagnostic_indicator_timer = QTimer(owner)
    owner._diagnostic_indicator_timer.timeout.connect(refresh)
    owner._diagnostic_indicator_timer.start(1000)
    refresh()
