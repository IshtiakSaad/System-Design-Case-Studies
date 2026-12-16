#!/usr/bin/env python3
"""Generates every diagram in this repository in one visual style.

    python tools/diagrams.py

Shared helpers fix the type scale, colours, node shapes and arrow routing, so
all case studies read as one set. Edges are orthogonal (horizontal and vertical
segments with rounded corners) and every coordinate sits on an 8 px grid.
Change a layout here and regenerate; do not edit the SVG files by hand.
"""

from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parent.parent

FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"
INK = "#1f2328"
MUTED = "#59636e"
BORDER = "#d0d7de"
EDGE = "#6e7781"
BAND = "#f6f8fa"
RED = "#cf222e"
GREEN = "#1a7f37"
ORANGE = "#bc4c00"
BADGE = "#8250df"

ACCENT = {
    "service": "#0969da",
    "queue": "#bf8700",
    "store": GREEN,
    "external": "#6e7781",
    "rejected": RED,
    "admin": BADGE,
}
FILL = {"rejected": "#fff5f5"}
STORE_FILL = "#f3fbf5"


def _attr_text(x, y, s, size=12, color=MUTED, anchor="middle", weight=None, halo=False, spacing=None):
    extra = ""
    if weight:
        extra += f' font-weight="{weight}"'
    if spacing:
        extra += f' letter-spacing="{spacing}"'
    if halo:
        extra += ' stroke="#ffffff" stroke-width="5" stroke-linejoin="round" paint-order="stroke"'
    return (f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" text-anchor="{anchor}"{extra}>'
            f"{escape(s)}</text>")


