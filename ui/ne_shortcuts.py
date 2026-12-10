"""Shortcut recording, conflict checks, QSettings persistence and QAction binding."""
import sys
from PyQt6.QtCore import Qt, QSettings
from PyQt6.QtGui import QKeySequence
from PyQt6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
                             QTreeWidget, QTreeWidgetItem, QMessageBox, QDialogButtonBox,
                             QAbstractItemView, QTabWidget, QWidget)
from ui.ne_shortcut_data import (
    DEFAULT_BINDINGS_VERSION, LEGACY_DEFAULTS, MAX_SHORTCUTS_PER_ACTION, SPECS,
    TOOLBAR_SHORTCUT_ORDER, conflicting, default_bindings,
)
from ui.ne_ui import add_dialog_header, add_dialog_hint

SCOPE_NAMES = {
    'global': '画布和文档窗口',
    'ink': '编辑区笔迹焦点',
    'page_normal': '页面侧栏普通模式',
    'page_batch': '页面批量选择模式',
}


def normalize(text):
    if not text:
        return ''
    seq = QKeySequence.fromString(text, QKeySequence.SequenceFormat.PortableText)
    return seq.toString(QKeySequence.SequenceFormat.PortableText)


def normalize_binding(binding):
    return ';'.join(filter(None, (normalize(item) for item in binding.split(';'))))


def display_binding(binding):
    return ' / '.join(QKeySequence.fromString(item, QKeySequence.SequenceFormat.PortableText)
                      .toString(QKeySequence.SequenceFormat.NativeText)
                      for item in binding.split(';') if item)


def key_from_event(event):
    if event.key() in (Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt,
                       Qt.Key.Key_Meta, Qt.Key.Key_unknown):
        return ''
    return QKeySequence(event.keyCombination()).toString(QKeySequence.SequenceFormat.PortableText)


def find_conflict(bindings, key, binding):
    new = set(filter(None, normalize_binding(binding).split(';')))
    if not new:
        return None
    for other, value in bindings.items():
        if other != key and conflicting(key, other) and new.intersection(normalize_binding(value).split(';')):
            return other
    return None


def migrate_default_bindings(settings):
    """Move untouched legacy defaults to the left-hand layout.

    User-customized values are preserved. Only values that still exactly match
    the previous shipped default are migrated.
    """
    try:
        version = int(settings.value('shortcuts/default_bindings_version', 1))
    except (TypeError, ValueError):
        version = 1
    if version >= DEFAULT_BINDINGS_VERSION:
        return
    current_defaults = default_bindings()
    for key, old_defaults in LEGACY_DEFAULTS.items():
        if not isinstance(old_defaults, tuple):
            old_defaults = (old_defaults,)
        stored = settings.value('shortcuts/' + key, None)
        normalized = None if stored is None else normalize_binding(str(stored))
        if stored is None or normalized in tuple(
                normalize_binding(value) for value in old_defaults):
            settings.setValue('shortcuts/' + key, current_defaults[key])
    settings.setValue('shortcuts/default_bindings_version', DEFAULT_BINDINGS_VERSION)
    settings.sync()


