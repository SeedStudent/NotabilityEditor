"""Immutable curve blocks with a spatial index; original samples remain intact."""
import math
from PyQt6.QtCore import QPointF,QRectF
from PyQt6.QtGui import QPainterPath


class LiveChunks:
    BLOCK=64
    CELL=128.

    def __init__(self,points,append):
        self.append=append
        self.blocks=[];self.cells={};self.wide=set()
        self.stable=QPainterPath(QPointF(*points[0]))
        self.next_index=1;self.block_start=1
        self.tail=QPainterPath(self.stable)
        self.visited=0

    def _cells(self,rect):
        left,right=math.floor(rect.left()/self.CELL),math.floor(rect.right()/self.CELL)
        top,bottom=math.floor(rect.top()/self.CELL),math.floor(rect.bottom()/self.CELL)
        if (right-left+1)*(bottom-top+1)>256:return None
        return [(x,y) for x in range(left,right+1) for y in range(top,bottom+1)]

    def update(self,points):
        # Capture stabilization and corner detection can inspect or move the
        # newest neighbours. Never freeze those segments into an old block.
        while self.next_index<=len(points)-6:
            self.append(self.stable,points,self.next_index)
            self.next_index+=1
            if self.next_index-self.block_start>=self.BLOCK:
                index=len(self.blocks);bounds=self.stable.controlPointRect()
                self.blocks.append((self.stable,bounds))
                cells=self._cells(bounds)
                if cells is None:self.wide.add(index)
                else:
                    for cell in cells:self.cells.setdefault(cell,set()).add(index)
                self.stable=QPainterPath(QPointF(*points[self.next_index-1]))
                self.block_start=self.next_index
        self.tail=QPainterPath(self.stable)
        for index in range(self.next_index,len(points)):
            self.append(self.tail,points,index)

    def path(self,clip=None):
        if not self.blocks:
            self.visited=0
            return QPainterPath(self.tail)
        if clip is None:indices=range(len(self.blocks))
        else:
            cells=self._cells(clip)
            if cells is None:indices=range(len(self.blocks))
            else:
                found=set(self.wide)
                for cell in cells:found.update(self.cells.get(cell,()))
                indices=sorted(found)
        result=QPainterPath();last=-2;self.visited=0
        for index in indices:
            path,bounds=self.blocks[index];self.visited+=1
            if clip is not None and not bounds.adjusted(-.001,-.001,.001,.001).intersects(clip):continue
            if index==last+1:result.connectPath(path)
            else:result.addPath(path)
            last=index
        if clip is None or self.tail.controlPointRect().adjusted(-.001,-.001,.001,.001).intersects(clip):
            if last==len(self.blocks)-1:result.connectPath(self.tail)
            else:result.addPath(self.tail)
        return result
