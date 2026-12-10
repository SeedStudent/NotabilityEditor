"""Reject known lossy native exports while leaving Markdown export available.

This preflight uses only Python data. It also runs in SaveWorker and must not
create QTextDocuments or other GUI objects. It does not claim that the official
client supports every other construct.
"""
import re
from html.parser import HTMLParser

from images.ne_rich_text import blocks_hash


class _Layout(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables = False
        self.rules = False
        self.list_depth = 0
        self.ordered_groups = 0
        self.custom_start = False

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == 'table':
            self.tables = True
        elif tag == 'hr':
            self.rules = True
        elif tag in ('ol', 'ul'):
            if tag == 'ol':
                if self.list_depth == 0:
                    self.ordered_groups += 1
                self.custom_start |= values.get('start', '1') != '1'
            self.list_depth += 1

    def handle_endtag(self, tag):
        if tag in ('ol', 'ul'):
            self.list_depth = max(0, self.list_depth - 1)


def _source_risks(source):
    """Inspect structural source markers, excluding literal fenced content."""
    risks = set()
    fence = None
    previous_code_end = None
    separator = True
    ordered = {}
    for line in source.replace('\r\n', '\n').replace('\r', '\n').split('\n'):
        quote = re.match(r'^ {0,3}((?:>[ \t]?)+)(.*)$', line)
        body = quote.group(2) if quote else line
        marker = re.match(r'^ {0,3}(`{3,}|~{3,})(.*)$', body)
        if fence is not None:
            if marker and marker.group(1)[0] == fence[0] and len(marker.group(1)) >= len(fence) and not marker.group(2).strip():
                fence = None
                previous_code_end = True
                separator = False
            continue
        if marker:
            fence = marker.group(1)
            info = marker.group(2).strip().split()
            if info and info[0] != 'plaintext':
                risks.add('code-language')
            if previous_code_end and not separator:
                risks.add('code-boundary')
            ordered.clear()
            continue
        if quote:
            if quote.group(1).count('>') > 1 or not body.strip():
                risks.add('quote-structure')
        listing = re.match(r'^( *)(\d+)[.)][ \t]+', body)
        if listing:
            indent = len(listing.group(1))
            number = int(listing.group(2))
            if number not in (1, ordered.get(indent, 1)):
                risks.add('list-number')
            ordered[indent] = ordered.get(indent, 1) + 1
            ordered = {level: value for level, value in ordered.items() if level <= indent}
        elif body.strip() and not re.match(r'^\s*[-*+][ \t]+', body):
            ordered.clear()
        if body.strip():
            separator = True
    return risks


_MESSAGES = {
    'list-number': '有序列表的起始编号或重新编号不能在官方客户端中完整保留',
    'quote-structure': '引用中的空段落或嵌套层级不能在官方客户端中完整保留',
    'task-first-checked': '官方导入会丢失正文首段任务框的已完成状态；可在任务列表前添加标题或正文后重试',
    'code-language': '官方导入会丢失代码语言标记',
    'code-boundary': '相邻的独立代码块在官方导入后会合并',
    'table': '当前 NTB 写入路径会将表格展平，丢失行列和单元格结构',
    'rule': '当前 NTB 写入路径不能保留分隔线',
    'stale-layout': 'Markdown 布局与当前正文不一致，请在编辑器中重新应用内容',
}


def compatibility_issues(style):
    blocks = style.get('rich', [])
    risks = set()
    if blocks and blocks[0].get('list') == 'check' and blocks[0].get('checked'):
        risks.add('task-first-checked')
    for block in blocks:
        if block.get('list') == 'codeblock' and block.get('language', 'plaintext') not in ('', 'plaintext'):
            risks.add('code-language')
    metadata = style.get('markdown') or {}
    if metadata:
        if metadata.get('rich_hash') != blocks_hash(blocks):
            risks.add('stale-layout')
        else:
            risks.update(_source_risks(metadata.get('source', '')))
            layout = _Layout()
            layout.feed(metadata.get('html', ''))
            if layout.tables:
                risks.add('table')
            if layout.rules or any('BlockTrailingHorizontalRulerWidth' in b for b in metadata.get('blocks', [])):
                risks.add('rule')
            if layout.custom_start:
                risks.add('list-number')
    return tuple({'code': key, 'message': _MESSAGES[key]} for key in _MESSAGES if key in risks)


def require_compatible(style):
    issues = compatibility_issues(style)
    if issues:
        raise ValueError('为避免内容丢失，本次未应用或写入 NTB：\n'
                         + '\n'.join('• ' + issue['message'] for issue in issues)
                         + '\n请先使用“导出 Markdown”保留原稿，再调整这些格式后重试。')
