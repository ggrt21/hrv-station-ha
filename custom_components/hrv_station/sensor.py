"""Sensors: HRV Station (climate, state, peak, schedule) and energy monitor."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import logging
from typing import Any

from homeassistant.components.sensor import (
    DOMAIN as SENSOR_DOMAIN,
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfPower,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import KIND_ENERGY, RUNNING_OPTIONS
from .coordinator import HrvStationConfigEntry, HrvStationCoordinator
from .entity import HrvStationEntity

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class HrvSensorDescription(SensorEntityDescription):
    """A sensor read from one /state field."""

    field: str
    object_id: str
    # Energy monitor: unavailable while the device reports pzem_ok false.
    needs_meter: bool = False


SENSORS: tuple[HrvSensorDescription, ...] = (
    HrvSensorDescription(
        key="indoor_temperature",
        object_id="indoor_temperature",
        field="indoor_temp_c",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    HrvSensorDescription(
        key="indoor_humidity",
        object_id="indoor_humidity",
        field="indoor_rh",
        device_class=SensorDeviceClass.HUMIDITY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
    ),
    HrvSensorDescription(
        key="outdoor_temperature",
        object_id="outdoor_temperature",
        field="outdoor_temp_c",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    HrvSensorDescription(key="hrv_state", object_id="hrv_state", field="hrv_state"),
    HrvSensorDescription(key="hrv_reason", object_id="hrv_reason", field="reason"),
    HrvSensorDescription(key="peak", object_id="peak", field="peak"),
    HrvSensorDescription(key="schedule", object_id="schedule", field="schedule"),
    HrvSensorDescription(
        key="boost_left",
        object_id="boost_left",
        field="boost_left_min",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
    ),
    HrvSensorDescription(
        key="running",
        object_id="running",
        field="running",
        device_class=SensorDeviceClass.ENUM,
        options=RUNNING_OPTIONS,
    ),
    HrvSensorDescription(
        key="firmware",
        object_id="firmware",
        field="fw",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    HrvSensorDescription(
        key="last_command",
        object_id="last_command",
        field="last_command",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


ENERGY_SENSORS: tuple[HrvSensorDescription, ...] = (
    HrvSensorDescription(
        key="voltage",
        object_id="voltage",
        field="voltage",
        needs_meter=True,
        device_class=SensorDeviceClass.VOLTAGE,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    HrvSensorDescription(
        key="current",
        object_id="current",
        field="current",
        needs_meter=True,
        device_class=SensorDeviceClass.CURRENT,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
    ),
    HrvSensorDescription(
        key="power",
        object_id="power",
        field="power",
        needs_meter=True,
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
    ),
    HrvSensorDescription(
        key="energy",
        object_id="energy",
        field="energy_wh",
        needs_meter=True,
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
        suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        state_class=SensorStateClass.TOTAL_INCREASING,
        suggested_display_precision=2,
    ),
    HrvSensorDescription(
        key="frequency",
        object_id="frequency",
        field="frequency",
        needs_meter=True,
        device_class=SensorDeviceClass.FREQUENCY,
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    HrvSensorDescription(
        key="power_factor",
        object_id="power_factor",
        field="pf",
        needs_meter=True,
        device_class=SensorDeviceClass.POWER_FACTOR,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
    ),
    HrvSensorDescription(
        key="rssi",
        object_id="wifi_signal",
        field="rssi",
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    HrvSensorDescription(
        key="firmware",
        object_id="firmware",
        field="fw",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HrvStationConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors."""
    coordinator = entry.runtime_data
    descriptions = ENERGY_SENSORS if coordinator.kind == KIND_ENERGY else SENSORS
    async_add_entities(HrvStationSensor(coordinator, desc) for desc in descriptions)


class HrvStationSensor(HrvStationEntity, SensorEntity):
    """One /state field."""

    entity_description: HrvSensorDescription

    def __init__(
        self, coordinator: HrvStationCoordinator, description: HrvSensorDescription
    ) -> None:
        super().__init__(
            coordinator, SENSOR_DOMAIN, description.key, description.object_id
        )
        self.entity_description = description
        self._unknown_logged: set[str] = set()

    @property
    def available(self) -> bool:
        """Energy values are unavailable while the meter does not answer."""
        if not super().available:
            return False
        if self.entity_description.needs_meter:
            return self._state.get("pzem_ok") is True
        return True

    @property
    def native_value(self) -> Any:
        """Field value; None (unknown) when the station sends null."""
        value = self._state.get(self.entity_description.field)
        if value is None:
            return None
        if self.entity_description.device_class == SensorDeviceClass.ENUM:
            value = str(value)
            if value in (self.entity_description.options or []):
                return value
            # Newer firmware value: show unknown, never raise. Log it once.
            if value not in self._unknown_logged:
                self._unknown_logged.add(value)
                _LOGGER.warning(
                    "%s: station sent %s=%r, not known to this version; "
                    "shown as unknown (update the integration)",
                    self.entity_id,
                    self.entity_description.field,
                    value,
                )
            return None
        return value

    @property
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        """The peak sensor lists the events the station holds."""
        if self.entity_description.key != "peak":
            return None
        peaks = self.coordinator.data.peaks
        if peaks is None:
            return None
        return {"accept": peaks.get("accept"), "events": peaks.get("events", [])}
