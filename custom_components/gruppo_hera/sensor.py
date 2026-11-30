"""Sensor platform for Gruppo Hera integration."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import logging

from homeassistant.components.sensor import (
    SensorEntity,
    SensorEntityDescription,
    SensorDeviceClass,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER

# Common date field names returned by the Hera bills API, in priority order
_BILL_DATE_FIELDS = ("emissionDate", "date", "issueDate", "dueDate", "billDate", "created")


def _latest_bill(bills: list) -> dict:
    """Return the most recent bill by sorting on the first recognised date field."""
    for field in _BILL_DATE_FIELDS:
        if bills and field in bills[0]:
            return max(bills, key=lambda b: b.get(field, ""))
    return bills[0]

_LOGGER = logging.getLogger(__name__)


@dataclass
class GruppoHeraSensorDescription(SensorEntityDescription):
    """Describes Gruppo Hera sensor."""
    contract_id: str | None = None
    band: str | None = None


_SERVICE_LABELS = {
    "ELECTRIC": "Luce",
    "GAS": "Gas",
    "WATER": "Acqua",
}

_ICON_BY_KEY_AND_SERVICE = {
    ("total_consumption", "ELECTRIC"): "mdi:lightning-bolt",
    ("total_consumption", "GAS"): "mdi:fire",
    ("total_consumption", "WATER"): "mdi:water",
    ("consumption_f0", "ELECTRIC"): "mdi:flash",
    ("consumption_f1", "ELECTRIC"): "mdi:weather-sunny",
    ("consumption_f2", "ELECTRIC"): "mdi:weather-sunset",
    ("consumption_f3", "ELECTRIC"): "mdi:weather-night",
    ("average_daily", "ELECTRIC"): "mdi:chart-line",
    ("average_daily", "GAS"): "mdi:chart-line",
    ("average_daily", "WATER"): "mdi:chart-line",
    ("last_bill_amount", "BILLS"): "mdi:receipt-text-outline",
}


def _service_label(service_type: str) -> str:
    """Return a human-friendly Italian label for a service type."""
    return _SERVICE_LABELS.get(service_type, service_type.capitalize())


def _resolve_icon(key: str, service_type: str) -> str:
    """Return an appropriate MDI icon for the sensor key and service type."""
    if (key, service_type) in _ICON_BY_KEY_AND_SERVICE:
        return _ICON_BY_KEY_AND_SERVICE[(key, service_type)]
    if key == "last_bill_amount":
        return "mdi:receipt-text-outline"
    if key == "average_daily":
        return "mdi:chart-line"
    return "mdi:lightning-bolt"


SENSOR_DESCRIPTIONS = [
    GruppoHeraSensorDescription(
        key="total_consumption",
        name="Consumo Totale",
        native_unit_of_measurement="kWh",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        icon="mdi:lightning-bolt",
    ),
    GruppoHeraSensorDescription(
        key="consumption_f0",
        name="Consumo F0",
        native_unit_of_measurement="kWh",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        band="F0",
        icon="mdi:flash",
    ),
    GruppoHeraSensorDescription(
        key="consumption_f1",
        name="Consumo F1",
        native_unit_of_measurement="kWh",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        band="F1",
        icon="mdi:weather-sunny",
    ),
    GruppoHeraSensorDescription(
        key="consumption_f2",
        name="Consumo F2",
        native_unit_of_measurement="kWh",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        band="F2",
        icon="mdi:weather-sunset",
    ),
    GruppoHeraSensorDescription(
        key="consumption_f3",
        name="Consumo F3",
        native_unit_of_measurement="kWh",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        band="F3",
        icon="mdi:weather-night",
    ),
    GruppoHeraSensorDescription(
        key="average_daily",
        name="Consumo Medio Giornaliero",
        native_unit_of_measurement="kWh",
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:chart-line",
    ),
    GruppoHeraSensorDescription(
        key="last_bill_amount",
        name="Importo Ultima Bolletta",
        native_unit_of_measurement="EUR",
        device_class=SensorDeviceClass.MONETARY,
        icon="mdi:receipt-text-outline",
    ),
]

_DESCRIPTIONS: dict[str, GruppoHeraSensorDescription] = {
    d.key: d for d in SENSOR_DESCRIPTIONS
}


def _build_sensors_for_contracts(contracts: list, coordinator) -> list[GruppoHeraSensor]:
    """Build consumption sensors for the given list of contracts."""
    sensors: list[GruppoHeraSensor] = []
    usage_map = coordinator.data.get("usage", {}) if coordinator.data else {}

    for contract in contracts:
        contract_id = contract.get("id")
        profile_id = contract.get("profileId")
        service_type = contract.get("serviceType", "UNKNOWN")
        address = contract.get("supplyAddress", "Unknown")

        usage_data = usage_map.get(contract_id, {})
        usage_list = usage_data.get("list", []) if usage_data else []
        if not usage_list:
            _LOGGER.debug(f"No usage data for contract {contract_id}")

        latest_usage = usage_list[0] if usage_list else None

        total_value = latest_usage.get("totalUsage", 0) if latest_usage else 0
        sensors.append(
            GruppoHeraSensor(
                coordinator,
                _DESCRIPTIONS["total_consumption"],
                contract_id,
                service_type,
                address,
                total_value,
                profile_id=profile_id,
            )
        )

        reads = latest_usage.get("reads", []) if latest_usage else []
        reads_by_band = {r.get("type"): r for r in reads}
        for band in ("F0", "F1", "F2", "F3"):
            if band in reads_by_band:
                sensors.append(
                    GruppoHeraSensor(
                        coordinator,
                        _DESCRIPTIONS[f"consumption_{band.lower()}"],
                        contract_id,
                        service_type,
                        address,
                        reads_by_band[band].get("value", 0),
                        band,
                        profile_id=profile_id,
                    )
                )

        avg_value = latest_usage.get("averageUsage", 0) if latest_usage else 0
        sensors.append(
            GruppoHeraSensor(
                coordinator,
                _DESCRIPTIONS["average_daily"],
                contract_id,
                service_type,
                address,
                avg_value,
                profile_id=profile_id,
            )
        )

    return sensors


def _build_bill_sensors(coordinator) -> list[GruppoHeraSensor]:
    """Build last-bill sensors (per-profile when multiple profiles exist)."""
    sensors: list[GruppoHeraSensor] = []
    data = coordinator.data or {}
    bills_by_profile = data.get("bills_by_profile", {})
    bill_desc = _DESCRIPTIONS["last_bill_amount"]

    if len(bills_by_profile) > 1:
        for pid, profile_bills in bills_by_profile.items():
            if profile_bills:
                latest_bill = _latest_bill(profile_bills)
                sensors.append(
                    GruppoHeraSensor(
                        coordinator,
                        bill_desc,
                        None,
                        "BILLS",
                        "All Bills",
                        latest_bill.get("amount", 0),
                        profile_id=pid,
                    )
                )
    else:
        bills = data.get("bills", [])
        if bills:
            latest_bill = _latest_bill(bills)
            sensors.append(
                GruppoHeraSensor(
                    coordinator,
                    bill_desc,
                    None,
                    "BILLS",
                    "All Bills",
                    latest_bill.get("amount", 0),
                )
            )

    return sensors


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities
):
    """Set up sensors based on a config entry."""
    coordinator = hass.data[DOMAIN][entry.entry_id]

    contracts = (coordinator.data or {}).get("contracts", [])
    sensors = _build_sensors_for_contracts(contracts, coordinator) + _build_bill_sensors(coordinator)
    known_unique_ids = {s._attr_unique_id for s in sensors}

    async_add_entities(sensors, update_before_add=True)

    def _async_sync_entities() -> None:
        """Dynamically add sensors when new contracts or profiles appear on refresh."""
        current_contracts = (coordinator.data or {}).get("contracts", [])
        candidate_sensors = (
            _build_sensors_for_contracts(current_contracts, coordinator)
            + _build_bill_sensors(coordinator)
        )
        new_entities = [s for s in candidate_sensors if s._attr_unique_id not in known_unique_ids]
        if new_entities:
            known_unique_ids.update(s._attr_unique_id for s in new_entities)
            async_add_entities(new_entities)

    entry.async_on_unload(coordinator.async_add_listener(_async_sync_entities))


class GruppoHeraSensor(CoordinatorEntity, SensorEntity):
    """Representation of a Gruppo Hera sensor."""

    def __init__(
        self,
        coordinator,
        description: GruppoHeraSensorDescription,
        contract_id: str | None,
        service_type: str,
        address: str,
        native_value: float,
        band: str | None = None,
        profile_id: str | None = None,
    ):
        """Initialize the sensor."""
        super().__init__(coordinator)
        
        self.entity_description = description
        self.contract_id = contract_id
        self.service_type = service_type
        self.address = address
        self.band = band
        self.profile_id = profile_id
        
        # Customize entity name based on contract / profile
        label = _service_label(service_type)
        if contract_id:
            self._attr_name = f"{label} {contract_id} - {description.name}"
            self._attr_unique_id = f"{contract_id}_{description.key}"
        elif profile_id:
            self._attr_name = f"Bollette {profile_id} - {description.name}"
            self._attr_unique_id = f"bills_{profile_id}_{description.key}"
        else:
            self._attr_name = f"Bollette - {description.name}"
            self._attr_unique_id = f"bills_{description.key}"

        # Group all entities of the same customer code (profile_id) under one device
        if profile_id:
            device_identifier = f"profile_{profile_id}"
            device_name = f"Gruppo Hera ({profile_id})"
            device_model = "Codice Cliente"
        elif contract_id:
            device_identifier = contract_id
            device_name = f"Gruppo Hera {label} ({contract_id})"
            device_model = label
        else:
            device_identifier = "bills"
            device_name = "Gruppo Hera Bollette"
            device_model = "Bollette"

        self._attr_icon = _resolve_icon(description.key, service_type)
        self._attr_native_value = native_value

        # Ensure correct units & device_class for non-electric utilities
        if service_type == "GAS":
            if description.key == "total_consumption" or description.key.startswith("consumption_"):
                self._attr_native_unit_of_measurement = "m³"
                self._attr_device_class = SensorDeviceClass.GAS
            elif description.key == "average_daily":
                self._attr_native_unit_of_measurement = "m³"
        elif service_type == "WATER":
            if description.key == "total_consumption" or description.key.startswith("consumption_"):
                self._attr_native_unit_of_measurement = "m³"
                water_dc = getattr(SensorDeviceClass, "WATER", None)
                if water_dc is not None:
                    self._attr_device_class = water_dc
            elif description.key == "average_daily":
                self._attr_native_unit_of_measurement = "m³"

        # Device info
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device_identifier)},
            name=device_name,
            manufacturer=MANUFACTURER,
            model=device_model,
            suggested_area=address[:30] if address and address != "All Bills" else None,
        )

    @property
    def extra_state_attributes(self):
        """Return extra state attributes for contracts, usage periods, and bills."""
        attrs = {}
        if self.profile_id:
            attrs["profile_id"] = self.profile_id

        if self.contract_id:
            attrs["contract_id"] = self.contract_id
            contracts = self.coordinator.data.get("contracts", [])
            contract = next((c for c in contracts if c.get("id") == self.contract_id), None)
            if contract:
                meters = contract.get("meters") or []
                pod = contract.get("pod") or (meters[0].get("pod") if meters else None)
                if pod:
                    attrs["pod"] = pod
                if contract.get("status"):
                    attrs["contract_status"] = contract.get("status")
                supply_addr = contract.get("supplyAddress") or contract.get("deliveryAddress")
                if supply_addr:
                    attrs["supply_address"] = supply_addr

            usage_data = self.coordinator.data.get("usage", {}).get(self.contract_id, {})
            usage_list = usage_data.get("list", []) if usage_data else []
            if usage_list:
                latest_usage = usage_list[0]
                if latest_usage.get("usageFromDate"):
                    attrs["period_from"] = latest_usage.get("usageFromDate")
                if latest_usage.get("usageToDate"):
                    attrs["period_to"] = latest_usage.get("usageToDate")
                if latest_usage.get("readType"):
                    attrs["read_type"] = latest_usage.get("readType")
                if self.entity_description.key == "total_consumption":
                    attrs["monthly_history"] = [
                        {
                            "from": item.get("usageFromDate"),
                            "to": item.get("usageToDate"),
                            "total": item.get("totalUsage"),
                            "average": item.get("averageUsage"),
                            "read_type": item.get("readType"),
                        }
                        for item in usage_list
                    ]
        elif self.entity_description.key == "last_bill_amount":
            if self.profile_id:
                bills = self.coordinator.data.get("bills_by_profile", {}).get(self.profile_id, [])
            else:
                bills = self.coordinator.data.get("bills", [])
            if bills:
                latest = _latest_bill(bills)
                bill_id = latest.get("id") or latest.get("documentId")
                if bill_id:
                    attrs["bill_id"] = bill_id
                if latest.get("paymentStatus"):
                    attrs["payment_status"] = latest.get("paymentStatus")
                for field in _BILL_DATE_FIELDS:
                    if latest.get(field):
                        attrs["emission_date"] = latest.get(field)
                        break

        return attrs or None

    @property
    def native_value(self):
        """Return the state of the sensor."""
        # Get latest usage data
        if self.contract_id:
            usage_data = self.coordinator.data.get("usage", {}).get(self.contract_id, {})
            # Handle API response format: {list: [...]}
            usage_list = usage_data.get("list", []) if usage_data else []
            
            if usage_list:
                latest_usage = usage_list[0]
                
                if self.band:
                    # Return specific band value
                    reads = latest_usage.get("reads", [])
                    reads_by_band = {r.get("type"): r for r in reads}
                    return reads_by_band.get(self.band, {}).get("value", 0)
                elif self.entity_description.key == "total_consumption":
                    return latest_usage.get("totalUsage", 0)
                elif self.entity_description.key == "average_daily":
                    return latest_usage.get("averageUsage", 0)
        
        # For bill sensor
        if self.entity_description.key == "last_bill_amount":
            if self.profile_id:
                bills = self.coordinator.data.get("bills_by_profile", {}).get(self.profile_id, [])
            else:
                bills = self.coordinator.data.get("bills", [])
            if bills:
                return _latest_bill(bills).get("amount", 0)
        
        return self._attr_native_value

    @property
    def available(self):
        """Return True if entity is available and its contract is still active."""
        if not self.coordinator.last_update_success:
            return False
        if self.contract_id and self.coordinator.data:
            contracts = self.coordinator.data.get("contracts")
            if contracts:
                return any(c.get("id") == self.contract_id for c in contracts)
        return True
