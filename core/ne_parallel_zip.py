"""Bounded parallel raw-DEFLATE blocks inside an ordinary ZIP member.

Every intermediate block ends with Z_FULL_FLUSH (byte-aligned, BFINAL=0).
Only the last block uses Z_FINISH. Concatenation is one standard DEFLATE
stream, so readers need no application-specific index or format support.
ZipFile still writes headers, sizes, CRC32 and the central directory.
"""
from concurrent.futures import ThreadPoolExecutor
from collections import deque, OrderedDict
import copy
import os
import zlib
import hashlib
import threading
from zipfile import ZIP_DEFLATED


def _block(data,level,last):
    compressor=zlib.compressobj(level,zlib.DEFLATED,-15)
    return compressor.compress(data)+compressor.flush(zlib.Z_FINISH if last else zlib.Z_FULL_FLUSH)


class DeflateCache:
    """Bounded compressed blocks; identity is exact bytes, level and final flag."""
    def __init__(self,budget=128*1024*1024):
        self.entries=OrderedDict();self.budget=budget;self.bytes=0
        self.lock=threading.Lock();self.hits=0

    def clear(self):
        with self.lock:self.entries.clear();self.bytes=0

    def block(self,data,level,last):
        key=(hashlib.sha256(data).digest(),len(data),level,last)
        with self.lock:
            found=self.entries.get(key)
            if found is not None:
                self.entries.move_to_end(key);self.hits+=1;return found
        result=_block(data,level,last)
        with self.lock:
            if key not in self.entries and len(result)<=self.budget:
                self.entries[key]=result;self.bytes+=len(result)
                while self.bytes>self.budget:
                    _,removed=self.entries.popitem(last=False);self.bytes-=len(removed)
        return result


class _ReadyBlock:
    def __init__(self):self.value=None
    def compress(self,data):
        if self.value is None:raise RuntimeError('Missing compressed block')
        result=self.value;self.value=None;return result
    def flush(self):return b''


def write_member(archive,info,data,level,cancelled=lambda:False,*,chunk_size=8*1024*1024,split_at=None):
    workers=min(4,os.cpu_count() or 1)
    if info.compress_type!=ZIP_DEFLATED or len(data)<chunk_size*2 or workers<2:
        archive.writestr(copy.copy(info),data,compresslevel=level);return
    metadata=copy.copy(info);metadata.file_size=len(data);metadata._compresslevel=level
    view=memoryview(data);pending=deque();cursor=0
    from core.ne_save_work import deflate_cache
    cache=deflate_cache()
    compress=cache.block if cache is not None else _block
    if split_at is not None and not 0<split_at<len(view):split_at=None
    def check():
        if cancelled():
            from formats.ne_loader import LoadCancelled
            raise LoadCancelled()
    # CPython 3.11's ZipFile writer supplies CRC/sizes using the uncompressed
    # input. Replace only its compressor with precomputed standard blocks.
    with ThreadPoolExecutor(max_workers=workers,thread_name_prefix='ntb-deflate') as pool:
        def submit():
            nonlocal cursor
            boundary=split_at if split_at is not None and cursor<split_at else len(view)
            end=min(boundary,cursor+chunk_size);part=view[cursor:end]
            pending.append((part,pool.submit(compress,part,level,end==len(view))))
            cursor=end
        for _ in range(workers):
            if cursor<len(view):submit()
        with archive.open(metadata,'w',force_zip64=len(data)>=2**31) as output:
            if not hasattr(output,'_compressor'):
                raise RuntimeError('Unsupported ZIP writer')
            ready=_ReadyBlock();output._compressor=ready
            while pending:
                check();part,future=pending.popleft();ready.value=future.result()
                check();output.write(part)
                if cursor<len(view):submit()
