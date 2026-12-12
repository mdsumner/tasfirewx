#!/usr/bin/env python3
"""Harvest Tasmanian fire weather products into small JSON files.

Sources (all public pages or services):
  - TFS republication of BoM fire weather forecasts (IDT13130-IDT13133)
  - TFS republication of BoM fire danger ratings (IDT13151)
  - TasALERT warnings replicated on the LIST ArcGIS server (layers 72, 81)
  - BoM fire danger ratings by sub-area, days 0-7, replicated on the LIST
    (layers 73-80, product IDT13152), plus the sub-area polygons for the map

Standard library only. Every product is written to its own file. If a fetch
or parse fails, the previous file (if any) is left in place and the failure
is recorded in status.json, so the page can say how old each piece is.
"""
import argparse
import datetime
import json
import math
import os
import re
import sys
import urllib.request
from html.parser import HTMLParser

TFS = "https://www.fire.tas.gov.au/fire-danger-rating"
LIST = ("https://services.thelist.tas.gov.au/arcgis/rest/services/Public/"
        "EmergencyManagementPublic/MapServer")

PAGES = {
    "fwf_day0": TFS + "/fire-weather-forecast/day-0/",
    "fwf_day1": TFS + "/fire-weather-forecast/day-1/",
    "fwf_day2": TFS + "/fire-weather-forecast/day-2/",
    "fwf_day3": TFS + "/fire-weather-forecast/day-3/",
    "ratings": TFS + "/summary/",
}
ALERT_LAYERS = {
    "72": LIST + "/72/query?where=1%3D1&outFields=*&returnGeometry=true&outSR=4326&f=geojson",
    "81": LIST + "/81/query?where=1%3D1&outFields=*&returnGeometry=true&outSR=4326&f=geojson",
}
FDR_LAYERS = list(range(73, 81))  # BOM Fire Danger Rating Day 0..7
FDR_ATTR = LIST + "/%d/query?where=1%%3D1&outFields=*&returnGeometry=false&f=json"
# Geometry is asked for in the layer's own CRS (web mercator) so the
# simplification tolerance is unambiguously in metres; converted below.
SUBAREA_GEOM = (LIST + "/73/query?where=1%3D1&outFields=BOM_AAC,BOM_NAME&returnGeometry=true"
                "&maxAllowableOffset=300&geometryPrecision=0&f=json")

