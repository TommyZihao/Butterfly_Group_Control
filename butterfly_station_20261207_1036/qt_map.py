"""Native Qt metric route editor. The grid represents real metres.

Every route starts where its butterfly is parked and ends at a landing spot:
the first waypoint is flown to right after takeoff, the last one is descended onto.
"""
import math
import time
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF, QFont
from PySide6.QtWidgets import QApplication, QWidget
from model import Waypoint
from flight import build_route_path

PICK = 14        # px: grab radius of a waypoint or of a parked butterfly
LEG_PICK = 9     # px: distance from a route leg that counts as pointing at it
FLYING = {      # states worth a tag next to the butterfly on the map
    'launching': '起飞中', 'running': '航线执行', 'landing': '降落中',
}


def segment_distance(point, a, b):
    dx, dy = b.x()-a.x(), b.y()-a.y()
    length = dx*dx+dy*dy
    t = 0. if length == 0 else max(0., min(1., ((point.x()-a.x())*dx+(point.y()-a.y())*dy)/length))
    return math.hypot(point.x()-a.x()-t*dx, point.y()-a.y()-t*dy)


class RouteMap(QWidget):
    routeChanged = Signal()
    cursorChanged = Signal(str)
    vehiclePicked = Signal(int)
    waypointActivated = Signal(int)
    cursorLeft = Signal()

    def __init__(self, service, parent=None):
        super().__init__(parent)
        self.service=service
        self.number=None
        self.editing=True
        self.new_height=1.
        self.zoom=1.;self.pan=QPointF();self.drag_index=None;self.pan_origin=None
        self.appended=None;self.appended_at=0.  # waypoint a single click just added at the end
        self.setMinimumSize(380,320)
        self.setMouseTracking(True)

    def vehicle(self):
        return next((v for v in self.service.mission.vehicles if v.number==self.number),None)

    def busy(self):
        """Any butterfly inside an automatic phase locks route editing."""
        return any(r.launching or r.running or r.landing for r in self.service.fleet.runtime.values())

    def editable(self):
        return self.editing and not self.busy()

    def parked(self,v,now=None):
        """Fresh position of a butterfly, i.e. where its route starts; None without a fix."""
        r=self.service.fleet.runtime.get(v.number);m=self.service.mission
        now=time.monotonic() if now is None else now
        if not r or not r.pose or now-r.pose.stamp>m.pose_ttl:return None
        return r.pose

    def transform(self):
        m=self.service.mission
        scale=max(1,min((self.width()-100)/m.width,(self.height()-100)/m.depth))*self.zoom
        return scale,(self.width()-m.width*scale)/2+self.pan.x(),(self.height()+m.depth*scale)/2+self.pan.y()

    def screen(self,x,y):
        s,ox,oy=self.transform();return QPointF(ox+x*s,oy-y*s)

    def world(self,point):
        s,ox,oy=self.transform();return (point.x()-ox)/s,(oy-point.y())/s

    def fit(self):
        self.zoom=1.;self.pan=QPointF();self.update()

    def points(self,v):
        return [self.screen(w.x,w.y) for w in v.route]

    def nearest(self,pos):
        v=self.vehicle()
        if not v: return None
        hits=[(math.hypot(q.x()-pos.x(),q.y()-pos.y()),i) for i,q in enumerate(self.points(v))]
        if not hits: return None
        distance,index=min(hits)
        return index if distance<PICK else None

    def pick(self,pos):
        """Butterfly parked under the cursor, if any."""
        best=None
        for v in self.service.mission.vehicles:
            pose=self.parked(v)
            if not pose:continue
            q=self.screen(pose.x,pose.y);distance=math.hypot(q.x()-pos.x(),q.y()-pos.y())
            if distance<PICK+2 and (best is None or distance<best[0]):best=(distance,v.number)
        return best[1] if best else None

    def leg(self,pos):
        """Where a double-click inserts a waypoint: on a route leg, else None.

        The dashed start-to-first-waypoint line counts as well, so a point can be
        inserted before the first waypoint.
        """
        v=self.vehicle()
        if not v or not v.route:return None
        chain=[];offset=0
        pose=self.parked(v)
        if pose:chain.append(self.screen(pose.x,pose.y));offset=1
        chain+=self.points(v)
        best=None
        for i in range(len(chain)-1):
            distance=segment_distance(pos,chain[i],chain[i+1])
            if best is None or distance<best[0]:best=(distance,i)
        # chain[i] -> chain[i+1]: the new point goes just before chain[i+1].
        return best[1]+1-offset if best and best[0]<=LEG_PICK else None

    def add(self,pos,at):
        v=self.vehicle();x,y=self.world(pos);m=self.service.mission
        if len(v.route)>=500 or not m.contains(x,y,self.new_height):return False
        v.route.insert(at,Waypoint(round(x,2),round(y,2),self.new_height))
        self.appended,self.appended_at=at,time.monotonic()
        self.routeChanged.emit();self.update();return True

    def mousePressEvent(self,event):
        pos=event.position()
        if event.button()==Qt.MouseButton.MiddleButton:
            self.pan_origin=pos-self.pan;return
        v=self.vehicle()
        index=self.nearest(pos) if v else None
        if event.button()==Qt.MouseButton.RightButton:
            if self.editable() and index is not None:
                v.route.pop(index);self.routeChanged.emit();self.update()
            return
        if event.button()!=Qt.MouseButton.LeftButton:return
        if index is not None:self.drag_index=index;return
        picked=self.pick(pos)
        if picked is not None:
            if picked!=self.number:self.vehiclePicked.emit(picked)
            return
        if self.editable() and v:self.add(pos,len(v.route))

    def mouseDoubleClickEvent(self,event):
        pos=event.position();v=self.vehicle()
        if event.button()!=Qt.MouseButton.LeftButton or not v:return
        # The first click of this double-click already appended a waypoint at the end. Take it
        # back first: otherwise it is found under the cursor and its editor would open.
        fresh=(time.monotonic()-self.appended_at)*1000<QApplication.doubleClickInterval()+150
        appended=self.appended is not None and fresh and self.appended==len(v.route)-1
        if appended:v.route.pop()
        index=self.nearest(pos)
        if index is not None:
            self.drag_index=None;self.waypointActivated.emit(index);return   # a waypoint from before this gesture
        if not self.editable():
            if appended:self.routeChanged.emit();self.update()
            return
        at=self.leg(pos)
        self.add(pos,len(v.route) if at is None else at)   # not on a leg: the point simply goes back to the end

    def mouseMoveEvent(self,event):
        pos=event.position();x,y=self.world(pos)
        self.cursorChanged.emit(f'X {x:.2f} m     Y {y:.2f} m')
        if event.buttons() & Qt.MouseButton.MiddleButton and self.pan_origin is not None:
            self.pan=pos-self.pan_origin;self.update()
        elif self.drag_index is not None and self.editable() and self.vehicle():
            m=self.service.mission;p=self.vehicle().route[self.drag_index]
            p.x=round(max(m.margin,min(m.width-m.margin,x)),2)
            p.y=round(max(m.margin,min(m.depth-m.margin,y)),2)
            self.update()

    def mouseReleaseEvent(self,event):
        if self.drag_index is not None:self.routeChanged.emit()
        self.drag_index=None;self.pan_origin=None

    def leaveEvent(self,event):
        self.cursorLeft.emit();super().leaveEvent(event)

    def wheelEvent(self,event):
        before=self.world(event.position())
        self.zoom=max(.5,min(5,self.zoom*(1.15 if event.angleDelta().y()>0 else 1/1.15)))
        after=self.screen(*before);self.pan+=event.position()-after;self.update()

    def _landing_marker(self,p,q,color,size,caption):
        """A rounded square tells the landing spot apart from the round pass waypoints."""
        box=QRectF(q.x()-size,q.y()-size,size*2,size*2)
        p.setBrush(color);p.setPen(QPen(QColor('white'),2));p.drawRoundedRect(box,5,5)
        if size<8:return
        p.setPen(QColor('white'));p.setFont(QFont('Microsoft YaHei UI',int(size*1.05),QFont.Weight.Bold))
        p.drawText(box,Qt.AlignmentFlag.AlignCenter,'降')
        p.setPen(color);p.setFont(QFont('Microsoft YaHei UI',9))
        p.drawText(QRectF(q.x()-60,q.y()+size+3,120,20),Qt.AlignmentFlag.AlignHCenter|Qt.AlignmentFlag.AlignTop,caption)

    def paintEvent(self,event):
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(),QColor('#FAFBFE'))
        m=self.service.mission
        lb=self.screen(0,0);rt=self.screen(m.width,m.depth)
        room=QRectF(lb.x(),rt.y(),rt.x()-lb.x(),lb.y()-rt.y())
        p.fillRect(room,QColor('white'));p.setPen(QPen(QColor('#C8D2E2'),1));p.drawRect(room)
        s,_,_=self.transform();step=.5 if s>100 else 1 if s>25 else 2
        p.setFont(QFont('Microsoft YaHei UI',9))
        for i in range(int(m.width/step)+1):
            q=self.screen(i*step,0);p.setPen(QPen(QColor('#E9EDF5'),1));p.drawLine(QPointF(q.x(),rt.y()),q)
            p.setPen(QColor('#748198'));p.drawText(QRectF(q.x()-20,lb.y()+10,40,24),Qt.AlignmentFlag.AlignCenter,f'{i*step:g}')
        for i in range(int(m.depth/step)+1):
            q=self.screen(0,i*step);p.setPen(QPen(QColor('#E9EDF5'),1));p.drawLine(q,QPointF(rt.x(),q.y()))
            p.setPen(QColor('#748198'));p.drawText(QRectF(lb.x()-40,q.y()-12,28,24),Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter,f'{i*step:g}')
        a=self.screen(m.margin,m.margin);b=self.screen(m.width-m.margin,m.depth-m.margin)
        p.setPen(QPen(QColor('#BFAE89'),1,Qt.PenStyle.DashLine));p.drawRect(QRectF(a.x(),b.y(),b.x()-a.x(),a.y()-b.y()))
        now=time.monotonic()
        for aid,xyz in m.anchors.items():
            q=self.screen(*xyz[:2]);evidence=self.service.inventory.anchors.get(aid)
            active=evidence and now-evidence.stamp<=m.range_ttl
            color=QColor('#21724D' if active else '#8491A6')
            p.setPen(QPen(color,1.5));p.setBrush(QColor('white'));p.drawRoundedRect(QRectF(q.x()-5,q.y()-5,10,10),2,2)
            p.setPen(color)
            right=xyz[0]>m.width*.7
            p.drawText(QRectF(q.x()-112 if right else q.x()+10,q.y()-28,102,22),
                       Qt.AlignmentFlag.AlignRight if right else Qt.AlignmentFlag.AlignLeft,f'A{aid}  {xyz[2]:g}m')
        # Planned routes: start (live position) -> waypoints -> landing spot (the last point).
        for v in m.vehicles:
            pts=self.points(v);selected=v.number==self.number;color=QColor(v.color);pose=self.parked(v,now)
            if len(pts)>1:
                if getattr(m,'route_mode','point')=='path':
                    # 沿线模式：实线是拟合后的平滑路径，点线保留原始折线便于对比。
                    fitted=build_route_path(v.route,v.loop,(m.margin,m.margin,m.width-m.margin,m.depth-m.margin))
                    faint=QColor(color);faint.setAlpha(90)
                    p.setPen(QPen(faint,1.2,Qt.PenStyle.DotLine));p.drawPolyline(QPolygonF(pts))
                    p.setPen(QPen(color,2.5 if selected else 1.3,Qt.PenStyle.SolidLine if selected else Qt.PenStyle.DashLine))
                    p.drawPolyline(QPolygonF([self.screen(x,y) for x,y,_ in fitted.points]))
                else:
                    p.setPen(QPen(color,2.5 if selected else 1.3,Qt.PenStyle.SolidLine if selected else Qt.PenStyle.DashLine))
                    p.setBrush(Qt.BrushStyle.NoBrush);p.drawPolyline(QPolygonF(pts))
            if pose and pts:
                connector=QColor(color);connector.setAlpha(150)
                p.setPen(QPen(connector,1.2,Qt.PenStyle.DotLine));p.drawLine(self.screen(pose.x,pose.y),pts[0])
            for i,q in enumerate(pts):
                last=i==len(pts)-1
                if last:self._landing_marker(p,q,color,11 if selected else 5,'降落点' if selected else '')
                elif selected:
                    p.setPen(QPen(color,2));p.setBrush(QColor('white'));p.drawEllipse(q,10,10)
                    p.setPen(color);p.setFont(QFont('Microsoft YaHei UI',9));p.drawText(QRectF(q.x()-10,q.y()-11,20,22),Qt.AlignmentFlag.AlignCenter,str(i+1))
                else:
                    p.setPen(QPen(color,1.5));p.setBrush(QColor('white'));p.drawEllipse(q,4.5,4.5)
        # Where each butterfly actually is: the start of its route.
        for v in m.vehicles:
            r=self.service.fleet.runtime.get(v.number)
            if not r or not r.pose:continue
            selected=v.number==self.number;color=QColor(v.color)
            if len(r.trail)>1 and (r.launching or r.running or r.landing or r.flying):
                p.setPen(QPen(color,1,Qt.PenStyle.DotLine));p.drawPolyline(QPolygonF([self.screen(*xy) for xy in r.trail]))
            q=self.screen(r.pose.x,r.pose.y)
            if now-r.pose.stamp>m.pose_ttl:color=QColor('#9AA5B5')
            tag=next((text for key,text in FLYING.items() if getattr(r,key)),'')
            on_floor=now-r.pose.stamp<=m.pose_ttl and not tag
            if selected and on_floor and r.state!='人工接管':
                # The dashed ring marks "起点": the butterfly's own position, not a stored waypoint.
                tag='起点'
                p.setBrush(Qt.BrushStyle.NoBrush);p.setPen(QPen(color,1.4,Qt.PenStyle.DashLine));p.drawEllipse(q,18,18)
            elif r.stick.armed:
                p.setBrush(Qt.BrushStyle.NoBrush);p.setPen(QPen(color,1.5));p.drawEllipse(q,16,16)
            if not tag:tag='已降落' if r.state=='已降落' else '人工接管' if r.state=='人工接管' else '已解锁' if r.stick.armed else ''
            angle=r.course or 0
            triangle=QPolygonF([QPointF(q.x()+math.cos(angle+off)*d,q.y()-math.sin(angle+off)*d) for off,d in ((0,13),(2.5,9),(-2.5,9))])
            p.setBrush(color);p.setPen(QPen(QColor('white'),1));p.drawPolygon(triangle)
            # Two short lines, so neighbours parked side by side keep readable labels.
            p.setPen(color);p.setFont(QFont('Microsoft YaHei UI',9))
            # Labels alternate above/below so a row of parked ones stays readable; one that would run
            # into the X-axis numbers along the bottom edge moves back above its butterfly.
            # Only the selected, unlocked or flying butterfly gets the second line with its position.
            below=v.number%2==0
            if below and room.bottom()-q.y()<48:below=False
            detailed=bool(tag or selected or r.stick.armed);height=38 if detailed else 20
            p.drawText(QRectF(q.x()+15,q.y()+4 if below else q.y()-4-height,200,height),
                       Qt.AlignmentFlag.AlignLeft|(Qt.AlignmentFlag.AlignTop if below else Qt.AlignmentFlag.AlignBottom),
                       f'{v.name}{" · "+tag if tag else ""}'+(f'\n({r.pose.x:.2f}, {r.pose.y:.2f}, {r.pose.z:.2f}) m' if detailed else ''))
            if r.running and v.route:
                p.setPen(QPen(color,1,Qt.PenStyle.DashLine));p.drawLine(q,self.screen(v.route[r.waypoint].x,v.route[r.waypoint].y))
        # Legend sits in the margin above the field, between the two anchor labels, never over the routes.
        legend='虚线环＝起点  ○＝航点  ▢＝降落点  彩色实线/虚线＝各蝴蝶航线';p.setFont(QFont('Microsoft YaHei UI',9))
        if p.fontMetrics().horizontalAdvance(legend)<room.width()-236:
            p.setPen(QColor('#748198'));p.drawText(QRectF(room.left()+118,room.top()-27,room.width()-236,22),Qt.AlignmentFlag.AlignCenter,legend)
        p.setFont(QFont('Microsoft YaHei UI',12));p.setPen(QColor('#627087'))
        if not m.vehicles:p.drawText(room,Qt.AlignmentFlag.AlignCenter,'先在“蝴蝶机队”登记设备，再绘制航线')
        elif self.vehicle() is not None and not self.vehicle().route and self.editable():
            p.drawText(room,Qt.AlignmentFlag.AlignCenter,'点击地图添加航点，最后一个点就是降落点')
        p.end()
