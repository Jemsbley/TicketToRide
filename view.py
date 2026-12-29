"""
game_view.py — a pygame renderer for a Ticket to Ride PlayerPerspectiveGameState.
Persistent window, redraw-every-frame, clickable, with hover highlights and tooltips.

What it shows to the perspective player (`me`)
----------------------------------------------
* their hand (grouped by colour, with counts)
* their tickets, outlined red if incomplete and green if complete
  (incomplete tickets are also drawn as faint dashed guides on the map)
* their own score and trains in a highlighted row, then every other player
* whether the game is on its final round, and the turn number
* the face-up cards along the top, plus deck and ticket-pile counts
* every city, labelled
* every route as a solid bar of its own colour, one block per train space.
  A claimed track gets a notched train car of the owner's colour on top of
  each block, so the route's own colour still shows around it.

Quick start
-----------
    from game_view import GameView

    view = GameView(me=PlayerColor.RED)
    while not view.closed:
        for click in view.poll():          # pumps events, handles window close
            print(click.kind, click.data)  # <- your move logic goes here
        view.redraw(state)                 # draw the current state
        view.tick(60)                      # cap the frame rate
    view.close()

Input
-----
  * `view.poll()` — non-blocking. Returns the Clicks since the last call and
    sets `view.closed` if the window's X was hit.
  * `view.wait_for_click(timeout=None)` — blocks until a drawn element is
    clicked, keeping the window painted and responsive. Returns the Click, or
    None if the window closed / it timed out.
  * `view.on_click(fn)` — register callbacks; fn(Click) fires on every hit.

Clicks report *what* was clicked, never what it means:

    Click.kind == "city"          -> {"city": <normalized name>}
    Click.kind == "route"         -> {"route_state", "track_color", "owner"}
    Click.kind == "hand_card"     -> {"card", "count"}
    Click.kind == "ticket"        -> {"ticket", "complete"}
    Click.kind == "revealed_card" -> {"card", "index"}

Assumptions
-----------
* `me` isn't on the state dataclass; pass GameView(me=...) or redraw(state, me=...).
* City coordinates for the standard US map are built in (CITY_COORDS), matched
  by name (City.NEW_YORK -> "NEW YORK"). Override with GameView(coords={...}).
* Objects are read defensively (no import of your engine modules):
    Route:  .color (Card or None), .length (int), endpoints via
            .city1/.city2 | .source/.dest | .start/.end | .a/.b | ...
    Ticket: endpoints (same), points via .points | .value | .point_value
    RouteState.claims: dict[Card, PlayerColor | None] — one entry per parallel
            track; key is the track's colour, value its owner (None = open).
* "Final round" isn't a field, so it's derived: any player at
  <= FINAL_ROUND_TRAIN_THRESHOLD trains lights the banner.
"""
from __future__ import annotations

import math
import re
import sys
from bisect import bisect_right
from dataclasses import dataclass, field

import pygame
import pygame.gfxdraw

# --------------------------------------------------------------------------- #
# ADAPT HERE: colours, coordinates, rules                                     #
# --------------------------------------------------------------------------- #

FINAL_ROUND_TRAIN_THRESHOLD = 2
STARTING_TRAINS = 45

# Route geometry, in map units (neighbouring cities are roughly 1 unit apart).
TRACK_W = 0.15          # width of one route bar
TRACK_GAP = 0.08        # gap between the two tracks of a double route

# Route curving. Each route is a gentle curve whose bend is chosen to keep it
# clear of nearly-parallel routes and of cities it doesn't stop at. Set
# CURVE_ROUTES = False for straight lines.
CURVE_ROUTES = True
BEND_CLEARANCE = 0.22   # wanted empty space between neighbouring routes
BEND_CITY_CLEAR = 0.30  # wanted space between a route and a city it passes
BEND_STEPS = (0.0, 0.05, -0.05, 0.10, -0.10, 0.15, -0.15, 0.21, -0.21,
              0.28, -0.28)  # tried bends, as a fraction of route length
BEND_MAX = 0.75         # never bow a route out more than this (map units)
BEND_COST = 2.5         # how strongly straight lines are preferred
BEND_PASSES = 4


def _hx(s: str):
    s = s.lstrip("#")
    return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))


# Route / card colours: saturated so they read at a glance.
CARD_COLORS = {
    "RED":    _hx("#e03b3b"), "ORANGE": _hx("#f28c1c"), "YELLOW": _hx("#f7d22e"),
    "GREEN":  _hx("#34a853"), "BLUE":   _hx("#2f6fd6"), "PURPLE": _hx("#a04fd0"),
    "BLACK":  _hx("#2a2a2e"), "WHITE":  _hx("#fbfbfb"), "WILD":   _hx("#a3a9b0"),
}
GRAY = _hx("#a3a9b0")          # colourless ("any colour") routes
RAINBOW = [CARD_COLORS[c] for c in
           ("RED", "ORANGE", "YELLOW", "GREEN", "BLUE", "PURPLE")]

PLAYER_COLORS = {
    "GREEN": _hx("#1b7a2f"), "BLUE": _hx("#1453b8"), "YELLOW": _hx("#ffb300"),
    "BLACK": _hx("#1c1c1c"), "RED":  _hx("#c41e1e"),
}

# Theme
BG          = _hx("#ece4d2")
MAP_WATER   = _hx("#cfe0e6")
MAP_LAND    = _hx("#e6efd9")
MAP_GRID    = _hx("#d7e3c8")
MAP_EDGE    = _hx("#a9b996")
PANEL_BG    = _hx("#fbf8f1")
PANEL_EDGE  = _hx("#cbbf9f")
CARD_BG     = _hx("#ffffff")
RULE_COL    = _hx("#e2d8bf")
CITY_FILL   = _hx("#fffdf6")
INK         = _hx("#1f2328")
INK_SOFT    = _hx("#5c6168")
INK_FAINT   = _hx("#8c9096")
GOOD        = _hx("#2e8b3a")
BAD         = _hx("#d23c3c")
HOVER       = _hx("#fff3a8")

# Standard Ticket to Ride USA board. x grows east, y grows north.
CITY_COORDS = {
    "VANCOUVER": (0.6, 8.6), "CALGARY": (2.1, 8.9), "WINNIPEG": (4.9, 8.9),
    "SAULT STE MARIE": (7.5, 8.1), "MONTREAL": (10.3, 8.5), "SEATTLE": (0.5, 7.8),
    "HELENA": (3.2, 7.2), "DULUTH": (5.7, 7.3), "TORONTO": (8.9, 7.6),
    "BOSTON": (11.5, 7.5), "PORTLAND": (0.3, 6.9), "OMAHA": (5.2, 5.9),
    "CHICAGO": (6.7, 6.3), "PITTSBURGH": (8.5, 6.3), "NEW YORK": (10.5, 6.7),
    "SALT LAKE CITY": (2.6, 5.6), "DENVER": (3.9, 5.2), "KANSAS CITY": (5.3, 5.0),
    "SAINT LOUIS": (6.3, 5.0), "WASHINGTON": (9.9, 5.9), "SAN FRANCISCO": (0.4, 4.8),
    "LAS VEGAS": (1.8, 4.4), "NASHVILLE": (7.1, 4.6), "RALEIGH": (9.3, 4.8),
    "LOS ANGELES": (1.0, 3.6), "PHOENIX": (2.3, 3.2), "SANTA FE": (3.5, 3.8),
    "OKLAHOMA CITY": (4.9, 3.8), "LITTLE ROCK": (6.1, 3.8), "ATLANTA": (7.9, 3.8),
    "CHARLESTON": (9.3, 3.6), "EL PASO": (3.3, 2.6), "DALLAS": (5.3, 2.8),
    "HOUSTON": (5.5, 1.8), "NEW ORLEANS": (6.7, 1.8), "MIAMI": (9.7, 1.2),
}

