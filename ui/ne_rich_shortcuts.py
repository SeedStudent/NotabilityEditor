"""Persistent preferences for shortcuts that apply only inside the note editor."""
import re
import sys
from PyQt6.QtCore import QSettings, Qt
from PyQt6.QtGui import QKeySequence
from PyQt6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QHBoxLayout, QLabel,
    QMessageBox, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ui.ne_rich_shortcut_data import (
    EDITOR_DEFAULT_BINDINGS_VERSION, EDITOR_SPECS,
    LEGACY_EDITOR_DEFAULTS, default_editor_bindings,
)
from ui.ne_shortcuts import RecordButton, key_from_event

MAX_EDITOR_SHORTCUTS = 4


def normalize_editor_shortcut(text):
    if not text:
        return ''
    return QKeySequence.fromString(
        text, QKeySequence.SequenceFormat.PortableText
    ).toString(QKeySequence.SequenceFormat.PortableText)


def validate_editor_shortcut(text):
    value = normalize_editor_shortcut(text)
    if not value:
        return ''
    parts = value.split('+')
    if len(parts) > 2:
        raise ValueError('编辑器快捷键最多使用两个按键')
    if len(parts) == 1 and not re.fullmatch(r'F(?:[1-9]|1\d|2[0-4])', parts[0]):
        raise ValueError('字母和符号快捷键需要配合 Ctrl 或 Alt')
    reserved = {
        'Ctrl+Q', 'Ctrl+Tab', 'Ctrl+Space', 'Ctrl+Alt+Esc'
    } if sys.platform == 'darwin' else {
        'Alt+F4', 'Ctrl+Alt+Delete', 'Meta+L'
    }
    # Ctrl+Tab is the intended editor-mode shortcut. It is locally routed and
    # does not compete with a macOS application-level Ctrl+Q command.
    reserved.discard(value)
    if value in reserved:
        raise ValueError('该组合键由操作系统保留')
    return value


def normalize_editor_binding(binding):
    values = []
    for item in str(binding or '').split(';'):
        value = normalize_editor_shortcut(item)
        if value and value not in values:
            values.append(value)
    return ';'.join(values)


def validate_editor_binding(binding):
    values = [
        validate_editor_shortcut(item)
        for item in str(binding or '').split(';')
        if item
    ]
    if len(values) > MAX_EDITOR_SHORTCUTS:
        raise ValueError(
            f'每个便签编辑器操作最多保留 {MAX_EDITOR_SHORTCUTS} 个快捷键'
        )
    if len(values) != len(set(values)):
        raise ValueError('同一操作不能重复绑定相同快捷键')
    return ';'.join(values)


def migrate_editor_defaults(settings):
    try:
        version = int(settings.value('editor_shortcuts/default_version', 1))
    except (TypeError, ValueError):
        version = 1
    if version >= EDITOR_DEFAULT_BINDINGS_VERSION:
        return
    defaults = default_editor_bindings()
    for key, old_defaults in LEGACY_EDITOR_DEFAULTS.items():
        stored = settings.value('editor_shortcuts/' + key, None)
        normalized = None if stored is None else normalize_editor_binding(str(stored))
        if stored is None or normalized in tuple(
                normalize_editor_binding(value) for value in old_defaults):
            settings.setValue('editor_shortcuts/' + key, defaults[key])
    settings.setValue(
        'editor_shortcuts/default_version', EDITOR_DEFAULT_BINDINGS_VERSION
    )
    settings.sync()