class Diagram:
    def __init__(self, w, h, title, desc):
        self.w, self.h, self.title, self.desc = w, h, title, desc
        self.back, self.mid, self.front = [], [], []
        self.markers = set()

    # --- layout furniture ---------------------------------------------------

    def band(self, x, y, w, h, label=None):
        self.back.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="{BAND}" stroke="{BORDER}"/>')
        if label:
            self.caps(x + 16, y + 24, label)

    def caps(self, x, y, s, anchor="start"):
        self.back.append(_attr_text(x, y, s.upper(), 11, MUTED, anchor, "600", spacing="0.08em"))

    def text(self, x, y, s, size=12, color=MUTED, anchor="middle", weight=None, halo=False):
        self.front.append(_attr_text(x, y, s, size, color, anchor, weight, halo))

    def rule(self, x1, y, x2):
        self.back.append(f'<line x1="{x1}" y1="{y}" x2="{x2}" y2="{y}" stroke="{BORDER}"/>')

    # --- nodes ----------------------------------------------------------------

    def node(self, x, y, w, h, title, sub=None, kind="service", chip=None, badges=(), glyph=False):
        a, r = ACCENT[kind], 8
        fill = FILL.get(kind, "#ffffff")
        f = self.front
        f.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{a}"/>')
        f.append(f'<path d="M{x + 4},{y} H{x + w - r} A{r},{r} 0 0 1 {x + w},{y + r} V{y + h - r} '
                 f'A{r},{r} 0 0 1 {x + w - r},{y + h} H{x + 4} Z" fill="{fill}"/>')
        f.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="none" stroke="{BORDER}"/>')
        cx = x + 2 + w / 2
        if glyph:
            cx -= 8
            for i in range(3):
                f.append(f'<rect x="{x + w - 16 - i * 6}" y="{y + h / 2 - 8}" width="3" height="16" rx="1" '
                         f'fill="{a}" fill-opacity="0.45"/>')
        block = 17 + (16 if sub else 0) + (24 if chip else 0)
        top = y + (h - block) / 2
        f.append(_attr_text(cx, top + 13, title, 14, INK, "middle", "600"))
        if sub:
            f.append(_attr_text(cx, top + 30, sub, 12, MUTED))
        if chip:
            cy = top + 17 + (16 if sub else 0) + 6
            cw = 7 * len(chip) + 16
            f.append(f'<rect x="{cx - cw / 2}" y="{cy}" width="{cw}" height="18" rx="9" fill="#fff8c5" stroke="#d4a72c"/>')
            f.append(_attr_text(cx, cy + 13, chip, 11, "#7d4e00"))
        for i, n in enumerate(badges):
            self.badge(x + w - 4 - i * 26, y, n)

    def store(self, x, y, w, h, title, sub=None, badges=()):
        ry = 8
        a = ACCENT["store"]
        f = self.front
        f.append(f'<path d="M{x},{y + ry} V{y + h - ry} A{w / 2},{ry} 0 0 0 {x + w},{y + h - ry} V{y + ry} Z" '
                 f'fill="{STORE_FILL}" stroke="{a}" stroke-width="1.2"/>')
        f.append(f'<ellipse cx="{x + w / 2}" cy="{y + ry}" rx="{w / 2}" ry="{ry}" fill="{STORE_FILL}" stroke="{a}" stroke-width="1.2"/>')
        cx = x + w / 2
        mid = y + ry + (h - ry) / 2
        if sub:
            f.append(_attr_text(cx, mid - 2, title, 14, INK, "middle", "600"))
            f.append(_attr_text(cx, mid + 15, sub, 12, MUTED))
        else:
            f.append(_attr_text(cx, mid + 5, title, 14, INK, "middle", "600"))
        for i, n in enumerate(badges):
            self.badge(x + w - 4 - i * 26, y + 2, n)

    def actor(self, x, y, w, h, title):
        self.front.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{h / 2}" fill="#ffffff" stroke="#8c959f"/>')
        self.front.append(_attr_text(x + w / 2, y + h / 2 + 5, title, 14, INK, "middle", "600"))

    def pill(self, x, y, w, h, title, color):
        self.front.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{h / 2}" fill="#ffffff" stroke="{color}" stroke-width="1.5"/>')
        self.front.append(_attr_text(x + w / 2, y + h / 2 + 5, title, 14, color, "middle", "600"))

    def badge(self, cx, cy, n):
        self.front.append(f'<circle cx="{cx}" cy="{cy}" r="11" fill="{BADGE}" stroke="#ffffff" stroke-width="2"/>')
        self.front.append(_attr_text(cx, cy + 4, str(n), 12, "#ffffff", "middle", "700"))

    # --- edges ----------------------------------------------------------------

    def edge(self, pts, label=None, at=None, anchor="middle", color=EDGE, dashed=False, both=False, lcolor=None):
        mid = f"m{color[1:]}"
        self.markers.add(color)
        d = f"M{pts[0][0]},{pts[0][1]}"
        for i in range(1, len(pts) - 1):
            (x0, y0), (x1, y1), (x2, y2) = pts[i - 1], pts[i], pts[i + 1]
            l1, l2 = abs(x1 - x0) + abs(y1 - y0), abs(x2 - x1) + abs(y2 - y1)
            u1 = ((x1 - x0) / (l1 or 1), (y1 - y0) / (l1 or 1))
            u2 = ((x2 - x1) / (l2 or 1), (y2 - y1) / (l2 or 1))
            r = min(8, l1 / 2, l2 / 2)
            d += f" L{x1 - u1[0] * r},{y1 - u1[1] * r} Q{x1},{y1} {x1 + u2[0] * r},{y1 + u2[1] * r}"
        d += f" L{pts[-1][0]},{pts[-1][1]}"
        dash = ' stroke-dasharray="5 4"' if dashed else ""
        start = f' marker-start="url(#{mid})"' if both else ""
        self.mid.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="1.5"{dash}{start} marker-end="url(#{mid})"/>')
        if label:
            self.front.append(_attr_text(at[0], at[1], label, 12, lcolor or MUTED, anchor, halo=True))

    # --- output ---------------------------------------------------------------

    def save(self, path):
        defs = "".join(
            f'<marker id="m{c[1:]}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
            f'orient="auto-start-reverse"><path d="M0,1 L10,5 L0,9 z" fill="{c}"/></marker>'
            for c in sorted(self.markers)
        )
        body = "\n  ".join(self.back + self.mid + self.front)
        svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w}" height="{self.h}" viewBox="0 0 {self.w} {self.h}" '
            f'role="img" aria-labelledby="title desc" font-family="{FONT}">\n'
            f'  <title id="title">{escape(self.title)}</title>\n'
            f'  <desc id="desc">{escape(self.desc)}</desc>\n'
            f"  <defs>{defs}</defs>\n"
            f'  <rect width="{self.w}" height="{self.h}" fill="#ffffff"/>\n'
            f"  {body}\n</svg>\n"
        )
        out = ROOT / path
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(svg, encoding="utf-8")
        print("wrote", path)


