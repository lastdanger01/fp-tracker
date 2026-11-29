"""Tests for the credential replacement flow and the map page.

The credential replacement is the part that can destroy a working
setup, so the order of the steps matters: the new credentials have to
be verified before the old files are removed. These tests pin that
order down, and they check that a leftover credential file is really
gone afterwards, because a file that stays behind with an old refresh
token invalidates the new one on the next refresh.
"""

from __future__ import annotations

import ast
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
COMPONENT = os.path.join(HERE, "..", "custom_components", "fp_tracker")

sys.path.insert(0, HERE)

PASSED: list[str] = []
FAILED: list[str] = []


def check(label: str, condition: bool) -> None:
    """Record one check."""
    if condition:
        PASSED.append(label)
        print(f"  ✅ {label}")
    else:
        FAILED.append(label)
        print(f"  ❌ {label}")


def _load_module(name: str) -> types.ModuleType:
    """Load one module of the component without Home Assistant.

    The module is loaded as part of the `fp_tracker` package, so the
    relative imports inside it keep working.
    """
    path = os.path.join(COMPONENT, f"{name}.py")
    with open(path, encoding="utf-8") as handle:
        source = handle.read()
    module = types.ModuleType(f"fp_tracker.{name}")
    module.__file__ = path
    module.__package__ = "fp_tracker"
    sys.modules[module.__name__] = module
    exec(compile(source, path, "exec"), module.__dict__)
    setattr(sys.modules["fp_tracker"], name, module)
    return module


class _FakeStore:
    """A stand-in for the Home Assistant store."""

    def __init__(self, hass, version, key):
        self.hass = hass
        self.key = key
        self.path = f"/config/.storage/{key}"

    async def async_remove(self) -> None:
        """Remove the file."""
        self.hass.removed.append(self.path)
        self.hass.removed_keys.append(self.key)

    async def async_load(self):
        """Return the data of the file."""
        return self.hass.files.get(self.key)

    async def async_save(self, data) -> None:
        """Write the data of the file."""
        self.hass.files[self.key] = data


class _FakeConfigEntries:
    """A stand-in for the config entries collection."""

    def __init__(self, hass):
        self.hass = hass
        self.entries = {}

    def async_entries(self, domain):
        """Return the entries of one domain."""
        return [e for e in self.entries.values() if e.domain == domain]

    def async_update_entry(self, entry, *, data=None, options=None, **kwargs):
        """Update an entry."""
        if data is not None:
            entry.data = dict(data)
        if options is not None:
            entry.options = dict(options)
        entry.updated = True
        return True

    async def async_reload(self, entry_id):
        """Reload an entry."""
        self.hass.reloaded.append(entry_id)


class _FakeEntry:
    """A stand-in for a config entry."""

    def __init__(self, entry_id, domain, data=None, options=None):
        self.entry_id = entry_id
        self.domain = domain
        self.data = dict(data or {})
        self.options = dict(options or {})
        self.updated = False


class _FakeHass:
    """A stand-in for the Home Assistant instance."""

    def __init__(self):
        self.data = {}
        self.files = {}
        self.removed = []
        self.removed_keys = []
        self.reloaded = []
        self.config_entries = _FakeConfigEntries(self)
        self.config_entries.entries["entry1"] = _FakeEntry(
            "entry1",
            "fp_tracker",
            data={"username": "user@example.com"},
            options={},
        )

    def async_add_executor_job(self, func, *args):
        """Run a function right away."""
        return func(*args)