BLOCK_TAGS = {"p", "div", "li", "section", "article", "header", "footer",
              "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "pre"}
SKIP_TAGS = {"script", "style", "noscript", "svg"}
MARK_RE = re.compile(r"red|alert|exceed|warn|danger|#f00|#ff0000", re.I)
BOILERPLATE_RE = re.compile(
    r"^(note|summary|fire weather district|district fbi|forecasts are issued|"
    r"when the table|red cells|idt\d|australian government|tasmania$|"
    r"fire weather forecast|for |issued|detailed|weather information)", re.I)


def utcnow():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def clean(text):
    return re.sub(r"\s+", " ", text).strip()


class PageParser(HTMLParser):
    """Collect tables (with colspan/rowspan expanded) and text blocks in order."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []
        self.tables = []
        self._skip = 0
        self._text = []
        self._table = None
        self._depth = 0
        self._row = None
        self._cell = None
        self._in_thead = False

    # -- helpers
    def _flush_text(self):
        t = clean("".join(self._text))
        self._text = []
        if t:
            self.blocks.append({"k": "text", "t": t})

    def _close_cell(self):
        if self._cell is not None and self._row is not None:
            self._cell["t"] = clean("".join(self._cell["t"]))
            self._row["cells"].append(self._cell)
        self._cell = None

    def _close_row(self):
        self._close_cell()
        if self._row is not None and self._table is not None:
            if self._row["cells"]:
                self._table["rows"].append(self._row)
        self._row = None

    # -- parser events
    def handle_starttag(self, tag, attrs):
        if tag in SKIP_TAGS:
            self._skip += 1
            return
        a = dict(attrs)
        if tag == "table":
            if self._table is None:
                self._flush_text()
                self._table = {"rows": []}
                self._depth = 1
            else:
                self._depth += 1
            return
        if self._table is not None:
            if self._depth > 1:
                return
            if tag == "thead":
                self._in_thead = True
            elif tag == "tr":
                self._close_row()
                self._row = {"cells": [], "head": self._in_thead,
                             "cls": a.get("class") or ""}
            elif tag in ("td", "th"):
                self._close_cell()
                if self._row is None:
                    self._row = {"cells": [], "head": self._in_thead, "cls": ""}
                probe = " ".join(str(a.get(k) or "") for k in ("class", "style", "bgcolor"))
                self._cell = {"t": [], "th": tag == "th",
                              "cs": _span(a.get("colspan")),
                              "rs": _span(a.get("rowspan")),
                              "mark": bool(MARK_RE.search(probe))}
            elif tag == "br" and self._cell is not None:
                self._cell["t"].append(" ")
            return
        if tag in BLOCK_TAGS:
            self._flush_text()
        elif tag == "br":
            self._text.append(" ")

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
            return
        if self._table is not None:
            if tag == "table":
                self._depth -= 1
                if self._depth == 0:
                    self._close_row()
                    self.tables.append(finish_table(self._table["rows"]))
                    self.blocks.append({"k": "table", "i": len(self.tables) - 1})
                    self._table = None
                    self._in_thead = False
                return
            if self._depth > 1:
                return
            if tag == "thead":
                self._close_row()
                self._in_thead = False
            elif tag == "tr":
                self._close_row()
            elif tag in ("td", "th"):
                self._close_cell()
            return
        if tag in BLOCK_TAGS:
            self._flush_text()

    def handle_data(self, data):
        if self._skip:
            return
        if self._cell is not None:
            self._cell["t"].append(data)
        elif self._table is None:
            self._text.append(data)

    def close(self):
        super().close()
        self._flush_text()


def _span(v):
    try:
        return max(1, min(50, int(v)))
    except (TypeError, ValueError):
        return 1


def finish_table(rows):
    """Expand spans into a rectangular grid, split header rows from body rows."""
    grid = []
    pending = {}
    for r in rows:
        out = []
        col = 0

        def fill():
            nonlocal col
            while col in pending:
                rem, cell = pending[col]
                out.append(cell)
                if rem <= 1:
                    del pending[col]
                else:
                    pending[col] = [rem - 1, cell]
                col += 1

        for c in r["cells"]:
            for _ in range(c["cs"]):
                fill()
                out.append(c)
                if c["rs"] > 1:
                    pending[col] = [c["rs"] - 1, c]
                col += 1
        fill()
        grid.append((r, out))

    nhead = 0
    if any(r["head"] for r, _ in grid):
        while nhead < len(grid) and grid[nhead][0]["head"]:
            nhead += 1
    else:
        while nhead < len(grid) and all(c["th"] for c in grid[nhead][1]):
            nhead += 1
        if nhead == len(grid):  # a table made only of th rows: keep one header row
            nhead = min(1, len(grid))
    width = max([len(cells) for _, cells in grid] or [0])

    headers = []
    for j in range(width):
        parts = []
        for _, cells in grid[:nhead]:
            t = cells[j]["t"] if j < len(cells) else ""
            if t and (not parts or parts[-1] != t):
                parts.append(t)
        headers.append(" ".join(parts))

    body, rowcls, marks = [], [], []
    for r, cells in grid[nhead:]:
        texts = [c["t"] for c in cells] + [""] * (width - len(cells))
        body.append(texts)
        rowcls.append(r["cls"])
        marks.append([j for j, c in enumerate(cells) if c["mark"]])
    return {"headers": headers, "rows": body, "rowcls": rowcls, "marks": marks}


def merge_split_tables(tables):
    """The TFS pages split one logical table into many: a header-only table
    followed by header-less tables of the same width. Stitch them together."""
    out = []
    for t in tables:
        blank = not any(h.strip() for h in t["headers"])
        if (out and blank and any(h.strip() for h in out[-1]["headers"])
                and len(t["headers"]) == len(out[-1]["headers"])):
            for k in ("rows", "rowcls", "marks"):
                out[-1][k] = out[-1][k] + t[k]
        else:
            out.append(t)
    return out


def merc_to_lonlat(x, y):
    r = 6378137.0
    return [round(math.degrees(x / r), 4),
            round(math.degrees(2 * math.atan(math.exp(y / r)) - math.pi / 2), 4)]


def ring_area(ring):
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:])) / 2.0


def point_in_ring(pt, ring):
    x, y = pt[0], pt[1]
    inside = False
    for a, b in zip(ring, ring[1:]):
        if (a[1] > y) != (b[1] > y) and x < (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]) + a[0]:
            inside = not inside
    return inside


def esri_to_multipolygon(rings, convert):
    """Esri rings (outer rings clockwise, holes anticlockwise) to GeoJSON
    MultiPolygon coordinates (outer anticlockwise, holes clockwise)."""
    rings = [r for r in rings if len(r) >= 4]
    outers = [r for r in rings if ring_area(r) < 0]
    holes = [r for r in rings if ring_area(r) >= 0]
    if not outers:
        outers, holes = rings, []
    polys = [[r] for r in outers]
    for h in holes:
        for poly in polys:
            if point_in_ring(h[0], poly[0]):
                poly.append(h)
                break
        else:
            polys.append([h])
    return [[[convert(pt) for pt in reversed(r)] for r in poly] for poly in polys]


def harvest_subareas(ua):
    raw = json.loads(fetch(SUBAREA_GEOM, ua, timeout=90))
    if "features" not in raw:
        raise ValueError("no features key (%s)" % str(raw)[:120])
    sr = raw.get("spatialReference") or {}
    wkid = sr.get("latestWkid") or sr.get("wkid")
    if wkid in (3857, 102100):
        convert = lambda pt: merc_to_lonlat(pt[0], pt[1])
    elif wkid in (4326, 4283, 7844):
        convert = lambda pt: [round(pt[0], 4), round(pt[1], 4)]
    else:
        raise ValueError("unexpected spatial reference %r" % (sr,))
    feats = []
    for f in raw["features"]:
        a = f.get("attributes") or {}
        rings = (f.get("geometry") or {}).get("rings") or []
        feats.append({"type": "Feature",
                      "properties": {"aac": a.get("BOM_AAC"), "name": a.get("BOM_NAME")},
                      "geometry": {"type": "MultiPolygon",
                                   "coordinates": esri_to_multipolygon(rings, convert)}})
    if not feats:
        raise ValueError("no sub-area polygons returned")
    return {"type": "FeatureCollection", "features": feats}


def harvest_fdr(ua):
    days, errors = [], []
    for lid in FDR_LAYERS:
        try:
            raw = json.loads(fetch(FDR_ATTR % lid, ua))
            feats = raw.get("features")
            if not feats:
                raise ValueError("no features")
            first = feats[0]["attributes"]
            areas = {}
            for f in feats:
                a = f["attributes"]
                areas[a.get("BOM_AAC") or a.get("BOM_NAME")] = {
                    "name": a.get("BOM_NAME"),
                    "fbi": a.get("BOM_FIRE_BEHAVIOUR_INDEX"),
                    "rating": a.get("BOM_FIRE_DANGER")}
            days.append({"layer": lid, "day": first.get("BOM_DAY"),
                         "start": first.get("BOM_START_TIME_LOCAL"),
                         "issue": first.get("BOM_ISSUE_TIME_LOCAL"),
                         "product": first.get("BOM_PRODUCT"), "areas": areas})
        except Exception as exc:
            errors.append("layer %d: %s: %s" % (lid, type(exc).__name__, exc))
    if not days:
        raise ValueError("; ".join(errors) or "no days")
    return {"days": days, "errors": errors}


def parse_page(html):
    p = PageParser()
    p.feed(html)
    p.close()
    p.tables = merge_split_tables(p.tables)
    texts = [b["t"] for b in p.blocks if b["k"] == "text"]
    full = "\n".join(texts)
    out = {"product": None, "issued": None, "valid_for": None,
           "synopsis": [], "tables": p.tables}
    m = re.search(r"\bID[A-Z]\d{5}\b", full)
    if m:
        out["product"] = m.group(0)
    m = re.search(r"Issued at ([^.\n]{5,80})\.", full)
    if m:
        out["issued"] = clean(m.group(1))
    m = re.search(r"\bfor ((?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day \d{1,2} [A-Z][a-z]+ \d{4})", full)
    if m:
        out["valid_for"] = m.group(1)
    # Statewide synopsis: free text between the first "Issued at" and the
    # "Detailed Forecast" heading that is not boilerplate.
    started = False
    for t in texts:
        if not started:
            started = "Issued at" in t
            continue
        if re.match(r"detailed forecast", t, re.I):
            break
        if len(t) >= 25 and not BOILERPLATE_RE.match(t) and t not in out["synopsis"]:
            out["synopsis"].append(t)
    return out


def has_header(doc, pattern):
    rx = re.compile(pattern, re.I)
    return any(any(rx.search(h) for h in t["headers"]) for t in doc["tables"])


def fetch(url, ua, timeout=40):
    req = urllib.request.Request(url, headers={
        "User-Agent": ua,
        "Accept": "text/html,application/json;q=0.9,*/*;q=0.5",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="ascii") as fh:
        json.dump(obj, fh, ensure_ascii=True, separators=(",", ":"))
    os.replace(tmp, path)


def previous_ok(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default="site/data", help="output directory")
    args = ap.parse_args(argv)
    os.makedirs(args.out, exist_ok=True)

    repo = os.environ.get("GITHUB_REPOSITORY", "local/tasfirewx")
    ua = "tasfirewx-harvester/0.1 (+https://github.com/%s)" % repo
    status = {"run_utc": utcnow(), "items": {}}

    for name, url in PAGES.items():
        path = os.path.join(args.out, name + ".json")
        item = {"source_url": url, "ok": False, "error": None, "fetched_utc": None}
        try:
            doc = parse_page(fetch(url, ua))
            want = r"district" if name == "ratings" else r"chaines|min rh"
            if not has_header(doc, want):
                raise ValueError("expected table not found (page layout changed?)")
            doc.update({"source_url": url, "fetched_utc": utcnow()})
            write_json(path, doc)
            item.update(ok=True, fetched_utc=doc["fetched_utc"])
        except Exception as exc:  # keep going; one bad source must not sink the rest
            item["error"] = "%s: %s" % (type(exc).__name__, exc)
            prev = previous_ok(path)
            item["fetched_utc"] = prev.get("fetched_utc") if prev else None
            print("WARN %s: %s" % (name, item["error"]), file=sys.stderr)
        status["items"][name] = item

    # TasALERT warnings replicated on the LIST
    path = os.path.join(args.out, "alerts.json")
    item = {"source_url": LIST, "ok": False, "error": None, "fetched_utc": None}
    try:
        layers = {}
        for lid, url in ALERT_LAYERS.items():
            raw = json.loads(fetch(url, ua))
            if "features" not in raw:
                raise ValueError("layer %s: no features key (%s)" % (lid, str(raw)[:120]))
            feats = []
            for f in raw["features"]:
                rec = dict(f.get("properties") or f.get("attributes") or {})
                rec["_geom"] = f.get("geometry")
                feats.append(rec)
            layers[lid] = feats
        doc = {"source_url": LIST, "fetched_utc": utcnow(), "layers": layers}
        write_json(path, doc)
        item.update(ok=True, fetched_utc=doc["fetched_utc"])
    except Exception as exc:
        item["error"] = "%s: %s" % (type(exc).__name__, exc)
        prev = previous_ok(path)
        item["fetched_utc"] = prev.get("fetched_utc") if prev else None
        print("WARN alerts: %s" % item["error"], file=sys.stderr)
    status["items"]["alerts"] = item

    # Ratings by sub-area (days 0-7) and the sub-area polygons, for the map
    for name, func in (("fdr", harvest_fdr), ("subareas", harvest_subareas)):
        path = os.path.join(args.out, name + ".json")
        item = {"source_url": LIST + "/73", "ok": False, "error": None, "fetched_utc": None}
        try:
            doc = func(ua)
            doc.update({"source_url": LIST + "/73", "fetched_utc": utcnow()})
            write_json(path, doc)
            item.update(ok=True, fetched_utc=doc["fetched_utc"])
            if doc.get("errors"):
                item["error"] = "partial: " + "; ".join(doc["errors"])
        except Exception as exc:
            item["error"] = "%s: %s" % (type(exc).__name__, exc)
            prev = previous_ok(path)
            item["fetched_utc"] = prev.get("fetched_utc") if prev else None
            print("WARN %s: %s" % (name, item["error"]), file=sys.stderr)
        status["items"][name] = item

    write_json(os.path.join(args.out, "status.json"), status)
    bad = [k for k, v in status["items"].items() if not v["ok"]]
    print("harvest done: %d ok, %d failed %s" % (len(status["items"]) - len(bad), len(bad), bad))
    return 0


if __name__ == "__main__":
    sys.exit(main())
