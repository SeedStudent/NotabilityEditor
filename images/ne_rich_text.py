"""Portable rich text runs shared by the Qt editor and native NTB writer."""
import hashlib,json,math,re
from PyQt6.QtCore import Qt
from PyQt6.QtGui import (QTextDocument,QTextCursor,QTextCharFormat,QTextBlockFormat,
                        QTextFormat,QFont,QColor,QTextListFormat)

HEADINGS={1:24.,2:21.,3:18.,4:14.,5:14.,6:14.}
COLORS=re.compile(r'#[0-9a-fA-F]{6}')
RUN_BASE={'text','size','bold','italic','underline','strike','color','highlight','family'}
RUN_EXTRA={'sup','sub','link','code'}
BLOCK_BASE={'runs','heading','align','list'}
BLOCK_EXTRA={'indent','checked','language'}
BLOCK_KINDS=('none','bullet','number','check','blockquote','codeblock')

SOURCE_FLAG='neSourceBacked'
RAW_STATE=1
BOLD_STATE=2
MARKER_COLOR='#94a3b8'
MARKER_MIN_SIZE=1.0

class SafeDocument(QTextDocument):
    def loadResource(self,kind,url):
        # Markdown never reads remote images or local files.
        return None

def plain(blocks):return '\n'.join(''.join(r['text'] for r in b['runs']) for b in blocks)

def validate(blocks):
    if not isinstance(blocks,list) or not 1<=len(blocks)<=2000:raise ValueError('富文本段落无效')
    count=0
    for b in blocks:
        if not isinstance(b,dict) or not BLOCK_BASE<=set(b) or set(b)-BLOCK_BASE-BLOCK_EXTRA:raise ValueError('富文本段落格式无效')
        if b['heading'] not in (0,1,2,3,4,5,6) or b['align'] not in ('left','center','right') or b['list'] not in BLOCK_KINDS:raise ValueError('富文本段落格式无效')
        if 'indent' in b and (type(b['indent']) is not int or not 0<=b['indent']<=7):raise ValueError('列表缩进无效')
        if 'checked' in b and type(b['checked']) is not bool:raise ValueError('任务勾选状态无效')
        if 'language' in b and (not isinstance(b['language'],str) or len(b['language'])>64 or '\n' in b['language']):raise ValueError('代码语言无效')
        if not isinstance(b['runs'],list):raise ValueError('富文本片段无效')
        for r in b['runs']:
            if not isinstance(r,dict) or not RUN_BASE<=set(r) or set(r)-RUN_BASE-RUN_EXTRA:raise ValueError('富文本片段字段无效')
            if not isinstance(r['text'],str) or '\n' in r['text'] or '\ufffc' in r['text']:raise ValueError('仅支持文字内容')
            if type(r['size']) not in (float,int) or not math.isfinite(r['size']) or not 4<=r['size']<=144:raise ValueError('字号须为 4–144')
            if any(type(r[k]) is not bool for k in ('bold','italic','underline','strike')):raise ValueError('字符格式无效')
            if not COLORS.fullmatch(r['color']) or (r['highlight'] is not None and not COLORS.fullmatch(r['highlight'])):raise ValueError('字符颜色无效')
            if not isinstance(r['family'],str) or len(r['family'])>100:raise ValueError('字体名称无效')
            if any(k in r and type(r[k]) is not bool for k in ('sup','sub','code')):raise ValueError('字符格式无效')
            if 'link' in r and (not isinstance(r['link'],str) or len(r['link'])>2048 or '\n' in r['link']):raise ValueError('超链接地址无效')
            count+=1
    if count>12000 or len(plain(blocks))>12000:raise ValueError('富文本最多 12,000 字或片段')

def base_run(style,text=''):
    return dict(text=text,size=float(style['size']),bold=style['bold'],italic=style['italic'],underline=style['underline'],strike=False,color=style['color'],highlight=None,family='Arial')