# Where each city's label sits relative to its dot. Default is "above".
# Options: "above", "below", "left", "right".
LABEL_SIDE = {
    "PORTLAND": "below", "SAN FRANCISCO": "below", "LOS ANGELES": "below",
    "PHOENIX": "below", "EL PASO": "below", "HOUSTON": "below",
    "NEW ORLEANS": "below", "MIAMI": "below", "DALLAS": "below",
    "CHARLESTON": "below", "ATLANTA": "below", "LITTLE ROCK": "below",
    "OKLAHOMA CITY": "below", "SANTA FE": "below", "NASHVILLE": "below",
    "RALEIGH": "below", "KANSAS CITY": "below", "SAINT LOUIS": "below",
    "LAS VEGAS": "below", "WASHINGTON": "below", "DENVER": "below",
    "PITTSBURGH": "below", "BOSTON": "below", "SALT LAKE CITY": "below",
}

_CARD_ORDER = ["RED", "ORANGE", "YELLOW", "GREEN", "BLUE",
               "PURPLE", "BLACK", "WHITE", "WILD"]

# --------------------------------------------------------------------------- #
# Defensive readers                                                           #
# --------------------------------------------------------------------------- #


def _enum_name(x):
    if x is None:
        return None
    return getattr(x, "name", str(x))


def _canon(s):
    """Spelling-insensitive form of a city name, so SAULT_STE_MARIE,
    SAULT_ST_MARIE, "Sault St. Marie" and "Sault Sainte Marie" all match,
    as do ST_LOUIS / SAINT_LOUIS."""
    s = re.sub(r"[^A-Z0-9]", "", str(s).upper())
    for long in ("SAINTE", "SAINT", "STE"):
        s = s.replace(long, "ST")
    return s


def _canon_variants(s):
    c = _canon(s)
    out = [c]
    for suffix in ("CITY", "DC"):       # NEW_YORK_CITY, WASHINGTON_DC ...
        if c.endswith(suffix) and len(c) > len(suffix) + 2:
            out.append(c[:-len(suffix)])
    return out


def _city_names(city):
    names = []
    for attr in ("name", "value", "label", "display_name"):
        v = getattr(city, attr, None)
        if isinstance(v, str) and v:
            names.append(v)
    names.append(str(city))
    return names


def _build_index(keys):
    idx = {}
    for k in keys:
        idx.setdefault(_canon(k), k)
    for k in keys:
        for v in _canon_variants(k)[1:]:
            idx.setdefault(v, k)
    return idx


_WARNED_CITIES = set()


def _resolve_city(city, index):
    if city is None:
        return None
    names = _city_names(city)
    for nm in names:
        for v in _canon_variants(nm):
            if v in index:
                return index[v]
    fallback = names[0].replace("_", " ").strip().upper()
    if fallback not in _WARNED_CITIES:
        _WARNED_CITIES.add(fallback)
        print(f"[game_view] no coordinates for city {names[0]!r}; routes "
              f"touching it are not drawn. Pass GameView(coords={{...}}).",
              file=sys.stderr)
    return fallback


_DEFAULT_INDEX = _build_index(CITY_COORDS)


def city_key(city):
    """Normalized name for `city`, matched against the built-in map."""
    return _resolve_city(city, _DEFAULT_INDEX)


def city_label(key):
    return " ".join(w.capitalize() for w in key.split())


def card_color(card):
    if card is None:
        return GRAY
    return CARD_COLORS.get(_enum_name(card).upper(), GRAY)


def player_color(pc):
    if pc is None:
        return GRAY
    return PLAYER_COLORS.get(_enum_name(pc).upper(), GRAY)


def _pair(obj):
    for a, b in (("city1", "city2"), ("source", "dest"), ("start", "end"),
                 ("a", "b"), ("u", "v"), ("from_city", "to_city"),
                 ("city_a", "city_b"), ("origin", "destination")):
        if hasattr(obj, a) and hasattr(obj, b):
            return getattr(obj, a), getattr(obj, b)
    try:
        seq = list(obj)
        if len(seq) >= 2:
            return seq[0], seq[1]
    except TypeError:
        pass
    return None, None


def route_length(route):
    for attr in ("length", "len", "num_cars", "cars", "cost"):
        v = getattr(route, attr, None)
        if isinstance(v, int) and v > 0:
            return v
    return 1


def ticket_points(ticket):
    for attr in ("points", "value", "point_value", "score"):
        v = getattr(ticket, attr, None)
        if isinstance(v, int):
            return v
    return 0


def _lighten(rgb, amt):
    return tuple(int(c + (255 - c) * amt) for c in rgb[:3])


def _darken(rgb, amt):
    return tuple(int(c * (1 - amt)) for c in rgb[:3])


def _lum(rgb):
    return (0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]) / 255


def _text_on(rgb):
    return INK if _lum(rgb) > 0.6 else (255, 255, 255)


def _edge_of(rgb):
    """Outline colour for a filled shape: darker, but never invisible."""
    return _darken(rgb, 0.45) if _lum(rgb) > 0.2 else _lighten(rgb, 0.35)


def _point_segment_dist(px, py, p1, p2):
    (x1, y1), (x2, y2) = p1, p2
    dx, dy = x2 - x1, y2 - y1
    seg2 = dx * dx + dy * dy
    if seg2 == 0:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / seg2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _short(card):
    name = (_enum_name(card) or "?").upper()
    return "\u2605" if name == "WILD" else name[0]


def _is_wild(card):
    return (_enum_name(card) or "").upper() == "WILD"


# --------------------------------------------------------------------------- #
# Route curving                                                               #
# --------------------------------------------------------------------------- #

def _bezier(a, c, b, n):
    """n+1 points (x, y, tx, ty) along the quadratic curve a-c-b, with unit
    tangents."""
    (ax, ay), (cx, cy), (bx, by) = a, c, b
    out = []
    for i in range(n + 1):
        t = i / n
        u = 1 - t
        x = u * u * ax + 2 * u * t * cx + t * t * bx
        y = u * u * ay + 2 * u * t * cy + t * t * by
        tx = 2 * u * (cx - ax) + 2 * t * (bx - cx)
        ty = 2 * u * (cy - ay) + 2 * t * (by - cy)
        ln = math.hypot(tx, ty) or 1e-9
        out.append((x, y, tx / ln, ty / ln))
    return out


