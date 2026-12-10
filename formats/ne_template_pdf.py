"""Document-level PDF paper, distinct from an imported page's PDF background."""
import struct
import time
import math

import formats.ne_ntb as ntb


def template_page_layout(events, buf, records, template):
    """Carry the official background rotation (radians) into display specs."""
    backgrounds = {}
    for _, event in events:
        kind = event.field(4)
        if kind and buf.data[kind] == 3:
            payload = ntb.payload_table(buf, event)
            backgrounds[buf.u32(event.field(0)+4)] = ntb.child_table(buf, payload, 1)
    result = []
    for record in records:
        item = dict(record)
        if item.get("asset") == template["asset"] or item.get("pdf") is None:
            background = backgrounds.get(item.get("event_id", item["id"]))
            field = background.field(2) if background else 0
            radians = buf.f32(field) if field and buf.valid(field, 4) else 0
            degrees = math.degrees(radians)
            if not math.isfinite(degrees) or abs(degrees-round(degrees/90)*90) > .001:
                raise ValueError("Custom paper rotation must be cardinal")
            rotation = round(degrees/90)*90 % 360
            item.update(pdf=template["pdf"], asset=template["asset"],
                        pdf_rotation=rotation)
            size = background.field(3) if background else 0
            if size and buf.valid(size, 8):
                width, height = struct.unpack_from("<2f", buf.data, size)
                if all(math.isfinite(value) and 0 < value <= 10000
                       for value in (width, height)):
                    item.update(width=width, height=height)
            if rotation in (90, 270) and "width" in item:
                item["width"], item["height"] = item["height"], item["width"]
        result.append(item)
    return result


def document_template_pdf(events, buf):
    """Replay SetPageBackground; pages without a PDF inherit its first sheet."""
    result = None
    for _, event in events:
        kind = event.field(4)
        if not kind or not buf.valid(kind, 1) or buf.data[kind] != 1:
            continue
        metadata = ntb.payload_table(buf, event)
        wrapper = ntb.child_table(buf, metadata, 1)
        if wrapper is None:
            continue
        result = None
        background = ntb.child_table(buf, wrapper, 0)
        pdf = ntb.child_table(buf, background, 1)
        asset = ntb.child_table(buf, pdf, 0)
        digest = asset.field(0) if asset else 0
        consumed = ntb.field_u32(buf, pdf, 3) if pdf else None
        if (digest and buf.valid(digest, 64)
                and (1 if consumed is None else consumed) == 1):
            result = {"asset": buf.data[digest:digest+64].hex(), "pdf": 0}
    return result


def orient_saved_template(archive, data, temporary_directory, cancelled=lambda: False):
    """Bake the first sheet's direction into official new-page fallback paper."""
    from hashlib import sha512
    from pathlib import Path
    import pymupdf
    from formats.ne_native import NativeWriteError
    from formats.ne_pagewrite import validate_page_structure

    buf, _, events, _ = validate_page_structure(data)
    template = document_template_pdf(events, buf)
    if template is None:
        return data, {}
    records = template_page_layout(events, buf, ntb.page_records(events, buf), template)
    if not records or records[0].get("asset") != template["asset"]:
        return data, {}
    rotation = records[0].get("pdf_rotation", 0)
    if not rotation:
        return data, {}
    if cancelled():
        raise NativeWriteError("Custom paper save cancelled")
    name = "assets/" + template["asset"] + ".pdf"
    blob = archive.read(name)
    if sha512(blob).hexdigest() != template["asset"]:
        raise NativeWriteError("Custom paper asset hash mismatch")
    with pymupdf.open(stream=blob, filetype="pdf") as original, pymupdf.open() as rotated:
        if original.page_count != 1 or original.needs_pass:
            raise NativeWriteError("Custom paper requires one readable PDF sheet")
        width, height = original[0].rect.width, original[0].rect.height
        if rotation in (90, 270):
            width, height = height, width
        sheet = rotated.new_page(width=width, height=height)
        sheet.show_pdf_page(sheet.rect, original, 0, rotate=-rotation)
        replacement = rotated.tobytes(garbage=4, deflate=True)
    digest = sha512(replacement).digest()
    new_name = "assets/" + digest.hex() + ".pdf"
    path = Path(temporary_directory) / (digest.hex() + ".pdf")
    path.write_bytes(replacement)
    changes = bytearray(data)
    patched = set()
    for _, event in events:
        kind = data[event.field(4)]
        if kind == 3:
            background = ntb.child_table(buf, ntb.payload_table(buf, event), 1)
        elif kind == 1:
            wrapper = ntb.child_table(buf, ntb.payload_table(buf, event), 1)
            background = ntb.child_table(buf, wrapper, 0)
        else:
            continue
        pdf = ntb.child_table(buf, background, 1)
        asset = ntb.child_table(buf, pdf, 0)
        field = asset.field(0) if asset else 0
        if not field or data[field:field+64].hex() != template["asset"]:
            continue
        if background.offset in patched:
            continue
        patched.add(background.offset)
        changes[field:field+64] = digest
        length = asset.field(3)
        size = background.field(3)
        angle = background.field(2)
        if not length or not size or (kind == 3 and not angle):
            raise NativeWriteError("Custom paper orientation fields are incomplete")
        struct.pack_into("<I", changes, length, len(replacement))
        if kind == 1:
            struct.pack_into("<2f", changes, size, records[0]["width"], records[0]["height"])
            if angle:
                struct.pack_into("<f", changes, angle, 0)
        else:
            old_angle = buf.f32(angle)
            struct.pack_into("<f", changes, angle,
                             math.radians((round(math.degrees(old_angle))-rotation) % 360))
            if rotation in (90, 270):
                w, h = struct.unpack_from("<2f", data, size)
                struct.pack_into("<2f", changes, size, h, w)
        crop = pdf.field(5)
        if crop and rotation in (90, 270):
            vector = crop + buf.u32(crop)
            count = buf.u32(vector)
            if count != 1 or not buf.valid(vector+4, 8):
                raise NativeWriteError("Custom paper crop dimensions are invalid")
            w, h = struct.unpack_from("<2f", data, vector+4)
            struct.pack_into("<2f", changes, vector+4, h, w)
    result = bytes(changes)
    validate_page_structure(result)
    return result, ({} if new_name in archive.namelist() else {new_name: path})