class RichEditorShortcutManager:
    """Load, validate and apply dialog-local shortcuts without touching globals."""

    def __init__(self, editor):
        self.editor = editor
        self.settings = QSettings('NotabilityEditor', 'NotabilityEditor')
        migrate_editor_defaults(self.settings)
        self.specs = EDITOR_SPECS
        self.bindings = {}
        defaults = default_editor_bindings()
        for key in self.specs:
            stored = self.settings.value('editor_shortcuts/' + key, None)
            if stored is None:
                value = defaults[key]
            else:
                try:
                    value = validate_editor_binding(str(stored))
                except ValueError:
                    value = defaults[key]
            conflict = self.conflict(key, value, self.bindings)
            if conflict:
                fallback = defaults[key]
                value = '' if self.conflict(key, fallback, self.bindings) else fallback
            self.bindings[key] = value

    def conflict(self, key, value, bindings=None):
        values = set(normalize_editor_binding(value).split(';'))
        values.discard('')
        if not values:
            return None
        bindings = self.bindings if bindings is None else bindings
        for other, current in bindings.items():
            current_values = set(normalize_editor_binding(current).split(';'))
            current_values.discard('')
            if other != key and values & current_values:
                return other
        return None

    def candidate(self, key, value):
        value = validate_editor_binding(value)
        conflict = self.conflict(key, value)
        if conflict:
            raise ValueError('已被“' + self.specs[conflict][1] + '”使用')
        return value

    def apply(self):
        if self.editor is None:
            return
        for key, value in self.bindings.items():
            action = self.editor.shortcut_actions.get(key)
            if action is None:
                continue
            action.setShortcuts([
                QKeySequence.fromString(
                    item, QKeySequence.SequenceFormat.PortableText
                )
                for item in value.split(';') if item
            ])
            action.setShortcutContext(
                Qt.ShortcutContext.WidgetWithChildrenShortcut
            )
            if action not in self.editor.actions():
                self.editor.addAction(action)

    def validate(self, bindings):
        cleaned = {}
        for key in self.specs:
            value = validate_editor_binding(bindings.get(key, ''))
            conflict = self.conflict(key, value, cleaned)
            if conflict:
                raise ValueError(
                    '“' + self.specs[key][1] + '”与“'
                    + self.specs[conflict][1] + '”快捷键冲突'
                )
            cleaned[key] = value
        return cleaned

    def save(self, bindings):
        cleaned = self.validate(bindings)
        for key, value in cleaned.items():
            self.settings.setValue('editor_shortcuts/' + key, value)
        self.settings.setValue(
            'editor_shortcuts/default_version', EDITOR_DEFAULT_BINDINGS_VERSION
        )
        self.settings.sync()
        self.bindings = cleaned
        self.apply()


def display_editor_binding(binding):
    values = [
        QKeySequence.fromString(
            item, QKeySequence.SequenceFormat.PortableText
        ).toString(QKeySequence.SequenceFormat.NativeText)
        for item in normalize_editor_binding(binding).split(';') if item
    ]
    return ' / '.join(values) if values else '未设置'