def char_format(r):
    f=QTextCharFormat();f.setFontPointSize(r['size']*72/96)
    f.setFontFamilies([r['family']]);f.setFontWeight(QFont.Weight.Bold if r['bold'] else QFont.Weight.Normal)
    f.setFontItalic(r['italic']);f.setFontUnderline(r['underline']);f.setFontStrikeOut(r['strike'])
    f.setForeground(QColor(r['color']))
    if r['highlight']:f.setBackground(QColor(r['highlight']))
    if r.get('sup'):f.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignSuperScript)
    elif r.get('sub'):f.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignSubScript)
    if r.get('code'):
        f.setFontFixedPitch(True)
        if r['family'].lower() in ('arial','sans serif'):f.setFontFamilies(['Consolas'])
    if r.get('link'):
        f.setAnchor(True);f.setAnchorHref(r['link'])
        if not f.fontUnderline():f.setFontUnderline(True)
    return f

def document(style):
    from images.ne_markdown_render import restore_document
    restored=restore_document(style)
    if restored is not None:return restored
    return document_from_blocks(style)


def document_from_blocks(style):
    """Build semantic rich text without importing Markdown display restoration."""
    doc=SafeDocument();doc.setDocumentMargin(0)
    font=QFont('Arial');font.setPointSizeF(style['size']*72/96);doc.setDefaultFont(font)
    blocks=style.get('rich') or [dict(runs=[base_run(style,t)],heading=0,align=style['alignment'],list='none') for t in style['text'].split('\n')]
    cur=QTextCursor(doc)
    for i,b in enumerate(blocks):
        if i:cur.insertBlock()
        bf=QTextBlockFormat();bf.setHeadingLevel(b['heading']);bf.setAlignment({'left':Qt.AlignmentFlag.AlignLeft,'center':Qt.AlignmentFlag.AlignHCenter,'right':Qt.AlignmentFlag.AlignRight}[b['align']])
        kind=b['list']
        if kind=='blockquote':
            bf.setProperty(QTextFormat.Property.BlockQuoteLevel,1);bf.setLeftMargin(24);bf.setRightMargin(24)
        elif kind=='codeblock':
            bf.setNonBreakableLines(True);bf.setProperty(QTextFormat.Property.BlockCodeFence,'```');bf.setProperty(QTextFormat.Property.BlockCodeLanguage,b.get('language') or 'plaintext')
        cur.setBlockFormat(bf)
        if kind in ('bullet','number','check'):
            lf=QTextListFormat();lf.setStyle(QTextListFormat.Style.ListDecimal if kind=='number' else QTextListFormat.Style.ListDisc);lf.setIndent(max(1,min(8,b.get('indent',1))));cur.createList(lf)
            if kind=='check':
                marker=QTextBlockFormat.MarkerType.Checked if b.get('checked') else QTextBlockFormat.MarkerType.Unchecked
                current=cur.blockFormat();current.setMarker(marker);cur.setBlockFormat(current)
        for r in b['runs']:
            cur.insertText(r['text'],char_format(dict(r,code=True) if kind=='codeblock' else r))
    return doc

def source_document(doc):
    return bool(doc.property(SOURCE_FLAG))

def _scratch(style):
    doc=SafeDocument();doc.setDocumentMargin(0)
    font=QFont(style.get('family') or 'Arial')
    font.setPointSizeF(float(style['size'])*72/96)
    font.setBold(bool(style.get('bold')));font.setItalic(bool(style.get('italic')))
    font.setUnderline(bool(style.get('underline')));font.setStrikeOut(bool(style.get('strike',False)))
    doc.setDefaultFont(font)
    return doc

