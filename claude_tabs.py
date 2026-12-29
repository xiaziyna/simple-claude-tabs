#!/usr/bin/python3
"""Bookmark tabs at the screen edge, one per open Claude Code session.

Reads ~/.claude/sessions/*.json (never writes there) and keeps its own labels,
links and read marks in ~/.config/claude-tabs/state.json.
"""
import ctypes
import fcntl
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HOME = str(Path.home())
SESSIONS = Path(os.environ.get("CLAUDE_TABS_SESSIONS", Path.home() / ".claude/sessions"))
CONFIG = Path(os.environ.get("CLAUDE_TABS_CONFIG", Path.home() / ".config/claude-tabs"))

COLORS = {
    "idle": "#CFCDC8",      # grey: nothing new
    "unread": "#F5E9A9",    # pale yellow: finished, not looked at yet
    "thinking": "#B3A0D3",  # purple
    "blocked": "#CB7F61",   # rust: needs permission or an answer
}
STATE_TEXT = {"idle": "idle", "unread": "finished, unread",
              "thinking": "thinking", "blocked": "waiting for you"}
INK = "#33302C"
TAB_W, TAB_H, GAP, GROUP_GAP, OUT, PAD = 78, 30, 0, 0, 8, 4
HEAD = 15  # the handle on top: drag it to move the strip, x to close
CLICK_MS = 230

STOP = set("""a an and are as at be by for from how in into is it my new of on or our
the this that to up via what when why with your today todays yesterday tomorrow daily weekly
plan planning make making build building create creating add adding fix fixing update
updating write writing review reviewing check checking help using use set setup get claude
session sessions manage managing discuss find run running project research""".split())


# ---------- plain logic (no GTK) ----------

def words(name):
    found = re.findall(r"[^\W_][\w'’+-]*", name or "")
    return [re.sub(r"['’](s)?$", "", w).lower() for w in found]


def auto_labels(sessions):
    """One distinctive word per session, avoiding duplicates."""
    used, out = set(), {}
    for s in sorted(sessions, key=lambda s: s["startedAt"]):
        folder = os.path.basename(s["cwd"].rstrip("/")).lower() or "home"
        options = [w for w in words(s.get("name")) if w not in STOP and len(w) > 1]
        options.append(folder)
        label = next((w for w in options if w not in used), options[0])
        used.add(label)
        out[s["sessionId"]] = label
    return out


def related(a, b):
    """Same folder, or one inside the other. Home itself is too broad to count."""
    a, b = os.path.normpath(a), os.path.normpath(b)
    if a == b:
        return True
    outer, inner = sorted((a, b), key=len)
    if outer in ("/", HOME):
        return False
    return inner.startswith(outer + "/")


def group(sessions, links, detached):
    """Lists of sessions, linked ones together, oldest first."""
    sessions = sorted(sessions, key=lambda s: s["startedAt"])
    root = {s["sessionId"]: s["sessionId"] for s in sessions}

    def find(x):
        while root[x] != x:
            x = root[x]
        return x

    for i, a in enumerate(sessions):
        for b in sessions[i + 1:]:
            ia, ib = a["sessionId"], b["sessionId"]
            if ia not in detached and ib not in detached and related(a["cwd"], b["cwd"]):
                root[find(ib)] = find(ia)
    for a, b in links:
        if a in root and b in root:
            root[find(b)] = find(a)
    groups = {}
    for s in sessions:
        groups.setdefault(find(s["sessionId"]), []).append(s)
    return list(groups.values())


def unlink(sid, links, detached):
    """Take sid out of its group; sessions joined only through it stay joined."""
    near = [b if a == sid else a for a, b in links if sid in (a, b)]
    links[:] = [l for l in links if sid not in l]
    links.extend([a, b] for a, b in zip(near, near[1:]))
    if sid not in detached:
        detached.append(sid)


def visible_state(s, seen):
    status = s.get("status")
    if status == "waiting" or s.get("waitingFor"):
        return "blocked"
    if status in ("idle", None):
        return "unread" if s.get("statusUpdatedAt", 0) > seen.get(s["sessionId"], 0) else "idle"
    return "thinking"


def alive(s):
    try:
        stat = Path(f"/proc/{s['pid']}/stat").read_text()
    except OSError:
        return False
    start = stat.rsplit(")", 1)[1].split()[19]  # guards against a reused pid
    return str(s.get("procStart", start)) == start


def window_id(pid):
    try:
        env = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
        return next((int(e[9:]) for e in env if e.startswith(b"WINDOWID=")), None)
    except (OSError, ValueError):
        return None


