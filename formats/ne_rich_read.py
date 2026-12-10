"""Replay native text insertion/removal and range styles for editable blocks."""
import struct,copy
from formats import ne_ntb as n

DECORATORS={0:'none',1:'bullet',2:'number',3:'check',4:'blockquote',5:'codeblock'}
HEADING_SIZES={24.:1,21.:2,18.:3}

def read(events,b,page_indices=None,layer_states=None):
    blocks={};content={};paragraphs={};checkboxes={}
    def seq(at):return struct.unpack_from('<3I',b.data,at) if at else None
    def target(p,slot):
        at=p.field(slot)
        return b.u32(at+4) if at and not b.u32(at) else None
    def string(p,slot):
        at=p.field(slot)
        if not at:return ''
        v=at+b.u32(at);size=b.u32(v)
        return b.data[v+4:v+4+size].decode('utf8') if size<=1000000 and b.valid(v+4,size) else ''
    def default():return dict(size=14.,bold=False,italic=False,underline=False,strike=False,color='#171a20',highlight=None,family='Arial',sup=False,sub=False,code=False)
    for _,e in events:
        kind=b.data[e.field(4)] if e.field(4) else -1;p=n.payload_table(b,e);ref=e.field(0)
        if not p or not ref or b.u32(ref):continue
        ident=b.u32(ref+4)
        if kind==22 and (not p.field(0) or b.data[p.field(0)]==0) and all(p.field(i) for i in (2,3,6)):
            owner=n.field_u32(b,p,2,4);page=n.field_u32(b,p,2,8)
            if page_indices:page=page_indices.get((owner,page),page_indices.get(owner))
            x,y=struct.unpack_from('<2f',b.data,p.field(3));w,h=struct.unpack_from('<2f',b.data,p.field(6))
            paper=n.child_table(b,p,15);color='#ffffff'
            if paper and paper.field(4):color='#'+bytes(b.data[paper.field(4):paper.field(4)+3]).hex()
            blocks[ident]=dict(page=page,x=x,y=y,width=w,height=h,event_id=ident,background=color,margins=struct.unpack_from('<4f',b.data,p.field(19)) if p.field(19) else (3.,10.,5.,5.))
            content.setdefault(ident,[]);paragraphs.setdefault(ident,[]);checkboxes.setdefault(ident,{})
        elif kind in (7,8):
            field=target(p,2)
            if field not in blocks:continue
            chars=content[field];location=seq(p.field(0));pos=0
            if location is not None:
                match=next((i for i,c in enumerate(chars) if c['id']==location),None)
                if match is None:continue
                pos=match+1
            text=string(p,1) if kind==8 else chr(n.field_u32(b,p,1) or 0)
            inherited=copy.deepcopy(chars[pos-1]['style']) if pos else default()
            chars[pos:pos]=[dict(id=(0,ident,i),text=ch,visible=True,style=copy.deepcopy(inherited)) for i,ch in enumerate(text)]
        elif kind in (9,10,11):
            field=target(p,1)
            if field not in content:continue
            locs=[]
            if kind==9:locs=[seq(p.field(0))]
            elif p.field(0):
                v=p.field(0)+b.u32(p.field(0));count=b.u32(v)
                if count<=200000 and b.valid(v+4,count*12):locs=[seq(v+4+i*12) for i in range(count)]
            wanted=set(locs)
            for c in content[field]:
                if c['id'] in wanted:c['visible']=kind==11
        elif kind==12:
            field=target(p,2)
            if field not in content:continue
            chars=content[field]
            def boundary(at,end=False):
                if not at:return len(chars) if end else 0
                typ=b.data[at+12]
                if typ==2:return 0
                if typ==3:return len(chars)
                index=next((i for i,c in enumerate(chars) if c['id']==seq(at)),None)
                return index+(1 if typ==1 else 0) if index is not None else None
            start,end=boundary(p.field(0)),boundary(p.field(1),True)
            if start is None or end is None:continue
            changes={}
            for slot,key in ((3,'bold'),(4,'italic'),(5,'underline'),(11,'sup'),(12,'sub'),(13,'strike'),(14,'code')):
                t=n.child_table(b,p,slot)
                if t:changes[key]=bool(t.field(0) and b.data[t.field(0)])
            for slot,key in ((6,'highlight'),(9,'color')):
                t=n.child_table(b,p,slot)
                if t:changes[key]='#'+bytes(b.data[t.field(0):t.field(0)+3]).hex() if t.field(0) else (None if key=='highlight' else '#171a20')
            t=n.child_table(b,p,8)
            if t and t.field(0):changes['size']=b.f32(t.field(0))
            t=n.child_table(b,p,7)
            if t:changes['family']=string(t,0) or 'Arial'
            t=n.child_table(b,p,10)
            if t:changes['link']=string(t,0) or None
            for c in chars[start:end]:
                c['style'].update({k:v for k,v in changes.items()
                                   if v is not None or k=='highlight'})
                if 'link' in changes and changes['link'] is None:c['style'].pop('link',None)
        elif kind==13:
            field=target(p,7)
            if field not in paragraphs:continue
            align=n.child_table(b,p,3);decor=n.child_table(b,p,5);indent=n.child_table(b,p,2);lang=n.child_table(b,p,8)
            changes={}
            if align:changes['align']={1:'left',2:'center',3:'right'}.get(b.data[align.field(0)] if align.field(0) else 0,'left')
            if decor:
                kind_name=DECORATORS.get(b.data[decor.field(0)] if decor.field(0) else 0,'none')
                changes['list']=kind_name
            # The official editor sends each paragraph property independently:
            # its language selector emits no decorator, and outdent emits a
            # SetIndentLevel whose scalar value may be the default zero.
            if indent:
                level=b.data[indent.field(0)] if indent.field(0) else 0
                changes['indent']=min(7,level+1)
            if lang:changes['language']=string(lang,0) or 'plaintext'
            paragraphs[field].append((seq(p.field(0)),seq(p.field(1)),changes))
        elif kind==28:
            field=target(p,0)
            if field not in checkboxes:continue
            location=seq(p.field(1)) if p.field(1) else None
            checked=bool(b.data[p.field(2)]) if p.field(2) else False
            previous=checkboxes[field].get(location)
            if previous is None or ident>previous[0]:
                checkboxes[field][location]=(ident,checked)
    hidden=n.hidden_image_event_ids(events,b);layers=n.native_image_event_state(events,b) if layer_states is None else layer_states
    result=[]
    for ident,block in blocks.items():
        if ident in hidden or block['page'] is None:continue
        chars=content[ident];runs=[];parts=[];anchor=None
        def finish():
            state=dict(runs=copy.deepcopy(runs),heading=0,align='left',list='none')
            index=next((i for i,c in enumerate(chars) if c['id']==anchor),-1)
            for start,end,changes in paragraphs[ident]:
                a=next((i for i,c in enumerate(chars) if c['id']==start),-1)
                z=next((i for i,c in enumerate(chars) if c['id']==end),len(chars))
                if a<=index<z:state.update(changes)
            if state['list'] not in ('bullet','number','check') or state.get('indent',1)<=1:
                state.pop('indent',None)
            if state['list']!='codeblock':state.pop('language',None)
            if state['list']=='check':
                state['checked']=checkboxes[ident].get(anchor,(None,False))[1]
            if state['list']=='codeblock':
                for run in state['runs']:run['code']=True
            if runs and all(r['bold'] and r['size']==runs[0]['size'] for r in runs):
                state['heading']=HEADING_SIZES.get(round(runs[0]['size'],2),0)
            parts.append(state);runs.clear()
        for c in chars:
            if not c['visible']:continue
            if c['text']=='\n':finish();anchor=c['id'];continue
            r=dict(c['style'],text=c['text'])
            for key in ('sup','sub','code'):
                if not r.get(key):r.pop(key,None)
            if runs and all(r.get(k)==runs[-1].get(k) for k in set(r)|set(runs[-1]) if k!='text'):runs[-1]['text']+=r['text']
            else:runs.append(r)
        finish()
        from images.ne_rich_text import plain
        state=layers.get(ident,{})
        result.append(dict(block,rich=parts,text=plain(parts),z_index=state.get('z_index',0),locked=state.get('locked',False)))
    return result