class EditorShortcutPreferencesWidget(QWidget):
    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.manager = manager
        self.bindings = dict(manager.bindings)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(12)
        title = QLabel('便签编辑器快捷键偏好')
        title.setStyleSheet('font-size:18px;font-weight:700;color:#172033;')
        layout.addWidget(title)
        hint = QLabel(
            '这些是便签 Markdown 编辑框的局部快捷键，不影响画布工具和文档全局快捷键。每项最多两个按键；'
            f'每个操作最多保存 {MAX_EDITOR_SHORTCUTS} 个快捷键；同一编辑器内不能重复，'
            '画布快捷键可在不同作用域继续使用。'
        )
        hint.setWordWrap(True)
        hint.setStyleSheet('color:#64748b;')
        layout.addWidget(hint)
        self.detail = QLabel(self)
        self.detail.setWordWrap(True)
        self.detail.setStyleSheet(
            'color:#475569;background:#f8fafc;border:1px solid #e2e8f0;'
            'border-radius:6px;padding:8px;'
        )
        layout.addWidget(self.detail)
        self.tree = QTreeWidget(self)
        self.tree.setHeaderLabels(['操作', '当前快捷键'])
        self.tree.setRootIsDecorated(True)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.rows = {}
        groups = {}
        for key, (category, label, _) in manager.specs.items():
            if category not in groups:
                groups[category] = QTreeWidgetItem(self.tree, [category, ''])
            row = QTreeWidgetItem(
                groups[category],
                [label, display_editor_binding(self.bindings[key])],
            )
            row.setData(0, Qt.ItemDataRole.UserRole, key)
            self.rows[key] = row
        self.tree.expandAll()
        self.tree.setColumnWidth(0, 330)
        self.tree.setCurrentItem(self.rows['source_mode'])
        self.tree.currentItemChanged.connect(self.update_detail)
        self.update_detail()
        layout.addWidget(self.tree, 1)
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
        restore = QPushButton('恢复便签编辑器默认')
        restore.clicked.connect(self.restore_defaults)
        edit.addWidget(restore)
        edit.addStretch()
        layout.addLayout(edit)

    def update_detail(self, *_):
        key = self.selected()
        if key is None:
            self.detail.setText('请选择一个便签编辑器操作查看说明。')
            return
        category, label, default = self.manager.specs[key]
        self.detail.setText(
            f'操作：{label}\n分类：{category}\n作用范围：便签 Markdown 编辑器（局部）\n'
            f'当前绑定：{display_editor_binding(self.bindings[key])}　默认：{display_editor_binding(default)}\n'
            f'每个快捷键最多两个按键；每个操作最多 {MAX_EDITOR_SHORTCUTS} 个别名。'
        )

    def selected(self):
        item = self.tree.currentItem()
        return item.data(0, Qt.ItemDataRole.UserRole) if item else None

    def assign(self, shortcut):
        key = self.selected()
        if key is None:
            QMessageBox.information(self, '请选择操作', '请先选择一个具体快捷键。')
            return
        try:
            value = self.manager.candidate(key, shortcut)
        except ValueError as exc:
            QMessageBox.warning(self, '无法设置快捷键', str(exc))
            return
        self.bindings[key] = value
        self.rows[key].setText(1, display_editor_binding(value))
        self.update_detail()

    def assign_additional(self, shortcut):
        key = self.selected()
        if key is None:
            QMessageBox.information(self, '请选择操作', '请先选择一个具体快捷键。')
            return
        try:
            value = normalize_editor_shortcut(shortcut)
            if not value:
                return
            values = [
                item for item in normalize_editor_binding(
                    self.bindings[key]
                ).split(';') if item
            ]
            if value in values:
                return
            if len(values) >= MAX_EDITOR_SHORTCUTS:
                raise ValueError(
                    f'每个操作最多保留 {MAX_EDITOR_SHORTCUTS} 个快捷键'
                )
            combined = ';'.join(values + [value])
            combined = self.manager.candidate(key, combined)
        except ValueError as exc:
            QMessageBox.warning(self, '无法添加快捷键', str(exc))
            return
        self.bindings[key] = combined
        self.rows[key].setText(1, display_editor_binding(combined))
        self.update_detail()

    def remove_last(self):
        key = self.selected()
        if key is None:
            return
        values = [
            item for item in normalize_editor_binding(
                self.bindings[key]
            ).split(';') if item
        ]
        self.bindings[key] = ';'.join(values[:-1])
        self.rows[key].setText(
            1, display_editor_binding(self.bindings[key])
        )
        self.update_detail()

    def restore_defaults(self):
        self.bindings = default_editor_bindings()
        for key, row in self.rows.items():
            row.setText(1, display_editor_binding(self.bindings[key]))
        self.update_detail()

    def save(self):
        try:
            self.manager.save(self.bindings)
        except ValueError as exc:
            QMessageBox.warning(self, '无法保存快捷键', str(exc))
            return False
        return True


class EditorShortcutsDialog(QDialog):
    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.setWindowTitle('便签编辑器快捷键偏好')
        self.resize(640, 620)
        layout = QVBoxLayout(self)
        self.prefs = EditorShortcutPreferencesWidget(manager, self)
        layout.addWidget(self.prefs)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Save).setText('保存')
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def __getattr__(self, name):
        prefs = self.__dict__.get('prefs')
        if prefs is not None:
            return getattr(prefs, name)
        raise AttributeError(name)

    def save(self):
        if self.prefs.save():
            self.accept()


def show_editor_shortcuts(editor, manager):
    EditorShortcutsDialog(manager, editor).exec()
