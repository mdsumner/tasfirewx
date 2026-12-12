"""Run: python tests/test_parse.py  (no network needed)"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
import harvest  # noqa: E402

with open(os.path.join(HERE, "fixture_fwf.html"), encoding="utf-8") as fh:
    doc = harvest.parse_page(fh.read())

assert doc["product"] == "IDT13130", doc["product"]
assert doc["issued"] == "4:00 pm EDT on Saturday 12 December 2026", doc["issued"]
assert doc["valid_for"] == "Sunday 13 December 2026", doc["valid_for"]
assert len(doc["synopsis"]) == 1 and doc["synopsis"][0].startswith("Fine apart"), doc["synopsis"]
assert len(doc["tables"]) == 3
summ, fuel, wx = doc["tables"]
assert summ["headers"][4] == "cHaines"
assert summ["rows"][3][0] == "Flinders" and len(summ["rows"]) == 12, summ["rows"]
assert summ["rows"][11][:3] == ["Hobart City", "", "Moderate"] and summ["marks"][10] == [5]
assert fuel["headers"][4] == "FBI >= 24 Cover (%)", fuel["headers"]
assert fuel["rows"][1][0] == "South East" and fuel["rows"][1][1] == "Grassland"
assert wx["headers"][3] == "Wind (km/h) Dir" and wx["headers"][7] == "1500 m Wind (km/h) Speed"
assert wx["rows"][3][0] == "South East" and wx["marks"][3] == [2]
assert all(len(r) == len(wx["headers"]) for r in wx["rows"])
print("ok")

# esri rings -> GeoJSON: clockwise outer with an anticlockwise hole, plus a second outer
outer = [[0, 0], [0, 10], [10, 10], [10, 0], [0, 0]]
hole = [[2, 2], [4, 2], [4, 4], [2, 4], [2, 2]]
other = [[20, 0], [20, 5], [25, 5], [25, 0], [20, 0]]
mp = harvest.esri_to_multipolygon([outer, hole, other], lambda p: p)
assert len(mp) == 2 and len(mp[0]) == 2 and len(mp[1]) == 1, mp
assert harvest.ring_area(mp[0][0]) > 0 and harvest.ring_area(mp[0][1]) < 0
lon, lat = harvest.merc_to_lonlat(16400000.0, -5300000.0)
assert abs(lon - 147.3236) < 0.001 and abs(lat - (-42.9244)) < 0.01, (lon, lat)
print("geometry ok")
