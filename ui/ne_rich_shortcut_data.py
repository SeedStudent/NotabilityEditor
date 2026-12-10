"""Serializable defaults for the Markdown note editor's local shortcuts."""

# identifier -> (category, label, portable Qt shortcut)
EDITOR_SPECS = {
    'undo': ('基础', '撤销', 'Ctrl+Z'),
    'redo': ('基础', '重做', 'Ctrl+R'),
    'cut': ('基础', '剪切', 'Ctrl+X'),
    'copy': ('基础', '复制', 'Ctrl+C'),
    'paste': ('基础', '粘贴', 'Ctrl+V'),
    'select_all': ('基础', '全选', 'Ctrl+A'),
    'paragraph': ('段落', '正文段落', 'Ctrl+0'),
    'heading_1': ('段落', '一级标题', 'Ctrl+1'),
    'heading_2': ('段落', '二级标题', 'Ctrl+2'),
    'heading_3': ('段落', '三级标题', 'Ctrl+3'),
    'heading_4': ('段落', '四级标题', 'Ctrl+4'),
    'heading_5': ('段落', '五级标题', 'Ctrl+5'),
    'heading_6': ('段落', '六级标题', 'Ctrl+6'),
    'heading_up': ('段落', '提升标题级别', 'Ctrl+9'),
    'heading_down': ('段落', '降低标题级别', 'Ctrl+8'),
    'code_block': ('段落', '代码块', 'Alt+C'),
    'quote': ('段落', '引用', 'Alt+Q'),
    'ordered_list': ('列表', '有序列表', 'Alt+1'),
    'unordered_list': ('列表', '无序列表', 'Alt+2'),
    'task_list': ('列表', '任务列表', 'Alt+3'),
    'clear_list': ('列表', '取消列表', 'Alt+0'),
    'indent': ('列表', '增加列表缩进', 'Alt+F'),
    'outdent': ('列表', '减少列表缩进', 'Alt+D'),
    'bold': ('格式', '加粗', 'Ctrl+B'),
    'italic': ('格式', '斜体', 'Ctrl+I'),
    'underline': ('格式', '下划线', 'Ctrl+U'),
    'inline_code': ('格式', '行内代码', 'Ctrl+E'),
    'strike': ('格式', '删除线', 'Alt+S'),
    'highlight': ('格式', '高亮', 'Ctrl+H'),
    'superscript': ('格式', '上标', 'Alt+R'),
    'subscript': ('格式', '下标', 'Alt+T'),
    'link': ('格式', '插入超链接', 'Ctrl+K'),
    'clear_format': ('格式', '清除选中样式', 'Ctrl+D'),
    'source_mode': ('视图', '普通/源代码模式', 'Ctrl+Tab'),
}


def default_editor_bindings():
    return {key: spec[2] for key, spec in EDITOR_SPECS.items()}

EDITOR_DEFAULT_BINDINGS_VERSION = 3

LEGACY_EDITOR_DEFAULTS = {
    'indent': ('Alt+D',),
    'outdent': ('Alt+A', 'Alt+W'),
}
