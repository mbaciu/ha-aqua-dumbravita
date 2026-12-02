"""'Index sent this month' - flipped by you (or an automation); resets when the month changes."""
from __future__ import annotations

from homeassistant.components.switch import SwitchEntity
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from .entity import AquaEntity


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([IndexSent(entry)])


class IndexSent(AquaEntity, SwitchEntity, RestoreEntity):
    _attr_icon = "mdi:counter"

    def __init__(self, entry):
        super().__init__(entry, "index_sent")
        self._on = False
        self._month = None  # "YYYY-MM" the flag belongs to

    async def async_added_to_hass(self) -> None:
        last = await self.async_get_last_state()
        if last is not None:
            self._on = last.state == "on"
            self._month = last.attributes.get("month")
        self._roll()
        self.async_on_remove(async_track_time_change(self.hass, self._tick, hour=0, minute=0, second=10))
        c = self._entry.runtime_data
        if c is not None:
            self.async_on_remove(c.async_add_listener(self.async_write_ha_state))

    def _roll(self) -> None:
        now = dt_util.now().strftime("%Y-%m")
        if self._month != now:
            self._on, self._month = False, now

    async def _tick(self, _now) -> None:
        self._roll()
        self.async_write_ha_state()

    @property
    def is_on(self) -> bool:
        return self._on or self._portal_has_reading()

    def _portal_has_reading(self) -> bool:
        """The portal already shows a reading dated in this month's window (5th or later)."""
        c = self._entry.runtime_data
        d = c.data if c is not None else None
        if not d or not d.last_reading:
            return False
        today = dt_util.now().date()
        return (d.last_reading.year, d.last_reading.month) == (today.year, today.month) and d.last_reading.day >= 5

    @property
    def extra_state_attributes(self):
        return {**self._base_attrs(), "month": self._month, "seen_on_portal": self._portal_has_reading()}

    async def async_turn_on(self, **kwargs) -> None:
        self._roll()
        self._on = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs) -> None:
        self._on = False
        self.async_write_ha_state()