class ShortcutManager:
    def __init__(self, owner):
        self.owner = owner
        self.settings = QSettings('NotabilityEditor', 'NotabilityEditor')
        migrate_default_bindings(self.settings)
        self.bindings = {key: normalize_binding(value)
                         for key, value in default_bindings().items()}
        for key in SPECS:
            value = self.settings.value('shortcuts/' + key, None)
            if value is not None:
                self.bindings[key] = normalize_binding(str(value))
        # New defaults yield to existing bindings in the same focus scope.
        for key in ('shape','tape','ink_copy','ink_paste'):
            if (self.settings.value('shortcuts/'+key, None) is None
                    and find_conflict(self.bindings, key, self.bindings[key])):
                self.bindings[key] = ''
        # Safeguard imported or manually modified registry values.
        for key in SPECS:
            if find_conflict(self.bindings, key, self.bindings[key]):
                self.bindings[key] = normalize_binding(SPECS[key][2])

    def matches(self, name, event):
        entered = key_from_event(event)
        return bool(entered and entered in normalize_binding(self.bindings[name]).split(';'))

    def apply(self):
        owner = self.owner
        actions = {
            'fullscreen': owner.fullscreen_action,
            'open': owner.open_action, 'save': owner.save_action,
            'save_as': owner.save_as_action, 'pdf_note': owner.pdf_note_action, 'export_pdf': owner.export_pdf_action,
            'export_note': owner.export_note_action,
            'undo': owner.undo_action, 'redo': owner.redo_action,
            'previous': owner.previous_action, 'next': owner.next_action,
            'zoom_in': owner.zoom_in_action, 'zoom_out': owner.zoom_out_action,
            'fit': owner.fit_action, 'goto': owner.goto_action,
            'sidebar': owner.page_toggle_action, 'help': owner.help_action,
        }
        actions.update({key: owner.tools[key] for key in TOOLBAR_SHORTCUT_ORDER})
        if hasattr(owner, 'insert_image_action'):
            actions['insert_image'] = owner.insert_image_action
        if hasattr(owner, 'tape_reveal_action'):
            actions['tape_reveal'] = owner.tape_reveal_action
        for name, action in actions.items():
            shortcuts = [QKeySequence.fromString(s, QKeySequence.SequenceFormat.PortableText)
                         for s in self.bindings[name].split(';') if s]
            action.setShortcuts(shortcuts)
            # Software shortcuts must never become OS-global hotkeys. They are
            # only active while this application window has focus.
            action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
            if action not in owner.actions():
                owner.addAction(action)
        owner.editor_panel.page_button.setToolTip('页面管理（' + (display_binding(self.bindings['sidebar']) or '未分配') + '）')
        if hasattr(owner.editor_panel, 'refresh_shortcut_hints'):
            owner.editor_panel.refresh_shortcut_hints()

    def validate(self, bindings):
        cleaned = {}
        for name in SPECS:
            value = normalize_binding(bindings.get(name, ''))
            values = [item for item in value.split(';') if item]
            if len(values) > MAX_SHORTCUTS_PER_ACTION:
                raise ValueError(
                    f'“{SPECS[name][1]}”最多保留 {MAX_SHORTCUTS_PER_ACTION} 个快捷键'
                )
            if len(values) != len(set(values)):
                raise ValueError(f'“{SPECS[name][1]}”包含重复快捷键')
            conflict = find_conflict(cleaned, name, value)
            if conflict:
                raise ValueError(
                    f'“{SPECS[name][1]}”与“{SPECS[conflict][1]}”快捷键冲突'
                )
            cleaned[name] = value
        return cleaned

    def save(self, bindings):
        cleaned = self.validate(bindings)
        for name, value in cleaned.items():
            self.settings.setValue('shortcuts/' + name, value)
        self.settings.sync()
        self.bindings = cleaned
        self.apply()


class RecordButton(QPushButton):
    def __init__(self, callback, parent=None, idle_text='录制快捷键'):
        super().__init__(idle_text, parent)
        self.callback = callback
        self.recording = False
        self.idle_text = idle_text
        self.clicked.connect(self.start_recording)

    def start_recording(self):
        self.recording = True
        self.setText('请按下组合键…（Esc 取消）')
        self.setFocus(Qt.FocusReason.OtherFocusReason)

    def keyPressEvent(self, event):
        if not self.recording:
            return super().keyPressEvent(event)
        if event.key() == Qt.Key.Key_Escape:
            self.stop_recording()
            event.accept(); return
        value = key_from_event(event)
        if value:
            self.stop_recording()
            self.callback(value)
        event.accept()

    def keyReleaseEvent(self, event):
        if self.recording:
            event.accept(); return
        super().keyReleaseEvent(event)

    def stop_recording(self):
        self.recording = False
        self.setText(self.idle_text)


