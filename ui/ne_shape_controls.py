"""Shape controls share the editor's palette, shortcuts and undo model."""
import json

from PyQt6.QtCore import Qt, QSize, QRect
from PyQt6.QtGui import QActionGroup, QColor, QPainter
from PyQt6.QtWidgets import (
    QLabel, QDoubleSpinBox, QToolButton, QColorDialog, QWidget,
    QHBoxLayout, QDialog, QVBoxLayout, QListWidget, QListWidgetItem,
    QDialogButtonBox, QGridLayout, QScrollArea, QStackedWidget, QTabBar,
    QStyledItemDelegate, QStyleOptionViewItem,
)
from editing.ne_shape_tools import SHAPES
from ui.ne_colors import ColorPalette


DEFAULT_FAVORITES = ('line', 'dashed_line', 'rectangle', 'triangle')
MAX_RECENT = 7
MAX_DIRECT = 7
SHAPE_CATEGORIES = (
    ('数学图形', ('axes', 'axes_simple', 'parabola', 'hyperbola')),
    ('线条图形', ('line', 'dashed_line', 'wavy_line', 'arc')),
    ('箭头类图形', ('arrow', 'double_arrow', 'curved_arrow', 'four_way_arrow')),
    ('基础几何图形', (
        'rectangle', 'ellipse', 'triangle', 'diamond',
        'rounded_rectangle', 'right_triangle', 'trapezoid',
        'parallelogram', 'pentagon', 'hexagon', 'octagon', 'star',
    )),
    ('立体图形', (
        'cube', 'sphere', 'cylinder', 'cone', 'pyramid',
        'triangular_prism',
    )),
)


def favorite_shape_keys(settings):
    raw = settings.value('shape/favorites', '')
    if not raw:
        raw = settings.value('shape/secondary_bar', '')
    return _shape_keys(settings, 'shape/favorites', DEFAULT_FAVORITES, raw)[:MAX_DIRECT]


def recent_shape_keys(settings):
    return _shape_keys(settings, 'shape/recent', ())[:MAX_RECENT]


def direct_shape_keys(settings):
    """Only explicitly selected shapes occupy the fixed toolbar slots."""
    return favorite_shape_keys(settings)


def _shape_keys(settings, key, default, raw=None):
    valid = dict(SHAPES)
    if raw is None:
        raw = settings.value(key, '')
    try:
        values = json.loads(raw) if raw else list(default)
    except (TypeError, ValueError):
        values = list(default)
    if not isinstance(values, list):
        values = list(default)
    result = []
    for kind in values:
        if isinstance(kind, str) and kind in valid and kind not in result:
            result.append(kind)
    return tuple(result)


class _ShapeOrderDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        kind = index.data(Qt.ItemDataRole.UserRole)
        selected = self.parent().selected_keys()
        numbered = kind in selected
        content = QStyleOptionViewItem(option)
        if numbered:
            content.rect.adjust(0, 0, -30, 0)
        super().paint(painter, content, index)
        if numbered:
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            rect = QRect(option.rect.right() - 27, option.rect.center().y() - 10, 20, 20)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor('#2860d9'))
            painter.drawEllipse(rect)
            painter.setPen(QColor('#ffffff'))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, str(selected.index(kind) + 1))
            painter.restore()


