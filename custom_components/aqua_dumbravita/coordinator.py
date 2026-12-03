"""Reads the portal with a session the user opened; otherwise shows the cached last read.

While the borrowed session lives, a light check every 10 min keeps it alive and a full read
runs every 3 h. When the portal ends it, Home Assistant goes quiet (no portal traffic, cached
data stays) and only asks the user to log in again once a read is actually due - see
schedule.py (expected invoice day, day after an unpaid due date).
"""
from __future__ import annotations

from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.components.http.auth import async_sign_path
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.network import NoURLAvailableError, get_url
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import AquaClient, AquaData, AquaError, AquaSessionExpired, Invoice, data_from_dict, data_to_dict
from .session_keeper import SessionKeeper
from .schedule import next_invoice_expected, next_read_due
from .fill import signed_fill_url
from .const import (
    CONF_SESSION,
    CONF_BASE_URL, DOMAIN, EVENT_NEW_INVOICE, EVENT_SESSION_EXPIRED, FULL_REFRESH, INVOICE_VIEW_URL,
    INVOICES_URL, KEEPALIVE_INTERVAL, SIGNED_URL_RENEW, SIGNED_URL_TTL,
)

_LOGGER = logging.getLogger(__name__)


class AquaCoordinator(DataUpdateCoordinator[AquaData | None]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: AquaClient) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=KEEPALIVE_INTERVAL)
        self.client = client
        self.keeper = SessionKeeper(hass, DOMAIN, entry, CONF_SESSION, "aquadumbravita-portal.emsys.ro", "Aqua Dumbrăvița")
        self.session_ok = False
        self.session_user: str | None = None
        self.last_full: datetime | None = None
        self.expired_at: datetime | None = None
        self._store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self._known: dict[str, Any] | None = None
        self.session_dead = False
        self.last_read: datetime | None = None
        self._asked_for: str | None = None
        self._signed: dict[str, tuple[str, datetime]] = {}
        self._pdf_cache: dict[str, bytes] = {}

    # ---- links -------------------------------------------------------------------------
    def pdf_url(self, invoice: Invoice | None) -> str | None:
        # also before the portal has attached the file: the view then sends you to the portal
        if invoice is None or invoice.id is None:
            return None
        key, now = str(invoice.id), dt_util.utcnow()
        cached = self._signed.get(key)
        if cached and now - cached[1] < SIGNED_URL_RENEW:
            return cached[0]
        path = INVOICE_VIEW_URL.format(entry_id=self.config_entry.entry_id, invoice_id=key)
        url = async_sign_path(self.hass, path, SIGNED_URL_TTL, use_content_user=True)
        base = self.config_entry.options.get(CONF_BASE_URL)
        if not base:
            try:
                base = get_url(self.hass, prefer_external=True, allow_cloud=False)
            except NoURLAvailableError:
                base = ""
        self._signed[key] = (base + url, now)
        return base + url

    async def async_get_pdf(self, invoice_id: str) -> bytes:
        if invoice_id not in self._pdf_cache:
            if not self.data or not any(str(i.id) == invoice_id for i in self.data.invoices):
                raise KeyError(invoice_id)
            self._pdf_cache[invoice_id] = await self.client.download_invoice(invoice_id)
        return self._pdf_cache[invoice_id]

    # ---- cache / schedule ----------------------------------------------------------------
    async def async_load_cache(self) -> None:
        await self.keeper.restore(self.client._session.cookie_jar, self.client.set_session_id)
        raw = await self._store.async_load() or {}
        self._known = raw
        self._asked_for = raw.get("asked_for")
        if raw.get("data"):
            self.data = data_from_dict(raw["data"])
            if raw.get("last_read"):
                self.last_read = dt_util.parse_datetime(raw["last_read"])

    async def _save(self) -> None:
        payload = {**(self._known or {}), "asked_for": self._asked_for,
                   "last_read": self.last_read.isoformat() if self.last_read else None}
        if self.data is not None:
            payload["data"] = data_to_dict(self.data)
        await self._store.async_save(payload)

    @property
    def invoice_expected(self):
        d = self.data
        return next_invoice_expected([i.issued for i in d.invoices if i.issued and i.amount > 0]) if d else None

    @property
    def read_due(self):
        """Next date on which a fresh read is useful (login asked for only then)."""
        d = self.data
        today = dt_util.now().date()
        last = dt_util.as_local(self.last_read).date() if self.last_read else None
        if d is None:
            return today
        return next_read_due([i.issued for i in d.invoices if i.issued and i.amount > 0],
                             [i.due for i in d.unpaid if i.due], last, today)

    # ---- refresh -----------------------------------------------------------------------
    async def _async_update_data(self) -> AquaData | None:
        now = dt_util.utcnow()
        if self.session_dead:  # quiet: no portal traffic until a new session arrives
            await self._maybe_ask_for_login()
            return self.data
        try:
            if self.data is None or self.last_full is None or now - self.last_full >= FULL_REFRESH:
                data = await self.client.fetch()
                self.last_full = self.last_read = now
                await self._fire_new(data)
                self.data = data
                await self._save()
            else:
                info = await self.client.check()  # keep-alive
                self.session_user = info.get("userName")
                data = self.data
        except AquaSessionExpired as err:
            await self.keeper.ended(str(err))
            _LOGGER.info("Aqua Dumbrăvița portal session ended (%s); showing cached data", err)
            self.session_ok, self.session_dead = False, True
            self.expired_at = now
            self.update_interval = timedelta(hours=1)
            await self._maybe_ask_for_login()
            return self.data
        except AquaError as err:
            raise UpdateFailed(str(err)) from err
        await self.keeper.alive()
        await self.keeper.save(self.client._session.cookie_jar)
        self.session_ok, self.session_dead, self.expired_at = True, False, None
        return data

    def fill_url(self) -> str:
        """Signed ABSOLUTE link to the phone fill page. (A relative /api/... link does not work in
        the Android app: it is routed inside the frontend instead of loading the page.)"""
        from homeassistant.helpers.network import NoURLAvailableError, get_url

        base = self.config_entry.options.get("link_base_url")
        if not base:
            try:
                base = get_url(self.hass, prefer_external=True, allow_cloud=False)
            except NoURLAvailableError:
                base = ""
        return signed_fill_url(self.hass, DOMAIN, self.config_entry.entry_id, base)

    async def _maybe_ask_for_login(self) -> None:
        due = self.read_due
        if dt_util.now().date() < due or self._asked_for == due.isoformat():
            return
        self._asked_for = due.isoformat()
        await self._save()
        _LOGGER.warning("Aqua Dumbrăvița: a portal read is due (%s) - asking the user to log in", due)
        self.hass.bus.async_fire(EVENT_SESSION_EXPIRED, {"entry_id": self.config_entry.entry_id,
                                                         "read_due": due.isoformat(),
                                                         "fill_url": self.fill_url()})
        self.config_entry.async_start_reauth(self.hass)

    async def _fire_new(self, data: AquaData) -> None:
        ids = [str(i.id) for i in data.invoices]
        if self._known and self._known.get("invoices"):
            old = set(self._known.get("invoices", []))
            for inv in data.invoices:
                if str(inv.id) not in old:
                    self.hass.bus.async_fire(EVENT_NEW_INVOICE, {
                        "entry_id": self.config_entry.entry_id, **inv.as_dict(),
                        "pdf_url": self.pdf_url(inv), "pay_url": INVOICES_URL,
                    })
        self._known = {**(self._known or {}), "invoices": ids}
