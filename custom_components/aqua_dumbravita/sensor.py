"""Index deadline / days left (offline) + portal sensors (balance, invoices, payments, water)."""
from __future__ import annotations

from datetime import date

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import EntityCategory, UnitOfVolume
from homeassistant.helpers.event import async_track_time_change
from homeassistant.util import dt as dt_util

from .const import INDEX_URL, INVOICES_URL, PAYMENTS_URL
from .entity import AquaEntity, AquaPortalEntity, deadline, payment_attrs, window_start

CURRENCY = "RON"


async def async_setup_entry(hass, entry, async_add_entities):
    entities = [IndexDeadline(entry), DaysLeft(entry)]
    c = entry.runtime_data
    if c is not None:
        entities += [Balance(c), AmountDue(c), LatestInvoice(c), LastPayment(c), PaidThisYear(c),
                     MeterIndex(c), LastConsumption(c), ConsumptionThisYear(c), LastReading(c), Contract(c)]
    async_add_entities(entities)


# ---- offline ------------------------------------------------------------------------------
class _Daily(AquaEntity, SensorEntity):
    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_track_time_change(self.hass, self._tick, hour=0, minute=0, second=5))

    async def _tick(self, _now) -> None:
        self.async_write_ha_state()


class IndexDeadline(_Daily):
    _attr_device_class = SensorDeviceClass.DATE
    _attr_icon = "mdi:calendar-end"

    def __init__(self, entry):
        super().__init__(entry, "index_deadline")

    @property
    def native_value(self):
        return deadline(dt_util.now().date())

    @property
    def extra_state_attributes(self):
        return {**self._base_attrs(), "window_start": window_start(dt_util.now().date()).isoformat(),
                "index_url": INDEX_URL}


class DaysLeft(_Daily):
    _attr_icon = "mdi:timer-sand"
    _attr_native_unit_of_measurement = "d"

    def __init__(self, entry):
        super().__init__(entry, "index_days_left")

    @property
    def native_value(self):
        t = dt_util.now().date()
        return (deadline(t) - t).days