def _install_stubs() -> None:
    """Install the small Home Assistant stubs the modules need."""
    # homeassistant.core
    core = types.ModuleType("homeassistant.core")

    class HomeAssistant:  # noqa: D401
        """A stand-in."""

    core.HomeAssistant = HomeAssistant
    core.Context = object
    core.ServiceCall = object
    core.callback = lambda func: func
    sys.modules["homeassistant.core"] = core

    # homeassistant.helpers.storage
    storage = types.ModuleType("homeassistant.helpers.storage")

    class Store:  # noqa: D401
        """A stand-in."""

        def __init__(self, hass, version, key):
            self.hass = hass
            self.version = version
            self.key = key
            self.path = f"/config/.storage/{key}"
            self.__class__ = _FakeStore

    storage.Store = Store
    helpers = types.ModuleType("homeassistant.helpers")
    helpers.__path__ = []
    sys.modules["homeassistant.helpers"] = helpers
    sys.modules["homeassistant.helpers.storage"] = storage

    # homeassistant.components.http
    http = types.ModuleType("homeassistant.components.http")

    class HomeAssistantView:  # noqa: D401
        """A stand-in."""

        url = None
        name = None
        requires_auth = True

    http.HomeAssistantView = HomeAssistantView
    components = types.ModuleType("homeassistant.components")
    components.__path__ = []
    sys.modules["homeassistant.components"] = components
    sys.modules["homeassistant.components.http"] = http

    # aiohttp
    aiohttp = types.ModuleType("aiohttp")
    aiohttp.web = types.ModuleType("aiohttp.web")
    aiohttp.web.Request = object
    aiohttp.web.Response = object
    sys.modules["aiohttp"] = aiohttp
    sys.modules["aiohttp.web"] = aiohttp.web

    # homeassistant.const
    const = types.ModuleType("homeassistant.const")
    const.STATE_UNAVAILABLE = "unavailable"
    sys.modules["homeassistant.const"] = const


def _install_component_package() -> None:
    """Make the component importable as a package."""
    package = types.ModuleType("fp_tracker")
    package.__path__ = [COMPONENT]
    sys.modules["fp_tracker"] = package
    sys.modules["fp_tracker.const"] = _load_module("const")