def set_imported_pdf_template(data):
    """Promote a checked one-page import's background to notebook paper."""
    from formats.ne_native import Builder, NativeWriteError, read_structure
    from formats.ne_pagewrite import validate_page_structure
    from core.ne_bundle_compact import validate_bundle_schema

    buf, root, events, pages = validate_page_structure(data)
    records = ntb.page_records(events, buf)
    if len(pages) != 1 or records[0].get("pdf") != 0:
        raise NativeWriteError("Custom paper requires exactly one PDF sheet")
    creator = next(event for _, event in events if buf.data[event.field(4)] == 3)
    payload = ntb.payload_table(buf, creator)
    background = ntb.child_table(buf, payload, 1)
    pdf = ntb.child_table(buf, background, 1)
    if (not background or not pdf or ntb.field_u32(buf, pdf, 2) != 1
            or (ntb.field_u32(buf, pdf, 3) or 1) != 1):
        raise NativeWriteError("Custom paper PDF range is invalid")
    sequence = max(buf.u32(event.field(0)+4) for _, event in events) + 1
    timestamp = max(int(time.time()*1000), max(
        struct.unpack_from("<Q", data, event.field(1))[0]
        for _, event in events if event.field(1)) + 1)
    if sequence >= 2**32:
        raise NativeWriteError("Custom paper event identity exhausted")
    builder = Builder()
    builder.data = bytearray(data)
    vector = builder.vector(bytes(4*(len(events)+1)), len(events)+1)
    builder.uoffset(root.field(6), vector)
    event, fields = builder.table(6, {
        0: (struct.pack("<2I", 0, sequence), 4),
        1: (struct.pack("<Q", timestamp), 8),
        4: (b"\x01", 1), 5: (bytes(4), 4),
    })
    metadata, fields_meta = builder.table(11, {1: (bytes(4), 4)})
    builder.uoffset(fields[5], metadata)
    wrapper, fields_wrapper = builder.table(1, {0: (bytes(4), 4)})
    builder.uoffset(fields_meta[1], wrapper)
    # Reuse the verified PageBackground graph, with forward-only uoffsets.
    builder.align(8)
    shift = builder.add(data)
    builder.uoffset(fields_wrapper[0], background.offset + shift)
    for index, (offset, _) in enumerate(events):
        builder.uoffset(vector+4+4*index, offset+shift)
    builder.uoffset(vector+4+4*len(events), event)
    result = bytes(builder.data)
    validate_bundle_schema(result)
    check, _, checked_events = read_structure(result)
    if document_template_pdf(checked_events, check) != {
            "asset": records[0]["asset"], "pdf": 0}:
        raise NativeWriteError("Custom paper metadata verification failed")
    return result