class EditShapeBarDialog(QDialog):
    """Choose and order the shape shortcuts shown in the secondary row."""

    def __init__(self, parent, current, recent=()):
        super().__init__(parent)
        self._selected = list(dict.fromkeys(kind for kind in current if kind in dict(SHAPES)))[:MAX_DIRECT]
        self.setWindowTitle('编辑二级图形栏')
        self.resize(660, 660)
        layout = QVBoxLayout(self)
        from ui.ne_toolbar import tool_icon
        self.recent_buttons = {}
        self.recent_badges = {}
        recent_keys = tuple(dict.fromkeys(kind for kind in recent if kind in dict(SHAPES)))[:MAX_RECENT]
        self.view_tabs = QTabBar(self)
        self.view_tabs.addTab('图形网格')
        self.view_tabs.addTab('列表')
        self.view_tabs.setAccessibleName('图形选择视图')
        self.view_tabs.setExpanding(False)
        layout.addWidget(self.view_tabs)
        self.views = QStackedWidget(self)
        layout.addWidget(self.views, 1)
        self.view_tabs.currentChanged.connect(self.views.setCurrentIndex)
        grid_scroll = QScrollArea(self)
        grid_scroll.setWidgetResizable(True)
        grid_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        grid_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.views.addWidget(grid_scroll)
        grid_content = QWidget(grid_scroll)
        grid = QGridLayout(grid_content)
        grid.setContentsMargins(8, 8, 8, 8)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(6)
        grid_scroll.setWidget(grid_content)
        list_page = QWidget(self)
        list_layout = QVBoxLayout(list_page)
        list_layout.setContentsMargins(0, 0, 0, 0)
        self.views.addWidget(list_page)
        self.list = QListWidget(self)
        self.list.setAccessibleName('图形列表')
        self.list.setIconSize(QSize(24, 24))
        self.list.setItemDelegate(_ShapeOrderDelegate(self))
        list_layout.addWidget(self.list, 1)
        self.shape_buttons = {}
        self.order_badges = {}
        known = {kind for _, kinds in SHAPE_CATEGORIES for kind in kinds}
        categories = list(SHAPE_CATEGORIES)
        if recent_keys:
            categories.insert(0, ('最近使用', recent_keys))
        remaining = [kind for kind, _ in SHAPES if kind not in known]
        if remaining:
            categories.append(('其他图形', tuple(remaining)))
        self.category_titles = tuple(title for title, _ in categories)
        grid_row = 0
        for title, kinds in categories:
            heading = QLabel(title, grid_content)
            heading.setStyleSheet('font-weight:600;color:#52627a;padding-top:6px;')
            grid.addWidget(heading, grid_row, 0, 1, 7)
            grid_row += 1
            header = QListWidgetItem(title, self.list)
            font = header.font()
            font.setBold(True)
            header.setFont(font)
            header.setFlags(Qt.ItemFlag.ItemIsEnabled)
            header.setData(Qt.ItemDataRole.UserRole, None)
            header.setSizeHint(QSize(0, 28))
            for offset, kind in enumerate(kinds):
                label = dict(SHAPES)[kind]
                item = QListWidgetItem(tool_icon('shape_'+kind), '    '+label, self.list)
                item.setData(Qt.ItemDataRole.UserRole, kind)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
                item.setSizeHint(QSize(0, 36))
                button = QToolButton(grid_content)
                button.setText({'axes': '带刻度坐标轴', 'axes_simple': '简洁坐标轴'}.get(kind, label))
                button.setIcon(tool_icon('shape_'+kind))
                button.setIconSize(QSize(26, 26))
                button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
                button.setFixedSize(82, 66)
                button.setCheckable(True)
                button.setStyleSheet(
                    'QToolButton {border:1px solid transparent;border-radius:6px;'
                    'background:transparent;font-size:9pt;padding:4px 2px;}'
                    'QToolButton:hover {background:#f0f4fa;border-color:#c5d1e4;}'
                    'QToolButton:checked {background:#eaf2ff;border-color:#8fb0ef;}'
                    'QToolButton:focus {border:2px solid #2860d9;}'
                    'QToolButton:disabled {color:#8a929e;}'
                )
                badge = QLabel(button)
                badge.setFixedSize(20, 20)
                badge.move(button.width() - 22, 2)
                badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
                badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                badge.setStyleSheet(
                    'background:#2860d9;color:white;border:1px solid white;'
                    'border-radius:10px;font-size:9pt;font-weight:600;'
                )
                if title == '最近使用':
                    self.recent_buttons[kind] = button
                    self.recent_badges[kind] = badge
                else:
                    self.shape_buttons[kind] = button
                    self.order_badges[kind] = badge
                button.toggled.connect(lambda checked, k=kind: self._toggle(k, checked))
                grid.addWidget(button, grid_row + offset // 7, offset % 7)
            grid_row += (len(kinds) + 6) // 7
        grid.setRowStretch(grid_row, 1)
        self.list.itemChanged.connect(self._list_changed)
        self.selection_summary = QLabel(self)
        layout.addWidget(self.selection_summary)
        actions = QHBoxLayout()
        up = QToolButton(self)
        up.setIcon(tool_icon('arrow_up'))
        up.setToolTip('上移已选图形')
        up.setAccessibleName('上移已选图形')
        down = QToolButton(self)
        down.setIcon(tool_icon('arrow_down'))
        down.setToolTip('下移已选图形')
        down.setAccessibleName('下移已选图形')
        self.up_button, self.down_button = up, down
        up.clicked.connect(lambda: self._move(-1))
        down.clicked.connect(lambda: self._move(1))
        self.list.currentRowChanged.connect(lambda _: self._sync_move_buttons())
        actions.addWidget(up)
        actions.addWidget(down)
        actions.addStretch()
        list_layout.addLayout(actions)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        self.reset_button = self.buttons.addButton('重置', QDialogButtonBox.ButtonRole.ResetRole)
        self.reset_button.setIcon(tool_icon('undo'))
        self.reset_button.setToolTip('恢复默认：直线、虚线、矩形、三角形')
        self.reset_button.setAutoDefault(False)
        self.reset_button.clicked.connect(self._reset)
        self.clear_button = self.buttons.addButton('清空', QDialogButtonBox.ButtonRole.ResetRole)
        self.clear_button.setIcon(tool_icon('deselect'))
        self.clear_button.setToolTip('清空当前选择')
        self.clear_button.setAutoDefault(False)
        self.clear_button.clicked.connect(self._clear)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self._sync_state()

    def _reset(self):
        self._selected = list(DEFAULT_FAVORITES)
        self._sync_state()

    def _clear(self):
        self._selected = []
        self._sync_state()

    def _move(self, delta):
        row = self.list.currentRow()
        if row < 0:
            return
        kind = self.list.item(row).data(Qt.ItemDataRole.UserRole)
        if kind not in self._selected:
            return
        index = self._selected.index(kind)
        target_index = index + delta
        if not 0 <= target_index < len(self._selected):
            return
        self._selected[index], self._selected[target_index] = (
            self._selected[target_index], self._selected[index])
        self._sync_state()

    def selected_keys(self):
        return tuple(self._selected)

    def _list_changed(self, item):
        self._toggle(item.data(Qt.ItemDataRole.UserRole), item.checkState() == Qt.CheckState.Checked)

    def _toggle(self, kind, checked):
        if kind is None:
            return
        if checked and kind not in self._selected and len(self._selected) < MAX_DIRECT:
            self._selected.append(kind)
        elif not checked and kind in self._selected:
            self._selected.remove(kind)
        self._sync_state()

    def _sync_move_buttons(self):
        item = self.list.currentItem()
        kind = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        index = self._selected.index(kind) if kind in self._selected else -1
        self.up_button.setEnabled(index > 0)
        self.down_button.setEnabled(0 <= index < len(self._selected) - 1)

    def _sync_state(self):
        count = len(self.selected_keys())
        self.selection_summary.setText(f'已选择 {count} / {MAX_DIRECT} 个图形')
        ok = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok.setEnabled(1 <= count <= MAX_DIRECT)
        self.clear_button.setEnabled(count > 0)
        labels = dict(SHAPES)
        self.list.blockSignals(True)
        for row in range(self.list.count()):
            item = self.list.item(row)
            kind = item.data(Qt.ItemDataRole.UserRole)
            if kind is None:
                continue
            selected = kind in self._selected
            enabled = selected or count < MAX_DIRECT
            number = self._selected.index(kind) + 1 if selected else None
            description = labels[kind] + (f'，已选第 {number} 项' if selected else '，未选择')
            item.setCheckState(Qt.CheckState.Checked if selected else Qt.CheckState.Unchecked)
            flags = item.flags()
            item.setFlags(flags | Qt.ItemFlag.ItemIsEnabled if enabled
                          else flags & ~Qt.ItemFlag.ItemIsEnabled)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, description)
            for button in (self.shape_buttons[kind], self.recent_buttons.get(kind)):
                if button is None:
                    continue
                button.blockSignals(True)
                button.setChecked(selected)
                button.blockSignals(False)
                button.setEnabled(enabled)
                button.setAccessibleName(description)
                button.setToolTip(description)
            for badge in (self.order_badges[kind], self.recent_badges.get(kind)):
                if badge is not None:
                    badge.setText(str(number) if selected else '')
                    badge.setVisible(selected)
        self.list.blockSignals(False)
        self.list.viewport().update()
        self._sync_move_buttons()