def tab_count(terminal_pid, win):
    """How many terminal tabs live in window win."""
    kids = []
    for f in Path(f"/proc/{terminal_pid}/task").glob("*/children"):
        try:
            kids += f.read_text().split()
        except OSError:
            pass
    return sum(window_id(k) == win for k in kids)


def press_next_tab():
    """Send Ctrl+Page_Down, the terminal's "next tab" key, to the focused window."""
    x, t = ctypes.CDLL("libX11.so.6"), ctypes.CDLL("libXtst.so.6")
    x.XOpenDisplay.restype = ctypes.c_void_p
    d = ctypes.c_void_p(x.XOpenDisplay(None))
    ctrl, page = (x.XKeysymToKeycode(d, ctypes.c_ulong(k)) for k in (0xFFE3, 0xFF56))
    for key, down in ((ctrl, 1), (page, 1), (page, 0), (ctrl, 0)):
        t.XTestFakeKeyEvent(d, key, down, ctypes.c_ulong(0))
    x.XCloseDisplay(d)


def read_sessions():
    out = {}
    for f in SESSIONS.glob("*.json"):
        try:
            s = json.loads(f.read_text())
            s["pid"], s["sessionId"], s["cwd"], s["startedAt"]
        except (OSError, ValueError, KeyError, TypeError):
            continue  # half-written or unfamiliar: next poll will retry
        if alive(s):
            out[s["sessionId"]] = s
    return list(out.values())


class Store:
    def __init__(self):
        self.path = CONFIG / "state.json"
        self.data = {"labels": {}, "links": [], "detached": [], "seen": {},
                     "edge": "right", "y": 0.3}
        self.first_run = not self.path.exists()
        if not self.first_run:
            try:
                self.data.update(json.loads(self.path.read_text()))
            except ValueError:
                self.path.replace(self.path.with_suffix(".broken"))

    def __getitem__(self, k):
        return self.data[k]

    def __setitem__(self, k, v):
        self.data[k] = v

    def save(self):
        CONFIG.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=1))
        tmp.replace(self.path)


# ---------- the strip ----------

