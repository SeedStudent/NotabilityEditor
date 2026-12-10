"""User-editable shortcuts: identifiers, defaults and contextual groups.

This module deliberately has no Qt dependency so the registry can be audited
and regression-tested on non-Windows build hosts.
"""

# Identifier -> (category, display name, portable Qt shortcut, context)
import sys

SPECS = {
    'fullscreen': ('视图', '全屏编辑', 'Ctrl+Meta+F' if sys.platform == 'darwin' else 'F11', 'global'),
    'open': ('文件', '打开文件', 'Ctrl+O', 'global'),
    'pdf_note': ('文件', '导入 PDF', 'Alt+R', 'global'),
    'save': ('文件', '保存', 'Ctrl+S', 'global'),
    'save_as': ('文件', '另存为', 'Alt+S', 'global'),
    'export_pdf': ('文件', '导出 PDF', 'Alt+F', 'global'),
    'export_note': ('文件', '导出 NOTE', 'Alt+N', 'global'),
    'undo': ('编辑', '撤销', 'Ctrl+Z', 'global'),
    'redo': ('编辑', '回退', 'Ctrl+R', 'global'),
    'draw': ('工具', '画笔（工具栏 1）', 'Ctrl+1', 'global'),
    'highlight': ('工具', '荧光笔（工具栏 2）', 'Ctrl+2', 'global'),
    'tape': ('工具', '遮字胶带（工具栏 3）', 'Ctrl+3', 'global'),
    'shape': ('工具', '图形绘制（工具栏 4）', 'Ctrl+4', 'global'),
    'erase': ('工具', '橡皮擦（工具栏 5）', 'Ctrl+5', 'global'),
    'select': ('工具', '选择笔迹（工具栏 6）', 'Ctrl+6', 'global'),
    'image': ('工具', '图片管理（工具栏 7）', 'Ctrl+7', 'global'),
    'sticky': ('工具', '便签（工具栏 8）', 'Ctrl+8', 'global'),
    'read': ('工具', '阅读模式（工具栏 9）', 'Ctrl+9', 'global'),
    'insert_image': ('工具', '插入图片', 'Alt+C', 'global'),
    'tape_reveal': ('工具', '临时揭开/恢复胶带', 'Alt+T', 'global'),
    'previous': ('视图', '上一页', 'Alt+Q', 'global'),
    'next': ('视图', '下一页', 'Alt+E', 'global'),
    'zoom_in': ('视图', '放大', 'Ctrl+=', 'global'),
    'zoom_out': ('视图', '缩小', 'Ctrl+-', 'global'),
    'fit': ('视图', '适应宽度', 'Ctrl+0', 'global'),
    'goto': ('视图', '跳转页码', 'Ctrl+G', 'global'),
    'sidebar': ('页面', '显示/隐藏页面侧栏', 'Alt+B', 'global'),
    'help': ('帮助', '操作与快捷键', 'F1', 'global'),
    'ink_select_all': ('编辑', '全选当前页笔迹（编辑区）', 'Ctrl+A', 'ink'),
    'ink_copy': ('编辑', '复制选中笔迹（编辑区）', 'Ctrl+C', 'ink'),
    'ink_paste': ('编辑', '粘贴笔迹（编辑区，本笔记内）', 'Ctrl+V', 'ink'),
    'ink_delete': ('编辑', '删除选中笔迹（编辑区）', 'Delete', 'ink'),
    'page_copy': ('页面', '复制当前页（页面侧栏）', 'Ctrl+C', 'page_normal'),
    'page_cut': ('页面', '剪切当前页（页面侧栏）', 'Ctrl+X', 'page_normal'),
    'page_paste': ('页面', '粘贴到当前页后（页面侧栏）', 'Ctrl+V', 'page_normal'),
    'page_delete': ('页面', '删除当前页（页面侧栏）', 'Delete', 'page_normal'),
    'page_all': ('页面', '批量全选（批量模式）', 'Ctrl+A', 'page_batch'),
    'page_invert': ('页面', '批量反选（批量模式）', 'Ctrl+I', 'page_batch'),
    'page_delete_batch': ('页面', '批量删除所选（批量模式）', 'Delete', 'page_batch'),
}

TOOLBAR_SHORTCUT_ORDER = (
    'draw', 'highlight', 'tape', 'shape', 'erase',
    'select', 'image', 'sticky', 'read',
)

DEFAULT_BINDINGS_VERSION = 4
MAX_SHORTCUTS_PER_ACTION = 4

LEGACY_DEFAULTS = {
    'pdf_note': 'Ctrl+Shift+N',
    'save_as': 'Ctrl+Shift+S',
    'export_pdf': ('Ctrl+Shift+E', 'Alt+E'),
    'redo': 'Ctrl+Y;Ctrl+Shift+Z',
    'draw': 'B',
    'highlight': 'H',
    'tape': 'T',
    'shape': 'G',
    'erase': 'E',
    'select': 'S',
    'image': 'I',
    'sticky': '',
    'read': 'V',
    'previous': ('Alt+Left', 'Alt+A', 'Alt+Z'),
    'next': ('Alt+Right', 'Alt+D', 'Alt+X'),
    'goto': 'Ctrl+L',
    'sidebar': 'Ctrl+Shift+P',
}

if sys.platform == 'darwin':
    for key in ('ink_delete', 'page_delete', 'page_delete_batch'):
        category, label, _, context = SPECS[key]
        SPECS[key] = (category, label, 'Backspace;Delete', context)


def default_bindings():
    return {key: spec[2] for key, spec in SPECS.items()}


def conflicting(left, right):
    """Only shortcuts installed in the same focus scope compete.

    A dialog-local editor may reuse a canvas/global sequence because Qt routes
    it to the modal editor while that editor has focus.
    """
    a, b = SPECS[left][3], SPECS[right][3]
    return a == b
