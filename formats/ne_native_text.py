"""Read simple native text blocks without treating them as image placeholders.

Supports a single InsertString and whole-block formatting, as in Python.ntb.
The original events remain the authority for saving, never the rendered text.
"""
import struct
import formats.ne_ntb as n


def validate_page_clear_style(events,buf,event):
    """Allow verified whole-body or inserted-char-to-end style clears.

    A schema-24 collaborator event starts at its preceding InsertChar and
    ends at the document boundary. This range contains no page reference:
    both target events are global text operations retained verbatim by the
    page writer. Other scoped text-field/range variants remain blocked.
    """
    from formats.ne_native import NativeWriteError
    payload=n.payload_table(buf,event)
    if (event.slots>6 or event.field(2) or event.field(3)
            or payload is None or payload.slots>4 or payload.field(3)):
        raise NativeWriteError('清除文字样式事件含尚未验证的文本框引用或扩展字段')
    events_by_identity={}
    for _,item in events:
        ref=item.field(0)
        kind=item.field(4)
        if ref and kind and buf.valid(ref,8) and buf.valid(kind,1):
            events_by_identity[struct.unpack_from('<2I',buf.data,ref)]=buf.data[kind]
    start=payload.field(0)
    whole_body=(
        start and buf.valid(start,16)
        and buf.data[start:start+12]==bytes(12) and buf.data[start+12]==2
    )
    inserted_char=(
        start and buf.valid(start,12)
        and events_by_identity.get(
            struct.unpack_from('<2I',buf.data,start)
        )==7
        and buf.u32(start+8)==0
    )
    if not (whole_body or inserted_char):
        raise NativeWriteError('清除文字样式事件不是已验证的正文起止边界')
    end=payload.field(1)
    if (not end or not buf.valid(end,16)
            or buf.data[end:end+12]!=bytes(12)
            or buf.data[end+12]!=3):
        raise NativeWriteError('清除文字样式事件不是已验证的正文起止边界')
    paragraph=payload.field(2)
    if paragraph and (not buf.valid(paragraph,1) or buf.data[paragraph] not in (0,1)):
        raise NativeWriteError('清除文字样式事件的段落标记无效')


def text_records(events,b,page_indices=None,*,layer_states=None):
    from formats.ne_rich_read import read
    return read(events,b,page_indices,layer_states)