def sequence(d, parts, msgs, top=24, head_h=48, first=112, step=40):
    """parts: (center_x, width, title, sub, kind); msgs: (from, to, label, style).
    style: call | return | async | self."""
    end = first + step * (len(msgs) - 1) + sum(24 for m in msgs if m[3] == "self") + 32
    for cx, w, title, sub, kind in parts:
        d.back.append(f'<line x1="{cx}" y1="{top + head_h}" x2="{cx}" y2="{end}" stroke="{BORDER}" stroke-width="1.5" stroke-dasharray="4 4"/>')
        if kind == "actor":
            d.actor(cx - w / 2, top, w, head_h, title)
        elif kind == "store":
            d.store(cx - w / 2, top - 4, w, head_h + 8, title, sub)
        else:
            d.node(cx - w / 2, top, w, head_h, title, sub, kind)
    y = first
    for a, b, label, style in msgs:
        xa, xb = parts[a][0], parts[b][0]
        if style == "self":
            d.edge([(xa, y), (xa + 32, y), (xa + 32, y + 24), (xa + 6, y + 24)])
            d.text(xa + 44, y + 17, label, 12, INK, "start")
            y += step + 24
            continue
        color = ORANGE if style == "async" else EDGE
        sgn = 1 if xb > xa else -1
        d.edge([(xa + 6 * sgn, y), (xb - 6 * sgn, y)], color=color, dashed=style in ("return", "async"))
        d.text((xa + xb) / 2, y - 9, label, 12, ORANGE if style == "async" else (MUTED if style == "return" else INK))
        y += step
    return end


# ==== 01 e-commerce product catalog =========================================

def catalog_architecture():
    d = Diagram(1000, 304, "E-commerce product catalog architecture",
                "A customer uses the catalog frontend and the shop owner uses the admin UI; both call one catalog "
                "backend over HTTP. The backend reads and writes the database primary and reads from the read replica, "
                "which the primary updates by asynchronous replication.")
    d.caps(32, 28, "Clients")
    d.caps(216, 28, "Stateless services")
    d.caps(776, 28, "Stateful")
    d.actor(32, 52, 136, 48, "Customer")
    d.actor(32, 212, 136, 48, "Shop owner")
    d.node(216, 48, 176, 56, "Catalog frontend", "customer pages")
    d.node(216, 208, 176, 56, "Admin UI", "owner screens")
    d.node(504, 124, 176, 64, "Catalog backend", "API · auth check on writes")
    d.store(776, 40, 160, 80, "Catalog DB", "primary")
    d.store(776, 200, 160, 80, "Catalog DB", "read replica")
    d.edge([(168, 76), (216, 76)])
    d.edge([(168, 236), (216, 236)])
    d.edge([(392, 76), (448, 76), (448, 148), (504, 148)], "HTTP", (456, 112), "start")
    d.edge([(392, 236), (448, 236), (448, 164), (504, 164)], "HTTP + admin token", (456, 212), "start")
    d.edge([(680, 148), (728, 148), (728, 84), (776, 84)], "reads + writes", (720, 112), "end")
    d.edge([(680, 164), (728, 164), (728, 244), (776, 244)], "reads", (720, 212), "end")
    d.edge([(856, 120), (856, 200)], "async replication", (868, 164), "start", color=ORANGE, dashed=True, lcolor=ORANGE)
    d.save("01-ecommerce-product-catalog/diagrams/architecture.svg")


