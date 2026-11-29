"""Bounded, thread-safe page materialization from indexed native ink."""
from collections import OrderedDict
from collections.abc import Mapping
import threading
from lxml import etree


class LazyInk(Mapping):
    def __init__(self, records, render, height):
        self.records = records
        self.render = render
        self.height = height
        self.cache = OrderedDict()
        self.bytes = 0
        self.lock = threading.RLock()
        self.materialized_pages = set()

    def __iter__(self): return iter(self.records)
    def __len__(self): return len(self.records)

    def __getitem__(self, page):
        with self.lock:
            if page not in self.records: raise KeyError(page)
            if page in self.cache:
                self.cache.move_to_end(page)
                return self.cache[page][0]
            result = tuple(self.render(self.records[page]))
            cost = sum(map(len, result))
            self.materialized_pages.add(page)
            if cost <= 32 * 1024 * 1024:
                self.cache[page] = (result, cost)
                self.bytes += cost
                while self.bytes > 32 * 1024 * 1024 or len(self.cache) > 6:
                    _, (_, old) = self.cache.popitem(last=False)
                    self.bytes -= old
            return result


class LazySpill(Mapping):
    def __init__(self, ink, owners):
        self.ink, self.owners = ink, owners
    def __iter__(self): return iter(self.owners)
    def __len__(self): return len(self.owners)
    def __getitem__(self, page):
        if page not in self.owners: raise KeyError(page)
        result = []
        for owner, ids in self.owners[page].items():
            for raw in self.ink[owner]:
                el = etree.fromstring(raw)
                if int(el.get('data-event-id', '-1')) in ids:
                    result.append((owner, raw))
        return result
