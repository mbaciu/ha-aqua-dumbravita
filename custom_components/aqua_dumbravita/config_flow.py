"""Config flow: client code (+ optionally a portal session the user opened in the browser).

The portal login is protected by Cloudflare Turnstile, so there is no password field here:
the user logs in in their browser and pastes the session cookie (JSESSIONID). Nothing in
this integration logs in or works around the bot check.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from aiohttp import CookieJar
import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import AquaClient, AquaError, AquaSessionExpired
from .const import CONF_BASE_URL, CONF_CLIENT_CODE, CONF_SESSION, DOMAIN, PORTAL_URL

PLACEHOLDERS = {
    "portal": PORTAL_URL,

}


async def validate_session(hass, session_id: str, code: str) -> dict[str, str]:
    session = async_create_clientsession(hass, auto_cleanup=False, cookie_jar=CookieJar())
    client = AquaClient(session, session_id, code)
    try:
        await client.check()
        contracts = await client.contracts()
    except AquaSessionExpired:
        return {CONF_SESSION: "session_invalid"}
    except AquaError:
        return {"base": "cannot_connect"}
    finally:
        await session.close()
    if contracts and not any(str(c.get("codClient")) == code for c in contracts):
        return {CONF_CLIENT_CODE: "wrong_client"}
    return {}


class AquaConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return AquaOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            code = str(user_input[CONF_CLIENT_CODE]).strip()
            sid = (user_input.get(CONF_SESSION) or "").strip()
            if not code:
                errors[CONF_CLIENT_CODE] = "required"
            else:
                await self.async_set_unique_id(code)
                self._abort_if_unique_id_configured()
                if sid:
                    errors = await validate_session(self.hass, sid, code)
                if not errors:
                    data = {CONF_CLIENT_CODE: code, **({CONF_SESSION: sid} if sid else {})}
                    return self.async_create_entry(title=f"Aqua Dumbrăvița ({code})", data=data)
        return self.async_show_form(
            step_id="user", errors=errors, description_placeholders=PLACEHOLDERS,
            data_schema=vol.Schema({vol.Required(CONF_CLIENT_CODE): str, vol.Optional(CONF_SESSION): str}),
        )

    async def _session_step(self, step_id: str, entry: ConfigEntry, user_input) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            sid = user_input[CONF_SESSION].strip()
            errors = await validate_session(self.hass, sid, entry.data[CONF_CLIENT_CODE])
            if not errors:
                return self.async_update_reload_and_abort(entry, data_updates={CONF_SESSION: sid})
        return self.async_show_form(
            step_id=step_id, errors=errors, description_placeholders=PLACEHOLDERS,
            data_schema=vol.Schema({vol.Required(CONF_SESSION): str}),
        )

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._session_step("reconfigure", self._get_reconfigure_entry(), user_input)

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._session_step("reauth_confirm", self._get_reauth_entry(), user_input)


class AquaOptionsFlow(OptionsFlow):
    """Base URL for the invoice PDF links."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            url = (user_input.get(CONF_BASE_URL) or "").strip().rstrip("/")
            panel = (user_input.get("browser_panel") or "").strip()
            return self.async_create_entry(data={**({CONF_BASE_URL: url} if url else {}),
                                                 **({"browser_panel": panel} if panel else {})})
        current = self.config_entry.options.get(CONF_BASE_URL, "")
        from .bridge import webhook_url

        return self.async_show_form(
            step_id="init", description_placeholders={"bridge_url": webhook_url(self.hass, self.config_entry)},
            data_schema=vol.Schema({
                vol.Optional(CONF_BASE_URL, description={"suggested_value": current}): str,
                vol.Optional("browser_panel", description={
                    "suggested_value": self.config_entry.options.get("browser_panel", "")}): str,
            }),
        )