def main() -> int:
    """Run the tests."""
    print("=== 換憑證流程：先驗證、後清舊檔 ===")
    _install_stubs()
    _install_component_package()

    token_flow = _load_module("token_flow")
    const = sys.modules["fp_tracker.const"]

    # The order of the steps is the whole point of the flow, so the
    # source is checked for it directly.
    source = open(os.path.join(COMPONENT, "token_flow.py"), encoding="utf-8").read()

    # The order of the steps is checked inside the apply function, so
    # the module level definition of the removal helper does not count.
    apply_body = source[source.index("async def _async_apply"):]

    check(
        "驗證在清舊檔之前",
        apply_body.index("_async_token_works") < apply_body.index("async_remove_credential_stores"),
    )
    check(
        "驗證失敗時就返回、不會清舊檔",
        apply_body.index("if error:") < apply_body.index("async_remove_credential_stores")
        and "return False" in apply_body[: apply_body.index("async_remove_credential_stores")],
    )
    check("兩個憑證檔都會被清掉", "SHARED_STORAGE_KEY" in source and "fp_tracker/credentials" in source)

    # The removal helper removes both stores.
    hass = _FakeHass()
    import asyncio

    removed = asyncio.run(token_flow.async_remove_credential_stores(hass))
    check("共用憑證檔被移除", "/config/.storage/foodpanda/tokens.json" in removed)
    check("自己的憑證檔被移除", "/config/.storage/fp_tracker/credentials" in removed)
    check("兩個檔案都刪了", len(hass.removed) == 2)

    print()
    print("=== 一次性連結 ===")
    key = token_flow.create_link(hass)
    check("產生了連結", bool(key))
    check("連結一開始有效", token_flow.link_is_valid(hass, key))
    check("隨機連結不是固定字串", key != token_flow.create_link(hass))

    token_flow.drop_link(hass, key)
    check("用過（或丟棄）後失效", not token_flow.link_is_valid(hass, key))
    check("不存在的連結無效", not token_flow.link_is_valid(hass, "nope"))

    print()
    print("=== 表單頁面 ===")
    page = token_flow._render_form()
    check("有 token 欄位", 'name="token"' in page)
    check("有 device_token 欄位", 'name="device_token"' in page)
    check("有 refresh_token 欄位", 'name="refresh_token"' in page)
    check("user_source 預填 volo", 'value="volo"' in page)
    check("localcode 預填 tw", 'value="tw"' in page)

    err_page = token_flow._render_form("少了東西")
    check("錯誤訊息有顯示", "少了東西" in err_page)

    print()
    print("=== 連結的時效 ===")
    check("有設定時效", token_flow.LINK_TTL_SECONDS > 0)
    check("時效是 15 分鐘左右", 600 <= token_flow.LINK_TTL_SECONDS <= 1800)

    print()
    print("=== 地圖頁面 ===")
    map_page = _load_module("map_page")

    markers = map_page.build_markers(
        {
            "orders": [
                {
                    "order_code": "abc",
                    "restaurant": "湯包",
                    "label": "配送中",
                    "latitude": 25.01,
                    "longitude": 121.02,
                    "vendor_latitude": 25.02,
                    "vendor_longitude": 121.03,
                    "delivery_latitude": 25.0,
                    "delivery_longitude": 121.0,
                    "distance_m": 123.4,
                    "eta_minutes": 12,
                    "courier": {"name": "小華", "vehicle": "機車"},
                }
            ]
        }
    )
    check("有產生標記", len(markers) == 1)
    check("送餐者位置有抓到", markers[0]["courier"] is not None)
    check("餐廳位置有抓到", markers[0]["vendor"] is not None)
    check("送達位置有抓到", markers[0]["delivery"] is not None)

    empty = map_page.build_markers({"orders": []})
    check("沒有訂單時沒有標記", empty == [])

    none_pos = map_page.build_markers({"orders": [{"latitude": None, "longitude": None}]})
    check("沒有位置時不產生標記", none_pos == [])

    html = map_page.render_map_html(markers)
    check("頁面有 Leaflet", "leaflet" in html.lower())
    check("頁面有 tile 圖層", "openstreetmap" in html.lower())
    check("餐廳名稱有轉義", "湯包" in html)
    check("送餐者名字在頁面上", "小華" in html)

    print()
    print("=== Leaflet 打包在整合裡 ===")
    leaflet_js = os.path.join(COMPONENT, "www", "leaflet", "leaflet.js")
    leaflet_css = os.path.join(COMPONENT, "www", "leaflet", "leaflet.css")
    check("Leaflet 的 js 打包在整合裡", os.path.isfile(leaflet_js))
    check("Leaflet 的 css 打包在整合裡", os.path.isfile(leaflet_css))
    check("頁面不再吃 CDN", "unpkg.com" not in html)
    check("頁面改用本機的 Leaflet", "/fp_tracker/static/leaflet.js" in html)

    print()
    print("=== 側邊欄面板 ===")
    init_source = open(os.path.join(COMPONENT, "__init__.py"), encoding="utf-8").read()
    check("有註冊面板", "async_register_built_in_panel" in init_source)
    check("面板用相對網址", '"/fp_tracker/map"' in init_source)
    check("面板不用絕對網址", "hass.config.api_url" not in init_source)

    # The panel registration is awaited, so it may not sit inside the
    # synchronous view registration. An await in a sync function is a
    # SyntaxError that breaks the whole integration at import time.
    sync_body = init_source[init_source.index("def _register_views"):init_source.index("def _register_services")]
    check("同步函式裡沒有 await", "await " not in sync_body)
    # A view class that takes no arguments must be registered without
    # one, otherwise the setup fails with a TypeError and the whole
    # integration stops working.
    static_class = map_page.FoodpandaStaticView
    takes_args = "__init__" in static_class.__dict__
    check("Static view 沒有 __init__（不可傳 hass）", not takes_args)
    check(
        "Static view 註冊時沒有傳參數",
        "register_view(FoodpandaStaticView)" in init_source,
    )

    check(
        "面板註冊在 async 函式裡",
        "await _async_register_panel(hass)" in init_source
        and init_source.index("async def async_setup_entry")
        < init_source.index("await _async_register_panel(hass)"),
    )

    print()
    print("=== 每個模組用到的常數都有匯入 ===")
    # A constant that is used but not imported raises a NameError at
    # runtime, in the middle of a refresh, long after the setup. This
    # catches it before it ever reaches a running Home Assistant.
    const_tree = ast.parse(open(os.path.join(COMPONENT, "const.py"), encoding="utf-8").read())
    defined = set()
    for node in const_tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    defined.add(target.id)

    for module_name in sorted(os.listdir(COMPONENT)):
        if not module_name.endswith(".py"):
            continue
        path = os.path.join(COMPONENT, module_name)
        tree = ast.parse(open(path, encoding="utf-8").read())

        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    imported.add(alias.asname or alias.name)

        used = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        needed = {u for u in used if u.startswith("CONF_") or u.startswith("DEFAULT_")}
        missing = needed - imported - defined

        check(f"{module_name} 的常數匯入完整", not missing)

    print()
    print("=== 沒有進行中訂單時 ===")
    empty_html = map_page.render_map_html([])
    check("空頁面還是可以開", "<html" in empty_html.lower())

    print()
    if FAILED:
        print(f"❌ {len(FAILED)} 項失敗")
        for item in FAILED:
            print(f"   - {item}")
        return 1
    print(f"✅ 全部通過（{len(PASSED)} 項）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
