"""
USEP sensor platform.

Creates 16 sensor entities from the coordinator data.
All sensors belong to a single service device: "USEP — Singapore Electricity Price".
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import ATTRIBUTION, DOMAIN, UNIT_MW, UNIT_MWH
from .coordinator import USEPConfigEntry, USEPCoordinator

# Big chart/table attributes are for live dashboards only. Keeping them out
# of the recorder avoids ~13 KB database writes ~96 times a day (the
# recorder's per-state limit is 16 KB).
UNRECORDED_ATTRIBUTES = frozenset({
    "chart_data_usep",
    "chart_data_demand",
    "chart_data_solar",
    "forecast_table",
    "chart_data_usep_tomorrow",
    "forecast_table_tomorrow",
})


@dataclass(frozen=True, kw_only=True)
class USEPSensorDescription(SensorEntityDescription):
    """Extends SensorEntityDescription with USEP-specific fields."""

    data_key: str = ""
    extra_keys: tuple[str, ...] = ()


SENSORS: tuple[USEPSensorDescription, ...] = (
    # ── Price sensors ─────────────────────────────────────────────────────────
    USEPSensorDescription(
        key="current_usep",
        data_key="current_usep",
        name="USEP Current",
        icon="mdi:lightning-bolt",
        native_unit_of_measurement=UNIT_MWH,
        state_class=SensorStateClass.MEASUREMENT,
        extra_keys=("current_period", "current_demand", "current_solar",
                    "current_is_forecast", "current_settled", "data_status",
                    "current_usep_raw", "current_tpc_status"),
    ),
    USEPSensorDescription(
        key="next_usep",
        data_key="next_usep",
        name="USEP Next Period",
        icon="mdi:lightning-bolt-circle",
        native_unit_of_measurement=UNIT_MWH,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    USEPSensorDescription(
        key="peak_usep_forecast",
        data_key="peak_usep_forecast",
        name="USEP Peak Forecast",
        icon="mdi:chart-line",
        native_unit_of_measurement=UNIT_MWH,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    USEPSensorDescription(
        key="peak_usep_today",
        data_key="peak_usep_today",
        name="USEP Peak Today",
        icon="mdi:chart-bar",
        native_unit_of_measurement=UNIT_MWH,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    USEPSensorDescription(
        key="lowest_usep_today",
        data_key="lowest_usep_today",
        name="USEP Lowest Today",
        icon="mdi:arrow-down-box",
        native_unit_of_measurement=UNIT_MWH,
        state_class=SensorStateClass.MEASUREMENT,
        extra_keys=("lowest_usep_today_period", "lowest_usep_today_dt"),
    ),
    USEPSensorDescription(
        key="lowest_forecast_usep",
        data_key="lowest_forecast_usep",
        name="USEP Lowest Forecast",
        icon="mdi:arrow-down-circle",
        native_unit_of_measurement=UNIT_MWH,
        state_class=SensorStateClass.MEASUREMENT,
        extra_keys=("lowest_forecast_period", "lowest_forecast_dt"),
    ),
    # ── TPC (Temporary Price Cap) sensor ─────────────────────────────────────
    # State: "Capped" / "Not Capped" / "Unknown". EMC's own flag once the
    # current period has settled; our implied-MAP estimate before that.
    # map_check: how well the implied-MAP model reproduces EMC's own MAP.
    USEPSensorDescription(
        key="tpc_status",
        data_key="current_tpc_status",
        name="USEP TPC Status",
        icon="mdi:shield-alert-outline",
        extra_keys=("current_usep_raw", "current_implied_map",
                    "current_mapt", "current_tpc_method", "current_is_forecast",
                    "map_check"),
    ),
    # ── Grid sensors ──────────────────────────────────────────────────────────
    USEPSensorDescription(
        key="current_demand",
        data_key="current_demand",
        name="Grid Demand",
        icon="mdi:transmission-tower",
        native_unit_of_measurement=UNIT_MW,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    USEPSensorDescription(
        key="current_solar",
        data_key="current_solar",
        name="Solar Generation",
        icon="mdi:solar-power",
        native_unit_of_measurement=UNIT_MW,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    # ── Period / status sensors ───────────────────────────────────────────────
    USEPSensorDescription(
        key="current_period",
        data_key="current_period",
        name="USEP Current Period",
        icon="mdi:clock-outline",
    ),
    USEPSensorDescription(
        key="data_status",
        data_key="data_status",
        name="USEP Data Status",
        icon="mdi:database-clock",
        extra_keys=("data_confirmed", "current_is_forecast", "current_settled",
                    "confirm_method", "fetch_attempts", "settled_seen_at",
                    "last_fetch_success", "last_fetch_attempt", "last_updated"),
    ),
    # ── Forecast data sensor ──────────────────────────────────────────────────
    # State = number of periods loaded.
    # Attributes carry the full dataset for Lovelace charts and tables.
    USEPSensorDescription(
        key="forecast_data",
        data_key="forecast_table",   # state = len(forecast_table)
        name="USEP Forecast Data",
        icon="mdi:database",
        extra_keys=(
            "chart_data_usep", "chart_data_demand", "chart_data_solar",
            "forecast_table", "periods_total", "periods_forecast",
            "last_updated", "last_fetch_success", "data_status",
        ),
    ),
    # ── Tomorrow forecast sensors (value=12, available after noon SGT) ────────
    USEPSensorDescription(
        key="peak_usep_tomorrow",
        data_key="peak_usep_tomorrow",
        name="USEP Peak Tomorrow",
        icon="mdi:chart-line-variant",
        native_unit_of_measurement=UNIT_MWH,
        state_class=SensorStateClass.MEASUREMENT,
        extra_keys=("peak_usep_tomorrow_period", "peak_usep_tomorrow_dt", "tomorrow_available"),
    ),
    USEPSensorDescription(
        key="lowest_usep_tomorrow",
        data_key="lowest_usep_tomorrow",
        name="USEP Lowest Tomorrow",
        icon="mdi:arrow-down-bold-box",
        native_unit_of_measurement=UNIT_MWH,
        state_class=SensorStateClass.MEASUREMENT,
        extra_keys=("lowest_usep_tomorrow_period", "lowest_usep_tomorrow_dt", "tomorrow_available"),
    ),
    USEPSensorDescription(
        key="avg_usep_tomorrow",
        data_key="avg_usep_tomorrow",
        name="USEP Average Tomorrow",
        icon="mdi:chart-bell-curve",
        native_unit_of_measurement=UNIT_MWH,
        state_class=SensorStateClass.MEASUREMENT,
        extra_keys=("tomorrow_available", "periods_tomorrow"),
    ),
    USEPSensorDescription(
        key="forecast_data_tomorrow",
        data_key="forecast_table_tomorrow",   # state = len(forecast_table_tomorrow)
        name="USEP Forecast Data Tomorrow",
        icon="mdi:database-arrow-right",
        extra_keys=(
            "chart_data_usep_tomorrow", "forecast_table_tomorrow",
            "periods_tomorrow", "tomorrow_available",
        ),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: USEPConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up USEP sensors from a config entry."""
    coordinator = entry.runtime_data
    async_add_entities(USEPSensor(coordinator, desc) for desc in SENSORS)


class USEPSensor(CoordinatorEntity[USEPCoordinator], SensorEntity):
    """A single USEP sensor entity backed by the coordinator."""

    entity_description: USEPSensorDescription
    _attr_attribution = ATTRIBUTION
    _attr_has_entity_name = True
    _unrecorded_attributes = UNRECORDED_ATTRIBUTES

    def __init__(
        self,
        coordinator: USEPCoordinator,
        description: USEPSensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{DOMAIN}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, "usep_emc")},
            name="USEP — Singapore Electricity Price",
            manufacturer="Energy Market Company (EMC)",
            model="NEMS Real-Time Prices",
            configuration_url="https://www.nems.emcsg.com/nems-prices",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def native_value(self) -> Any:
        if not self.coordinator.data:
            return None

        # forecast_data / forecast_data_tomorrow: state is the count of loaded periods
        if self.entity_description.key in ("forecast_data", "forecast_data_tomorrow"):
            table = self.coordinator.data.get(self.entity_description.data_key) or []
            return len(table)

        return self.coordinator.data.get(self.entity_description.data_key)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        if not self.coordinator.data:
            return {}
        return {
            key: self.coordinator.data.get(key)
            for key in self.entity_description.extra_keys
        }
