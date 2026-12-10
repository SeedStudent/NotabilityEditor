"""Materialize checked native paper ranges before per-sheet size changes."""
import struct
import time

from formats import ne_ntb as n
from formats.ne_native import Builder, NativeWriteError, read_structure
from formats.ne_pagewrite import validate_page_structure


def expand_orientation_pages(data):
    _, original_root, _ = read_structure(data)
    version_field=original_root.field(7)
    if not version_field or struct.unpack_from('<H',data,version_field)[0] not in (20,22,23,24):
        raise NativeWriteError('当前结构版本尚未适配逐页方向')
    from formats.ne_range_pages import expand_range_pages
    from formats.ne_paper_graph import expand_paper_graph
    data = expand_paper_graph(expand_range_pages(data))
    try:
        validate_page_structure(data)
        return data
    except NativeWriteError:
        pass
    from formats.ne_grouped_paper import native_paper_info, PAGE_FIELDS
    count = native_paper_info(data)
    b, root, events = read_structure(data)
    version = b.u16(root.field(7))
    layout = n.native_paper_page_records(events, b, version)
    records = layout['records'] if layout else []
    if not records or len(records) != count:
        raise NativeWriteError('当前分组纸张尚不支持逐页方向')
    # Keep opaque objects on their existing adapter until their page references
    # can also be proved. In particular, do not guess connector ownership.
    if any(data[e.field(4)] not in (1, 3, 7, 8, 12, 13, 14, 15, 17, 18, 20, 22, 23, 24, 25)
           for _, e in events):
        raise NativeWriteError('当前页面含尚未适配方向修改的原生对象')
    maximum = max(b.u32(e.field(0)+4) for _, e in events)
    ids = list(range(maximum+1, maximum+count+1))
    if ids[-1] >= 2**32:
        raise NativeWriteError('页面事件编号超过上限')
    mapping = {(record.get('event_id', record['id']), record.get('page_index', 0)): ident
               for record, ident in zip(records, ids)}
    retained = [(off, e) for off, e in events if data[e.field(4)] not in (3, 4)]
    builder = Builder()
    builder.data = bytearray(data[:root.offset+root.osize])
    vector = builder.vector(bytes(4*(len(retained)+count)), len(retained)+count)
    builder.uoffset(root.field(6), vector)
    pages = []
    timestamp=max(int(time.time()*1000),max(
        (struct.unpack_from('<Q',data,e.field(1))[0] for _,e in events if e.field(1)),
        default=0)+1)
    for index, (record, ident) in enumerate(zip(records, ids)):
        event, ef = builder.table(6, {0: (struct.pack('<2I', 0, ident), 4),
            1: (struct.pack('<Q',timestamp+index),8),
            4: (b'\x03', 1), 5: (bytes(4), 4)})
        fields = {1: (bytes(4), 4)}
        if index:
            fields[0] = (struct.pack('<3I', 0, ids[index-1], 0), 4)
        payload, pf = builder.table(2, fields)
        builder.uoffset(ef[5], payload)
        bg, _ = builder.table(5, {3: (struct.pack('<2f', record['width'], record['height']), 4)})
        builder.uoffset(pf[1], bg)
        pages.append(event)
    builder.align(8)
    shift = len(builder.data)
    builder.add(data)
    for slot in (3, 5):
        field = root.field(slot)
        if field:
            builder.uoffset(field, field+b.u32(field)+shift)
    for _, event in retained:
        kind = data[event.field(4)]
        if kind not in PAGE_FIELDS:
            continue
        payload = n.payload_table(b, event)
        field = payload.field(PAGE_FIELDS[kind]) if payload else None
        if not field or not b.valid(field, 12):
            raise NativeWriteError('页面对象缺少完整归属')
        actor, owner, index = struct.unpack_from('<3I', data, field)
        if actor or (owner, index) not in mapping:
            raise NativeWriteError('页面对象引用无法安全转换')
        struct.pack_into('<3I', builder.data, field+shift, 0, mapping[owner, index], 0)
    for index, offset in enumerate(pages+[off+shift for off, _ in retained]):
        builder.uoffset(vector+4+4*index, offset)
    result = bytes(builder.data)
    if len(validate_page_structure(result)[3]) != count:
        raise NativeWriteError('逐页方向结构校验失败')
    return result


def orientation_page_supported(canvas, prepared, page):
    if not getattr(canvas,'orientation_editable',False):
        return False
    pdf_index=canvas.pdf_pages[page]
    if pdf_index is None:
        return True
    custom=(getattr(canvas,'template_pdf',None) is not None
            and getattr(canvas,'page_edit_kind',None)=='native_per_page'
            and 'pdf_rotation' in canvas.edits.specs[canvas.edits.page_key(page)])
    writer=True if custom else getattr(prepared,'orientation_pdf_writer',None)
    if writer is None:
        from formats.ne_grouped_pdf_range import (grouped_pdf_page_management_info,
                                                 mixed_grouped_pdf_page_management_info)
        try:
            writer=bool(grouped_pdf_page_management_info(prepared.bundle_data,prepared.path)
                        or mixed_grouped_pdf_page_management_info(prepared.bundle_data,prepared.path))
        except (ValueError,OSError,KeyError,IndexError):
            writer=False
        prepared.orientation_pdf_writer=writer
    if not writer:
        return False
    cache=getattr(prepared,'orientation_pdf_pages',None)
    if cache is None:
        cache={}
        prepared.orientation_pdf_pages=cache
    if pdf_index not in cache:
        import pymupdf
        try:
            with pymupdf.open(prepared.pdf_path) as document:
                sheet=document[pdf_index]
                cache[pdf_index]=not (sheet.get_links() or list(sheet.annots() or ()) or list(sheet.widgets() or ()))
        except (OSError,ValueError,IndexError):
            cache[pdf_index]=False
    return cache[pdf_index]


