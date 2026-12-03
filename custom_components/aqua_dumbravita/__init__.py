"""Aqua Dumbrăvița (water/sewage, Dumbrăvița - Timiș).

Offline part (always): meter-index window (days 5-25), deadline, "index sent" switch, payment
details. Portal part (optional): balance, invoices + PDFs, payments, meter index and
consumption, read with a session the USER opened in their browser. The portal's login needs a
Cloudflare Turnstile (human) check, so this integration never logs in by itself.
"""
from __future__ import annotations

from aiohttp import CookieJar

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import AquaClient
from .bridge import async_setup_bridge
from .fill import FillView
from .const import CONF_WEBHOOK_ID
from .const import CONF_CLIENT_CODE, CONF_SESSION, DOMAIN
from .coordinator import AquaCoordinator
from .http import AquaInvoiceView

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR, Platform.SWITCH]

type AquaConfigEntry = ConfigEntry[AquaCoordinator | None]


def _webhook_for_entry(hass: HomeAssistant, entry_id: str):
    entry = hass.config_entries.async_get_entry(entry_id)
    return entry.data.get(CONF_WEBHOOK_ID) if entry and entry.domain == DOMAIN else None


async def _register_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, "request_login"):
        return
    hass.http.register_view(FillView(DOMAIN, "Aqua Dumbrăvița – login", "E-mail", _webhook_for_entry))

    async def request_login(call) -> None:
        """Ask the browser bridge for a fresh session now (also: "Reconnect now")."""
        hass.data[f"{DOMAIN}_login_requested"] = True
        for entry in hass.config_entries.async_entries(DOMAIN):
            coord = getattr(entry, "runtime_data", None)
            hass.bus.async_fire(f"{DOMAIN}_session_expired", {
                "entry_id": entry.entry_id, "read_due": "requested",
                "fill_url": coord.fill_url() if coord is not None else None})

    hass.services.async_register(DOMAIN, "request_login", request_login)


async def async_setup_entry(hass: HomeAssistant, entry: AquaConfigEntry) -> bool:
    entry.runtime_data = None
    await _register_services(hass)
    await async_setup_bridge(hass, entry)
    if entry.data.get(CONF_SESSION):
        if not hass.data.get(f"{DOMAIN}_view"):
            hass.http.register_view(AquaInvoiceView())
            hass.data[f"{DOMAIN}_view"] = True
        session = async_create_clientsession(hass, auto_cleanup=False, cookie_jar=CookieJar())
        entry.async_on_unload(session.close)  # own session: closed with the entry
        client = AquaClient(session, entry.data[CONF_SESSION], entry.data[CONF_CLIENT_CODE])
        coordinator = AquaCoordinator(hass, entry, client)
        await coordinator.async_load_cache()  # last read shows at once, even without the portal
        # never fail setup on the portal: the offline entities must keep working
        await coordinator.async_refresh()
        entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


async def _reload(hass: HomeAssistant, entry: AquaConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
    if entry.data.get(CONF_SESSION) and entry.runtime_data is not None and entry.runtime_data.session_ok:
        hass.bus.async_fire(f"{DOMAIN}_session_connected", {"entry_id": entry.entry_id})


async def async_unload_entry(hass: HomeAssistant, entry: AquaConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