def highlight_markup(text):
    """Turn ==text== into inline HTML that Qt's Markdown parser understands."""
    out=[];i=0;n=len(text);fence=None
    while i<n:
        ch=text[i]
        if ch=='\\' and i+1<n:
            out.append(text[i:i+2]);i+=2;continue
        if ch=='`':
            j=i
            while j<n and text[j]=='`':j+=1
            run=text[i:j]
            if fence is None:fence=run
            elif fence==run:fence=None
            out.append(run);i=j;continue
        if fence is None and text.startswith('==',i):
            close=text.find('==',i+2)
            if close>i+2 and '\n' not in text[i:close]:
                out.append('<span style="background-color:#fff176">'+text[i+2:close]+'</span>')
                i=close+2;continue
        out.append(ch);i+=1
    return ''.join(out)

def _block_runs(block,style,kind,heading):
    runs=[];it=block.begin()
    while not it.atEnd():
        frag=it.fragment();it+=1
        if not frag.isValid():continue
        f=frag.charFormat();text=frag.text().replace('\u2028',' ').replace('\ufffc','')
        if not text:continue
        r=base_run(style,text)
        r.update(size=f.fontPointSize()*96/72 if f.fontPointSize()>0 else float(style['size']),
                 bold=f.fontWeight()>=QFont.Weight.Bold or bool(style.get('bold')),
                 italic=f.fontItalic() or bool(style.get('italic')),
                 underline=f.fontUnderline() or bool(style.get('underline')),
                 strike=f.fontStrikeOut() or bool(style.get('strike')))
        if f.foreground().style()!=Qt.BrushStyle.NoBrush:r['color']=f.foreground().color().name()
        if f.background().style()!=Qt.BrushStyle.NoBrush:r['highlight']=f.background().color().name()
        families=f.fontFamilies()
        if families:r['family']=families[0]
        fixed=f.fontFixedPitch() or bool(families and families[0].lower() in ('monospace','consolas','courier new'))
        if kind=='codeblock' or fixed:r['code']=True
        if f.verticalAlignment()==QTextCharFormat.VerticalAlignment.AlignSuperScript:r['sup']=True
        elif f.verticalAlignment()==QTextCharFormat.VerticalAlignment.AlignSubScript:r['sub']=True
        if f.isAnchor() and f.anchorHref():
            r['link']=f.anchorHref();r['underline']=True
        if heading:r['size']=HEADINGS[heading];r['bold']=True
        elif r.get('code'):r['size']=float(style['size'])
        runs.append(r)
    return runs

def inline_runs(text,style,heading=0):
    """Parse one raw inline Markdown line into rich runs using Qt as the oracle."""
    if not text:return []
    doc=_scratch(style)
    doc.setMarkdown('\u2060'+highlight_markup(text),QTextDocument.MarkdownFeature.MarkdownDialectGitHub)
    runs=_block_runs(doc.begin(),style,'none',heading)
    if runs:
        runs[0]['text']=runs[0]['text'][1:]
        if not runs[0]['text']:runs.pop(0)
    return runs

def _merge_spans(items,text):
    merged=[]
    for start,length,flags,marker in items:
        if length<=0:continue
        if merged and merged[-1][3]==marker and merged[-1][2]==flags and merged[-1][0]+merged[-1][1]==start:
            merged[-1]=(merged[-1][0],merged[-1][1]+length,flags,marker)
        else:merged.append((start,length,flags,marker))
    return merged