def catalog_customer_read():
    d = Diagram(900, 352, "Customer read path",
                "The customer requests a catalogue page; the frontend calls GET /products on the backend, which runs "
                "SELECT on the primary or a replica chosen at random, and the rows return as JSON and then a rendered page.")
    sequence(d, [
        (110, 160, "Customer", None, "actor"),
        (330, 176, "Catalog frontend", None, "service"),
        (560, 176, "Catalog backend", None, "service"),
        (790, 184, "Primary or replica", "chosen at random", "store"),
    ], [
        (0, 1, "GET catalogue page", "call"),
        (1, 2, "GET /products", "call"),
        (2, 3, "SELECT * FROM products", "call"),
        (3, 2, "rows", "return"),
        (2, 1, "JSON", "return"),
        (1, 0, "rendered page", "return"),
    ])
    d.save("01-ecommerce-product-catalog/diagrams/customer-read.svg")


def catalog_owner_edit():
    d = Diagram(1000, 432, "Owner edit path",
                "The owner edits a product in the admin UI, which sends PUT /products/42 with an admin token. The backend "
                "checks admin rights, updates the primary, which replicates to the replica asynchronously, reads the "
                "product back from the primary and returns it.")
    sequence(d, [
        (96, 144, "Owner", None, "actor"),
        (296, 160, "Admin UI", None, "service"),
        (504, 176, "Catalog backend", None, "service"),
        (712, 152, "Primary", None, "store"),
        (904, 152, "Replica", None, "store"),
    ], [
        (0, 1, "edit product", "call"),
        (1, 2, "PUT /products/42 + admin token", "call"),
        (2, 2, "check admin rights", "self"),
        (2, 3, "UPDATE products …", "call"),
        (3, 2, "ok", "return"),
        (3, 4, "replicate (async)", "async"),
        (2, 3, "read back from primary", "call"),
        (2, 1, "updated product", "return"),
    ])
    d.save("01-ecommerce-product-catalog/diagrams/owner-edit.svg")


# ==== 02 API rate limiter ====================================================

def limiter_architecture():
    d = Diagram(992, 520, "API rate limiter architecture",
                "Clients reach the API gateway, whose limiter library checks a per-IP fixed window and answers 429 at "
                "once. The gateway forwards to the API service (token bucket per API key and route) and the auth "
                "service (sliding log for logins). Each caller runs one atomic script on the Redis Cluster shard that "
                "owns the key: one hop. The admin service, used by developers, is off the hot path.")
    d.actor(284, 32, 160, 48, "Client")
    d.actor(780, 32, 160, 48, "Developer")
    d.node(264, 128, 200, 80, "API gateway", "fixed window · per client IP", chip="limiter library")
    d.node(32, 248, 200, 80, "API service", "token bucket · key + route", chip="limiter library")
    d.node(496, 248, 200, 80, "Auth service", "sliding log · account, IP", chip="limiter library")
    d.node(760, 248, 200, 80, "Admin service", "metrics · reset · allow-list", kind="admin")
    d.band(32, 384, 928, 112, "Redis Cluster · 5 shards · each key on one shard")
    for i in range(5):
        d.store(56 + i * 180, 420, 160, 60, f"Shard {i + 1}", "primary + replica")
    d.edge([(356, 80), (356, 128)], "HTTPS", (348, 108), "end")
    d.edge([(372, 128), (372, 80)], "429", (380, 108), "start", color=RED, dashed=True, lcolor=RED)
    d.edge([(264, 168), (132, 168), (132, 248)])
    d.edge([(464, 168), (596, 168), (596, 248)])
    d.edge([(364, 208), (364, 384)], "1 hop", (372, 300), "start")
    d.edge([(132, 328), (132, 384)])
    d.edge([(596, 328), (596, 384)])
    d.edge([(860, 80), (860, 248)], "browser", (868, 168), "start")
    d.edge([(860, 328), (860, 384)], "off the hot path", (868, 360), "start")
    d.save("02-api-rate-limiter/diagrams/architecture.svg")


