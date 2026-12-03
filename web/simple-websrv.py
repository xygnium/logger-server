#!/usr/bin/env python3
"""Proof-of-concept small web server.

  ./simple-websrv.py                            serve on port 8081, ~/logserv.sqlite
  ./simple-websrv.py --port 9000 --db FILE

  /          sample page
  /logserv   today's logserv data, since local midnight, local times; a chart of
             temperature, RH and pressure for the last 7 days (30-minute averages);
             and the logger's clock offset at each sync for the last 7 days
  /events    every event, newest first

The database is opened read-only. Python standard library only. Stop with Ctrl-C.
"""
import argparse
import datetime
import html
import json
import math
import os
import re
import sqlite3
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STYLE = """<style>
:root { --bg: #ffffff; --ink: #191919; --ink2: #666666; --grid: #e7e7e7; --axis: #c2c2c2;
        --border: #cccccc; --th: #eeeeee;
        --s1: #257de0; --s2: #f47230; --s3: #00b894; --s4: #f2a600; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #191919; --ink: #efefef; --ink2: #9c9c9c; --grid: #303030; --axis: #474747;
          --border: #474747; --th: #262626;
          --s1: #338ced; --s2: #e76624; --s3: #00a888; --s4: #d28e05; }
}
body { font-family: sans-serif; margin: 16px; background: var(--bg); color: var(--ink); }
a { color: var(--s1); }
table { border-collapse: collapse; margin-bottom: 24px; font-variant-numeric: tabular-nums; }
th, td { border: 1px solid var(--border); padding: 3px 8px; text-align: right; }
th { background: var(--th); }
td:first-child, th:first-child { text-align: left; }
.tbl, .scroll { overflow-x: auto; }
.chart { position: relative; min-width: 600px; max-width: 900px; }
.chart svg { display: block; width: 100%; height: auto; font-size: 12px; touch-action: pan-y; }
.grid { stroke: var(--grid); stroke-width: 1; }
.axis, .cross { stroke: var(--axis); stroke-width: 1; }
.ax, .lab { fill: var(--ink2); }
.pt { fill: var(--ink); font-weight: 600; font-size: 13px; }
.line { fill: none; stroke-width: 2; stroke-linejoin: round; stroke-linecap: round; }
.dot { stroke: var(--bg); stroke-width: 2; }
.stem { stroke: var(--ink2); stroke-width: 1.5; }
.kpt { fill: var(--ink2); }
.pt { paint-order: stroke; stroke: var(--bg); stroke-width: 4px; stroke-linejoin: round; }
.legend { display: flex; gap: 16px; color: var(--ink2); font-size: 13px; margin: 4px 0; }
.sw { display: inline-block; width: 12px; height: 4px; border-radius: 2px;
      vertical-align: middle; margin-right: 6px; }
.tip { position: absolute; top: 8px; background: var(--bg); border: 1px solid var(--border);
       border-radius: 6px; padding: 6px 8px; font-size: 13px; pointer-events: none;
       white-space: nowrap; box-shadow: 0 2px 6px rgba(0,0,0,.15);
       font-variant-numeric: tabular-nums; }
details { margin: 8px 0; }
details table { margin: 8px 0 16px; }
summary { color: var(--ink2); cursor: pointer; }
</style>"""

BUCKET = 1800    # seconds averaged into one chart point
DAYS = 7
SLOTS = {"bmp388": 1, "sht45": 2, "thermistor": 3}  # fixed colour per sensor; others get 4
PANELS = [       # title, short name, data_type, scale, unit, decimals
    ("Temperature", "temp", "temp_c", 1, "°C", 2),
    ("Relative humidity", "RH", "rh_pct", 1, "%", 1),
    ("Pressure", "pressure", "pressure_pa", 0.01, "hPa", 1),
]
EXCLUDE = {("bmp388", "temp_c")}   # (sensor, data_type) left out of the chart

