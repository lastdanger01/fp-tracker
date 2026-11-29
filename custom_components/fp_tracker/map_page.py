"""Live map page for the courier of an active order.

The order history is rendered into a statistics page (see `stats.py`),
but that page says nothing about where the courier is right now. This
module renders the live position of every running order on a map, so
the delivery can be followed from a phone without opening the
foodpanda app.

The page is served by Home Assistant itself (`/fp_tracker/map`) and is
built on demand from the data the coordinator already has, so it never
goes stale and nothing has to be written to disk.

The map is drawn with Leaflet and the OpenStreetMap tiles. The tiles
are downloaded from the internet, so the map needs a connection; the
rest of the integration works without one.
"""

from __future__ import annotations

import html
import json
import logging
import os
from typing import Any

from aiohttp import web

from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

MAP_URL = "/fp_tracker/map"
STATIC_URL = "/fp_tracker/static"

# The panel in the Home Assistant sidebar. The icon is a foodpanda
# style delivery marker.
PANEL_TITLE = "foodpanda 地圖"
PANEL_ICON = "mdi:map-marker-radius"

# The Leaflet build is bundled with the integration, so the page opens
# even when the server has no access to the internet. Only the map
# tiles come from the network.
LEAFLET_CSS = "/fp_tracker/static/leaflet.css"
LEAFLET_JS = "/fp_tracker/static/leaflet.js"
TILE_URL = "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
TILE_ATTRIBUTION = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> 貢獻者'


def _marker(kind: str, lat: float | None, lon: float | None) -> dict | None:
    """Return one marker, or None when the position is not known."""
    if lat is None or lon is None:
        return None
    try:
        return {"kind": kind, "lat": float(lat), "lon": float(lon)}
    except (TypeError, ValueError):
        return None


def build_markers(coordinator_data: dict | None) -> list[dict]:
    """Return the markers of every order slot that has a position."""
    markers: list[dict] = []
    orders = (coordinator_data or {}).get("orders") or []

    for slot, order in enumerate(orders, start=1):
        if not isinstance(order, dict):
            continue

        courier = order.get("courier") or {}
        courier_marker = _marker(
            "courier",
            courier.get("latitude") or order.get("latitude"),
            courier.get("longitude") or order.get("longitude"),
        )
        vendor_marker = _marker(
            "vendor",
            order.get("vendor_latitude"),
            order.get("vendor_longitude"),
        )
        delivery_marker = _marker(
            "delivery",
            order.get("delivery_latitude"),
            order.get("delivery_longitude"),
        )

        if not any((courier_marker, vendor_marker, delivery_marker)):
            continue

        markers.append(
            {
                "slot": slot,
                "order_code": order.get("order_code"),
                "restaurant": order.get("restaurant"),
                "state": order.get("label"),
                "distance_m": order.get("distance_m"),
                "eta_minutes": order.get("eta_minutes"),
                "eta_estimate": order.get("eta_estimate"),
                "courier_name": courier.get("name"),
                "courier_vehicle": courier.get("vehicle"),
                "courier": courier_marker,
                "vendor": vendor_marker,
                "delivery": delivery_marker,
            }
        )

    return markers


def _popup(order: dict) -> str:
    """Return the HTML of the marker popup."""
    rows = []

    def row(label: str, value: Any) -> None:
        if value in (None, ""):
            return
        rows.append(
            f"<div class='row'><span class='k'>{html.escape(label)}</span>"
            f"<span class='v'>{html.escape(str(value))}</span></div>"
        )

    row("狀態", order.get("state"))
    row("餐廳", order.get("restaurant"))
    row("訂單", order.get("order_code"))
    row("送餐者", order.get("courier_name"))
    row("交通工具", order.get("courier_vehicle"))

    if order.get("eta_minutes") is not None:
        row("預計送達", f"{order['eta_minutes']} 分鐘")
    elif order.get("eta_estimate") is not None:
        row("預估剩餘", f"約 {order['eta_estimate']} 分鐘")

    if order.get("distance_m") is not None:
        row("距離送達地點", f"{float(order['distance_m']):.0f} 公尺")

    return "".join(rows) or "<div class='row'>位置更新中</div>"


TEMPLATE = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>foodpanda 送餐地圖</title>
<link rel="stylesheet" href="__LEAFLET_CSS__">
<style>
:root { --accent: #ff7043; --text: #1f2328; --muted: #6b7280; }
* { box-sizing: border-box; }
body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI",
  "Noto Sans TC", "PingFang TC", "Microsoft JhengHei", sans-serif;
  color: var(--text); }
#map { height: 100vh; width: 100%; }
.topbar { position: absolute; top: 0; left: 0; right: 0; z-index: 1000;
  padding: 10px 14px; display: flex; gap: 10px; align-items: center;
  flex-wrap: wrap; pointer-events: none; }
.card { background: rgba(255,255,255,0.96); border-radius: 12px;
  padding: 8px 12px; font-size: 13px; box-shadow: 0 2px 10px rgba(0,0,0,.12);
  pointer-events: auto; }
