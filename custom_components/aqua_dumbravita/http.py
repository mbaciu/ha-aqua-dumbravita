"""Serves invoice PDFs from the portal through Home Assistant (auth or signed link)."""
from __future__ import annotations

from http import HTTPStatus

from aiohttp import web

from homeassistant.components.http import HomeAssistantView

from .api import AquaError
from .const import DOMAIN


class AquaInvoiceView(HomeAssistantView):
    url = "/api/aqua_dumbravita/{entry_id}/invoice/{invoice_id}"
    name = "api:aqua_dumbravita:invoice"
    requires_auth = True

    async def get(self, request: web.Request, entry_id: str, invoice_id: str) -> web.Response:
        hass = request.app["hass"]
        entry = hass.config_entries.async_get_entry(entry_id)
        coordinator = getattr(entry, "runtime_data", None) if entry and entry.domain == DOMAIN else None
        if coordinator is None:
            return web.Response(status=HTTPStatus.NOT_FOUND)
        try:
            pdf = await coordinator.async_get_pdf(invoice_id)
        except KeyError:
            return web.Response(status=HTTPStatus.NOT_FOUND)
        except AquaError as err:
            return web.Response(status=HTTPStatus.BAD_GATEWAY,
                                text=f"Portal unavailable ({err}). Log in again at the Aqua portal and reconnect.")
        number = next((i.number for i in coordinator.data.invoices if str(i.id) == invoice_id), invoice_id)
        return web.Response(
            body=pdf, content_type="application/pdf",
            headers={"Content-Disposition": f'inline; filename="Aqua-{number.replace(" ", "-")}.pdf"',
                     "Cache-Control": "private, max-age=86400"},
        )