def scan_inline(text):
    """Display-only tokenizer: yields (start,length,flags,is_marker)."""
    items=[]
    def walk(start,end,flags):
        i=start
        while i<end:
            low=text[i:i+6].lower()
            if text[i]=='\\' and i+1<end:
                items.append((i,1,flags,True));items.append((i+1,1,flags,False));i+=2;continue
            if text.startswith('**',i):
                j=text.find('**',i+2,end)
                if j>i+2:
                    items.append((i,2,flags,True));walk(i+2,j,dict(flags,bold=True));items.append((j,2,flags,True));i=j+2;continue
            if text.startswith('~~',i):
                j=text.find('~~',i+2,end)
                if j>i+2:
                    items.append((i,2,flags,True));walk(i+2,j,dict(flags,strike=True));items.append((j,2,flags,True));i=j+2;continue
            if text.startswith('==',i):
                j=text.find('==',i+2,end)
                if j>i+2:
                    items.append((i,2,flags,True));walk(i+2,j,dict(flags,highlight=True));items.append((j,2,flags,True));i=j+2;continue
            if low.startswith('<u>'):
                j=text.lower().find('</u>',i+3,end)
                if j>=0:
                    items.append((i,3,flags,True));walk(i+3,j,dict(flags,underline=True));items.append((j,4,flags,True));i=j+4;continue
            if low.startswith('<sup>'):
                j=text.lower().find('</sup>',i+5,end)
                if j>=0:
                    items.append((i,5,flags,True));walk(i+5,j,dict(flags,sup=True));items.append((j,6,flags,True));i=j+6;continue
            if low.startswith('<sub>'):
                j=text.lower().find('</sub>',i+5,end)
                if j>=0:
                    items.append((i,5,flags,True));walk(i+5,j,dict(flags,sub=True));items.append((j,6,flags,True));i=j+6;continue
            if low.startswith('<span'):
                k=text.find('>',i,end);j=text.lower().find('</span>',k+1,end) if k>=0 else -1
                if k>=0 and j>=0:
                    tag=text[i:k+1]
                    extra=dict(flags)
                    color=re.search(r'color:\s*(#[0-9a-fA-F]{6})',tag)
                    background=re.search(r'background-color:\s*(#[0-9a-fA-F]{6})',tag)
                    size=re.search(r'font-size:\s*([0-9.]+)pt',tag)
                    family=re.search(r'font-family:\s*([^;"]+)',tag)
                    if color:extra['color']=color.group(1)
                    if background:extra['background']=background.group(1)
                    if size:extra['size']=float(size.group(1))
                    if family:extra['family']=family.group(1).strip()
                    items.append((i,k+1-i,flags,True));walk(k+1,j,extra);items.append((j,7,flags,True));i=j+7;continue
            if low.startswith('<a '):
                k=text.find('>',i,end);j=text.lower().find('</a>',k+1,end) if k>=0 else -1
                if k>=0 and j>=0:
                    href=re.search(r'href=["\']([^"\']*)',text[i:k+1])
                    items.append((i,k+1-i,flags,True));walk(k+1,j,dict(flags,link=href.group(1) if href else ''));items.append((j,4,flags,True));i=j+4;continue
            if text[i]=='`':
                j=i
                while j<end and text[j]=='`':j+=1
                run=text[i:j];close=text.find(run,j,end)
                if close>=0:
                    items.append((i,len(run),flags,True));items.append((j,close-j,dict(flags,code=True),False));items.append((close,len(run),flags,True));i=close+len(run);continue
            if text[i]=='[':
                close=text.find('](',i+1,end);rp=text.find(')',close+2,end) if close>=0 else -1
                if close>=0 and rp>=0:
                    items.append((i,1,flags,True));walk(i+1,close,dict(flags,link=text[close+2:rp]));items.append((close,rp+1-close,flags,True));i=rp+1;continue
            if text[i]=='*':
                j=text.find('*',i+1,end)
                if j>i+1:
                    items.append((i,1,flags,True));walk(i+1,j,dict(flags,italic=True));items.append((j,1,flags,True));i=j+1;continue
            if text[i]=='<':
                k=text.find('>',i,end)
                if k>=0:
                    items.append((i,k+1-i,flags,True));i=k+1;continue
            j=i+1
            while j<end and text[j] not in '*~=`[<\\':j+=1
            items.append((i,j-i,flags,False));i=j
    walk(0,len(text),{})
    return _merge_spans(items,text)