def build_controls(owner, panel):
    from ui.ne_toolbar import (FavoriteSwatches, CustomColorButton,
                               restore_color, restore_number, tool_icon, icon_label)
    settings = owner.color_settings
    owner.shape_kind = settings.value('shape/kind', 'rectangle')
    if not isinstance(owner.shape_kind, str) or owner.shape_kind not in dict(SHAPES):
        owner.shape_kind = 'rectangle'
    owner.current_shape_color = restore_color(settings.value('shape/color', '#e53935'), '#e53935')
    row = panel.pages['shape'][1]
    group = QActionGroup(panel)
    group.setExclusive(True)
    owner.shape_actions = {}
    owner.shape_shortcut_buttons = {}
    favorites = list(favorite_shape_keys(settings))
    recent = list(recent_shape_keys(settings))
    owner.shape_recent_keys = tuple(recent)

    def save_shape_keys(key, values):
        settings.setValue(key, json.dumps(list(values), ensure_ascii=False))
        settings.sync()

    edit_button = QToolButton(panel)
    edit_button.setIcon(tool_icon('shape_edit', '#2860d9'))
    edit_button.setProperty('icon_name', 'shape_edit')
    edit_button.setText('编辑')
    edit_button.setAccessibleName('编辑二级图形栏')
    edit_button.setToolTip('编辑二级图形栏')
    edit_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    edit_button.setIconSize(QSize(21, 21))
    edit_button.setFixedSize(64, 34)
    edit_button.setStyleSheet(
        'QToolButton {background:#eaf2ff;border:1px solid #8fb0ef;'
        'border-radius:7px;padding:3px 6px;color:#1f4fae;}'
        'QToolButton:hover {background:#dce9ff;border-color:#5f89df;}'
        'QToolButton:pressed {background:#cadcff;}'
    )
    edit_button.clicked.connect(lambda: edit_secondary_bar())
    owner.shape_edit_button = edit_button

    shortcut_strip = QWidget(panel)
    shortcut_layout = QHBoxLayout(shortcut_strip)
    shortcut_layout.setContentsMargins(0, 0, 0, 0)
    shortcut_layout.setSpacing(4)
    shortcut_layout.setAlignment(Qt.AlignmentFlag.AlignLeft)

    def select_kind(kind):
        nonlocal recent
        if hasattr(owner.canvas, 'finishGesture'): owner.canvas.finishGesture()
        owner.shape_kind = kind
        settings.setValue('shape/kind', kind)
        recent[:] = [kind]+[value for value in recent if value != kind]
        del recent[MAX_RECENT:]
        owner.shape_recent_keys = tuple(recent)
        save_shape_keys('shape/recent', recent)
        owner.select_tool('shape')

    def layout_shortcuts():
        while shortcut_layout.count():
            item = shortcut_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().setParent(shortcut_strip)
        ordered = [
            kind for kind in direct_shape_keys(settings)
            if kind in owner.shape_shortcut_buttons
        ]
        if not ordered:
            ordered = [
                kind for kind in DEFAULT_FAVORITES
                if kind in owner.shape_shortcut_buttons
            ]
        for kind in ordered:
            shortcut_layout.addWidget(owner.shape_shortcut_buttons[kind])
        visible_kinds = set(ordered)
        for kind, button in owner.shape_shortcut_buttons.items():
            button.setVisible(kind in visible_kinds)
        shortcut_layout.addWidget(edit_button)
        favorite_names = [dict(SHAPES)[kind] for kind in favorites]
        direct_names = [dict(SHAPES)[kind] for kind in ordered]
        edit_button.setToolTip(
            '编辑常用图形（最多 7 个）'
            + '\n当前直显：' + (' / '.join(direct_names) if direct_names else '未选择')
            + '\n常用设置：' + (' / '.join(favorite_names) if favorite_names else '未选择')
            + '\n最近使用可在编辑窗口中选择'
        )

    def edit_secondary_bar():
        dialog = EditShapeBarDialog(owner, tuple(favorites), recent_shape_keys(settings))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        selected = dialog.selected_keys()
        if not selected:
            owner.statusBar().showMessage('二级图形栏至少需要保留一个图形', 4000)
            return
        if len(selected) > MAX_DIRECT:
            owner.statusBar().showMessage('二级图形栏最多显示 7 个图形', 4000)
            return
        favorites[:] = list(selected)
        save_shape_keys('shape/favorites', favorites)
        layout_shortcuts()

    for kind, label in SHAPES:
        action = owner.action(panel, label, lambda checked=False, k=kind: select_kind(k))
        action.setCheckable(True)
        action.setChecked(kind == owner.shape_kind)
        action.setIcon(tool_icon('shape_'+kind))
        action.setToolTip(label+'：拖动绘制；Shift 约束比例或角度')
        group.addAction(action)
        owner.shape_actions[kind] = action
        button = QToolButton(panel)
        button.setDefaultAction(action)
        button.setIconSize(QSize(24, 24))
        button.setFixedSize(34, 34)
        button.setAccessibleName(label)
        owner.shape_shortcut_buttons[kind] = button
    row.addWidget(shortcut_strip)
    layout_shortcuts()
    panel.separator(row)
    row.addWidget(icon_label('palette','颜色'))
    owner.shape_palette = ColorPalette(settings, 'shape', panel)
    def apply_color(color):
        owner.current_shape_color = color
        settings.setValue('shape/color', color)
        settings.sync()
        palette.sync_selection()
        custom.setColor(color)
        owner.update_edit_settings()
    palette = FavoriteSwatches(owner.shape_palette, lambda: owner.current_shape_color,
                              apply_color, panel)
    row.addWidget(palette)
    custom = CustomColorButton(owner.current_shape_color, panel)
    custom.setAccessibleName('图形自定义颜色')
    custom.setToolTip('选择图形颜色')
    def choose_color():
        color = QColorDialog.getColor(QColor(owner.current_shape_color), owner, '图形颜色')
        if color.isValid():
            value = color.name()
            owner.shape_palette.add(value)
            apply_color(value)
    custom.clicked.connect(choose_color)
    row.addWidget(custom)
    panel.separator(row)
    row.addWidget(icon_label('width','线宽'))
    owner.shape_size = QDoubleSpinBox()
    owner.shape_size.setDecimals(1)
    owner.shape_size.setRange(.1, 128)
    owner.shape_size.setSingleStep(.1)
    owner.shape_size.setValue(restore_number(settings.value('shape/width', 2), 2, .1, 128))
    owner.shape_size.setFixedWidth(72)
    owner.shape_size.setAccessibleName('图形线宽')
    owner.shape_size.valueChanged.connect(owner.update_edit_settings)
    owner.shape_size.valueChanged.connect(lambda v: owner.remember_tool_setting('shape/width', v))
    row.addWidget(owner.shape_size)
    row.addStretch()
    row.addWidget(icon_label('info','拖动绘制 · Shift 约束 · Esc 取消'))