.legend { display: flex; gap: 12px; flex-wrap: wrap; }
.legend span { display: flex; align-items: center; gap: 5px; }
.dot { width: 11px; height: 11px; border-radius: 50%; }
.dot.courier { background: #1e88e5; }
.dot.vendor { background: #f6a623; }
.dot.delivery { background: #4caf50; }
.empty { padding: 18px; font-size: 14px; color: var(--muted); }
.row { display: flex; justify-content: space-between; gap: 14px;
  font-size: 13px; margin-bottom: 3px; }
.row .k { color: var(--muted); }
.row .v { font-weight: 600; text-align: right; }
.leaflet-popup-content { margin: 10px 12px; }
</style>
</head>
<body>
<div id="map"></div>
<div class="topbar">
  <div class="card legend">
    <span><i class="dot courier"></i>送餐者</span>
    <span><i class="dot vendor"></i>餐廳</span>
    <span><i class="dot delivery"></i>送達地點</span>
  </div>
  <div class="card" id="summary">載入中…</div>
</div>
<script src="__LEAFLET_JS__"></script>
<script>
const ORDERS = __ORDERS__;
const map = L.map('map').setView([23.7, 120.9], 12);
L.tileLayer('__TILE_URL__', {attribution: '__TILE_ATTRIBUTION__', maxZoom: 19})
  .addTo(map);

const ICONS = {
  courier: L.divIcon({className:'', html:
    '<div style="width:18px;height:18px;border-radius:50%;background:#1e88e5;' +
    'border:3px solid #fff;box-shadow:0 1px 4px rgba(0,0,0,.4)"></div>',
    iconSize:[18,18], iconAnchor:[9,9]}),
  vendor: L.divIcon({className:'', html:
    '<div style="width:16px;height:16px;border-radius:50%;background:#f6a623;' +
    'border:3px solid #fff;box-shadow:0 1px 4px rgba(0,0,0,.4)"></div>',
    iconSize:[16,16], iconAnchor:[8,8]}),
  delivery: L.divIcon({className:'', html:
    '<div style="width:16px;height:16px;border-radius:50%;background:#4caf50;' +
    'border:3px solid #fff;box-shadow:0 1px 4px rgba(0,0,0,.4)"></div>',
    iconSize:[16,16], iconAnchor:[8,8]}),
};

let bounds = null;
const texts = [];
for (const order of ORDERS) {
  const points = [];
  for (const key of ['vendor','courier','delivery']) {
    const m = order[key];
    if (!m) continue;
    points.push([m.lat, m.lon]);
    L.marker([m.lat, m.lon], {icon: ICONS[key]})
      .addTo(map).bindPopup(__POPUPS__[order.slot]);
  }
  if (points.length > 1) {
    L.polyline(points, {color:'#ff7043', weight:3, opacity:.7, dashArray:'6 6'})
      .addTo(map);
  }
  if (points.length) {
    bounds = bounds ? bounds.extend(points) : L.latLngBounds(points);
  }
  texts.push(order.state ? order.state : ('訂單 ' + order.slot));
}
if (bounds) {
  map.fitBounds(bounds.pad(0.25));
} else {
  document.getElementById('summary').innerHTML =
    '<span class="empty">目前沒有進行中的訂單，沒有可顯示的位置。</span>';
}
if (texts.length) {
  document.getElementById('summary').textContent = texts.join('　｜　');
}
</script>
</body>
</html>
"""


def render_map_html(orders: list[dict]) -> str:
    """Return the map page for the given orders."""
    popups = {order["slot"]: _popup(order) for order in orders}

    page = TEMPLATE
    page = page.replace("__LEAFLET_CSS__", LEAFLET_CSS)
    page = page.replace("__LEAFLET_JS__", LEAFLET_JS)
    page = page.replace("__TILE_URL__", TILE_URL)
    page = page.replace("__TILE_ATTRIBUTION__", TILE_ATTRIBUTION)
    page = page.replace("__POPUPS__", json.dumps(popups, ensure_ascii=False))
    page = page.replace(
        "__ORDERS__",
        json.dumps(
            [
                {k: v for k, v in order.items() if k not in ("courier", "vendor", "delivery")}
                for order in orders
            ],
            ensure_ascii=False,
            default=str,
        ),
    )
    return page


async def async_build_map(hass: HomeAssistant) -> str:
    """Return the map page with the data of every running coordinator."""
    orders: list[dict] = []
    for coordinator in (hass.data.get(DOMAIN) or {}).values():
        data = getattr(coordinator, "data", None)
        for order in build_markers(data):
            orders.append(order)

    # The slot numbers are per coordinator, so they can repeat when
    # more than one entry is set up. The popup lookup is keyed by them,
    # so they are made unique here.
    seen: dict[int, int] = {}
    for order in orders:
        slot = int(order["slot"])
        order["slot"] = seen.get(slot, 0) + 1
        seen[slot] = order["slot"]

    return render_map_html(orders)


class FoodpandaStaticView(HomeAssistantView):
    """Serve the files that are bundled with the integration.

    The Leaflet build is served from here, so the map page opens even
    without an internet connection.
    """

    url = f"{STATIC_URL}/{{filename}}"
    name = "fp_tracker:static"
    requires_auth = False

    async def get(self, request: web.Request, filename: str) -> web.Response:
        """Return one of the bundled files."""
        # The name comes from the URL, so it is checked against the
        # files that are actually there.
        if "/" in filename or ".." in filename:
            raise web.HTTPForbidden()

        path = os.path.join(os.path.dirname(__file__), "www", "leaflet", filename)
        if not os.path.isfile(path):
            raise web.HTTPNotFound()

        def _read() -> bytes:
            with open(path, "rb") as handle:
                return handle.read()

        body = await request.app["hass"].async_add_executor_job(_read)

        content_type = "text/css" if filename.endswith(".css") else "text/javascript"
        return web.Response(body=body, content_type=content_type)


class FoodpandaMapView(HomeAssistantView):
    """Serve the live courier map."""

    url = MAP_URL
    name = "fp_tracker:map"

    def __init__(self, hass: HomeAssistant) -> None:
        """Store the Home Assistant instance."""
        self.hass = hass

    async def get(self, request: web.Request) -> web.Response:
        """Return the map page."""
        page = await async_build_map(self.hass)
        return web.Response(text=page, content_type="text/html")