def inline_spans(text,style,heading=0):
    """(start,length,run,is_marker) display spans for the editor highlighter."""
    spans=[]
    for start,length,flags,marker in scan_inline(text):
        if marker:
            spans.append((start,length,None,True));continue
        run=base_run(style,text[start:start+length])
        if heading:run['size']=HEADINGS[heading];run['bold']=True
        if flags.get('bold'):run['bold']=True
        if flags.get('italic'):run['italic']=True
        if flags.get('strike'):run['strike']=True
        if flags.get('underline'):run['underline']=True
        if flags.get('sup'):run['sup']=True
        if flags.get('sub'):run['sub']=True
        if flags.get('highlight'):run['highlight']='#fff176'
        if flags.get('background'):run['highlight']=flags['background']
        if flags.get('color'):run['color']=flags['color']
        if flags.get('family'):run['family']=flags['family']
        if flags.get('size'):run['size']=flags['size']
        if flags.get('code'):
            run['code']=True;run['family']='Consolas';run['size']=float(style['size'])
        if flags.get('link') is not None:
            run['link']=flags.get('link') or '';run['underline']=True
            if run['color'].lower() in ('#171a20','#202124'):run['color']='#2563eb'
        spans.append((start,length,run,False))
    return spans

def _extract_source(doc,style):
    blocks=[];block=doc.begin()
    while block.isValid():
        bf=block.blockFormat();heading=min(6,max(0,bf.headingLevel()))
        align='center' if bf.alignment()&Qt.AlignmentFlag.AlignHCenter else 'right' if bf.alignment()&Qt.AlignmentFlag.AlignRight else 'left'
        listing=block.textList();kind='none';indent=0;checked=None;language=None
        if bf.hasProperty(QTextFormat.Property.BlockCodeFence) or bf.nonBreakableLines():
            kind='codeblock';language=bf.stringProperty(QTextFormat.Property.BlockCodeLanguage) or 'plaintext'
        elif bf.intProperty(QTextFormat.Property.BlockQuoteLevel)>0:
            kind='blockquote'
        elif listing:
            indent=listing.format().indent()
            if not 0<=indent<=7:raise ValueError('列表缩进最多 7 级')
            if bf.marker() in (QTextBlockFormat.MarkerType.Checked,QTextBlockFormat.MarkerType.Unchecked):
                kind='check';checked=bf.marker()==QTextBlockFormat.MarkerType.Checked
            elif listing.format().style() in (QTextListFormat.Style.ListDecimal,QTextListFormat.Style.ListLowerAlpha,QTextListFormat.Style.ListUpperAlpha):kind='number'
            else:kind='bullet'
        state=block.userState();text=block.text()
        if kind=='codeblock':runs=_block_runs(block,style,kind,heading)
        elif state>0 and state&RAW_STATE:
            base=dict(style,bold=bool(state&BOLD_STATE))
            runs=inline_runs(text,base,heading) if text else []
        else:runs=_block_runs(block,style,kind,heading)
        item=dict(runs=runs,heading=heading,align=align,list=kind)
        if indent>1:item['indent']=indent
        if kind=='check':item['checked']=bool(checked)
        if kind=='codeblock':item['language']=language
        blocks.append(item);block=block.next()
    validate(blocks);return blocks

