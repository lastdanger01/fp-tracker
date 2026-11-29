"""Self service credential replacement for the fp_tracker integration.

The foodpanda refresh token is bound to a device, and it can only be
used once: every refresh hands out a new one and drops the old one.
That makes a credential that was copied to another machine worse than
useless, because the two machines invalidate each other.

So the credentials live in exactly one place, and replacing them is
something the user has to be able to do without opening a shell. This
module provides the flow for that:

1. The button creates a one time link that is valid for a short while.
2. The link opens a small page with a form.
3. The form is submitted with the fresh cookies from the browser.
4. The new credentials are verified against the foodpanda API.
5. Only then the old credential files are removed and the new ones are
   written, so a typo in the form cannot destroy a working setup.

The old files are the two stores the credentials can live in:

    /config/.storage/foodpanda/tokens.json   (the shared file)
    /config/.storage/fp_tracker/credentials  (the store of this integration)
"""

from __future__ import annotations

import html
import json
import logging
import secrets
import time
from typing import Any

from aiohttp import web

from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import (
    CONF_CLIENT_ID,
    CONF_DEVICE_TOKEN,
    CONF_LOCALCODE,
    CONF_REFRESH_TOKEN,
    CONF_SESSION_ID,
    CONF_TOKEN,
    CONF_USER_SOURCE,
    CONF_X_DEVICE,
    DEFAULT_LOCALCODE,
    DEFAULT_USER_SOURCE,
    DOMAIN,
    SHARED_STORAGE_KEY,
)

_LOGGER = logging.getLogger(__name__)

FORM_URL = "/fp_tracker/token"
SERVICE_GENERATE_LINK = "generate_token_link"

# How long a generated link stays usable. Long enough to walk from the
# phone to the computer, short enough that a link that ends up in a chat
# log is worthless after a while.
LINK_TTL_SECONDS = 900

# The two stores the credentials can live in. Both are removed before
# the new credentials are written, so no stale copy of a refresh token
# is left behind that could invalidate the new one.
STORAGE_KEYS = (SHARED_STORAGE_KEY, "fp_tracker/credentials")


def _links(hass: HomeAssistant) -> dict[str, float]:
    """Return the map of open links and their expiry."""
    return hass.data.setdefault(DOMAIN, {}).setdefault("token_links", {})


def create_link(hass: HomeAssistant) -> str:
    """Create a one time link and return its key."""
    links = _links(hass)
    now = time.time()

    # The expired links are dropped here, so the map cannot grow
    # without bound.
    for key in [k for k, expiry in links.items() if expiry < now]:
        links.pop(key, None)

    key = secrets.token_urlsafe(24)
    links[key] = now + LINK_TTL_SECONDS
    return key


def link_is_valid(hass: HomeAssistant, key: str) -> bool:
    """Say whether the link is still usable."""
    expiry = _links(hass).get(key)
    return bool(expiry) and expiry >= time.time()


def drop_link(hass: HomeAssistant, key: str) -> None:
    """Remove the link, so it cannot be used a second time."""
    _links(hass).pop(key, None)


async def async_remove_credential_stores(hass: HomeAssistant) -> list[str]:
    """Remove the credential files and return the ones that were removed.

    Both stores are removed, not just emptied. A leftover file that
    holds an old refresh token would invalidate the new one on the
    next refresh, which is exactly the failure this flow is meant to
    avoid.
    """
    removed: list[str] = []

    for key in STORAGE_KEYS:
        store = Store(hass, 1, key)
        path = store.path
        try:
            await store.async_remove()
        except (FileNotFoundError, OSError):
            continue
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("移除憑證檔 %s 失敗：%s", path, err)
            continue
        removed.append(path)
        _LOGGER.info("已移除舊的憑證檔：%s", path)

    return removed


