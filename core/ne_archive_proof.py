"""Session-local byte proofs avoid repeatedly inflating unchanged archives.

Every lookup hashes all archive bytes, including assets and metadata. A proof
is inserted only after ZIP/CRC decoding and equal before/after fingerprints.
This never substitutes a file timestamp for content validation.
"""
from collections import OrderedDict
import hashlib


class ArchiveProofs:
    def __init__(self, budget=512*1024*1024):
        self.entries=OrderedDict()
        self.budget=budget
        self.hits=0

    def clear(self):
        self.entries.clear()

    def get(self, digest):
        value=self.entries.get(digest)
        if value is not None:
            self.entries.move_to_end(digest)
            self.hits+=1
        return value

    def put(self, digest, bundle):
        if type(bundle) is not bytes or len(bundle)>self.budget:return
        self.entries[digest]=bundle
        self.entries.move_to_end(digest)
        while (len(self.entries)>4 or
               sum({id(v):len(v) for v in self.entries.values()}.values())>self.budget):
            self.entries.popitem(last=False)


def fingerprint(archive):
    stream=archive.fp
    position=stream.tell()
    digest=hashlib.sha256()
    try:
        stream.seek(0)
        while True:
            chunk=stream.read(4*1024*1024)
            if not chunk:break
            digest.update(chunk)
        return digest.digest()
    finally:
        stream.seek(position)


def read_bundle(archive, expected=None):
    from core.ne_save_work import archive_proofs, checkpoint
    proofs=archive_proofs()
    if proofs is None:return archive.read('noteBundle')
    checkpoint()
    before=fingerprint(archive)
    bundle=proofs.get(before)
    if bundle is not None:return bundle
    bundle=archive.read('noteBundle')  # ZipFile verifies the member CRC.
    if fingerprint(archive)!=before:
        raise ValueError('校验期间笔记文件发生变化，已停止保存；当前编辑仍保留。')
    if type(expected) is bytes and bundle==expected:bundle=expected
    proofs.put(before,bundle)
    checkpoint()
    return bundle