CHART_JS = """<script>
document.querySelectorAll('.chart[data-d]').forEach(function (w) {
  var d = JSON.parse(w.dataset.d), svg = w.querySelector('svg'), tip = w.querySelector('.tip'),
      cross = svg.querySelector('.cross'), dots = svg.querySelectorAll('.dot'),
      kdot = svg.querySelector('.kdot');
  function X(t) { return d.L + (t - d.t0) / (d.t1 - d.t0) * d.pw; }
  function Y(p, v) { return p.T + (p.hi - v) / (p.hi - p.lo) * p.ph; }
  function show(c, x, y) {
    c.setAttribute('cx', x); c.setAttribute('cy', y); c.style.visibility = 'visible';
  }
  function row(text, c) {
    var el = document.createElement('div');
    if (c) {
      var sw = document.createElement('span');
      sw.className = 'sw'; sw.style.background = 'var(--s' + c + ')'; el.appendChild(sw);
    }
    el.appendChild(document.createTextNode(text)); tip.appendChild(el);
  }
  function hide() {
    tip.hidden = true; cross.style.visibility = 'hidden';
    dots.forEach(function (c) { c.style.visibility = 'hidden'; });
    if (kdot) kdot.style.visibility = 'hidden';
  }
  function nearest(ts, t) {
    var i = 0, best = Infinity;
    ts.forEach(function (tt, k) { var a = Math.abs(tt - t); if (a < best) { best = a; i = k; } });
    return i;
  }
  svg.addEventListener('pointermove', function (e) {
    var r = svg.getBoundingClientRect(), vx = (e.clientX - r.left) * d.W / r.width,
        vy = (e.clientY - r.top) * d.H / r.height,
        t = d.t0 + (vx - d.L) / d.pw * (d.t1 - d.t0), x;
    hide(); tip.textContent = '';
    if (d.k && vy >= d.k.T - 8) {             // clock panel: snap to the nearest sync
      var s = d.k.s[nearest(d.k.s.map(function (q) { return q[0]; }), t)];
      x = X(s[0]); show(kdot, x, Y(d.k, s[1])); row(s[2]);
    } else if (d.t.length) {                  // line panels: nearest 30-minute point
      var i = nearest(d.t, t);
      x = X(d.t[i]);
      row(new Date(d.t[i] * 1000).toLocaleString([], {weekday: 'short', day: 'numeric',
          hour: '2-digit', minute: '2-digit'}) + ' (30 min avg)');
      d.s.forEach(function (s, k) {
        var v = s.v[i], p = d.p[s.p];
        row(s.l + ': ' + (v == null ? '–' : v.toFixed(p.dec) + ' ' + p.u), s.c);
        if (v != null) show(dots[k], x, Y(p, v));
      });
    } else return;
    cross.setAttribute('x1', x); cross.setAttribute('x2', x); cross.style.visibility = 'visible';
    tip.hidden = false;
    var px = x * r.width / d.W;
    tip.style.left = (px + 260 > r.width ? px - tip.offsetWidth - 12 : px + 12) + 'px';
  });
  svg.addEventListener('pointerleave', hide);
  hide();
});
// keep the open/closed state of each table across the automatic reloads
document.querySelectorAll('details[id]').forEach(function (el) {
  try { if (sessionStorage.getItem('open-' + el.id) === '1') el.open = true; } catch (e) {}
  el.addEventListener('toggle', function () {
    try { sessionStorage.setItem('open-' + el.id, el.open ? '1' : '0'); } catch (e) {}
  });
});
</script>"""