class ShortcutsDialog(QDialog):
    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.manager = manager
        self.bindings = dict(manager.bindings)
        self.setWindowTitle('自定义操作与快捷键')
        self.resize(760, 780)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(13)
        add_dialog_header(layout, '自定义快捷键', '选中操作后点击“录制快捷键”，直接按下新组合键。')
        add_dialog_hint(layout, f'修改在点击“保存”后生效，重启后继续保留。两个分页可分别恢复各自默认值。可为一个操作添加最多 {MAX_SHORTCUTS_PER_ACTION} 个快捷键；同一作用范围内不能重复，不同作用范围可以复用。Escape 取消录制。')
        global_page = QWidget(self)
        global_layout = QVBoxLayout(global_page)
        global_layout.setContentsMargins(0, 0, 0, 0)
        self.detail = QLabel(global_page)
        self.detail.setWordWrap(True)
        self.detail.setStyleSheet('color:#475569;background:#f8fafc;border:1px solid #e2e8f0;border-radius:6px;padding:8px;')
        global_layout.addWidget(self.detail)
        self.tree = QTreeWidget(global_page)
        self.tree.setHeaderLabels(['操作', '当前快捷键'])
        self.tree.setRootIsDecorated(True)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.rows = {}
        groups = {}
        for key, (category, label, _, _) in SPECS.items():
            if category not in groups:
                groups[category] = QTreeWidgetItem(self.tree, [category, ''])
            row = QTreeWidgetItem(groups[category], [label, display_binding(self.bindings[key]) or '未设置'])
            row.setData(0, Qt.ItemDataRole.UserRole, key)
            self.rows[key] = row
        self.tree.expandAll()
        self.tree.setColumnWidth(0, 390)
        self.tree.setCurrentItem(self.rows['open'])
        self.tree.currentItemChanged.connect(self.update_detail)
        self.update_detail()
        global_layout.addWidget(self.tree, 1)
        edit = QHBoxLayout()
        self.record = RecordButton(self.assign, self, '替换快捷键')
        edit.addWidget(self.record)
        self.append = RecordButton(self.assign_additional, self, '添加备用键')
        edit.addWidget(self.append)
        clear = QPushButton('清除当前绑定')
        clear.clicked.connect(lambda: self.assign(''))
        edit.addWidget(clear)
        remove = QPushButton('删除最后一项')
        remove.clicked.connect(self.remove_last)
        edit.addWidget(remove)
        restore = QPushButton('恢复画布与文档默认')
        restore.clicked.connect(self.restore_all)
        edit.addWidget(restore)
        edit.addStretch()
        global_layout.addLayout(edit)
        self.tabs = QTabWidget(self)
        self.tabs.addTab(global_page, '画布与文档')
        self.tabs.setTabToolTip(0, '画布工具、文件、页面和文档快捷键；只重置本页默认值')
        from ui.ne_rich_shortcuts import EditorShortcutPreferencesWidget, RichEditorShortcutManager
        self.editor_prefs = EditorShortcutPreferencesWidget(RichEditorShortcutManager(None), self)
        self.tabs.addTab(self.editor_prefs, '便签编辑器')
        self.tabs.setTabToolTip(1, '便签 Markdown 编辑框局部快捷键；只重置本页默认值')
        layout.addWidget(self.tabs, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText('保存')
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        buttons.accepted.connect(self.accept_changes)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def update_detail(self, *_):
        key = self.selected()
        if key is None:
            self.detail.setText('请选择一个具体操作查看作用范围和当前绑定。')
            return
        category, label, default, context = SPECS[key]
        self.detail.setText(
            f'操作：{label}\n作用范围：{SCOPE_NAMES.get(context, context)}\n'
            f'当前绑定：{display_binding(self.bindings[key])}　默认：{display_binding(default) or "未设置"}\n'
            '不同作用范围可以复用同一快捷键；同一作用范围内不可重复。'
        )

    def selected(self):
        item = self.tree.currentItem()
        return item.data(0, Qt.ItemDataRole.UserRole) if item else None

    def assign(self, shortcut):
        key = self.selected()
        if key is None:
            QMessageBox.information(self, '请选择操作', '请先选中列表中的具体操作。')
            return
        shortcut = normalize(shortcut)
        reserved = ('Ctrl+Q', 'Ctrl+Tab', 'Ctrl+Space', 'Ctrl+Alt+Esc') if sys.platform == 'darwin' else ('Alt+F4', 'Ctrl+Alt+Delete', 'Meta+L')
        if shortcut in reserved:
            QMessageBox.warning(self, '系统保留快捷键', '该组合键由操作系统保留，请选择其他按键。')
            return
        conflict = find_conflict(self.bindings, key, shortcut)
        if conflict:
            QMessageBox.warning(self, '快捷键冲突',
                                f'“{shortcut}”已被“{SPECS[conflict][1]}”使用。\n请先为该操作设置其他按键或清除绑定。')
            return
        self.bindings[key] = shortcut
        self.rows[key].setText(1, display_binding(shortcut) or '未设置')
        self.update_detail()

    def assign_additional(self, shortcut):
        key = self.selected()
        if key is None:
            QMessageBox.information(self, '请选择操作', '请先选中列表中的具体操作。')
            return
        shortcut = normalize(shortcut)
        if not shortcut:
            return
        values = [value for value in self.bindings[key].split(';') if value]
        if shortcut in values:
            return
        if len(values) >= MAX_SHORTCUTS_PER_ACTION:
            QMessageBox.information(self, '快捷键已满', f'每个操作最多保留 {MAX_SHORTCUTS_PER_ACTION} 个快捷键。')
            return
        conflict = find_conflict(self.bindings, key, shortcut)
        if conflict:
            QMessageBox.warning(
                self, '快捷键冲突',
                f'“{shortcut}”已被“{SPECS[conflict][1]}”使用。\n请先调整该操作的绑定。',
            )
            return
        self.bindings[key] = ';'.join(values + [shortcut])
        self.rows[key].setText(1, display_binding(self.bindings[key]))
        self.update_detail()

    def remove_last(self):
        key = self.selected()
        if key is None:
            return
        values = [value for value in self.bindings[key].split(';') if value]
        self.bindings[key] = ';'.join(values[:-1])
        self.rows[key].setText(1, display_binding(self.bindings[key]) or '未设置')
        self.update_detail()

    def restore_all(self):
        self.bindings = default_bindings()
        for key, row in self.rows.items():
            row.setText(1, display_binding(self.bindings[key]) or '未设置')
        self.update_detail()

    def accept_changes(self):
        try:
            global_bindings = self.manager.validate(self.bindings)
            editor_bindings = self.editor_prefs.manager.validate(
                self.editor_prefs.bindings
            )
        except ValueError as exc:
            QMessageBox.warning(self, '快捷键冲突', str(exc))
            return
        self.manager.save(global_bindings)
        self.editor_prefs.manager.save(editor_bindings)
        self.accept()


def show_shortcuts(owner):
    ShortcutsDialog(owner.shortcut_manager, owner).exec()