def main(on_start=None):
    import cairo
    import gi
    gi.require_version("Gdk", "3.0")
    gi.require_version("Gtk", "3.0")
    gi.require_version("Wnck", "3.0")
    gi.require_version("PangoCairo", "1.0")
    from gi.repository import Gdk, GLib, Gtk, Pango, PangoCairo, Wnck

    CONFIG.mkdir(parents=True, exist_ok=True)
    lock = open(CONFIG / "lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit("claude-tabs is already running")

    def rgb(h):
        return [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]

    class Strip(Gtk.Window):
        def __init__(self):
            super().__init__(title="claude-tabs")
            self.store = Store()
            self.tabs, self.windows = [], {}
            self.seeking = False  # stepping through terminal tabs: none of them count as read
            self.snapshot = self.press = self.click = self.drag_xy = self.editor = self.moving = None
            self.set_type_hint(Gdk.WindowTypeHint.DOCK)
            self.set_decorated(False)
            self.set_accept_focus(False)
            self.set_keep_above(True)
            self.stick()
            self.set_app_paintable(True)
            self.set_has_tooltip(True)
            visual = self.get_screen().get_rgba_visual()
            if visual:
                self.set_visual(visual)
            E = Gdk.EventMask
            self.add_events(E.BUTTON_PRESS_MASK | E.BUTTON_RELEASE_MASK
                            | E.POINTER_MOTION_MASK | E.SCROLL_MASK)
            self.connect("draw", self.on_draw)
            self.connect("button-press-event", self.on_press)
            self.connect("button-release-event", self.on_release)
            self.connect("motion-notify-event", self.on_motion)
            self.connect("scroll-event", self.on_scroll)
            self.connect("query-tooltip", self.on_tooltip)
            self.connect("destroy", Gtk.main_quit)
            self.get_screen().connect("monitors-changed", lambda *_: self.refresh(True))
            self.get_screen().connect("size-changed", lambda *_: self.refresh(True))
            self.wnck = Wnck.Screen.get_default()
            self.wnck.force_update()
            self.wnck.connect("active-window-changed", lambda *_: self.refresh())
            self.refresh()
            GLib.timeout_add(1000, self.refresh)

        # --- data ---
        def refresh(self, force=False):
            try:
                self._refresh(force)
            except Exception as e:  # keep polling through a bad read
                print("claude-tabs:", repr(e), file=sys.stderr, flush=True)
            return True

        def _refresh(self, force):
            st, now = self.store, int(time.time() * 1000)
            sessions = read_sessions()
            active = self.wnck.get_active_window()
            title = active.get_name() if active else ""
            tabbed = active and tab_count(active.get_pid(), active.get_xid()) > 1
            active = active.get_xid() if active else None
            if st.first_run:  # don't greet with a wall of yellow
                st["seen"] = {s["sessionId"]: now for s in sessions}
                st.first_run = False
                st.save()
            for s in sessions:
                if s["pid"] not in self.windows:
                    self.windows[s["pid"]] = window_id(s["pid"])
                s["win"] = self.windows[s["pid"]] if s.get("kind") == "interactive" else None
                s["active"] = s["win"] is not None and s["win"] == active
                if s["active"] and tabbed:  # the title is that of the tab in front
                    s["active"] = bool(s.get("name")) and title.endswith(s["name"])
                if s["active"] and not self.seeking and visible_state(s, st["seen"]) == "unread":
                    st["seen"][s["sessionId"]] = now
                    st.save()
                s["show"] = visible_state(s, st["seen"])
            labels = {**auto_labels(sessions), **st["labels"]}
            groups = group(sessions, st["links"], st["detached"])
            tabs, y = [], PAD + HEAD
            for g, members in enumerate(groups):
                for s in members:
                    tabs.append(dict(s=s, sid=s["sessionId"], y=y, group=g,
                                     label=labels[s["sessionId"]]))
                    y += TAB_H + GAP
                y += GROUP_GAP - GAP
            snap = [(t["sid"], t["y"], t["group"], t["label"], t["s"]["show"], t["s"]["active"])
                    for t in tabs]
            busy = self.press or self.moving is not None
            if (snap == self.snapshot and not force) or busy:
                self.tabs = self.tabs if busy else tabs
                return
            self.tabs, self.snapshot = tabs, snap
            self.place(max(y - GROUP_GAP + PAD, 1))
            self.queue_draw()

        def place(self, h):
            if not self.tabs:
                self.hide()
                return
            disp = Gdk.Display.get_default()
            mon = disp.get_primary_monitor() or disp.get_monitor(0)
            a, w = mon.get_workarea(), TAB_W + OUT
            self.area, self.free = a, max(a.height - h, 1)
            self.right = self.store["edge"] == "right"
            self.set_size_request(w, h)
            self.resize(w, h)
            x = a.x + a.width - w if self.right else a.x
            self.move(x, a.y + int(self.free * self.store["y"]))
            self.show()
            # only the tabs catch clicks, not the gaps between them
            region = cairo.Region([cairo.RectangleInt(*map(int, box))
                                   for box in [self.head()] + [self.rect(t) for t in self.tabs]])
            self.input_shape_combine_region(region)
            if not self.get_screen().is_composited():
                self.shape_combine_region(region)

        def rect(self, t):
            wide = TAB_W + (OUT if t["s"]["active"] else 0)
            return (TAB_W + OUT - wide if self.right else 0, t["y"], wide, TAB_H)

        def head(self):
            return (OUT if self.right else 0, PAD, TAB_W, HEAD)

        def at(self, y):
            return next((t for t in self.tabs if t["y"] <= y < t["y"] + TAB_H), None)

        # --- drawing ---
        def on_draw(self, _w, cr):
            cr.set_operator(cairo.OPERATOR_SOURCE)
            cr.set_source_rgba(0, 0, 0, 0)
            cr.paint()
            cr.set_operator(cairo.OPERATOR_OVER)
            self.draw_head(cr)
            target = self.at(self.drag_xy[1]) if self.drag_xy else None
            for t in self.tabs:
                x, y, w, h = self.rect(t)
                r, pi = 7, 3.14159265
                cr.new_path()
                if self.right:
                    cr.arc(x + r, y + r, r, pi, 1.5 * pi)
                    cr.line_to(x + w, y)
                    cr.line_to(x + w, y + h)
                    cr.arc(x + r, y + h - r, r, .5 * pi, pi)
                else:
                    cr.arc(w - r, y + r, r, 1.5 * pi, 2 * pi)
                    cr.arc(w - r, y + h - r, r, 0, .5 * pi)
                    cr.line_to(0, y + h)
                    cr.line_to(0, y)
                cr.close_path()
                cr.set_source_rgb(*rgb(COLORS[t["s"]["show"]]))
                cr.fill_preserve()
                hot = self.drag_xy and (t is target or t["sid"] == self.press["sid"])
                cr.set_source_rgba(*rgb(INK), .9 if hot else .28)
                cr.set_line_width(2 if hot else 1)
                cr.stroke()
                lay = PangoCairo.create_layout(cr)
                lay.set_font_description(Pango.FontDescription("Lato Medium 9.5"))
                lay.set_text(t["label"], -1)
                lay.set_width(int((w - 16) * Pango.SCALE))
                lay.set_ellipsize(Pango.EllipsizeMode.END)
                cr.set_source_rgb(*rgb(INK))
                cr.move_to(x + 9, y + (h - lay.get_pixel_size()[1]) / 2)
                PangoCairo.show_layout(cr, lay)
            # little binder loops joining neighbours in a group
            for a, b in zip(self.tabs, self.tabs[1:]):
                if a["group"] != b["group"]:
                    continue
                cx = OUT + TAB_W - 16 if self.right else 16
                top, bot = a["y"] + TAB_H - 6, b["y"] + 6
                cr.save()
                cr.translate(cx, (top + bot) / 2)
                cr.scale(4.5, (bot - top) / 2)
                cr.new_path()
                cr.arc(0, 0, 1, 0, 6.2832)
                cr.restore()
                cr.set_source_rgba(1, 1, 1, .75)
                cr.set_line_width(3.6)
                cr.stroke_preserve()
                cr.set_source_rgb(*rgb(INK))
                cr.set_line_width(1.5)
                cr.stroke()

        def draw_head(self, cr):
            x, y, w, h = self.head()
            cr.rectangle(x, y, w, h)
            cr.set_source_rgb(*rgb("#E9E7E2"))
            cr.fill_preserve()
            cr.set_source_rgba(*rgb(INK), .28)
            cr.set_line_width(1)
            cr.stroke()
            cr.set_source_rgba(*rgb(INK), .55)
            for i in range(5):  # grip
                for dy in (-2, 2):
                    cr.arc(x + 24 + i * 5, y + h / 2 + dy, 1, 0, 6.2832)
                    cr.fill()
            cx, cy = x + w - 10, y + h / 2
            cr.set_line_width(1.4)
            for d in (-3, 3):
                cr.move_to(cx - 3, cy - d)
                cr.line_to(cx + 3, cy + d)
            cr.stroke()

        # --- mouse ---
        def on_press(self, _w, ev):
            if ev.y < PAD + HEAD:
                if ev.button == 1 and ev.type == Gdk.EventType.BUTTON_PRESS:
                    if ev.x > self.head()[0] + TAB_W - 20:
                        self.destroy()
                    else:
                        self.moving = ev.y_root - self.get_position()[1]
                return
            t = self.at(ev.y)
            if not t:
                return
            if ev.button == 3:
                self.menu(t, ev)
            elif ev.button == 1 and ev.type == Gdk.EventType._2BUTTON_PRESS:
                if self.click:
                    GLib.source_remove(self.click)
                self.click = self.press = self.drag_xy = None
                self.edit(t)
            elif ev.button == 1 and ev.type == Gdk.EventType.BUTTON_PRESS:
                self.press = dict(sid=t["sid"], y=ev.y)

        def on_motion(self, _w, ev):
            if self.moving is not None:
                y = (ev.y_root - self.moving - self.area.y) / self.free
                self.store["y"] = min(1, max(0, y))
                self.move(self.get_position()[0], self.area.y + int(self.free * self.store["y"]))
                return
            if self.press and (self.drag_xy or abs(ev.y - self.press["y"]) > 10):
                self.drag_xy = (ev.x, ev.y)
                self.queue_draw()

        def on_release(self, _w, ev):
            if self.moving is not None:
                self.moving = None
                self.store.save()
                return
            if ev.button != 1 or not self.press:
                return
            sid, dragged, target = self.press["sid"], self.drag_xy, self.at(ev.y)
            self.press = self.drag_xy = None
            if dragged:
                if target and target["sid"] != sid:
                    self.toggle_link(sid, target["sid"])
                self.refresh(True)
            else:
                if self.click:
                    GLib.source_remove(self.click)
                self.click = GLib.timeout_add(CLICK_MS, self.go, sid, ev.time)

        def on_scroll(self, _w, ev):
            step = {Gdk.ScrollDirection.UP: -.03, Gdk.ScrollDirection.DOWN: .03}.get(ev.direction)
            if step:
                self.store["y"] = min(1, max(0, self.store["y"] + step))
                self.store.save()
                self.refresh(True)

        def on_tooltip(self, _w, _x, y, _k, tip):
            t = self.at(y)
            if y < PAD + HEAD:
                tip.set_text("Drag to move, × to close")
                return True
            if not t or self.drag_xy:
                return False
            s, mins = t["s"], int(time.time() - t["s"].get("statusUpdatedAt", 0) / 1000) // 60
            ago = f"{mins} min" if mins < 60 else f"{mins // 60} h" if mins < 2880 else f"{mins // 1440} days"
            cwd = s["cwd"].replace(HOME, "~", 1)
            tip.set_text(f"{s.get('name') or 'Untitled'}\n{cwd}\n{STATE_TEXT[s['show']]}, {ago}")
            return True

        # --- actions ---
        def go(self, sid, when):
            self.click = None
            t = next((t for t in self.tabs if t["sid"] == sid), None)
            if not t:
                return False
            if t["s"].get("kind") != "interactive":
                subprocess.Popen(["xfce4-terminal", "-x", "claude", "attach", sid[:8]],
                                 start_new_session=True)
                self.store["seen"][sid] = int(time.time() * 1000)
                self.store.save()
                return False
            win = Wnck.Window.get(t["s"]["win"]) if t["s"]["win"] else None
            if win:
                space = win.get_workspace()
                if space and space != self.wnck.get_active_workspace():
                    space.activate(when)
                win.activate(when)
                left = tab_count(win.get_pid(), t["s"]["win"]) - 1
                if left > 0 and t["s"].get("name"):
                    self.seeking = True
                    GLib.timeout_add(120, self.seek_tab, t["s"]["win"], t["s"]["name"], [left, 5])
            return False

        def seek_tab(self, xid, name, tries):
            """Step through the window's tabs until the title shows this session."""
            active = self.wnck.get_active_window()
            if not active or active.get_xid() != xid:
                tries[1] -= 1  # not focused yet; never type into another window
                self.seeking = tries[1] > 0
                return self.seeking
            if active.get_name().endswith(name) or tries[0] <= 0:
                self.seeking = False
                self.refresh()
                return False
            tries[0] -= 1
            press_next_tab()
            return True

        def toggle_link(self, a, b):
            st = self.store
            groups = {t["sid"]: t["group"] for t in self.tabs}
            if a in groups and groups.get(a) == groups.get(b):
                unlink(a, st["links"], st["detached"])
            else:
                st["links"].append([b, a])
            st.save()

        def menu(self, t, ev):
            m, sid, st = Gtk.Menu(), t["sid"], self.store

            def item(text, fn):
                i = Gtk.MenuItem(label=text)
                i.connect("activate", lambda *_: (fn(), st.save(), self.refresh(True)))
                m.append(i)

            def reset_links():
                st["links"] = [l for l in st["links"] if sid not in l]
                st["detached"] = [d for d in st["detached"] if d != sid]

            item("Rename", lambda: self.edit(t))
            if sum(o["group"] == t["group"] for o in self.tabs) > 1:
                item("Unlink from group", lambda: unlink(sid, st["links"], st["detached"]))
            if sid in st["detached"] or any(sid in l for l in st["links"]):
                item("Link by folder again", reset_links)
            m.append(Gtk.SeparatorMenuItem())
            other = "left" if st["edge"] == "right" else "right"
            item(f"Move strip to {other} edge", lambda: st.__setitem__("edge", other))
            item("Close claude-tabs", self.destroy)
            m.show_all()
            m.attach_to_widget(self, None)
            m.popup_at_pointer(ev)

        def edit(self, t):
            if self.editor:
                self.editor.destroy()
            win = self.editor = Gtk.Window(title="claude-tabs label", decorated=False,
                                           skip_taskbar_hint=True, skip_pager_hint=True)
            win.set_type_hint(Gdk.WindowTypeHint.DIALOG)
            win.set_keep_above(True)
            entry = Gtk.Entry(text=t["label"], width_chars=12, max_length=24)
            win.add(entry)

            def close(*_):
                if self.editor is win:
                    self.editor = None
                    win.destroy()
                return False

            def commit(*_):
                self.set_label(t["sid"], entry.get_text())
                close()

            entry.connect("activate", commit)
            win.connect("key-press-event",
                        lambda _w, e: e.keyval == Gdk.KEY_Escape and (close() or True))
            win.connect("focus-out-event", close)
            x, y = self.get_position()
            w = entry.get_preferred_width()[1]
            win.move(x + TAB_W + OUT - w if self.right else x, y + t["y"])
            win.show_all()
            win.present_with_time(Gtk.get_current_event_time())

        def set_label(self, sid, text):
            """An empty label goes back to the automatic one."""
            text = text.strip()
            if text:
                self.store["labels"][sid] = text
            else:
                self.store["labels"].pop(sid, None)
            self.store.save()
            self.refresh(True)

    import signal
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, lambda: Gtk.main_quit() or False)
    strip = Strip()
    if on_start:
        on_start(strip)
    Gtk.main()


if __name__ == "__main__":
    main()