def limiter_hops():
    d = Diagram(992, 304, "Hops per check: limiter as a service versus as a library",
                "Rejected: the service calls a limiter load balancer, which calls a limiter server, which calls Redis: "
                "three hops, six traversals per check. Chosen: the limiter library inside the service calls Redis "
                "directly: one hop, two traversals.")
    d.text(32, 36, "Rejected · limiter as a separate service", 14, RED, "start", "600")
    d.node(32, 52, 152, 72, "Service")
    d.node(240, 52, 152, 72, "Limiter LB", "load balancer", kind="rejected")
    d.node(448, 52, 152, 72, "Limiter server", kind="rejected")
    d.store(656, 52, 144, 72, "Redis")
    d.edge([(184, 88), (240, 88)], "hop 1", (212, 80), both=True)
    d.edge([(392, 88), (448, 88)], "hop 2", (420, 80), both=True)
    d.edge([(600, 88), (656, 88)], "hop 3", (628, 80), both=True)
    d.text(840, 88, "3 hops", 20, INK, "start", "600")
    d.text(840, 108, "6 traversals per check", 12, MUTED, "start")
    d.rule(32, 152, 960)
    d.text(32, 188, "Chosen · limiter as a library in each caller", 14, GREEN, "start", "600")
    d.node(32, 204, 152, 72, "Service", chip="limiter library")
    d.store(240, 204, 144, 72, "Redis")
    d.edge([(184, 240), (240, 240)], "hop 1", (212, 232), both=True)
    d.text(840, 240, "1 hop", 20, INK, "start", "600")
    d.text(840, 260, "2 traversals per check", 12, MUTED, "start")
    d.save("02-api-rate-limiter/diagrams/hops.svg")


# ==== 03 notification service ================================================

def notification_architecture():
    d = Diagram(1072, 456, "Notification service: final architecture",
                "Teams call the control service, which stores templates in the meta DB. Single notifications go to the "
                "P1 or P2 queue; campaigns go in chunks to the bulk queue, where iterators read the cohort from the users "
                "replica, filter against the tracker in Redis and enqueue on P3. Each priority lane has its own queue and "
                "worker pool; workers take a token from their lane's provider budget and claim or mark the send in Redis "
                "before calling the providers. Failed messages go to a dead-letter queue. Numbered badges mark the design "
                "step that added each part.")
    d.caps(32, 64, "Callers and data")
    d.caps(216, 64, "Control and bulk")
    d.band(472, 40, 392, 272)
    d.caps(488, 64, "Priority lanes")
    d.badge(624, 60, 1)
    d.badge(650, 60, 3)
    d.caps(904, 64, "External")

    d.actor(32, 84, 136, 48, "Teams, services")
    d.store(32, 188, 136, 72, "Meta DB", "templates")
    d.store(32, 312, 136, 72, "Users replica", "contacts, opt-outs")

    d.node(216, 80, 184, 56, "Control service", "render · route · chunk")
    d.node(216, 200, 184, 56, "Bulk queue", "100k-user chunks", kind="queue", glyph=True, badges=(2,))
    d.node(216, 320, 184, 56, "Iterators", "cohort · opt-outs · render", badges=(2,))

    lanes = [("P1", "transactional", "1,000 sends/s"), ("P2", "default", "1,000 sends/s"), ("P3", "marketing", "3,000 sends/s")]
    for i, (p, what, rate) in enumerate(lanes):
        y = 80 + i * 80
        d.node(488, y, 152, 56, f"{p} queue", what, kind="queue", glyph=True)
        d.node(696, y, 152, 56, f"{p} workers", rate)
        d.edge([(640, y + 28), (696, y + 28)])

    d.node(904, 80, 136, 136, "Providers", "email · push · SMS", kind="external")
    d.node(904, 240, 136, 56, "Dead-letter", "after 5 failures", kind="rejected")
    d.store(696, 328, 152, 72, "Redis", "tracker · budgets", badges=(5, 4))

    d.edge([(168, 108), (216, 108)])
    d.edge([(216, 124), (200, 124), (200, 224), (168, 224)])
    d.edge([(400, 108), (488, 108)], "single", (424, 100))
    d.edge([(400, 108), (448, 108), (448, 188), (488, 188)])
    d.edge([(308, 136), (308, 200)], "campaigns", (316, 172), "start")
    d.edge([(308, 256), (308, 320)])
    d.edge([(168, 348), (216, 348)], "scan", (192, 340))
    d.edge([(400, 340), (464, 340), (464, 268), (488, 268)], "chunk", (432, 332))
    d.edge([(400, 364), (696, 364)], "filter", (560, 356))
    d.edge([(848, 108), (904, 108)])
    d.edge([(848, 188), (904, 188)])
    d.edge([(848, 256), (880, 256), (880, 204), (904, 204)])
    d.edge([(848, 276), (904, 276)])
    d.edge([(772, 296), (772, 328)], "token · claim", (764, 318), "end")

    legend = [(1, "queue + stateless workers"), (2, "bulk tier"), (3, "priority lanes"), (4, "tracker"), (5, "provider budgets")]
    for i, (n, s) in enumerate(legend):
        x = 32 + i * 208
        d.badge(x + 11, 432, n)
        d.text(x + 28, 436, s, 12, MUTED, "start")
    d.save("03-notification-service/diagrams/architecture.svg")