def head(title, refresh=None):
    r = f'<meta http-equiv="refresh" content="{refresh}">' if refresh else ""
    return (f'<!doctype html><html><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f"{r}<title>{title}</title>{STYLE}</head><body>")


def table(cols, rows):
    h = "".join(f"<th>{html.escape(str(c))}</th>" for c in cols)
    b = "".join("<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in r) + "</tr>"
                for r in rows)
    return f'<div class="tbl"><table><tr>{h}</tr>{b}</table></div>'


def nice_ticks(lo, hi, n=5):
    """Round tick values spanning lo..hi, about n intervals."""
    if hi - lo < 1e-9:
        lo, hi = lo - 1, hi + 1
    raw = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    first, last = math.floor(lo / step), math.ceil(hi / step)
    return [round(k * step, 6) for k in range(first, last + 1)]


def week_data(db, t0):
    """{data_type: {sensor: {bucket mid time (epoch s): average}}} for ok readings since t0."""
    start = datetime.datetime.fromtimestamp(t0, datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%S.000Z")
    out = {}
    for s, d, b, v in db.execute(
            "SELECT sensor, data_type, "
            "CAST(strftime('%s', substr(timestamp, 1, 19)) AS INTEGER) / ? AS b, AVG(value) "
            "FROM readings WHERE timestamp >= ? AND status = 'ok' "
            "AND data_type IN ('temp_c', 'rh_pct', 'pressure_pa') GROUP BY 1, 2, 3",
            (BUCKET, start)):
        out.setdefault(d, {}).setdefault(s, {})[b * BUCKET + BUCKET // 2] = v
    return out


def collapsible(id_, title, inner):
    return (f'<details id="{id_}"><summary>{html.escape(title)}</summary>{inner}</details>')


def figure(panels, syncs, t0, t1):
    """panels: [(title, unit, dec, [(name, label, slot, {t: value})])] and clock syncs
    [(t, offset ms, tip text)] -> (stacked chart HTML with a hover readout, data table HTML).
    The panels share one time axis; the clock offset is the last panel."""
    panels = [p for p in panels if any(pts for *_, pts in p[3])]
    if not panels and not syncs:
        return f"<p>No data in the last {DAYS} days.</p>", ""
    W, L, R, PH, GAP = 900, 52, 100, 140, 16
    pw = W - L - R

    def X(t):
        return L + (t - t0) / (t1 - t0) * pw

    midnights = []
    day = datetime.datetime.fromtimestamp(t0).replace(hour=0, minute=0, second=0, microsecond=0)
    while (day := day + datetime.timedelta(days=1)).timestamp() < t1:
        midnights.append(day)

    svg, titles, pinfo, y = [], [], [], 0

    def frame(T, ticks, title, fmt):
        """Grid, tick labels, day lines and baseline of one panel; returns its y scale."""
        lo, hi = ticks[0], ticks[-1]

        def Y(v):
            return T + (hi - v) / (hi - lo) * PH

        for v in ticks:
            svg.append(f'<line class="{"axis" if v == 0 and lo < 0 else "grid"}" x1="{L}" '
                       f'x2="{L + pw}" y1="{Y(v):.1f}" y2="{Y(v):.1f}"/><text class="ax" '
                       f'x="{L - 6}" y="{Y(v) + 4:.1f}" text-anchor="end">{fmt(v)}</text>')
        for m in midnights:
            x = X(m.timestamp())
            svg.append(f'<line class="grid" x1="{x:.1f}" x2="{x:.1f}" y1="{T}" y2="{T + PH}"/>')
        svg.append(f'<line class="axis" x1="{L}" x2="{L + pw}" y1="{T + PH}" y2="{T + PH}"/>')
        titles.append(f'<text class="pt" x="{L + 6}" y="{T + 15}">{html.escape(title)}</text>')
        return Y, lo, hi

    for title, unit, dec, series in panels:
        T = y + GAP
        vals = [v for *_, pts in series for v in pts.values()]
        vlo, vhi = min(vals), max(vals)     # headroom at the top for the panel title
        Y, lo, hi = frame(T, nice_ticks(vlo, vhi + 0.2 * (vhi - vlo), 4), f"{title} ({unit})",
                          lambda v: f"{v:g}")
        for _, _, slot, pts in series:
            d, prev = [], None
            for t in sorted(pts):
                cmd = "L" if prev is not None and t - prev <= 1.5 * BUCKET else "M"
                d.append(f"{cmd}{X(t):.1f},{Y(pts[t]):.1f}")
                prev = t
            svg.append(f'<path class="line" stroke="var(--s{slot})" d="{" ".join(d)}"/>')
        # direct labels at the line ends, pushed apart so they don't overlap
        prev = -1e9
        for ly, name, slot in sorted((Y(pts[max(pts)]), n, s) for n, _, s, pts in series if pts):
            ly = max(ly, prev + 14)
            prev = ly
            svg.append(f'<line class="line" stroke="var(--s{slot})" x1="{L + pw + 6}" '
                       f'x2="{L + pw + 16}" y1="{ly:.1f}" y2="{ly:.1f}"/>'
                       f'<text class="lab" x="{L + pw + 20}" y="{ly + 4:.1f}">'
                       f'{html.escape(name)}</text>')
        pinfo.append({"T": T, "ph": PH, "lo": lo, "hi": hi, "u": unit, "dec": dec})
        y = T + PH

    k = None
    if syncs:
        T = y + GAP
        span = max(abs(o) for _, o, _ in syncs)
        Y, lo, hi = frame(T, nice_ticks(-span, span, 4), "Clock offset at sync (ms)",
                          lambda v: f"{v:+g}")
        svg.append(f'<text class="lab" x="{L + pw + 6}" y="{T + 12}">▲ logger slow</text>'
                   f'<text class="lab" x="{L + pw + 6}" y="{T + PH - 4}">▼ logger fast</text>')
        for t, off, _ in syncs:
            x = X(t)
            svg.append(f'<line class="stem" x1="{x:.1f}" x2="{x:.1f}" y1="{Y(0):.1f}" '
                       f'y2="{Y(off):.1f}"/><circle class="kpt" r="4" cx="{x:.1f}" '
                       f'cy="{Y(off):.1f}"/>')
        k = {"T": T, "ph": PH, "lo": lo, "hi": hi, "s": [[t, o, tip] for t, o, tip in syncs]}
        y = T + PH

    for m in midnights:
        x = X(m.timestamp())
        if x + 44 < W:
            svg.append(f'<text class="ax" x="{x + 4:.1f}" y="{y + 18}">{m:%a %d}</text>')
    H = y + 26
    svg += titles      # drawn last, so they sit on top of the lines
    svg.append(f'<line class="cross" x1="0" x2="0" y1="{GAP}" y2="{y}"/>')
    flat = [(i, s) for i, p in enumerate(panels) for s in p[3]]
    svg += [f'<circle class="dot" r="4" fill="var(--s{s[2]})"/>' for _, s in flat]
    if syncs:
        svg.append('<circle class="dot kdot" r="6" fill="var(--ink2)"/>')
    svg = (f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="'
           f'{html.escape(", ".join([p[0] for p in panels] + (["clock offset"] if syncs else [])))}'
           f', last {DAYS} days">' + "".join(svg) + "</svg>")

    times = sorted({t for _, s in flat for t in s[3]})
    data = {"W": W, "H": H, "L": L, "pw": pw, "t0": t0, "t1": t1, "t": times, "p": pinfo,
            "k": k,
            "s": [{"l": lab, "c": slot, "p": i,
                   "v": [None if t not in pts else round(pts[t], 4) for t in times]}
                  for i, (_, lab, slot, pts) in flat]}
    sensors = sorted({(s[2], s[0]) for _, s in flat})
    legend = '<div class="legend">' + "".join(
        f'<span><span class="sw" style="background:var(--s{slot})"></span>'
        f'{html.escape(n)}</span>' for slot, n in sensors) + "</div>"
    rows = [[datetime.datetime.fromtimestamp(t).strftime("%a %d %H:%M")] +
            ["" if t not in s[3] else f"{s[3][t]:.{panels[i][2]}f}" for i, s in flat]
            for t in reversed(times)]
    chart = (legend + f'<div class="scroll"><div class="chart" '
             f'data-d="{html.escape(json.dumps(data, separators=(",", ":")))}">'
             + svg + '<div class="tip" hidden></div></div></div>')
    return chart, table(["time"] + [f"{s[1]} ({panels[i][1]})" for i, s in flat], rows)


def week_panels(week):
    panels = []
    for title, short, dtype, scale, unit, dec in PANELS:
        sensors = sorted((s for s in week.get(dtype, {}) if (s, dtype) not in EXCLUDE),
                         key=lambda s: (SLOTS.get(s, 4), s))
        panels.append((title, unit, dec,
                       [(s, f"{s} {short}", SLOTS.get(s, 4),
                         {t: v * scale for t, v in week[dtype][s].items()}) for s in sensors]))
    return panels


def sample_page():
    now = datetime.datetime.now().astimezone()
    return (head("websrv sample") +
            f"<h2>websrv sample page</h2>"
            f"<p>Served at {now:%Y-%m-%d %H:%M:%S %Z}. Reload to see the time change. "
            f'Today\'s logserv data: <a href="/logserv">/logserv</a>.</p>' +
            table(["item", "value"], [("alpha", "1.00"), ("beta", "2.50"), ("gamma", "3.75")]) +
            "</body></html>")


def local_time(ts):
    """'2026-11-06T07:10:00.137Z' (UTC) -> local 'HH:MM:SS'."""
    t = datetime.datetime.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S")
    return t.replace(tzinfo=datetime.timezone.utc).astimezone().strftime("%H:%M:%S")


def utc(ts):
    """'2026-11-06T07:10:00.137Z' -> seconds since the epoch."""
    t = datetime.datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S.%fZ")
    return t.replace(tzinfo=datetime.timezone.utc).timestamp()


def temp_diffs(sht, therm, window=5.0):
    """Pair each sht45 reading with the nearest thermistor reading within
    window seconds; return [(sht45 timestamp, sht45 - thermistor)], oldest first.
    Both lists are [(seconds, timestamp, value)] sorted by time."""
    out, j = [], 0
    for t, ts, v in sht:
        while j + 1 < len(therm) and abs(therm[j + 1][0] - t) <= abs(therm[j][0] - t):
            j += 1
        if therm and abs(therm[j][0] - t) <= window:
            out.append((ts, v - therm[j][2]))
    return out


def num(v):
    return "" if v is None else f"{v:.2f}"


def logserv_page(db_path):
    now = datetime.datetime.now().astimezone()
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    start = midnight.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        summary = db.execute("""
            SELECT sensor, data_type,
                   (SELECT value FROM readings r2 WHERE r2.sensor = r.sensor
                      AND r2.data_type = r.data_type AND r2.status = 'ok'
                      AND r2.timestamp >= ? ORDER BY timestamp DESC LIMIT 1),
                   MIN(CASE WHEN status = 'ok' THEN value END),
                   MAX(CASE WHEN status = 'ok' THEN value END),
                   COUNT(*), SUM(status != 'ok'), MAX(timestamp)
            FROM readings r WHERE timestamp >= ?
            GROUP BY sensor, data_type ORDER BY sensor, data_type""",
                             (start, start)).fetchall()
        hourly = {}
        temps = {"sht45": [], "thermistor": []}
        for ts, s, d, v in db.execute(
                "SELECT timestamp, sensor, data_type, value FROM readings "
                "WHERE timestamp >= ? AND status = 'ok' ORDER BY timestamp", (start,)):
            hourly.setdefault(local_time(ts)[:2], {}).setdefault((s, d), []).append(v)
            if d == "temp_c" and s in temps:
                temps[s].append((utc(ts), ts, v))
        t1 = time.time()
        t0 = t1 - DAYS * 86400
        week = week_data(db, t0)
        syncs = clock_syncs(db.execute(
            "SELECT timestamp, source, event, detail FROM events "
            "WHERE source = 'clock' OR (source = 'logger' AND event = 'boot') "
            "ORDER BY timestamp").fetchall())
    finally:
        db.close()

    keys = [(s, d) for s, d, *_ in summary]
    summary_rows = [(s, d, num(last), num(lo), num(hi), n, bad, local_time(ts))
                    for s, d, last, lo, hi, n, bad, ts in summary]

    diffs = temp_diffs(temps["sht45"], temps["thermistor"])
    if diffs:
        key = ("sht45 − thermistor", "temp_c")
        keys.append(key)
        vals = [v for _, v in diffs]
        summary_rows.append((*key, num(vals[-1]), num(min(vals)), num(max(vals)),
                             len(vals), "", local_time(diffs[-1][0])))
        for ts, v in diffs:
            hourly.setdefault(local_time(ts)[:2], {}).setdefault(key, []).append(v)
    hourly_rows = [[h] + [num(sum(hourly[h][k]) / len(hourly[h][k])) if k in hourly[h] else ""
                          for k in keys]
                   for h in sorted(hourly, reverse=True)]

    syncs = [s for s in syncs if t0 <= s[0] <= t1]
    chart, data_table = figure(week_panels(week), syncs, t0, t1)
    sync_rows = [(datetime.datetime.fromtimestamp(t).strftime("%a %d %H:%M:%S"), f"{o:+g}",
                  sense(o)) for t, o, _ in reversed(syncs)]

    return (head("logserv today", refresh=120) +
            f"<h2>logserv {now:%Y-%m-%d}</h2>"
            f"<p>Last {DAYS} days, 30-minute averages; times are local. As of "
            f'{now:%H:%M:%S}, reloads every 2 min. Event log: <a href="/events">/events</a>.</p>'
            + chart +
            collapsible("t-readings", "Readings today (since local midnight)",
                        table(["sensor", "quantity", "latest", "min", "max", "count", "not ok",
                               "last at"], summary_rows)) +
            collapsible("t-hourly", "Hourly averages today",
                        table(["hour"] + [f"{s} {d}" for s, d in keys], hourly_rows)) +
            collapsible("t-week", f"Chart data, last {DAYS} days (30-minute averages)",
                        data_table) +
            collapsible("t-clock", f"Clock syncs, last {DAYS} days",
                        table(["time", "offset (ms)", ""], sync_rows)) +
            CHART_JS + "</body></html>")


def sense(off):
    """Offset sign in a `clock synced` event: positive = logger slow, negative = fast."""
    return "in step" if off == 0 else "logger slow" if off > 0 else "logger fast"


def clock_syncs(events):
    """events: [(timestamp, source, event, detail)] oldest first ->
    [(epoch s, offset ms, description)] for each `clock synced` event."""
    syncs, prev = [], None
    for ts, src, ev, det in events:
        if not ts:
            continue
        m = re.fullmatch(r"([+-]?\d+(?:\.\d+)?) ms", det or "")
        if (src, ev) == ("clock", "synced") and m:
            t, off = utc(ts), float(m.group(1))
            desc = (f"clock sync {datetime.datetime.fromtimestamp(t):%a %d %H:%M:%S}: "
                    f"{off:+g} ms, {sense(off)}")
            if prev is not None:
                gap = (t - prev) / 3600
                desc += (f", {gap:.1f} h" if gap >= 1 else f", {gap * 60:.0f} min") + \
                    " after the previous sync or boot"
            syncs.append((t, off, desc))
        if (src, ev) in (("clock", "synced"), ("clock", "set"), ("logger", "boot")):
            prev = utc(ts)
    return syncs


def events_page(db_path):
    """Every event the loggers have sent, newest first."""
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        events = db.execute("SELECT timestamp, source, event, detail FROM events "
                            "ORDER BY timestamp DESC, id DESC").fetchall()
    finally:
        db.close()
    rows = [(datetime.datetime.fromtimestamp(utc(ts)).strftime("%a %Y-%m-%d %H:%M:%S")
             if ts else "(clock not set)", src, ev, det) for ts, src, ev, det in events]
    return (head("logserv events", refresh=120) +
            "<h2>logserv events</h2>"
            f'<p><a href="/logserv">Back to the data</a>. All {len(rows)} events, newest '
            "first; times are local.</p>" +
            table(["time", "source", "event", "detail"], rows) + "</body></html>")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", type=int, default=8081)
    ap.add_argument("--db", default=os.path.expanduser("~/logserv.sqlite"))
    args = ap.parse_args()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/clock":        # old page; its chart is now on /logserv
                self.send_response(302)
                self.send_header("Location", "/logserv")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if self.path in ("/", "/index.html"):
                body = sample_page()
            elif self.path in ("/logserv", "/events"):
                try:
                    body = (logserv_page if self.path == "/logserv" else events_page)(args.db)
                except sqlite3.Error as e:
                    self.send_error(500, f"database {args.db}: {e}")
                    return
            else:
                self.send_error(404)
                return
            body = body.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    print(f"serving http://0.0.0.0:{args.port}/, /logserv and /events from {args.db}")
    try:
        ThreadingHTTPServer(("", args.port), Handler).serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