def _control_point(p1, p2, bend):
    """Control point that bows the p1->p2 curve sideways by `bend` at its
    middle (positive = to the left of the direction of travel)."""
    (x1, y1), (x2, y2) = p1, p2
    dx, dy = x2 - x1, y2 - y1
    d = math.hypot(dx, dy) or 1e-9
    return ((x1 + x2) / 2 - dy / d * 2 * bend,
            (y1 + y2) / 2 + dx / d * 2 * bend)


def _optimize_bends(specs, coords):
    """specs: [(city1, city2, n_tracks)]. Returns {(city1, city2): bend}.
    Greedy coordinate descent: each route in turn takes the bend from
    BEND_STEPS that best keeps it away from nearly-parallel neighbours and
    from cities it passes through, with a mild cost for bending at all."""
    n_s = 9
    ts = [0.12 + 0.76 * i / (n_s - 1) for i in range(n_s)]
    geo = []
    for k1, k2, n in specs:
        a, b = coords[k1], coords[k2]
        d = math.hypot(b[0] - a[0], b[1] - a[1]) or 1e-9
        hw = (n - 1) / 2 * (TRACK_W + TRACK_GAP) + TRACK_W / 2
        geo.append((a, b, d, hw))

    def samples(r, bend):
        a, b, _d, _hw = geo[r]
        c = _control_point(a, b, bend)
        out = []
        for t in ts:
            u = 1 - t
            x = u * u * a[0] + 2 * u * t * c[0] + t * t * b[0]
            y = u * u * a[1] + 2 * u * t * c[1] + t * t * b[1]
            tx = 2 * u * (c[0] - a[0]) + 2 * t * (b[0] - c[0])
            ty = 2 * u * (c[1] - a[1]) + 2 * t * (b[1] - c[1])
            ln = math.hypot(tx, ty) or 1e-9
            out.append((x, y, tx / ln, ty / ln))
        return out

    hw_max = max((g[3] for g in geo), default=TRACK_W)
    cell = max(BEND_CLEARANCE + 2 * hw_max, BEND_CITY_CLEAR + hw_max)

    def cell_of(x, y):
        return (int(math.floor(x / cell)), int(math.floor(y / cell)))

    grid = {}
    cur = [0.0] * len(specs)
    samp = [samples(r, 0.0) for r in range(len(specs))]

    def add(r):
        for x, y, tx, ty in samp[r]:
            grid.setdefault(cell_of(x, y), []).append((r, x, y, tx, ty))

    def remove(r):
        for x, y, _tx, _ty in samp[r]:
            c = cell_of(x, y)
            grid[c] = [e for e in grid[c] if e[0] != r]

    for r in range(len(specs)):
        add(r)
    cgrid = {}
    for k, (x, y) in coords.items():
        cgrid.setdefault(cell_of(x, y), []).append((k, x, y))

    def cost(r, bend, pts):
        _a, _b, d, hw = geo[r]
        ends = (specs[r][0], specs[r][1])
        w = d / len(pts)
        c = BEND_COST * bend * bend / max(d, 1.0)
        for x, y, tx, ty in pts:
            gx, gy = cell_of(x, y)
            for i in (-1, 0, 1):
                for j in (-1, 0, 1):
                    key = (gx + i, gy + j)
                    for q, qx, qy, qtx, qty in grid.get(key, ()):
                        lim = BEND_CLEARANCE + hw + geo[q][3]
                        dd = math.hypot(x - qx, y - qy)
                        if dd < lim:
                            al = (tx * qtx + ty * qty) ** 2
                            c += w * (0.1 + al) * ((lim - dd) / lim) ** 2
                    for k, cx, cy in cgrid.get(key, ()):
                        if k in ends:
                            continue
                        lim = BEND_CITY_CLEAR + hw
                        dd = math.hypot(x - cx, y - cy)
                        if dd < lim:
                            c += w * 4.0 * ((lim - dd) / lim) ** 2
        return c

    for _ in range(BEND_PASSES):
        changed = False
        for r in range(len(specs)):
            remove(r)
            d = geo[r][2]
            best = None
            for f in BEND_STEPS:
                bend = max(-BEND_MAX, min(BEND_MAX, f * d))
                pts = samples(r, bend)
                c = cost(r, bend, pts)
                if best is None or c < best[0] - 1e-9:
                    best = (c, bend, pts)
            if best[1] != cur[r]:
                changed = True
            cur[r], samp[r] = best[1], best[2]
            add(r)
        if not changed:
            break
    return {(s[0], s[1]): cur[r] for r, s in enumerate(specs)}


# --------------------------------------------------------------------------- #
# Ticket completion (union-find)                                              #
# --------------------------------------------------------------------------- #

class _DSU:
    def __init__(self):
        self.parent = {}

    def find(self, x):
        self.parent.setdefault(x, x)
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != root:
            self.parent[x], x = root, self.parent[x]
        return root

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[ra] = rb

    def connected(self, a, b):
        return (a in self.parent and b in self.parent
                and self.find(a) == self.find(b))


# --------------------------------------------------------------------------- #
# Click result                                                                #
# --------------------------------------------------------------------------- #

@dataclass
class Click:
    kind: str
    data: dict = field(default_factory=dict)
    pos: tuple = (0, 0)          # pixel position of the click


# --------------------------------------------------------------------------- #
# Geometry for the train car piece                                            #
# --------------------------------------------------------------------------- #

def _car_outline(hl, hw):
    """Outline of a notched train car in local coords (u along, v across),
    centred on the origin, facing +u. Two wheel notches bite into each long
    side; a coupler sticks out the front and a matching socket is cut into
    the back."""
    n = hw * 0.36                       # notch depth
    nw = max(1.5, hl * 0.12)            # notch half-width
    a = hl * 0.56                       # notch centre distance from middle
    c = hw * 0.30                       # coupler half-width
    cn = min(hl * 0.12, 4.0)            # coupler length
    ch = min(hw * 0.40, hl * 0.18)      # corner chamfer
    top = [(-hl + ch, -hw),
           (-a - nw, -hw), (-a - nw, -hw + n), (-a + nw, -hw + n), (-a + nw, -hw),
           (a - nw, -hw), (a - nw, -hw + n), (a + nw, -hw + n), (a + nw, -hw),
           (hl - ch, -hw)]
    front = [(hl, -hw + ch), (hl, -c), (hl + cn, -c), (hl + cn, c), (hl, c),
             (hl, hw - ch)]
    bottom = [(x, -y) for (x, y) in reversed(top)]
    back = [(-hl, hw - ch), (-hl, c), (-hl + cn, c), (-hl + cn, -c), (-hl, -c),
            (-hl, -hw + ch)]
    return top + front + bottom + back, (a - nw, hw - n)


