"""Shared base entities + the index-window calendar logic."""
from __future__ import annotations

from datetime import date

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (BANK, BENEFICIARY, CONF_CLIENT_CODE, DOMAIN, IBAN, INDEX_FIRST_DAY,
                    INDEX_LAST_DAY, INVOICES_URL, PORTAL_URL)


def window_open(today: date) -> bool:
    return INDEX_FIRST_DAY <= today.day <= INDEX_LAST_DAY


def deadline(today: date) -> date:
    """Last day to send the index: the 25th of this month, or of next month once past it."""
    if today.day <= INDEX_LAST_DAY:
        return today.replace(day=INDEX_LAST_DAY)
    y, m = (today.year + 1, 1) if today.month == 12 else (today.year, today.month + 1)
    return date(y, m, INDEX_LAST_DAY)


def window_start(today: date) -> date:
    d = deadline(today)
    return d.replace(day=INDEX_FIRST_DAY)


def _device(entry) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, entry.unique_id)}, name="Aqua Dumbrăvița",
        manufacturer="Aqua Dumbrăvița SRL", model="Apă-canal",
        entry_type=DeviceEntryType.SERVICE, configuration_url=PORTAL_URL,
    )


def payment_attrs(entry) -> dict:
    code = entry.data[CONF_CLIENT_CODE]
    return {"pay_url": INVOICES_URL, "client_code": code, "iban": IBAN, "bank": BANK,
            "beneficiary": BENEFICIARY, "payment_reference": f"Cod client {code}"}


class AquaEntity(Entity):
    """Offline entity (works without the portal)."""

    _attr_has_entity_name = True

    def __init__(self, entry, key: str) -> None:
        self._entry = entry
        self._attr_unique_id = f"{entry.unique_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = _device(entry)

    def _base_attrs(self) -> dict:
        return payment_attrs(self._entry)


class AquaPortalEntity(CoordinatorEntity):
    """Entity fed by the portal session."""

    _attr_has_entity_name = True
    _unrecorded_attributes = frozenset({"pdf_url", "invoices", "payments", "readings"})

    def __init__(self, coordinator, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._entry = entry
        self._attr_unique_id = f"{entry.unique_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = _device(entry)

    @property
    def available(self) -> bool:
        return self.coordinator.data is not None

    @property
    def data(self):
        return self.coordinator.data