def notification_guarantees():
    d = Diagram(960, 328, "Delivery guarantee per priority",
                "Transactional messages: skip if marked, call the provider, then mark. A crash between sending and "
                "marking means the message is redelivered and sent twice: at least once. Campaign messages: claim the "
                "user's bit, then call the provider. A crash between claiming and sending means the bit is set and the "
                "message is never sent: at most once.")
    d.text(32, 36, "Transactional (P1, P2) · send, then mark", 14, INK, "start", "600")
    d.node(32, 56, 184, 56, "Skip if marked", "GET sent:n:{id}")
    d.node(272, 56, 184, 56, "Call provider", "message delivered", kind="external")
    d.node(512, 56, 184, 56, "Mark as sent", "SET sent:n:{id} EX 24h")
    d.pill(752, 64, 176, 40, "At least once", GREEN)
    d.edge([(216, 84), (272, 84)])
    d.edge([(456, 84), (512, 84)])
    d.edge([(696, 84), (752, 84)])
    d.back.append(f'<line x1="484" y1="48" x2="484" y2="124" stroke="{RED}" stroke-width="1.5" stroke-dasharray="3 3"/>')
    d.text(484, 144, "crash here: redelivered, sent twice", 12, RED)

    d.rule(32, 172, 928)
    d.text(32, 208, "Campaigns (P3) · claim, then send", 14, INK, "start", "600")
    d.node(32, 228, 184, 56, "Claim the user", "SETBIT sent:{c} uid 1")
    d.node(272, 228, 184, 56, "Call provider", "only if old bit was 0", kind="external")
    d.pill(752, 236, 176, 40, "At most once", ORANGE)
    d.edge([(216, 256), (272, 256)])
    d.edge([(456, 256), (752, 256)])
    d.back.append(f'<line x1="244" y1="220" x2="244" y2="296" stroke="{RED}" stroke-width="1.5" stroke-dasharray="3 3"/>')
    d.text(244, 316, "crash here: bit set, never sent", 12, RED)
    d.save("03-notification-service/diagrams/guarantees.svg")


if __name__ == "__main__":
    catalog_architecture()
    catalog_customer_read()
    catalog_owner_edit()
    limiter_architecture()
    limiter_hops()
    notification_architecture()
    notification_guarantees()
