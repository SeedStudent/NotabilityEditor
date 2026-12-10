"""Native layout metadata. Whiteboards keep one page and unbounded coordinates."""
from __future__ import annotations

PAGED = 0
PAGELESS = 1
WHITEBOARD = 2
COORDINATE_LIMIT = 1_000_000.


def layout_mode(bundle=None, *, structure=None):
    """Read explicit SetMetadata.layoutMode (slot 6), preserving absent values."""
    from formats.ne_native import read_structure
    from formats.ne_ntb import table_at
    buf, root, events = structure if structure is not None else read_structure(bundle)
    value = PAGED
    for _, event in events:
        kind, payload = event.field(4), event.field(5)
        if not kind or not payload or buf.data[kind] != 1:
            continue
        metadata = table_at(buf, payload + buf.u32(payload))
        field = metadata.field(6) if metadata else None
        if field and buf.valid(field, 1):
            value = buf.data[field]
    return value


def validate_write_layout(data, *, page_plan=None, structure=None):
    """All writers reject unknown modes and structural whiteboard edits."""
    from formats.ne_native import NativeWriteError, read_structure
    from formats.ne_ntb import document_page_count
    structure = structure if structure is not None else read_structure(data)
    mode = layout_mode(structure=structure)
    if mode not in (PAGED, PAGELESS, WHITEBOARD):
        raise NativeWriteError(f'NTB 布局模式 {mode} 尚未验证写入，已停止保存以保护原数据')
    if mode == WHITEBOARD:
        buf, _, events = structure
        if page_plan is not None:
            raise NativeWriteError('白板不支持新建页、复制页、删除页或重排页面')
        if document_page_count(events, buf) != 1:
            raise NativeWriteError('白板必须保持单一原生画布，已停止保存')
    return mode


def validate_stroke_bounds(stroke, limit=COORDINATE_LIMIT):
    import math
    values = (*stroke.bounds, *(v for point in stroke.points for v in point))
    if not all(math.isfinite(v) and abs(v) <= limit for v in values):
        raise ValueError('白板笔迹坐标超出安全范围，当前内容未修改')


def valid_native_image_rect(x, y, width, height, *, whiteboard=False):
    """Use the same image bounds in previews and the native writer."""
    import math
    values = (x, y, width, height)
    if not all(math.isfinite(v) for v in values):
        return False
    if not (0.1 <= width <= 100000 and 0.1 <= height <= 100000):
        return False
    if whiteboard:
        return (-COORDINATE_LIMIT <= x <= COORDINATE_LIMIT - width
                and -COORDINATE_LIMIT <= y <= COORDINATE_LIMIT - height)
    return 0 <= x <= 100000 and 0 <= y <= 100000
