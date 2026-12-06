"""Home Connect Coordinator."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

from homeassistant.const import CONF_DEVICE_ID, CONF_HOST
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeconnect_websocket import (
    AllreadyConnectedError,
    ConnectionFailedError,
    ConnectionState,
    DeviceDescription,
    HCHandshakeError,
    HomeAppliance,
)
from homeconnect_websocket.entities import Access

from .const import CONF_AES_IV, CONF_PSK, MAX_RECONECT_TIME

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeconnect_websocket.entities import Program

    from . import HCConfigEntry

_LOGGER = logging.getLogger(__name__)
OVEN_MODEL = "HB876G8B6"
OVEN_SETPOINT = "Cooking.Oven.Option.SetpointTemperature"
MEAT_PROBE_SETPOINT = "Cooking.Oven.Option.MeatProbeTemperature"
MEAT_PROBE_PLUGGED = "Cooking.Oven.Status.MeatprobePlugged"
type ProgramOptions = dict[int, str | int | float | bool]


class HomeConnectCoordinator(DataUpdateCoordinator):
    """My custom coordinator."""

    config_entry: HCConfigEntry
    appliance: HomeAppliance
    _connecting: bool = True
    _reconnecting: bool = False
    connected: bool = False

    def __init__(
        self, hass: HomeAssistant, config_entry: HCConfigEntry, description: DeviceDescription
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            # Name of the data. For logging purposes.
            name=description["info"]["model"],
            config_entry=config_entry,
            always_update=True,
        )

        self.appliance = HomeAppliance(
            description=description,
            host=config_entry.data[CONF_HOST],
            app_name="Homeassistant",
            app_id=config_entry.data[CONF_DEVICE_ID],
            psk64=config_entry.data[CONF_PSK],
            iv64=config_entry.data.get(CONF_AES_IV, None),
            connection_callback=self._connection_state_callback,
        )
        self.program_descriptions = {
            program["uid"]: program for program in description.get("program", [])
        }
        self.disconnect_time = time.time()
        if not self.appliance.info:
            msg = "Appliance has no device info"
            raise ConfigEntryError(msg)

    @property
    def uses_oven_program_options(self) -> bool:
        """Whether this oven needs explicit options in local program commands."""
        return self.appliance.info.get("vib") == OVEN_MODEL

    def program_options(
        self, program: Program, overrides: ProgramOptions | None = None
    ) -> ProgramOptions | None:
        """Build the options accepted by this oven, leaving other appliances to the library."""
        if not self.uses_oven_program_options:
            return overrides

        options = dict(overrides or {})
        probe = self.appliance.status.get(MEAT_PROBE_PLUGGED)
        probe_plugged = probe is not None and probe.value is True
        for option in self.program_descriptions.get(program.uid, {}).get("options", []):
            uid = option["refUID"]
            entity = self.appliance.entities_uid[uid]
            if entity.name == MEAT_PROBE_SETPOINT and not probe_plugged:
                continue
            if entity.access != Access.READ_WRITE or uid in options:
                continue
            value = entity.value_shadow
            if value is None and entity.name == OVEN_SETPOINT and "default" in option:
                value = int(option["default"])
            if value is not None:
                options[uid] = value
        return options

    async def close(self) -> None:
        self._connecting = False
        await self.appliance.close()

    async def _async_setup(self) -> None:
        self.config_entry.async_create_background_task(
            self.hass, self._connect(), f"homeconnect_ws_{self.name}"
        )

    async def _connect(self) -> None:
        self.logger.debug("Connecting to %s", self.appliance.info.get("vib"))
        first_failure = True
        while self._connecting:
            try:
                await self.appliance.connect()
                if self.appliance.session.connected:
                    self.connected = True  # FIX
                    self.async_set_updated_data(None)  # FIX
                    return
            except (ConnectionFailedError, HCHandshakeError):
                await self.appliance.close()
                msg = f"Can't connect to {self.config_entry.data[CONF_HOST]}, retrying"
                if first_failure:
                    self.logger.error(msg)  # noqa: TRY400
                    first_failure = False  # first_failure_fix
                else:
                    self.logger.debug(msg)
            except AllreadyConnectedError:
                await self.appliance.close()
                msg = f"Allready connected to {self.config_entry.data[CONF_HOST]}"
                self.logger.error(msg)  # noqa: TRY400
                return
            except Exception:
                await self.appliance.close()
                msg = f"Can't connect to {self.config_entry.data[CONF_HOST]}"
                self.logger.exception(msg)

    async def _async_update_data(self) -> None:
        return None

    async def _connection_state_callback(self, event: ConnectionState) -> None:
        if event == ConnectionState.RECONNECTING:
            if not self._reconnecting:
                self._reconnecting = True
                reconnect_timeout = int(self.hass.loop.time()) + MAX_RECONECT_TIME
                self.hass.loop.call_at(reconnect_timeout, self._connection_reconnect_callback)

        elif event == ConnectionState.CONNECTED:
            self.connected = True
            if self._reconnecting:
                self.logger.debug("Reconnected to %s", self.appliance.info.get("vib"))
                self._reconnecting = False

        elif event == ConnectionState.CLOSED:
            self.connected = False

        self.async_set_updated_data(None)

    def _connection_reconnect_callback(self) -> None:
        if not self.appliance.session.connected:
            self.connected = False
            self.async_set_updated_data(None)
