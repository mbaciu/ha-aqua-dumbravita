"""Diagnostics (session and personal data redacted)."""
from __future__ import annotations

from homeassistant.components.diagnostics import async_redact_data

from .const import CONF_SESSION

REDACT = {CONF_SESSION, "name", "address", "client_code", "contract"}


async def async_get_config_entry_diagnostics(hass, entry):
    c = entry.runtime_data
    d = c.data if c else None
    return {
        "entry": async_redact_data(dict(entry.data), REDACT),
        "portal": None if d is None else {
            "session_ok": c.session_ok, "balance": d.balance, "due": d.due, "in_progress": d.in_progress,
            "invoices": [i.as_dict() for i in d.invoices], "payments": [p.as_dict() for p in d.payments],
            "readings": [r.as_dict() for r in d.readings], "meter_index": d.meter_index,
            "last_reading": str(d.last_reading), "window": d.window,
            "contract": async_redact_data(d.contract, REDACT),
        },
    }
