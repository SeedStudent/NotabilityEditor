/* Closed winding regions and round-stroke hit testing in note coordinates. */
'use strict';
const TabletSelection = (() => {
  const epsilon = 1e-8;
  const cross = (a,b,p) => (b[0]-a[0])*(p[1]-a[1])-(b[1]-a[1])*(p[0]-a[0]);
  function pointSegment(p,a,b) {
    const dx=b[0]-a[0],dy=b[1]-a[1],length=dx*dx+dy*dy;
    const t=length?Math.max(0,Math.min(1,((p[0]-a[0])*dx+(p[1]-a[1])*dy)/length)):0;
    return Math.hypot(p[0]-a[0]-t*dx,p[1]-a[1]-t*dy);
  }
  function segmentDistance(a,b,c,d) {
    const abC=cross(a,b,c),abD=cross(a,b,d),cdA=cross(c,d,a),cdB=cross(c,d,b);
    if(((abC>0&&abD<0)||(abC<0&&abD>0))&&
       ((cdA>0&&cdB<0)||(cdA<0&&cdB>0)))return 0;
    return Math.min(pointSegment(a,c,d),pointSegment(b,c,d),pointSegment(c,a,b),pointSegment(d,a,b));
  }
  function inside(p,poly) {
    let winding=0;
    for(let i=0;i<poly.length;i++) {
      const a=poly[i],b=poly[(i+1)%poly.length];
      if(pointSegment(p,a,b)<epsilon)return true;
      if(a[1]<=p[1]&&b[1]>p[1]&&cross(a,b,p)>0)winding++;
      if(a[1]>p[1]&&b[1]<=p[1]&&cross(a,b,p)<0)winding--;
    }
    return winding!==0;
  }
  function hasArea(poly) {
    if(poly.length<3)return false;
    const a=poly[0],b=poly.find(p=>Math.hypot(p[0]-a[0],p[1]-a[1])>epsilon);
    return !!b&&poly.some(p=>Math.abs(cross(a,b,p))>epsilon);
  }
  function bounds(points,pad=0) {
    const box=[Infinity,Infinity,-Infinity,-Infinity];
    for(const p of points) {
      box[0]=Math.min(box[0],p[0]-pad);box[1]=Math.min(box[1],p[1]-pad);
      box[2]=Math.max(box[2],p[0]+pad);box[3]=Math.max(box[3],p[1]+pad);
    }
    return box;
  }
  function overlaps(a,b) {return a[0]<=b[2]&&b[0]<=a[2]&&a[1]<=b[3]&&b[1]<=a[3];}
  function segments(stroke) {
    const pts=stroke.points,result=[];
    for(let i=1;i<pts.length;i++) {
      const factor=stroke.tool==='highlight'||stroke.brush==='marker'?1:
        .65+((pts[i][2]??.5)+(pts[i-1][2]??.5))*.35;
      result.push([pts[i-1],pts[i],stroke.filled?0:stroke.width*factor/2]);
    }
    if(stroke.filled&&pts.length)result.push([pts.at(-1),pts[0],0]);
    if(pts.length===1)result.push([pts[0],pts[0],stroke.width/2]);
    return result;
  }
  function strokeHit(stroke,poly,mode='exact') {
    if(stroke.locked||!stroke.points.length)return false;
    const contained=mode==='contained',edges=segments(stroke);
    let intersects=false;
    for(const [a,b,radius] of edges) {
      const aInside=inside(a,poly),bInside=inside(b,poly);
      if(contained&&(!aInside||!bInside))return false;
      intersects ||= aInside||bInside;
      for(let i=0;i<poly.length;i++) {
        if(segmentDistance(a,b,poly[i],poly[(i+1)%poly.length])<=radius+epsilon) {
          if(contained)return false;
          intersects=true;
        }
      }
    }
    if(stroke.filled&&poly.some(p=>inside(p,stroke.points))) {
      if(contained)return false;
      intersects=true;
    }
    return contained||intersects;
  }
  function select(strokes,poly,mode='exact') {
    if(!hasArea(poly))return new Set();
    const box=bounds(poly),result=new Set();
    for(const stroke of strokes) {
      if(overlaps(box,bounds(stroke.points,stroke.filled?0:stroke.width*1.05))&&strokeHit(stroke,poly,mode))
        result.add(stroke.id);
    }
    return result;
  }
  function click(strokes,p,tolerance) {
    for(let i=strokes.length-1;i>=0;i--) {
      const stroke=strokes[i];
      if(stroke.locked)continue;
      if(stroke.filled&&inside(p,stroke.points))return stroke.id;
      if(segments(stroke).some(([a,b,r])=>pointSegment(p,a,b)<=r+tolerance))return stroke.id;
    }
    return undefined;
  }
  return {select,click,inside,strokeHit};
})();
if(typeof module!=='undefined'&&module.exports)module.exports=TabletSelection;
