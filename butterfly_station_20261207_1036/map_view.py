"""A metric, zoomable XY mission canvas, with editable waypoint handles."""
import math
import tkinter as tk


class MissionMap(tk.Canvas):
    def __init__(self, master, app, **kw):
        super().__init__(master, background='#F8FBFC', highlightthickness=0, **kw)
        self.app = app
        self.zoom, self.pan_x, self.pan_y = 1., 0., 0.
        self.drag_index = None
        self.pan_origin = None
        self.bind('<Configure>', lambda e: self.draw())
        self.bind('<Button-1>', self.press)
        self.bind('<B1-Motion>', self.drag)
        self.bind('<ButtonRelease-1>', self.release)
        self.bind('<Button-3>', self.remove)
        self.bind('<MouseWheel>', self.wheel)
        self.bind('<Button-2>', self.pan_start)
        self.bind('<B2-Motion>', self.pan_move)
        self.bind('<Motion>', self.motion)

    def transform(self):
        m = self.app.mission
        w, h = max(100, self.winfo_width()), max(100, self.winfo_height())
        scale = max(1, min((w-100)/m.width, (h-100)/m.depth))*self.zoom
        return scale, (w-m.width*scale)/2+self.pan_x, (h+m.depth*scale)/2+self.pan_y

    def screen(self, x, y):
        s, ox, oy = self.transform()
        return ox+x*s, oy-y*s

    def world(self, x, y):
        s, ox, oy = self.transform()
        return (x-ox)/s, (oy-y)/s

    def fit(self):
        self.zoom, self.pan_x, self.pan_y = 1., 0., 0.
        self.draw()

    def near(self, event):
        v = self.app.selected_vehicle()
        if not v:
            return None
        choices = [(math.hypot(event.x-self.screen(p.x, p.y)[0], event.y-self.screen(p.x, p.y)[1]), i)
                   for i, p in enumerate(v.route)]
        return min(choices)[1] if choices and min(choices)[0] <= 14 else None

    def press(self, event):
        if not self.app.edit_var.get() or not self.app.editable():
            return
        self.drag_index = self.near(event)
        if self.drag_index is None:
            self.app.add_point(*self.world(event.x, event.y))

    def drag(self, event):
        if self.drag_index is None or not self.app.editable():
            return
        v = self.app.selected_vehicle()
        x, y = self.world(event.x, event.y)
        m = self.app.mission
        v.route[self.drag_index].x = round(max(m.margin, min(m.width-m.margin, x)), 2)
        v.route[self.drag_index].y = round(max(m.margin, min(m.depth-m.margin, y)), 2)
        self.draw()

    def release(self, event):
        if self.drag_index is not None:
            self.app.refresh_route()
        self.drag_index = None

    def remove(self, event):
        if not self.app.edit_var.get() or not self.app.editable():
            return
        index = self.near(event)
        if index is not None:
            self.app.selected_vehicle().route.pop(index)
            self.app.refresh_route()

    def wheel(self, event):
        before = self.world(event.x, event.y)
        self.zoom = max(0.5, min(6., self.zoom*(1.15 if event.delta > 0 else 1/1.15)))
        after = self.screen(*before)
        self.pan_x += event.x-after[0]
        self.pan_y += event.y-after[1]
        self.draw()

    def pan_start(self, event):
        self.pan_origin = event.x-self.pan_x, event.y-self.pan_y

    def pan_move(self, event):
        if self.pan_origin:
            self.pan_x, self.pan_y = event.x-self.pan_origin[0], event.y-self.pan_origin[1]
            self.draw()

    def motion(self, event):
        x, y = self.world(event.x, event.y)
        self.app.cursor_var.set(f'X {x:.2f} m    Y {y:.2f} m')

    def draw(self):
        if not hasattr(self.app, 'fleet'):
            return
        self.delete('all')
        m = self.app.mission
        left, bottom = self.screen(0, 0)
        right, top = self.screen(m.width, m.depth)
        self.create_rectangle(left, top, right, bottom, fill='#FFFFFF', outline='#B8CCD2', width=2)
        s, _, _ = self.transform()
        step = 0.5 if s > 110 else 1. if s > 30 else 2.
        for i in range(int(m.width/step)+1):
            x, _ = self.screen(i*step, 0)
            self.create_line(x, top, x, bottom, fill='#E6EEF1')
            self.create_text(x, bottom+18, text=f'{i*step:g}', fill='#536D7A', font=('Segoe UI', 9))
        for i in range(int(m.depth/step)+1):
            _, y = self.screen(0, i*step)
            self.create_line(left, y, right, y, fill='#E6EEF1')
            self.create_text(left-20, y, text=f'{i*step:g}', fill='#536D7A', font=('Segoe UI', 9))
        a, b = self.screen(m.margin, m.margin)
        c, d = self.screen(m.width-m.margin, m.depth-m.margin)
        self.create_rectangle(a, d, c, b, outline='#B9A376', dash=(5, 5))
        for aid, xyz in m.anchors.items():
            x, y = self.screen(*xyz[:2])
            self.create_rectangle(x-5, y-5, x+5, y+5, fill='#476673', outline='')
            align_right = xyz[0] > m.width*0.7
            self.create_text(x-9 if align_right else x+9, y-12, text=f'A{aid} · {xyz[2]:g}m',
                             anchor='e' if align_right else 'w', fill='#476673', font=('Microsoft YaHei UI', 9))
        now = self.app.clock()
        for v in m.vehicles:
            selected = v.number == self.app.selected
            pts = [self.screen(p.x, p.y) for p in v.route]
            if len(pts) > 1:
                path = pts + ([pts[0]] if v.loop else [])
                self.create_line(*[a for xy in path for a in xy], fill=v.color,
                                 width=2.5 if selected else 1.3, dash=() if selected else (4, 5),
                                 arrow=tk.LAST, arrowshape=(9, 10, 4))
            if selected:
                for i, (x, y) in enumerate(pts):
                    self.create_oval(x-9, y-9, x+9, y+9, fill='white', outline=v.color, width=2)
                    self.create_text(x, y, text=str(i+1), font=('Segoe UI', 8, 'bold'), fill=v.color)
            r = self.app.fleet.runtime[v.number]
            if len(r.trail) > 1:
                self.create_line(*[a for xy in r.trail for a in self.screen(*xy)], fill=v.color, width=1, dash=(2, 5))
            if not r.pose:
                continue
            x, y = self.screen(r.pose.x, r.pose.y)
            fresh = now-r.pose.stamp <= min(m.height_ttl, m.range_ttl)
            color = v.color if fresh else '#88969C'
            radius = max(9, min(20, m.arrival_radius*s))
            self.create_oval(x-radius, y-radius, x+radius, y+radius, outline=color, width=1)
            angle = r.course if r.course is not None else 0
            triangle = []
            for offset, dist in ((0, 13), (2.5, 10), (-2.5, 10)):
                triangle.extend((x+math.cos(angle+offset)*dist, y-math.sin(angle+offset)*dist))
            self.create_polygon(*triangle, fill=color, outline='white', width=1.5)
            self.create_text(x+18, y-21, text=f'{v.name}  {r.pose.z:.2f}m', anchor='w', fill=color,
                             font=('Microsoft YaHei UI', 9, 'bold'))
            if r.running and v.route:
                target = v.route[r.waypoint]
                tx, ty = self.screen(target.x, target.y)
                self.create_line(x, y, tx, ty, fill=v.color, dash=(3, 4), width=1)
        self.create_text(right-2, bottom+38, anchor='e', text='X →   Y ↑   /   单位：米',
                         fill='#536D7A', font=('Microsoft YaHei UI', 9))