FORM_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>foodpanda 更新 Token</title>
<style>
:root { --bg:#f4f5f7; --card:#fff; --text:#1f2328; --muted:#6b7280;
  --line:#e5e7eb; --accent:#ff7043; }
* { box-sizing: border-box; }
body { margin:0; padding:16px; background:var(--bg); color:var(--text);
  font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Noto Sans TC",
  "PingFang TC","Microsoft JhengHei",sans-serif; }
.wrap { max-width: 560px; margin: 0 auto; }
h1 { font-size: 20px; margin: 0 0 4px; }
.sub { color: var(--muted); font-size: 13px; margin-bottom: 14px; line-height:1.6; }
.card { background: var(--card); border: 1px solid var(--line); border-radius:14px;
  padding:16px; margin-bottom:12px; }
label { display:block; font-size:13px; font-weight:600; margin:12px 0 4px; }
label:first-of-type { margin-top:0; }
.hint { font-size:11px; color:var(--muted); margin-bottom:5px; }
input[type=text], textarea { width:100%; padding:9px 10px; font-size:12px;
  font-family:ui-monospace,SFMono-Regular,Menlo,monospace;
  border:1px solid var(--line); border-radius:8px; background:#fafbfc; }
textarea { min-height: 74px; resize: vertical; }
button { width:100%; margin-top:16px; padding:12px; font-size:15px; font-weight:600;
  color:#fff; background:var(--accent); border:0; border-radius:10px; cursor:pointer; }
button:disabled { background:#c9cdd3; cursor:default; }
.err { background:#fdecea; color:#b3261e; border:1px solid #f5c6c2;
  border-radius:10px; padding:11px 13px; font-size:13px; margin-bottom:12px; }
.ok { background:#e7f5ec; color:#1e6b34; border:1px solid #bfe3cd;
  border-radius:10px; padding:14px; font-size:14px; line-height:1.6; }
.steps { font-size:13px; line-height:1.7; margin:0; padding-left:20px; }
code { background:#f3f4f6; padding:1px 5px; border-radius:4px; font-size:12px; }
</style>
</head>
<body>
<div class="wrap">
<h1>更新 foodpanda Token</h1>
<div class="sub">
貼上重新登入 foodpanda 後取得的 cookie。送出後系統會先驗證，
確認能用才會刪掉舊的憑證檔並寫入新的。
</div>
__ERROR__
<div class="card">
<form method="post" id="f">
<label for="token">Access token</label>
<div class="hint">cookie 名稱：token</div>
<textarea id="token" name="token" required></textarea>

<label for="device_token">Device token</label>
<div class="hint">cookie 名稱：device_token</div>
<textarea id="device_token" name="device_token" required></textarea>

<label for="refresh_token">Refresh token</label>
<div class="hint">cookie 名稱：refresh_token</div>
<textarea id="refresh_token" name="refresh_token" required></textarea>

<label for="user_source">User Source</label>
<div class="hint">台灣填 volo</div>
<input type="text" id="user_source" name="user_source" value="__USER_SOURCE__">

<label for="localcode">國家代碼</label>
<div class="hint">台灣 tw、香港 hk、新加坡 sg</div>
<input type="text" id="localcode" name="localcode" value="__LOCALCODE__">

<button type="submit" id="submit">送出並設定</button>
</form>
</div>
<div class="card">
<ol class="steps">
<li>Chrome 登入 <code>foodpanda.com.tw</code></li>
<li>F12 → Application → Storage → Cookies → <code>www.foodpanda.com</code></li>
<li>Filter 輸入 <code>token</code>，會看到 token、device_token、refresh_token</li>
<li>把三個值貼到上面，再按送出</li>
</ol>
</div>
</div>
</body>
</html>
"""

RESULT_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>foodpanda 更新 Token</title>
<style>
body { margin:0; padding:20px; background:#f4f5f7; color:#1f2328;
  font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Noto Sans TC",
  "PingFang TC","Microsoft JhengHei",sans-serif; }
.wrap { max-width:560px; margin:0 auto; }
.card { background:#fff; border:1px solid #e5e7eb; border-radius:14px; padding:18px; }
h1 { font-size:19px; margin:0 0 10px; }
.ok { color:#1e6b34; font-weight:600; }
.bad { color:#b3261e; font-weight:600; }
ul { font-size:13px; line-height:1.7; padding-left:20px; }
code { background:#f3f4f6; padding:1px 5px; border-radius:4px; font-size:12px; }
</style>
</head>
<body>
<div class="wrap"><div class="card">
<h1 class="__KIND__">__TITLE__</h1>
__BODY__
</div></div>
</body>
</html>
"""


def _render_form(error: str = "", user_source: str = DEFAULT_USER_SOURCE,
                 localcode: str = DEFAULT_LOCALCODE) -> str:
    """Return the form page."""
    page = FORM_TEMPLATE
    page = page.replace("__ERROR__", f'<div class="err">{html.escape(error)}</div>' if error else "")
    page = page.replace("__USER_SOURCE__", html.escape(user_source))
    page = page.replace("__LOCALCODE__", html.escape(localcode))
    return page


def _render_result(title: str, body: str, ok: bool) -> str:
    """Return the result page."""
    page = RESULT_TEMPLATE
    page = page.replace("__TITLE__", html.escape(title))
    page = page.replace("__BODY__", body)
    page = page.replace("__KIND__", "ok" if ok else "bad")
    return page


def _account_name(hass: HomeAssistant) -> str:
    """Return the account key to use for the shared credential file.

    The file is keyed by the foodpanda account name. After the old
    file has been removed there is nothing left to read the key from,
    so the name of the config entry is used.
    """
    for entry in hass.config_entries.async_entries(DOMAIN):
        for source in (entry.options, entry.data):
            name = str(source.get("username", "") or "").strip()
            if name:
                return name
    return "foodpanda"


async def _async_apply(hass: HomeAssistant, credentials: dict[str, Any]) -> tuple[bool, str]:
    """Verify the new credentials and put them in place.

    The old credential files are only removed after the new ones have
    been verified against the foodpanda API, so a typo in the form
    cannot destroy a setup that still works.
    """
    from .api import FoodpandaApiError, FoodpandaClient
    from .config_flow import _async_token_works

    error = await _async_token_works(hass, credentials)
    if error:
        messages = {
            "token_invalid": "這組 token 無效或已過期（API 回 401），請重新登入 foodpanda 後再貼一次。",
            "token_forbidden": "API 拒絕了這個請求（HTTP 403）。請確認 user_source 有填、國家代碼正確。",
            "cannot_connect": "連不到 foodpanda API，請檢查網路後再試一次。",
            "token_is_device_token": "token 欄位貼的是 device token，請把 cookie 裡的 token 貼到那欄。",
            "token_required": "token 不能空白。",
            "user_source_required": "user source 不能空白，台灣請填 volo。",
        }
        return False, messages.get(error, "這組 token 無法使用。")

    # The new credentials work, so the old ones can go.
    removed = await async_remove_credential_stores(hass)

    # Write the new credentials into the shared file, so the older
    # foodpanda integration picks them up as well instead of keeping a
    # second copy of the refresh token.
    #
    # The file was just removed, so there is no account key to reuse
    # any more. The account name of the config entry is used instead,
    # and a plain "foodpanda" when there is none.
    from .credentials import async_save_shared_credentials

    account = _account_name(hass)
    try:
        written = await async_save_shared_credentials(hass, credentials, account)
        if not written:
            _LOGGER.warning("共用憑證檔沒有寫入")
    except Exception as err:  # noqa: BLE001
        _LOGGER.warning("寫入共用憑證檔失敗：%s", err)

    # Put the new credentials into the config entry as well, so the
    # integration uses them right away.
    for entry in list(hass.config_entries.async_entries(DOMAIN)):
        options = dict(entry.options)
        data = dict(entry.data)
        for key in (
            CONF_TOKEN,
            CONF_DEVICE_TOKEN,
            CONF_REFRESH_TOKEN,
            CONF_CLIENT_ID,
            CONF_SESSION_ID,
            CONF_USER_SOURCE,
            CONF_LOCALCODE,
        ):
            if credentials.get(key):
                options[key] = credentials[key]
                data[key] = credentials[key]
        hass.config_entries.async_update_entry(entry, data=data, options=options)

    # A reload picks the new credentials up and clears the coordinator
    # that still holds the old ones.
    for entry in list(hass.config_entries.async_entries(DOMAIN)):
        await hass.config_entries.async_reload(entry.entry_id)

    lines = []
    if removed:
        lines.append("<li>已移除舊的憑證檔：</li><ul>")
        for path in removed:
            lines.append(f"<li><code>{html.escape(path)}</code></li>")
        lines.append("</ul>")
    else:
        lines.append("<li>沒有找到舊的憑證檔（這台機器上可能從來沒存過）。</li>")
    lines.append("<li>已寫入新的憑證並重新載入整合。</li>")

    return True, "".join(lines)


class FoodpandaTokenView(HomeAssistantView):
    """Serve the credential replacement form."""

    url = f"{FORM_URL}/{{key}}"
    name = "fp_tracker:token"
    requires_auth = False

    def __init__(self, hass: HomeAssistant) -> None:
        """Store the Home Assistant instance."""
        self.hass = hass

    async def get(self, request: web.Request, key: str) -> web.Response:
        """Return the form, or a message that the link is not valid."""
        if not link_is_valid(self.hass, key):
            return web.Response(
                text=_render_result(
                    "連結已失效",
                    "<p>這個更新連結不存在或已經過期。請回到 Home Assistant，"
                    "再按一次「更新 foodpanda Token」取得新的連結。</p>",
                    ok=False,
                ),
                content_type="text/html",
            )

        return web.Response(text=_render_form(), content_type="text/html")

    async def post(self, request: web.Request, key: str) -> web.Response:
        """Take the new credentials and put them in place."""
        if not link_is_valid(self.hass, key):
            return web.Response(
                text=_render_result(
                    "連結已失效",
                    "<p>這個更新連結不存在或已經過期。請再按一次按鈕取得新的連結。</p>",
                    ok=False,
                ),
                content_type="text/html",
                status=410,
            )

        form = await request.post()

        credentials = {
            CONF_TOKEN: str(form.get("token", "") or "").strip(),
            CONF_DEVICE_TOKEN: str(form.get("device_token", "") or "").strip(),
            CONF_REFRESH_TOKEN: str(form.get("refresh_token", "") or "").strip(),
            CONF_CLIENT_ID: str(form.get("client_id", "") or "").strip(),
            CONF_SESSION_ID: str(form.get("session_id", "") or "").strip(),
            CONF_USER_SOURCE: str(form.get("user_source", "") or "").strip()
            or DEFAULT_USER_SOURCE,
            CONF_LOCALCODE: str(form.get("localcode", "") or "").strip()
            or DEFAULT_LOCALCODE,
            CONF_X_DEVICE: str(form.get("x_device", "") or "").strip(),
        }

        missing = [
            name
            for name in (CONF_TOKEN, CONF_DEVICE_TOKEN, CONF_REFRESH_TOKEN)
            if not credentials[name]
        ]
        if missing:
            return web.Response(
                text=_render_form("以下欄位不能空白：" + "、".join(missing)),
                content_type="text/html",
            )

        ok, body = await _async_apply(self.hass, credentials)

        if ok:
            # The link has served its purpose.
            drop_link(self.hass, key)
            return web.Response(
                text=_render_result("Token 已更新", body, ok=True),
                content_type="text/html",
            )

        return web.Response(
            text=_render_result("更新失敗", f"<p>{html.escape(body)}</p>"
                                "<p>舊的憑證沒有動，現在的設定仍然照常運作。</p>",
                                ok=False),
            content_type="text/html",
        )
