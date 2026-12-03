"""Index window (offline) + payment due and portal session (portal)."""
from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers.event import async_track_time_change
from homeassistant.util import dt as dt_util

from .const import INDEX_URL, PORTAL_URL
from .entity import AquaEntity, AquaPortalEntity, deadline, payment_attrs, window_open, window_start


async def async_setup_entry(hass, entry, async_add_entities):
    entities = [IndexWindow(entry)]
    if entry.runtime_data is not None:
        entities += [PaymentDue(entry.runtime_data), PortalSession(entry.runtime_data)]
    async_add_entities(entities)


class IndexWindow(AquaEntity, BinarySensorEntity):
    _attr_icon = "mdi:water-check"

    def __init__(self, entry):
        super().__init__(entry, "index_window")

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_track_time_change(self.hass, self._tick, hour=0, minute=0, second=5))

    async def _tick(self, _now) -> None:
        self.async_write_ha_state()

    @property
    def is_on(self) -> bool:
        return window_open(dt_util.now().date())

    @property
    def extra_state_attributes(self):
        t = dt_util.now().date()
        return {**self._base_attrs(), "window_start": window_start(t).isoformat(),
                "deadline": deadline(t).isoformat(), "index_url": INDEX_URL}


class PaymentDue(AquaPortalEntity, BinarySensorEntity):
    _attr_icon = "mdi:cash-alert"

    def __init__(self, c):
        super().__init__(c, "payment_due")

    @property
    def is_on(self):
        return self.data.amount_due > 0 if self.data else None

    @property
    def extra_state_attributes(self):
        d = self.data
        if not d:
            return payment_attrs(self._entry)
        first = min(d.unpaid, key=lambda i: i.due or i.issued) if d.unpaid else None
        nd = d.next_due
        return {**payment_attrs(self._entry), "amount": d.amount_due, "credit": d.credit,
                "due_date": nd.isoformat() if nd else None,
                "overdue": bool(nd and nd < dt_util.now().date()),
                "invoice": first.number if first else None, "pdf_url": self.coordinator.pdf_url(first)}


class PortalSession(AquaPortalEntity, BinarySensorEntity):
    """On while the borrowed browser session works. Off = log in again and reconnect."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, c):
        super().__init__(c, "portal_session")

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self):
        return self.coordinator.session_ok

    @property
    def extra_state_attributes(self):
        c = self.coordinator
        return {"portal_url": PORTAL_URL, **c.keeper.attributes(), "next_read_due": c.read_due.isoformat(),
                "next_invoice_expected": c.invoice_expected.isoformat() if c.invoice_expected else None,
                "last_read": c.last_read.isoformat() if c.last_read else None,
                "last_full_refresh": c.last_full.isoformat() if c.last_full else None,
                "ended_at": c.expired_at.isoformat() if c.expired_at else None}