# ---- portal -------------------------------------------------------------------------------
class _Money(AquaPortalEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_native_unit_of_measurement = CURRENCY


class Balance(_Money):
    """Account balance as the portal shows it: negative = credit (paid in advance)."""

    _attr_icon = "mdi:scale-balance"
    _attr_state_class = SensorStateClass.TOTAL

    def __init__(self, c):
        super().__init__(c, "balance")

    @property
    def native_value(self):
        return self.data.balance if self.data else None

    @property
    def extra_state_attributes(self):
        d = self.data
        return {**payment_attrs(self._entry), "credit": d.credit, "amount_due": d.amount_due, "overdue": d.overdue,
                "payments_in_progress": d.in_progress} if d else {}


class AmountDue(_Money):
    _attr_icon = "mdi:cash-clock"
    _attr_state_class = SensorStateClass.TOTAL

    def __init__(self, c):
        super().__init__(c, "amount_due")

    @property
    def native_value(self):
        return self.data.amount_due if self.data else None

    @property
    def extra_state_attributes(self):
        d = self.data
        if not d:
            return {}
        nd = d.next_due
        return {**payment_attrs(self._entry), "due_date": nd.isoformat() if nd else None,
                "credit": d.credit,
                "unpaid_invoices": [{**i.as_dict(), "pdf_url": self.coordinator.pdf_url(i)} for i in d.unpaid]}


class LatestInvoice(_Money):
    _attr_icon = "mdi:file-document-outline"

    def __init__(self, c):
        super().__init__(c, "latest_invoice")

    @property
    def native_value(self):
        inv = self.data.latest if self.data else None
        return inv.amount if inv else None

    @property
    def extra_state_attributes(self):
        d = self.data
        if not d:
            return {}
        inv = d.latest
        reading = next((r for r in d.readings if inv and r.invoice == inv.number), None)
        return {
            **(inv.as_dict() if inv else {}), "pay_url": INVOICES_URL,
            "pdf_url": self.coordinator.pdf_url(inv),
            "consumption": reading.consumption if reading else None,
            "invoices": [{**i.as_dict(), "pdf_url": self.coordinator.pdf_url(i)} for i in d.sorted_invoices[:24]],
        }


class LastPayment(_Money):
    _attr_icon = "mdi:cash-check"

    def __init__(self, c):
        super().__init__(c, "last_payment")

    @property
    def native_value(self):
        p = self.data.last_payment if self.data else None
        return p.amount if p else None

    @property
    def extra_state_attributes(self):
        d = self.data
        if not d:
            return {}
        p = d.last_payment
        paid = [i for i in d.sorted_invoices if not i.unpaid and i.amount > 0 and p and i.issued and p.date
                and i.issued <= p.date]
        return {**(p.as_dict() if p else {}), "payments_url": PAYMENTS_URL,
                "last_paid_invoice": paid[0].number if paid else None,
                "invoice_pdf_url": self.coordinator.pdf_url(paid[0]) if paid else None,
                "payments": [x.as_dict() for x in sorted(d.payments, key=lambda x: x.date or date.min,
                                                         reverse=True)[:24]]}


class PaidThisYear(_Money):
    _attr_icon = "mdi:cash-multiple"
    _attr_state_class = SensorStateClass.TOTAL

    def __init__(self, c):
        super().__init__(c, "paid_this_year")

    @property
    def native_value(self):
        return self.data.paid_in_year(date.today().year) if self.data else None

    @property
    def extra_state_attributes(self):
        d, y = self.data, date.today().year
        if not d:
            return {}
        return {"year": y, "paid_last_year": d.paid_in_year(y - 1),
                "invoiced_this_year": round(sum(i.amount for i in d.invoices if i.issued and i.issued.year == y), 2)}


class _Water(AquaPortalEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.WATER
    _attr_native_unit_of_measurement = UnitOfVolume.CUBIC_METERS


class MeterIndex(_Water):
    """Last index the operator has for the meter (usable in the Energy dashboard)."""

    _attr_icon = "mdi:counter"
    _attr_state_class = SensorStateClass.TOTAL_INCREASING

    def __init__(self, c):
        super().__init__(c, "meter_index")

    @property
    def native_value(self):
        d = self.data
        if not d:
            return None
        if d.meter_index is not None:
            return d.meter_index
        r = d.sorted_readings
        return r[0].new if r else None

    @property
    def extra_state_attributes(self):
        d = self.data
        return {"meter": d.meter, "last_reading": d.last_reading.isoformat() if d and d.last_reading else None,
                "index_url": INDEX_URL} if d else {}


class LastConsumption(_Water):
    _attr_icon = "mdi:water"

    def __init__(self, c):
        super().__init__(c, "last_consumption")

    @property
    def native_value(self):
        r = self.data.sorted_readings if self.data else []
        return r[0].consumption if r else None

    @property
    def extra_state_attributes(self):
        r = self.data.sorted_readings if self.data else []
        if not r:
            return {}
        avg = [x.consumption for x in r[:12] if x.kind.upper() != "MONTARE CT."]
        return {**r[0].as_dict(), "average_last_12": round(sum(avg) / len(avg), 2) if avg else None,
                "readings": [x.as_dict() for x in r[:24]]}


class ConsumptionThisYear(_Water):
    _attr_icon = "mdi:water-outline"
    _attr_state_class = SensorStateClass.TOTAL

    def __init__(self, c):
        super().__init__(c, "consumption_this_year")

    @property
    def native_value(self):
        return self.data.consumption_in_year(date.today().year) if self.data else None

    @property
    def extra_state_attributes(self):
        y = date.today().year
        return {"year": y, "last_year": self.data.consumption_in_year(y - 1)} if self.data else {}


class LastReading(AquaPortalEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.DATE
    _attr_icon = "mdi:calendar-check"

    def __init__(self, c):
        super().__init__(c, "last_reading")

    @property
    def native_value(self):
        d = self.data
        if not d:
            return None
        if d.last_reading:
            return d.last_reading
        r = d.sorted_readings
        return r[0].date if r else None


class Contract(AquaPortalEntity, SensorEntity):
    _attr_icon = "mdi:file-sign"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, c):
        super().__init__(c, "contract")

    @property
    def native_value(self):
        return (self.data.contract or {}).get("status") if self.data else None

    @property
    def extra_state_attributes(self):
        return dict(self.data.contract or {}) if self.data else {}
