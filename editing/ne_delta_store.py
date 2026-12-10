"""Incremental, content-addressed recovery chunks; NTB publication is separate."""
from collections import OrderedDict
import hashlib
import json


class DeltaStore:
    def __init__(self):
        self.blocks = OrderedDict()
        self.bytes = 0

    def encode_added(self, added, folder, encode, atomic, cancelled):
        references = []
        for start in range(0, len(added), 64):
            if cancelled():
                from formats.ne_loader import LoadCancelled
                raise LoadCancelled()
            block = tuple(added[start:start+64])
            # Retain source objects with each cached key to prevent id reuse.
            key = tuple((page, id(s.points), s.color, s.width, s.opacity,
                         s.source_id, s.tool, s.geometry_is_smoothed,
                         s.geometry_is_linear, id(s.outline), s.tape_pattern,
                         s.smart_interpolation, s.shape_group) for page, s in block)
            previous = self.blocks.get(key)
            if previous is not None:
                digest = previous[1]
                self.blocks.move_to_end(key)
            else:
                blob = json.dumps(encode(block, folder, cancelled),
                                  ensure_ascii=False,allow_nan=False,
                                  separators=(',', ':')).encode('utf8')
                digest = hashlib.sha256(blob).hexdigest()
                path = folder / digest
                if not path.exists(): atomic(path, blob)
                cost = len(blob) + sum(len(s.points)*16+512 for _,s in block)
                if cost <= 32*1024*1024:
                    self.blocks[key] = (block, digest, cost)
                    self.bytes += cost
                    while self.bytes > 32*1024*1024 or len(self.blocks)>4096:
                        _, entry = self.blocks.popitem(last=False)
                        self.bytes -= entry[2]
            references.append({'type':'blob','value':digest})
        return {'type':'added_blocks','value':references}


def decode_blocks(references, folder, decode):
    result = []
    for reference in references:
        blob = decode(reference, folder)
        block = decode(json.loads(blob), folder)
        if not isinstance(block, (tuple,list)):
            raise ValueError('恢复笔迹分块无效')
        result.extend(block)
    return result