def extract(doc,style):
    if source_document(doc):return _extract_source(doc,style)
    blocks=[];block=doc.begin()
    while block.isValid():
        bf=block.blockFormat();heading=min(6,max(0,bf.headingLevel()))
        align='center' if bf.alignment()&Qt.AlignmentFlag.AlignHCenter else 'right' if bf.alignment()&Qt.AlignmentFlag.AlignRight else 'left'
        listing=block.textList();kind='none';indent=0;checked=None;language=None
        if bf.hasProperty(QTextFormat.Property.BlockCodeFence) or bf.nonBreakableLines():
            kind='codeblock';language=bf.stringProperty(QTextFormat.Property.BlockCodeLanguage) or 'plaintext'
        elif bf.intProperty(QTextFormat.Property.BlockQuoteLevel)>0:
            kind='blockquote'
        elif listing:
            indent=listing.format().indent()
            if not 0<=indent<=7:raise ValueError('列表缩进最多 7 级')
            if bf.marker() in (QTextBlockFormat.MarkerType.Checked,QTextBlockFormat.MarkerType.Unchecked):
                kind='check';checked=bf.marker()==QTextBlockFormat.MarkerType.Checked
            elif listing.format().style() in (QTextListFormat.Style.ListDecimal,QTextListFormat.Style.ListLowerAlpha,QTextListFormat.Style.ListUpperAlpha):kind='number'
            else:kind='bullet'
        runs=[];it=block.begin()
        while not it.atEnd():
            frag=it.fragment();it+=1
            if not frag.isValid():continue
            f=frag.charFormat();text=frag.text().replace('\u2028',' ').replace('\ufffc','')
            if not text:continue
            r=base_run(style,text)
            r.update(size=f.fontPointSize()*96/72 if f.fontPointSize()>0 else float(style['size']),bold=f.fontWeight()>=QFont.Weight.Bold,italic=f.fontItalic(),underline=f.fontUnderline(),strike=f.fontStrikeOut())
            if f.foreground().style()!=Qt.BrushStyle.NoBrush:r['color']=f.foreground().color().name()
            if f.background().style()!=Qt.BrushStyle.NoBrush:r['highlight']=f.background().color().name()
            families=f.fontFamilies()
            if families:r['family']=families[0]
            fixed=f.fontFixedPitch() or (families and families[0].lower() in ('monospace','consolas','courier new'))
            if kind=='codeblock' or fixed:r['code']=True
            if f.verticalAlignment()==QTextCharFormat.VerticalAlignment.AlignSuperScript:r['sup']=True
            elif f.verticalAlignment()==QTextCharFormat.VerticalAlignment.AlignSubScript:r['sub']=True
            if f.isAnchor() and f.anchorHref():
                r['link']=f.anchorHref();r['underline']=True
            if heading:r['size']=HEADINGS[heading];r['bold']=True
            elif r.get('code'):r['size']=float(style['size'])
            runs.append(r)
        item=dict(runs=runs,heading=heading,align=align,list=kind)
        # Top-level lists keep the implicit indent of 1 so markdown and native
        # reads share one canonical shape; deeper levels stay explicit.
        if indent>1:item['indent']=indent
        if kind=='check':item['checked']=bool(checked)
        if kind=='codeblock':item['language']=language
        blocks.append(item);block=block.next()
    validate(blocks);return blocks

def markdown(source,style):
    if len(source)>60000:raise ValueError('Markdown 内容过长')
    doc=SafeDocument();font=QFont('Arial');font.setPointSizeF(style['size']*72/96);doc.setDefaultFont(font)
    # Qt handles CommonMark/GFM, including inline HTML underline. Highlight
    # is an explicit extension, applied only to literal paired == markers.
    doc.setMarkdown(source,QTextDocument.MarkdownFeature.MarkdownDialectGitHub)
    blocks=extract(doc,style)
    for b in blocks:
        output=[]
        for r in b['runs']:
            cursor=0
            for m in re.finditer(r'==([^=\n]+)==',r['text']):
                if m.start()>cursor:output.append(dict(r,text=r['text'][cursor:m.start()]))
                output.append(dict(r,text=m.group(1),highlight='#fff176'));cursor=m.end()
            if cursor<len(r['text']):output.append(dict(r,text=r['text'][cursor:]))
        b['runs']=output
    validate(blocks);return blocks


def blocks_hash(blocks):
    data=json.dumps(blocks,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf8')
    return hashlib.sha256(data).hexdigest()

def source_for(style,doc):
    """Use original source only while its rendered rich content is unchanged."""
    blocks=extract(doc,style)
    saved=style.get('markdown')
    if saved and saved.get('rich_hash')==blocks_hash(blocks):
        from images.ne_markdown_render import restore_document,snapshot
        original=restore_document(style)
        if original is None or snapshot(original)==snapshot(doc):return saved['source']
    from images.ne_markdown_codec import serialize
    return serialize(doc,style)