# --------------------------------------------------------------------------- #
# The view                                                                    #
# --------------------------------------------------------------------------- #

class GameView:
    def __init__(self, me=None, coords=None, size=(1400, 860),
                 title="Ticket to Ride", fps=60):
        self.me = me
        self.coords = dict(CITY_COORDS)
        if coords:
            idx = _build_index(self.coords)
            for k, v in coords.items():
                key = idx.get(_canon(k)) or str(k).replace("_", " ").strip().upper()
                self.coords[key] = v
        self._index = _build_index(self.coords)
        self._bend_cache = (None, {})

        pygame.init()
        pygame.display.set_caption(title)
        self.w, self.h = size
        self.screen = pygame.display.set_mode(size, pygame.RESIZABLE)
        self.clock = pygame.time.Clock()
        self.fps = fps

        self.f_title = self._font(26, bold=True)
        self.f_big = self._font(22, bold=True)
        self.f_hdr = self._font(15, bold=True)
        self.f_med = self._font(15)
        self.f_med_b = self._font(15, bold=True)
        self.f_small = self._font(13)
        self.f_tiny = self._font(11, bold=True)
        self.f_mono = self._font(14, bold=True, mono=True)
        self.f_label = self._font(12, bold=True)
        self.f_card = self._font(20, bold=True)

        self._regions = []
        self._click_cbs = []
        self._closed = False
        self._last_state = None
        self._hover = None
        self._cursor_hand = False
        self._layout()

    # -- setup helpers ---------------------------------------------------- #

    @staticmethod
    def _font(size, bold=False, mono=False):
        family = ("dejavusansmono,consolas,menlo,courier" if mono
                  else "segoeui,helveticaneue,dejavusans,arial")
        return pygame.font.SysFont(family, size, bold=bold)

    def _layout(self):
        self.panel_w = max(320, int(self.w * 0.25))
        self.top_h = 92
        self.panel = pygame.Rect(self.w - self.panel_w, 0, self.panel_w, self.h)
        self.top_rect = pygame.Rect(0, 0, self.w - self.panel_w, self.top_h)
        self.map_rect = pygame.Rect(0, self.top_h,
                                    self.w - self.panel_w, self.h - self.top_h)
        self.board = self.map_rect.inflate(-24, -24)
        self.board.y = self.map_rect.y + 4
        self.board.h = self.map_rect.h - 16

        xs = [c[0] for c in self.coords.values()]
        ys = [c[1] for c in self.coords.values()]
        self.minx, self.maxx = min(xs), max(xs)
        self.miny, self.maxy = min(ys), max(ys)
        pad_x, pad_y = 62, 40
        span_x = (self.maxx - self.minx) or 1
        span_y = (self.maxy - self.miny) or 1
        self.scale = min((self.board.w - 2 * pad_x) / span_x,
                         (self.board.h - 2 * pad_y) / span_y)
        draw_w = span_x * self.scale
        draw_h = span_y * self.scale
        self.ox = self.board.x + (self.board.w - draw_w) / 2
        self.oy = self.board.y + (self.board.h - draw_h) / 2
        self.draw_h = draw_h

        # sizes that follow the map scale
        self.track_w = max(9.0, TRACK_W * self.scale)    # width of a route bar
        self.track_sep = max(self.track_w + 4.0,          # double-route spacing
                             (TRACK_W + TRACK_GAP) * self.scale)
        self.city_r = max(6, int(0.11 * self.scale))
        self.car_gap = max(2.5, 0.035 * self.scale)      # gap between blocks

    def _w2s(self, wx, wy):
        sx = self.ox + (wx - self.minx) * self.scale
        sy = self.oy + self.draw_h - (wy - self.miny) * self.scale   # flip y
        return (sx, sy)

    # -- public: input / persistence ------------------------------------- #

    def on_click(self, callback):
        self._click_cbs.append(callback)
        return callback

    def remove_click_callback(self, callback):
        if callback in self._click_cbs:
            self._click_cbs.remove(callback)

    def poll(self):
        """Pump the event queue once; return a list of Clicks (may be empty).
        Sets .closed if the window was closed. Non-blocking."""
        clicks = []
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                self._closed = True
            elif event.type == pygame.VIDEORESIZE:
                self.w, self.h = max(900, event.w), max(600, event.h)
                self.screen = pygame.display.set_mode((self.w, self.h),
                                                      pygame.RESIZABLE)
                self._layout()
                if self._last_state is not None:
                    self.redraw(self._last_state)
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                hit = self._hit_test(event.pos)
                if hit is not None:
                    click = Click(kind=hit["kind"], data=hit["data"],
                                  pos=event.pos)
                    clicks.append(click)
                    for cb in list(self._click_cbs):
                        cb(click)
        return clicks

    def wait_for_click(self, timeout=None):
        """Block until a drawn element is clicked; keep the window live.
        Returns the Click, or None if closed / timed out."""
        start = pygame.time.get_ticks()
        while not self._closed:
            clicks = self.poll()
            if clicks:
                return clicks[0]
            if self._last_state is not None:
                self.redraw(self._last_state)
            self.tick(self.fps)
            if timeout is not None and \
                    (pygame.time.get_ticks() - start) / 1000.0 >= timeout:
                return None
        return None

    def tick(self, fps=None):
        self.clock.tick(fps or self.fps)

    @property
    def closed(self):
        return self._closed

    def close(self):
        self._closed = True
        pygame.quit()

    def screenshot(self, path):
        pygame.image.save(self.screen, path)

    # -- hit testing ------------------------------------------------------ #

    def _hit_test(self, pos, regions=None):
        x, y = pos
        best_seg, best_d = None, None
        for reg in reversed(self._regions if regions is None else regions):
            shape = reg["shape"]
            if shape == "circle":
                cx, cy, r = reg["geom"]
                if math.hypot(x - cx, y - cy) <= r:
                    return reg
            elif shape == "rect":
                if reg["geom"].collidepoint(x, y):
                    return reg
            elif shape == "segment":
                p1, p2, tol = reg["geom"]
                d = _point_segment_dist(x, y, p1, p2)
                if d <= tol and (best_d is None or d < best_d):
                    best_seg, best_d = reg, d
        return best_seg

    def _reg(self, shape, geom, kind, key, tip, data):
        self._regions.append({"shape": shape, "geom": geom, "kind": kind,
                              "key": key, "tip": tip, "data": data})

    def _is_hover(self, key):
        return self._hover is not None and self._hover.get("key") == key

    # -- drawing primitives ---------------------------------------------- #

    def _blit(self, text, pos, font, color, anchor="topleft"):
        img = font.render(str(text), True, color)
        rect = img.get_rect(**{anchor: (int(pos[0]), int(pos[1]))})
        self.screen.blit(img, rect)
        return rect

    def _poly(self, pts, fill, outline=None):
        ip = [(int(round(x)), int(round(y))) for x, y in pts]
        pygame.gfxdraw.filled_polygon(self.screen, ip, fill)
        pygame.gfxdraw.aapolygon(self.screen, ip, outline or fill)

    def _circle(self, x, y, r, fill, outline=None, width=1):
        x, y, r = int(round(x)), int(round(y)), int(round(r))
        if outline is not None and width > 1:
            pygame.gfxdraw.filled_circle(self.screen, x, y, r, outline)
            pygame.gfxdraw.aacircle(self.screen, x, y, r, outline)
            r -= width
        pygame.gfxdraw.filled_circle(self.screen, x, y, r, fill)
        pygame.gfxdraw.aacircle(self.screen, x, y, r,
                                outline if (outline and width == 1) else fill)

    def _rrect(self, rect, fill, radius=8, edge=None, width=1, shadow=0):
        if shadow:
            sh = pygame.Surface((rect.w + shadow * 2, rect.h + shadow * 2),
                                pygame.SRCALPHA)
            pygame.draw.rect(sh, (0, 0, 0, 38), sh.get_rect().move(0, 0),
                             border_radius=radius + shadow)
            self.screen.blit(sh, (rect.x - shadow + 1, rect.y - shadow + 3))
        pygame.draw.rect(self.screen, fill, rect, border_radius=radius)
        if edge is not None:
            pygame.draw.rect(self.screen, edge, rect, width, border_radius=radius)

    def _pill_text(self, text, center, font, fg, bg, alpha=225, pad=(5, 1)):
        img = font.render(str(text), True, fg)
        r = img.get_rect(center=(int(center[0]), int(center[1])))
        box = r.inflate(pad[0] * 2, pad[1] * 2)
        surf = pygame.Surface(box.size, pygame.SRCALPHA)
        pygame.draw.rect(surf, (*bg, alpha), surf.get_rect(),
                         border_radius=box.h // 2)
        self.screen.blit(surf, box.topleft)
        self.screen.blit(img, r)
        return box

    def _rule(self, L, R, y):
        pygame.draw.line(self.screen, RULE_COL, (L, y), (R, y), 1)
        return y + 12

    def _section(self, title, L, R, y, right=None):
        self._blit(title.upper(), (L, y), self.f_tiny, INK_FAINT)
        if right is not None:
            self._blit(right, (R, y), self.f_tiny, INK_FAINT, anchor="topright")
        return y + 18

    # ---- card face (used for face-up cards and the hand) ----

    def _card_face(self, rect, card, label=None, badge=None, hover=False,
                   radius=7):
        col = card_color(card)
        if hover:
            glow = rect.inflate(6, 6)
            pygame.draw.rect(self.screen, HOVER, glow, border_radius=radius + 3)
        self._rrect(rect, CARD_BG, radius, edge=_darken(PANEL_EDGE, 0.15),
                    shadow=2)
        inner = rect.inflate(-6, -6)
        if _is_wild(card):
            # rainbow locomotive
            stripe_h = inner.h / len(RAINBOW)
            clip = self.screen.get_clip()
            self.screen.set_clip(inner.clip(clip) if clip else inner)
            for i, c in enumerate(RAINBOW):
                pygame.draw.rect(self.screen, c,
                                 (inner.x, inner.y + int(i * stripe_h),
                                  inner.w, int(stripe_h) + 2))
            self.screen.set_clip(clip)
            pygame.draw.rect(self.screen, (255, 255, 255), inner, 2,
                             border_radius=radius - 2)
            fg = (255, 255, 255)
        else:
            pygame.draw.rect(self.screen, col, inner, border_radius=radius - 2)
            if _lum(col) > 0.85:
                pygame.draw.rect(self.screen, _hx("#c9c9c9"), inner, 1,
                                 border_radius=radius - 2)
            fg = _text_on(col)
        if label is not None:
            if _is_wild(card):
                self._blit(label, (inner.centerx + 1, inner.centery + 1),
                           self.f_card, (0, 0, 0), anchor="center")
            self._blit(label, inner.center, self.f_card, fg, anchor="center")
        if badge is not None:
            bx, by = rect.right - 3, rect.top + 3
            br = 10
            self._circle(bx, by, br, INK, outline=(255, 255, 255), width=2)
            self._blit(badge, (bx, by), self.f_tiny, (255, 255, 255),
                       anchor="center")

    # -- frame ------------------------------------------------------------ #

    def redraw(self, state, me=None):
        """Draw one full frame from `state` and flip. Safe to call every frame."""
        if me is not None:
            self.me = me
        self._last_state = state

        # hover is resolved against last frame's regions (layout is stable)
        mouse = pygame.mouse.get_pos() if pygame.mouse.get_focused() else None
        self._hover = self._hit_test(mouse) if mouse else None
        self._set_cursor(self._hover is not None)
        self._regions = []

        self.screen.fill(BG)
        owned = self._owned_edges(state)
        self._draw_map(state, owned)
        self._draw_top(state)
        self._draw_panel(state, owned)
        if self._hover is not None and mouse:
            self._draw_tooltip(self._hover.get("tip"), mouse)
        pygame.display.flip()

    def _set_cursor(self, hand):
        if hand == self._cursor_hand:
            return
        self._cursor_hand = hand
        try:
            pygame.mouse.set_cursor(pygame.SYSTEM_CURSOR_HAND if hand
                                    else pygame.SYSTEM_CURSOR_ARROW)
        except (pygame.error, AttributeError, TypeError):
            pass

    def _owned_edges(self, state):
        dsu = _DSU()
        for rs in getattr(state, "routes", []) or []:
            claims = getattr(rs, "claims", {}) or {}
            if self.me is not None and self.me in claims.values():
                c1, c2 = _pair(getattr(rs, "route", rs))
                k1, k2 = self._key(c1), self._key(c2)
                if k1 and k2:
                    dsu.union(k1, k2)
        return dsu

    # ---- map ----

    def _draw_map(self, state, owned):
        pygame.draw.rect(self.screen, MAP_WATER, self.map_rect)
        prev_clip = self.screen.get_clip()
        self.screen.set_clip(self.map_rect)

        # the board
        self._rrect(self.board, MAP_LAND, 18, edge=MAP_EDGE, width=2, shadow=4)
        step = self.scale
        gx = self.ox - math.floor((self.ox - self.board.x) / step) * step
        while gx < self.board.right:
            if gx > self.board.x + 10:
                pygame.draw.line(self.screen, MAP_GRID, (gx, self.board.y + 3),
                                 (gx, self.board.bottom - 4))
            gx += step
        gy = self.oy - math.floor((self.oy - self.board.y) / step) * step
        while gy < self.board.bottom:
            if gy > self.board.y + 10:
                pygame.draw.line(self.screen, MAP_GRID, (self.board.x + 3, gy),
                                 (self.board.right - 4, gy))
            gy += step

        my_tickets = getattr(state, "my_tickets", []) or []
        ticket_cities = {}
        for t in my_tickets:
            k1, k2 = (self._key(c) for c in _pair(t))
            done = owned.connected(k1, k2)
            for k in (k1, k2):
                # a city is "pending" if any ticket touching it is unfinished
                ticket_cities[k] = ticket_cities.get(k, True) and done
            if not done and k1 in self.coords and k2 in self.coords:
                self._dashed_line(self._w2s(*self.coords[k1]),
                                  self._w2s(*self.coords[k2]),
                                  _lighten(BAD, 0.25))

        # routes: shadows first, then bars, then trains -> clean overlaps
        tracks = []
        bends = self._bends_for(state)
        for rs in getattr(state, "routes", []) or []:
            route = getattr(rs, "route", rs)
            k1, k2 = (self._key(c) for c in _pair(route))
            if k1 not in self.coords or k2 not in self.coords:
                continue
            w1, w2 = self.coords[k1], self.coords[k2]
            if (k1, k2) in bends:
                bend = bends[(k1, k2)]
            else:
                bend = -bends.get((k2, k1), 0.0)
            # the map transform is affine, so bend in map space, then convert
            centre = _bezier(self._w2s(*w1),
                             self._w2s(*_control_point(w1, w2, bend)),
                             self._w2s(*w2), 28)
            length = route_length(route)
            claims = getattr(rs, "claims", {}) or {}
            items = list(claims.items()) or [(getattr(route, "color", None), None)]
            n = len(items)
            for i, (track_color, owner) in enumerate(items):
                # screen y is flipped, so "left" in map space is -offset here
                offset = -(i - (n - 1) / 2) * self.track_sep
                line = [(x - ty * offset, y + tx * offset)
                        for x, y, tx, ty in centre]
                key = ("route", k1, k2, i)
                tip = [f"{city_label(k1)} \u2013 {city_label(k2)}",
                       f"{length} \u00d7 {(_enum_name(track_color) or 'gray').lower()}"
                       f"{'  (any colour)' if track_color is None or _is_wild(track_color) else ''}",
                       (f"Claimed by {_enum_name(owner)}" if owner is not None
                        else "Open")]
                bl = self._blocks_on(line, length, self.city_r + 4)
                tracks.append((bl, track_color, owner, key))
                data = {"route_state": rs, "track_color": track_color,
                        "owner": owner}
                tol = self.track_w / 2 + 4
                for _c, (cx, cy), (ux, uy), hl in bl:
                    self._reg("segment", ((cx - ux * (hl + 2), cy - uy * (hl + 2)),
                                          (cx + ux * (hl + 2), cy + uy * (hl + 2)),
                                          tol), "route", key, tip, data)

        blocks = [(t[1:], t[0]) for t in tracks]
        for (tc, owner, key), bl in blocks:
            if self._is_hover(key):
                for _corners, c, u, hl in bl:
                    self._poly(self._rect_corners(c, u, hl + 4,
                                                  self.track_w / 2 + 5), HOVER)
        for _, bl in blocks:
            for corners, _c, _u, _hl in bl:
                self._poly([(x + 1.5, y + 2.5) for x, y in corners],
                           _darken(MAP_LAND, 0.22))
        for (tc, owner, key), bl in blocks:
            base = card_color(tc)
            edge = _edge_of(base)
            for corners, _c, _u, _hl in bl:
                self._poly(corners, base, edge)
        for (tc, owner, key), bl in blocks:
            if owner is None:
                continue
            pc = player_color(owner)
            for _corners, c, u, hl in bl:
                self._draw_car(c, u, hl, self.track_w / 2, pc)

        # cities
        r = self.city_r
        for key, (wx, wy) in self.coords.items():
            x, y = self._w2s(wx, wy)
            hov = self._is_hover(("city", key))
            if hov:
                self._circle(x, y, r + 6, HOVER)
            if key in ticket_cities:
                ring = GOOD if ticket_cities[key] else BAD
                self._circle(x, y, r + 3, ring)
            self._circle(x + 1, y + 2, r, _darken(MAP_LAND, 0.3))
            self._circle(x, y, r, CITY_FILL, outline=INK, width=2)
            self._circle(x, y, max(2, r // 3), INK)
            self._reg("circle", (x, y, r + 5), "city", ("city", key),
                      [city_label(key)], {"city": key})

        # labels on top of everything on the map
        for key, (wx, wy) in self.coords.items():
            x, y = self._w2s(wx, wy)
            side = LABEL_SIDE.get(key, "above")
            h = self.f_label.get_height()
            off = r + 4 + h // 2
            if side == "above":
                c = (x, y - off)
            elif side == "below":
                c = (x, y + off)
            elif side == "left":
                w = self.f_label.size(city_label(key))[0]
                c = (x - r - 8 - w / 2, y)
            else:
                w = self.f_label.size(city_label(key))[0]
                c = (x + r + 8 + w / 2, y)
            self._pill_text(city_label(key), c, self.f_label, INK, CITY_FILL,
                            alpha=215)

        self.screen.set_clip(prev_clip)

    def _key(self, city):
        """Map an engine city object to a key of self.coords."""
        return _resolve_city(city, self._index)

    def _bends_for(self, state):
        """Bend per route, cached until the set of routes changes."""
        if not CURVE_ROUTES:
            return {}
        tracks = {}
        for rs in getattr(state, "routes", []) or []:
            route = getattr(rs, "route", rs)
            k1, k2 = (self._key(c) for c in _pair(route))
            if k1 in self.coords and k2 in self.coords and k1 != k2:
                pair = tuple(sorted((k1, k2)))
                n = len(getattr(rs, "claims", {}) or {}) or 1
                tracks[pair] = tracks.get(pair, 0) + n
        specs = tuple(sorted((a, b, n) for (a, b), n in tracks.items()))
        cache_key = (specs, tuple(sorted(self.coords.items())))
        if self._bend_cache[0] != cache_key:
            self._bend_cache = (cache_key, _optimize_bends(list(specs),
                                                           self.coords))
        return self._bend_cache[1]

    @staticmethod
    def _rect_corners(c, u, hl, hw):
        (cx, cy), (ux, uy) = c, u
        px, py = -uy, ux
        return [(cx + ux * hl + px * hw, cy + uy * hl + py * hw),
                (cx + ux * hl - px * hw, cy + uy * hl - py * hw),
                (cx - ux * hl - px * hw, cy - uy * hl - py * hw),
                (cx - ux * hl + px * hw, cy - uy * hl + py * hw)]

    def _blocks_on(self, line, length, trim):
        """One solid rectangle per train space, spaced evenly along the
        polyline `line` by arc length, each lined up with the curve under it.
        Returns [(corners, centre, unit_vec, half_len)]."""
        cum = [0.0]
        for (x1, y1), (x2, y2) in zip(line, line[1:]):
            cum.append(cum[-1] + math.hypot(x2 - x1, y2 - y1))
        total = cum[-1] or 1e-9
        trim = min(trim, total * 0.3)

        def at(s):
            s = max(0.0, min(total, s))
            j = min(len(line) - 2, max(0, bisect_right(cum, s) - 1))
            seg = (cum[j + 1] - cum[j]) or 1e-9
            f = (s - cum[j]) / seg
            (x1, y1), (x2, y2) = line[j], line[j + 1]
            return (x1 + (x2 - x1) * f, y1 + (y2 - y1) * f)

        n = max(1, length)
        seg = (total - 2 * trim) / n
        hl = max(2.0, seg / 2 - self.car_gap / 2)
        hw = self.track_w / 2
        out = []
        for k in range(n):
            s = trim + (k + 0.5) * seg
            (ax, ay), (bx, by) = at(s - hl), at(s + hl)
            d = math.hypot(bx - ax, by - ay) or 1e-9
            u = ((bx - ax) / d, (by - ay) / d)
            c = ((ax + bx) / 2, (ay + by) / 2)   # chord midpoint: hugs curve
            out.append((self._rect_corners(c, u, hl, hw), c, u, hl))
        return out

    def _draw_car(self, centre, u, slot_hl, slot_hw, color):
        """A notched train car in `color`, sitting inside a route block so a
        rim of the route's own colour stays visible around it."""
        cx, cy = centre
        ux, uy = u
        px, py = -uy, ux
        cn = min(slot_hl * 0.12, 4.0)
        hl = max(2.0, slot_hl * 0.94 - cn)
        hw = slot_hw * 0.80

        def to_screen(pts):
            return [(cx + ux * a + px * b, cy + uy * a + py * b) for a, b in pts]

        outline, (roof_hl, roof_hw) = _car_outline(hl, hw)
        edge = _edge_of(color) if _lum(color) > 0.2 else (235, 235, 235)
        self._poly(to_screen(outline), color, edge)
        # roof highlight between the notches
        rh = max(1.0, roof_hw * 0.55)
        rl = max(1.0, roof_hl - 1.5)
        roof = [(-rl, -rh), (rl, -rh), (rl, rh), (-rl, rh)]
        self._poly(to_screen(roof), _lighten(color, 0.30))
        # a thin dark seam down the middle for a little depth
        seam = [(-rl, -0.6), (rl, -0.6), (rl, 0.6), (-rl, 0.6)]
        if rh > 2:
            self._poly(to_screen(seam), _darken(color, 0.25))

    def _dashed_line(self, p1, p2, color, dash=9, gap=7, width=2):
        (x1, y1), (x2, y2) = p1, p2
        dx, dy = x2 - x1, y2 - y1
        d = math.hypot(dx, dy) or 1e-9
        ux, uy = dx / d, dy / d
        n = int(d // (dash + gap))
        for k in range(n + 1):
            s = k * (dash + gap)
            e = min(s + dash, d)
            pygame.draw.line(self.screen, color,
                             (x1 + ux * s, y1 + uy * s),
                             (x1 + ux * e, y1 + uy * e), width)

    # ---- top strip: face-up cards and piles ----

    def _draw_top(self, state):
        pygame.draw.rect(self.screen, BG, self.top_rect)
        pygame.draw.line(self.screen, PANEL_EDGE, (0, self.top_h - 1),
                         (self.top_rect.right, self.top_h - 1))
        x = 18
        self._blit("FACE-UP CARDS", (x, 10), self.f_tiny, INK_FAINT)
        cw, ch = 54, 62
        y = 26
        for idx, card in enumerate(getattr(state, "revealed_cards", []) or []):
            rect = pygame.Rect(x, y, cw, ch)
            key = ("revealed", idx)
            self._card_face(rect, card, label=_short(card),
                            hover=self._is_hover(key))
            name = "Locomotive (wild)" if _is_wild(card) else \
                (_enum_name(card) or "?").capitalize()
            self._reg("rect", rect, "revealed_card", key, [name],
                      {"card": card, "index": idx})
            x += cw + 10

        # piles on the right of the strip
        right = self.top_rect.right - 18
        deck = getattr(state, "deck_left", "?")
        tix = getattr(state, "tickets_left", "?")
        right = self._pile(right, y, "TICKETS", tix, _hx("#f3e6c4"),
                           _hx("#b89c5a")) - 18
        self._pile(right, y, "DECK", deck, _hx("#3b4a6b"), _hx("#22304d"))

    def _pile(self, right, y, title, count, face, edge):
        w, h = 54, 62
        x = right - w
        self._blit(title, (x + w // 2, 10), self.f_tiny, INK_FAINT,
                   anchor="midtop")
        for k in (4, 2, 0):
            r = pygame.Rect(x + k, y - k + 4, w - 4, h - 4)
            self._rrect(r, _darken(face, 0.06 * (k // 2)), 7, edge=edge,
                        shadow=2 if k == 4 else 0)
        top = pygame.Rect(x, y + 4, w - 4, h - 4)
        self._blit(count, top.center, self.f_big, _text_on(face),
                   anchor="center")
        return x

    # ---- side panel ----

    def _draw_panel(self, state, owned):
        pygame.draw.rect(self.screen, PANEL_BG, self.panel)
        pygame.draw.line(self.screen, PANEL_EDGE, self.panel.topleft,
                         self.panel.bottomleft, 2)
        prev_clip = self.screen.get_clip()
        self.screen.set_clip(self.panel)
        L = self.panel.x + 18
        R = self.panel.right - 18
        y = 14

        # header: who you are
        me_col = player_color(self.me)
        hdr = pygame.Rect(L, y, R - L, 44)
        self._rrect(hdr, me_col, 10, shadow=2)
        fg = _text_on(me_col)
        self._blit(f"You \u00b7 {_enum_name(self.me) or '?'}",
                   (hdr.x + 14, hdr.centery), self.f_big, fg, anchor="midleft")
        turn = getattr(state, "turn_number", "?")
        self._blit(f"Turn {turn}", (hdr.right - 14, hdr.centery), self.f_med_b,
                   fg, anchor="midright")
        y = hdr.bottom + 10

        cur = getattr(state, "player_turn", None)
        my_turn = cur is not None and cur == self.me
        if my_turn:
            msg, col = "Your move", GOOD
        else:
            msg, col = f"Waiting on {_enum_name(cur) or '?'}", INK_SOFT
        self._circle(L + 6, y + 9, 5, player_color(cur) if cur else GRAY,
                     outline=INK, width=1)
        y = self._blit(msg, (L + 18, y), self.f_med_b, col).bottom + 8

        trains = getattr(state, "trains_remaining", {}) or {}
        if any(v <= FINAL_ROUND_TRAIN_THRESHOLD for v in trains.values()):
            banner = pygame.Rect(L, y, R - L, 30)
            self._rrect(banner, BAD, 8, shadow=2)
            self._blit("FINAL ROUND \u2014 last turn each", banner.center,
                       self.f_hdr, (255, 255, 255), anchor="center")
            y = banner.bottom + 10
        y = self._rule(L, R, y + 2)

        # players
        scores = getattr(state, "scores", {}) or {}
        players = list(getattr(state, "players", []) or
                       (scores.keys() | trains.keys()))
        players.sort(key=lambda p: (p != self.me, _enum_name(p) or ""))
        lr_owner = getattr(state, "longest_road_owner", None)
        lr_len = getattr(state, "longest_road_length", 0) or 0
        y = self._section("Players", L, R, y, right="PTS    TRAINS")
        for p in players:
            is_me = (p == self.me)
            pc = player_color(p)
            row_h = 40
            row = pygame.Rect(L - 6, y, R - L + 12, row_h)
            if is_me:
                self._rrect(row, _lighten(pc, 0.85), 8,
                            edge=_lighten(pc, 0.4))
            if cur is not None and p == cur:
                tri_x = row.x - 2
                pygame.draw.polygon(self.screen, INK, [
                    (tri_x - 6, y + 13), (tri_x, y + 19), (tri_x - 6, y + 25)])
            # little train swatch
            self._draw_car((L + 16, y + 14), (1, 0), 15, 8, pc)
            name = (_enum_name(p) or "?").capitalize() + (" (you)" if is_me else "")
            font = self.f_med_b if is_me else self.f_med
            nr = self._blit(name, (L + 38, y + 14), font, INK, anchor="midleft")
            if lr_owner is not None and p == lr_owner:
                self._pill_text(f"longest {lr_len}",
                                (nr.right + 40, y + 14), self.f_tiny,
                                (255, 255, 255), _hx("#b8860b"), alpha=255,
                                pad=(6, 2))
            score = scores.get(p, 0)
            tr = trains.get(p, 0)
            low = tr <= FINAL_ROUND_TRAIN_THRESHOLD
            self._blit(f"{score:>3}", (R - 62, y + 14), self.f_mono, INK,
                       anchor="midright")
            self._blit(f"{tr:>2}", (R, y + 14), self.f_mono,
                       BAD if low else INK_SOFT, anchor="midright")
            # trains-left bar
            bar = pygame.Rect(L + 38, y + 27, R - L - 38, 5)
            pygame.draw.rect(self.screen, RULE_COL, bar, border_radius=3)
            frac = max(0.0, min(1.0, tr / STARTING_TRAINS))
            if frac > 0:
                fill = pygame.Rect(bar.x, bar.y, max(4, int(bar.w * frac)), bar.h)
                pygame.draw.rect(self.screen, BAD if low else pc, fill,
                                 border_radius=3)
            y = row.bottom + 4
        y = self._rule(L, R, y + 4)

        # hand
        hand = getattr(state, "my_hand", []) or []
        y = self._section("Your hand", L, R, y, right=f"{len(hand)} CARDS")
        counts, card_by_name = {}, {}
        for c in hand:
            nm = (_enum_name(c) or "?").upper()
            counts[nm] = counts.get(nm, 0) + 1
            card_by_name.setdefault(nm, c)
        cw, ch, gap = 44, 50, 9
        per_row = max(1, (R - L + gap) // (cw + gap))
        col, row_y, drew = 0, y + 4, False
        order = _CARD_ORDER + sorted(k for k in counts if k not in _CARD_ORDER)
        for nm in order:
            if nm not in counts:
                continue
            drew = True
            if col == per_row:
                col = 0
                row_y += ch + gap
            rect = pygame.Rect(L + col * (cw + gap), row_y, cw, ch)
            key = ("hand", nm)
            card = card_by_name[nm]
            self._card_face(rect, card, label=_short(card), badge=counts[nm],
                            hover=self._is_hover(key))
            label = "Locomotive" if nm == "WILD" else nm.capitalize()
            self._reg("rect", rect, "hand_card", key,
                      [f"{counts[nm]} \u00d7 {label}"],
                      {"card": card, "count": counts[nm]})
            col += 1
        if drew:
            y = row_y + ch + 12
        else:
            y = self._blit("No cards yet", (L, y), self.f_small,
                           INK_FAINT).bottom + 10
        y = self._rule(L, R, y)

        # tickets
        tickets = getattr(state, "my_tickets", []) or []
        done_n = sum(1 for t in tickets
                     if owned.connected(*(self._key(c) for c in _pair(t))))
        y = self._section("Your tickets", L, R, y,
                          right=f"{done_n}/{len(tickets)} DONE")
        for i, t in enumerate(tickets):
            k1, k2 = (self._key(c) for c in _pair(t))
            complete = owned.connected(k1, k2)
            edge = GOOD if complete else BAD
            box = pygame.Rect(L, y, R - L, 30)
            key = ("ticket", i)
            if self._is_hover(key):
                pygame.draw.rect(self.screen, HOVER, box.inflate(6, 6),
                                 border_radius=9)
            self._rrect(box, CARD_BG, 7, edge=edge, width=2)
            # status mark
            mx, my = box.x + 15, box.centery
            self._circle(mx, my, 8, edge)
            if complete:
                pygame.draw.lines(self.screen, (255, 255, 255), False,
                                  [(mx - 4, my), (mx - 1, my + 3),
                                   (mx + 4, my - 3)], 2)
            else:
                pygame.draw.line(self.screen, (255, 255, 255),
                                 (mx - 3, my - 3), (mx + 3, my + 3), 2)
                pygame.draw.line(self.screen, (255, 255, 255),
                                 (mx + 3, my - 3), (mx - 3, my + 3), 2)
            label = f"{city_label(k1 or '?')} \u2192 {city_label(k2 or '?')}"
            self._blit(label, (box.x + 30, box.centery), self.f_small, INK,
                       anchor="midleft")
            pts = ticket_points(t)
            sign = "+" if complete else "\u2212"
            self._pill_text(f"{sign}{pts}",
                            (box.right - 22, box.centery), self.f_label,
                            (255, 255, 255), edge, alpha=255, pad=(6, 2))
            self._reg("rect", box, "ticket", key,
                      [label, ("Complete" if complete else "Not yet connected")
                       + f" \u00b7 {pts} pts"],
                      {"ticket": t, "complete": complete})
            y = box.bottom + 6
        if not tickets:
            y = self._blit("No tickets", (L, y), self.f_small,
                           INK_FAINT).bottom + 6

        self.screen.set_clip(prev_clip)

    # ---- tooltip ----

    def _draw_tooltip(self, lines, pos):
        if not lines:
            return
        imgs = [(self.f_med_b if i == 0 else self.f_small)
                .render(str(s), True, (255, 255, 255) if i == 0 else
                        _hx("#d6d9de")) for i, s in enumerate(lines)]
        w = max(i.get_width() for i in imgs) + 20
        h = sum(i.get_height() for i in imgs) + 12 + 2 * (len(imgs) - 1)
        x, y = pos[0] + 16, pos[1] + 18
        if x + w > self.w - 4:
            x = pos[0] - w - 10
        if y + h > self.h - 4:
            y = pos[1] - h - 10
        box = pygame.Rect(x, y, w, h)
        self._rrect(box, _hx("#262a31"), 8, shadow=3)
        yy = y + 6
        for img in imgs:
            self.screen.blit(img, (x + 10, yy))
            yy += img.get_height() + 2
