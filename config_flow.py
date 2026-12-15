"""Config flow for the USEP integration — zero-configuration setup."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

from .const import DOMAIN


class USEPConfigFlow(ConfigFlow, domain=DOMAIN):
    """
    One-step setup: the integration needs no user input.
    Clicking Submit creates the entry and all sensors. A second instance is
    blocked by "single_config_entry" in manifest.json.
    """

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()

        if user_input is not None:
            return self.async_create_entry(
                title="USEP — Singapore Electricity Price",
                data={},
            )

        # Empty confirmation form (no fields to fill in)
        return self.async_show_form(step_id="user")
