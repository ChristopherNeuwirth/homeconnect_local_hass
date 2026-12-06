"""Tests for number entity."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING

from custom_components.homeconnect_ws.coordinator import MEAT_PROBE_SETPOINT, OVEN_SETPOINT
from homeassistant.components.number import (
    ATTR_MAX,
    ATTR_MIN,
    ATTR_STEP,
    ATTR_VALUE,
    SERVICE_SET_VALUE,
)
from homeassistant.components.number import DOMAIN as NUMBER_DOMAIN
from homeassistant.const import ATTR_ENTITY_ID, ATTR_FRIENDLY_NAME
from homeconnect_websocket.message import Action, Message

from . import setup_config_entry
from .const import CONFIG_ENTRIES, ENTITY_DESCRIPTIONS

if TYPE_CHECKING:
    import pytest
    from homeassistant.core import HomeAssistant
    from homeconnect_websocket.testutils import MockAppliance


async def test_setup(
    hass: HomeAssistant,
    mock_appliance: MockAppliance,
    patch_entity_description: None,
) -> None:
    """Test setting up entity."""
    assert await setup_config_entry(hass, CONFIG_ENTRIES[0])

    state = hass.states.get("number.fake_brand_homeappliance_number")
    assert state
    assert state.name == "Fake_brand HomeAppliance Number"
    assert state.attributes[ATTR_FRIENDLY_NAME] == "Fake_brand HomeAppliance Number"
    assert state.attributes[ATTR_MIN] == 0
    assert state.attributes[ATTR_MAX] == 20
    assert state.attributes[ATTR_STEP] == 2


async def test_update(
    hass: HomeAssistant,
    mock_appliance: MockAppliance,
    patch_entity_description: None,
) -> None:
    """Test updating entity."""
    entity_id = "number.fake_brand_homeappliance_number"
    assert await setup_config_entry(hass, CONFIG_ENTRIES[0])

    await mock_appliance.entities["Test.Number"].update({"value": 0})
    await hass.async_block_till_done()

    state = hass.states.get(entity_id)
    assert state
    assert state.state == "0"

    await mock_appliance.entities["Test.Number"].update({"value": 10})
    await hass.async_block_till_done()

    state = hass.states.get(entity_id)
    assert state.state == "10"

    await mock_appliance.entities["Test.Number"].update({"min": 10, "max": 50, "stepSize": 5})
    await hass.async_block_till_done()

    state = hass.states.get(entity_id)
    assert state.attributes[ATTR_MIN] == 10
    assert state.attributes[ATTR_MAX] == 50
    assert state.attributes[ATTR_STEP] == 5


async def test_set_value(
    hass: HomeAssistant,
    mock_appliance: MockAppliance,
    patch_entity_description: None,
) -> None:
    """Test setting a value."""
    entity_id = "number.fake_brand_homeappliance_number"
    assert await setup_config_entry(hass, CONFIG_ENTRIES[0])

    await hass.services.async_call(
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        {ATTR_ENTITY_ID: entity_id, ATTR_VALUE: "2"},
        blocking=True,
    )
    mock_appliance.session.send_sync.assert_awaited_once_with(
        Message(
            resource="/ro/values",
            action=Action.POST,
            data={"uid": 204, "value": 2},
        )
    )


async def test_ready_oven_temperature_reselects_current_program(
    hass: HomeAssistant,
    mock_appliance: MockAppliance,
    patch_entity_description: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Change the actual setpoint by reselecting, without an active program command."""
    monkeypatch.setitem(mock_appliance.info, "vib", "HB876G8B6")
    monkeypatch.setitem(
        mock_appliance.status, "BSH.Common.Status.OperationState", SimpleNamespace(value="Ready")
    )
    temperature = mock_appliance.options["Test.Option1"]
    monkeypatch.setattr(temperature, "_name", OVEN_SETPOINT)
    await temperature.update({"min": 30, "max": 300})
    probe_setpoint = mock_appliance.options["Test.Option2"]
    monkeypatch.setattr(probe_setpoint, "_name", MEAT_PROBE_SETPOINT)
    await probe_setpoint.update({"value": 60})
    monkeypatch.setitem(
        ENTITY_DESCRIPTIONS,
        "number",
        [replace(ENTITY_DESCRIPTIONS["number"][0], entity="Test.Option1")],
    )
    assert await setup_config_entry(hass, CONFIG_ENTRIES[0])
    await mock_appliance.entities["Test.SelectedProgram"].update({"value": 501})

    await hass.services.async_call(
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        {ATTR_ENTITY_ID: "number.fake_brand_homeappliance_number", ATTR_VALUE: 180},
        blocking=True,
    )

    mock_appliance.session.send_sync.assert_awaited_once_with(
        Message(
            resource="/ro/selectedProgram",
            action=Action.POST,
            data={"program": 501, "options": [{"uid": 401, "value": 180}]},
        )
    )
    await temperature.update({"value": 180})
    await hass.async_block_till_done()
    assert float(hass.states.get("number.fake_brand_homeappliance_number").state) == 180
