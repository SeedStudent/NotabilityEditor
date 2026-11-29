"""Conservative page/spill index for validated attributed cubic streams.

Unrecognized encodings use the established decoder for the whole document.
The fast path retains original event bytes; no geometry is simplified.
"""
from collections import defaultdict
import math
import struct
import numpy as np


def index_simple_ink(buf, events, hidden, moves, page_indices, grouped,
                     grouped_layout, individual, height, layers, progress):
    from formats.ne_ntb import payload_table
    records=defaultdict(list); bounds=[]; owners=defaultdict(lambda:defaultdict(set))
    data=buf.data
    for index,(off,event) in enumerate(events):
        if progress and index % 128 == 0: progress(index,len(events))
        if not event.field(4) or data[event.field(4)] != 15: continue
        sequence=event.field(0)
        if not sequence or not buf.valid(sequence,8): return None
        ident=buf.u32(sequence+4)
        if ident in hidden: continue
        p=payload_table(buf,event)
        if not p:return None
        outline=p.field(10)
        if outline:
            if not buf.valid(outline,4):return None
            outline+=buf.u32(outline)
            if not buf.valid(outline,4) or buf.u32(outline):return None
        # Baseline z-order exists on ordinary ink too, even without layer-edit
        # events. Collect it here instead of decoding every payload twice.
        z=p.field(14) or event.field(1)
        if ident not in layers and buf.u32(sequence)==0 and z and buf.valid(z,8):
            layers.setdefault(ident,{})['z_index']=struct.unpack_from('<Q',data,z)[0]
        if p.field(4) and data[p.field(4)] == 3: return None
        ref=p.field(0); origin=p.field(1); vector=p.field(9)
        if not ref or not origin or not vector or not buf.valid(ref,12) or not buf.valid(origin,8): return None
        group,number=buf.u32(ref+4),buf.u32(ref+8)
        if ident in moves:
            _,group,number=moves[ident][0]
        page=grouped.get((group,number)) if grouped_layout else page_indices.get(group) if individual else number
        if page is None or not 0<=page<100000: return None
        ox,oy=moves[ident][1] if ident in moves else struct.unpack_from('<2f',data,origin)
        sx,sy=struct.unpack_from('<2f',data,p.field(3)) if p.field(3) and buf.valid(p.field(3),8) else (1.,1.)
        vector += buf.u32(vector)
        if not buf.valid(vector,4): return None
        length=buf.u32(vector);start=vector+4
        if not buf.valid(start,length) or length<18 or data[start]!=1: return None
        count=buf.u16(start+1)
        if count<2 or length != 18+(count-1)*31 or data[start+3]!=3: return None
        commands=np.ndarray((count-1,),dtype='u1',buffer=data,offset=start+18,strides=(31,))
        if np.any(commands): return None
        points=np.ndarray((count-1,6),dtype='<f4',buffer=data,offset=start+19,strides=(31,4))
        first=struct.unpack_from('<2f',data,start+4)
        if not np.isfinite(points).all() or not all(map(math.isfinite,(*first,ox,oy,sx,sy))): return None
        x0=min(float(points[:,0::2].min()),first[0])*sx+ox
        x1=max(float(points[:,0::2].max()),first[0])*sx+ox
        y0=min(float(points[:,1::2].min()),first[1])*sy+oy
        y1=max(float(points[:,1::2].max()),first[1])*sy+oy
        left,right=sorted((x0,x1));top,bottom=sorted((y0,y1))
        bounds.append((page,ident,int(layers.get(ident,{}).get('z_index',0)),'ink',(left,top,right,bottom)))
        records[page].append((off,event))
        low=max(0,math.floor(top/height)+page);high=min(99999,math.floor(bottom/height)+page)
        for target in range(low,high+1):
            if target!=page and top+page*height < (target+1)*height and bottom+page*height > target*height:
                owners[target][page].add(ident)
    return dict(records),bounds,dict(owners)
