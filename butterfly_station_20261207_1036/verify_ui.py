"""Exercise the actual Tk window and capture its shipping desktop sizes."""
import json
import ctypes
from pathlib import Path
import time
import tkinter as tk

from PIL import ImageGrab
from app import Station

HERE = Path(__file__).resolve().parent
OUT = HERE/'artifacts'
OUT.mkdir(exist_ok=True)
root = tk.Tk()
failures = []
root.report_callback_exception = lambda typ, value, tb: failures.append(repr(value))
app = Station(root)
root.geometry('1480x850+24+24')
root.update()


def pump(seconds):
    end = time.monotonic()+seconds
    while time.monotonic() < end:
        root.update()
        time.sleep(.01)


def capture(name, widget=None):
    root.update()
    # Capture this HWND directly: foreground apps cannot obscure the evidence.
    widget = widget or root
    handle = ctypes.windll.user32.GetAncestor(widget.winfo_id(), 2)
    ImageGrab.grab(window=handle).save(OUT/name)


capture('desktop-idle.png')
initial = len(app.selected_vehicle().route)
x, y = app.map.screen(2., 3.)
app.map.event_generate('<Button-1>', x=round(x), y=round(y))
app.map.event_generate('<ButtonRelease-1>', x=round(x), y=round(y))
root.update()
assert len(app.selected_vehicle().route) == initial+1, 'map click did not add waypoint'
app.undo_point()
assert len(app.selected_vehicle().route) == initial
app.edit_var.set(False)
x, y = app.map.screen(app.selected_vehicle().route[0].x, app.selected_vehicle().route[0].y)
app.map.event_generate('<Button-3>', x=round(x), y=round(y))
root.update()
assert len(app.selected_vehicle().route) == initial, 'edit lock allowed deletion'
app.edit_var.set(True)
app.fleet_tree.selection_set('2')
root.update()
assert app.selected == 2
app.fleet_tree.selection_set('1')
root.update()
app.connect()
pump(.2)
app.start_routes(app.numbers())
pump(3.0)
assert all(r.running for r in app.fleet.runtime.values()), [(n,r.reason) for n,r in app.fleet.runtime.items()]
capture('desktop-running.png')
root.geometry('1140x740+24+24')
pump(.3)
capture('desktop-compact.png')
for widget in (app.fleet_tree, app.route_tree, app.map):
    assert widget.winfo_width() > 100
    assert widget.winfo_rootx()+widget.winfo_width() <= root.winfo_rootx()+root.winfo_width()+2
app.pause([1])
assert not app.fleet.runtime[1].running
assert app.fleet.runtime[2].running
app.stop_all()
assert all(not r.stick.armed for r in app.fleet.runtime.values())
app.disconnect()
assert not app.connected
app.scene_dialog()
root.update()
capture('scene-settings.png', next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel)))
for child in list(root.winfo_children()):
    if isinstance(child, tk.Toplevel):
        child.destroy()
app.vehicles_dialog()
root.update()
capture('vehicle-settings.png', next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel)))
for child in list(root.winfo_children()):
    if isinstance(child, tk.Toplevel):
        child.destroy()
assert not failures, failures
result = dict(result='passed', sizes=[[1480,850],[1140,740]],
              checks=['map editing','vehicle selection','simulated UWB/barometer guidance',
                      'individual pause','fleet stop','disconnect','scene and vehicle settings'],
              screenshots=[p.name for p in OUT.glob('*.png')])
(OUT/'ui-verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
app.close()
print(json.dumps(result,ensure_ascii=False))
