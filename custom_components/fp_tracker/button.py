"""Button platform for the fp_tracker integration.

The button hands out a one time link to the credential replacement
form. It lives on its own device instead of on an order slot, because
it is about the integration as a whole and not about one delivery.
"""

from __future__ import annotations

import logging

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .token_flow import create_link

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the fp_tracker buttons."""
    async_add_entities([UpdateTokenButton(hass)])


class UpdateTokenButton(ButtonEntity):
    """Hand out a link to the credential replacement form."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:key-change"
    _attr_translation_key = "update_token"

    def __init__(self, hass: HomeAssistant) -> None:
        """Store the Home Assistant instance."""
        self.hass = hass
        self._attr_unique_id = f"{DOMAIN}_update_token"

    @property
    def device_info(self) -> DeviceInfo:
        """Return the device info of this button."""
        return DeviceInfo(
            identifiers={(DOMAIN, f"{DOMAIN}_update_token")},
            name="foodpanda 設定",
            manufacturer="foodpanda",
        )

    async def async_press(self) -> None:
        """Create the link and send it out as a notification."""
        from homeassistant.helpers.network import get_url

        key = create_link(self.hass)
        url = f"{get_url(self.hass)}/fp_tracker/token/{key}"

        _LOGGER.info("已產生 foodpanda token 更新連結")

        message = (
            "foodpanda Token 更新連結（有效期 15 分鐘，只能用一次）：\n"
            f"{url}\n\n"
            "開啟後貼上重新登入 foodpanda 取得的 cookie，"
            "送出後系統會先驗證再換掉舊的憑證。"
        )

        try:
            await self.hass.services.async_call(
                "notify",
                "notify",
                {"title": "foodpanda 更新 Token", "message": message},
                blocking=False,
            )
        except Exception as err:  # noqa: BLE001
            # The link is still usable, so a failing notification is
            # not a reason to fail the press.
            _LOGGER.warning("送出 token 更新連結通知失敗：%s", err)
            self._attr_extra_state_attributes = {"link": url}
