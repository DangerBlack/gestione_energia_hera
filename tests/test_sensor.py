"""Unit tests for sensor.py — all mocked, no real credentials needed."""
import sys
from unittest.mock import MagicMock

import pytest

import enum
from sys import modules as _sys_modules

# Grab the enum classes registered in conftest for assertions
_SensorDeviceClass = _sys_modules['homeassistant.components.sensor'].SensorDeviceClass
_SensorStateClass  = _sys_modules['homeassistant.components.sensor'].SensorStateClass

from gruppo_hera.const import DOMAIN
from gruppo_hera.sensor import (
    _DESCRIPTIONS,
    _latest_bill,
    SENSOR_DESCRIPTIONS,
    GruppoHeraSensor,
    async_setup_entry,
)


# ---------------------------------------------------------------------------
# _latest_bill
# ---------------------------------------------------------------------------

def test_latest_bill_sorted_by_date():
    bills = [
        {'id': 'jan', 'amount': 50.0, 'date': '2024-01-01'},
        {'id': 'mar', 'amount': 150.0, 'date': '2024-03-01'},
        {'id': 'feb', 'amount': 100.0, 'date': '2024-02-01'},
    ]
    assert _latest_bill(bills)['id'] == 'mar'


def test_latest_bill_sorted_by_issue_date():
    bills = [
        {'id': 'old', 'amount': 50.0, 'issueDate': '2023-12-01'},
        {'id': 'new', 'amount': 100.0, 'issueDate': '2024-06-01'},
    ]
    assert _latest_bill(bills)['id'] == 'new'


def test_latest_bill_fallback_to_first_when_no_date():
    bills = [
        {'id': 'first', 'amount': 50.0},
        {'id': 'second', 'amount': 100.0},
    ]
    assert _latest_bill(bills)['id'] == 'first'


def test_latest_bill_single_entry():
    bills = [{'id': 'only', 'amount': 75.0}]
    assert _latest_bill(bills)['id'] == 'only'


def test_latest_bill_date_takes_priority_over_issue_date():
    """'date' field has higher priority than 'issueDate' per _BILL_DATE_FIELDS order."""
    bills = [
        {'id': 'b1', 'date': '2024-06-01', 'issueDate': '2023-01-01'},
        {'id': 'b2', 'date': '2024-01-01', 'issueDate': '2025-01-01'},
    ]
    assert _latest_bill(bills)['id'] == 'b1'


# ---------------------------------------------------------------------------
# SENSOR_DESCRIPTIONS
# ---------------------------------------------------------------------------

def test_sensor_descriptions_unique_keys():
    keys = [d.key for d in SENSOR_DESCRIPTIONS]
    assert len(keys) == len(set(keys)), "Duplicate sensor description keys found"


def test_energy_sensors_have_kwh_unit():
    energy_sensors = [d for d in SENSOR_DESCRIPTIONS if d.key != 'last_bill_amount']
    for desc in energy_sensors:
        assert desc.native_unit_of_measurement == 'kWh', f"{desc.key} should use kWh"


def test_bill_sensor_uses_eur():
    bill = next(d for d in SENSOR_DESCRIPTIONS if d.key == 'last_bill_amount')
    assert bill.native_unit_of_measurement == 'EUR'


def test_average_daily_uses_measurement_state_class():
    avg = next(d for d in SENSOR_DESCRIPTIONS if d.key == 'average_daily')
    assert avg.state_class == _SensorStateClass.MEASUREMENT


def test_consumption_sensors_use_total_increasing():
    consumption_keys = {'total_consumption', 'consumption_f0', 'consumption_f1',
                        'consumption_f2', 'consumption_f3'}
    for desc in SENSOR_DESCRIPTIONS:
        if desc.key in consumption_keys:
            assert desc.state_class == _SensorStateClass.TOTAL_INCREASING, (
                f"{desc.key} should be TOTAL_INCREASING"
            )


# ---------------------------------------------------------------------------
# GruppoHeraSensor.native_value
# ---------------------------------------------------------------------------

def _make_coordinator(data: dict) -> MagicMock:
    coordinator = MagicMock()
    coordinator.data = data
    coordinator.last_update_success = True
    return coordinator


def _make_sensor(coordinator, description_key: str, contract_id=None,
                 service_type='ELECTRIC', band=None) -> GruppoHeraSensor:
    desc = next(d for d in SENSOR_DESCRIPTIONS if d.key == description_key)
    return GruppoHeraSensor(coordinator, desc, contract_id, service_type, 'Via Test', 0, band)


def test_native_value_total_consumption():
    data = {
        'usage': {'c1': {'list': [{'totalUsage': 300.0, 'averageUsage': 10.0, 'reads': []}]}},
        'bills': [],
        'contracts': [],
    }
    sensor = _make_sensor(_make_coordinator(data), 'total_consumption', contract_id='c1')
    assert sensor.native_value == 300.0


def test_native_value_band_f1():
    data = {
        'usage': {'c1': {'list': [{'totalUsage': 300.0, 'averageUsage': 10.0, 'reads': [
            {'type': 'F1', 'value': 180.0},
            {'type': 'F2', 'value': 120.0},
        ]}]}},
        'bills': [],
        'contracts': [],
    }
    sensor = _make_sensor(_make_coordinator(data), 'consumption_f1', contract_id='c1', band='F1')
    assert sensor.native_value == 180.0


def test_native_value_average_daily():
    data = {
        'usage': {'c1': {'list': [{'totalUsage': 300.0, 'averageUsage': 9.7, 'reads': []}]}},
        'bills': [],
        'contracts': [],
    }
    sensor = _make_sensor(_make_coordinator(data), 'average_daily', contract_id='c1')
    assert sensor.native_value == 9.7


def test_native_value_last_bill_amount():
    data = {
        'usage': {},
        'contracts': [],
        'bills': [
            {'id': 'b1', 'amount': 85.0, 'date': '2024-01-01'},
            {'id': 'b2', 'amount': 110.0, 'date': '2024-06-01'},
        ],
    }
    sensor = _make_sensor(_make_coordinator(data), 'last_bill_amount')
    assert sensor.native_value == 110.0


def test_native_value_returns_zero_when_no_usage():
    data = {'usage': {}, 'bills': [], 'contracts': []}
    sensor = _make_sensor(_make_coordinator(data), 'total_consumption', contract_id='c1')
    assert sensor.native_value == 0


def test_sensor_available_reflects_coordinator():
    coordinator = _make_coordinator({'usage': {}, 'bills': [], 'contracts': []})
    coordinator.last_update_success = False
    desc = next(d for d in SENSOR_DESCRIPTIONS if d.key == 'total_consumption')
    sensor = GruppoHeraSensor(coordinator, desc, 'c1', 'ELECTRIC', 'addr', 0)
    assert sensor.available is False


def test_native_value_last_bill_amount_per_profile():
    data = {
        'usage': {},
        'contracts': [],
        'bills': [],
        'bills_by_profile': {
            'cod_111': [{'id': 'b1', 'amount': 50.0, 'date': '2024-01-01'}],
            'cod_222': [{'id': 'b2', 'amount': 125.0, 'date': '2024-02-01'}],
        },
    }
    desc = next(d for d in SENSOR_DESCRIPTIONS if d.key == 'last_bill_amount')
    sensor = GruppoHeraSensor(
        _make_coordinator(data), desc, None, 'BILLS', 'All Bills', 0, profile_id='cod_222'
    )
    assert sensor.native_value == 125.0
    assert sensor._attr_unique_id == 'bills_cod_222_last_bill_amount'
    assert sensor.extra_state_attributes == {
        'profile_id': 'cod_222',
        'bill_id': 'b2',
        'emission_date': '2024-02-01',
    }


async def test_async_setup_entry_multi_profile():
    coordinator = _make_coordinator({
        'profiles': ['cod_111', 'cod_222'],
        'contracts': [
            {'id': 'c1', 'profileId': 'cod_111', 'serviceType': 'ELECTRIC', 'supplyAddress': 'Via A 1'},
            {'id': 'c2', 'profileId': 'cod_222', 'serviceType': 'GAS', 'supplyAddress': 'Via B 2'},
        ],
        'bills': [
            {'id': 'b1', 'amount': 60.0, 'date': '2024-01-01'},
            {'id': 'b2', 'amount': 95.0, 'date': '2024-02-01'},
        ],
        'bills_by_profile': {
            'cod_111': [{'id': 'b1', 'amount': 60.0, 'date': '2024-01-01'}],
            'cod_222': [{'id': 'b2', 'amount': 95.0, 'date': '2024-02-01'}],
        },
        'usage': {
            'c1': {'list': [{'totalUsage': 100.0, 'averageUsage': 3.3, 'reads': []}]},
            'c2': {'list': [{'totalUsage': 200.0, 'averageUsage': 6.6, 'reads': []}]},
        },
    })

    hass = MagicMock()
    entry = MagicMock()
    entry.entry_id = 'entry_1'
    hass.data = {DOMAIN: {'entry_1': coordinator}}

    added = []
    async_setup_entry_res = await async_setup_entry(
        hass, entry, lambda entities, update_before_add=True: added.extend(entities)
    )
    assert async_setup_entry_res is None

    unique_ids = {s._attr_unique_id for s in added}
    assert 'c1_total_consumption' in unique_ids
    assert 'c2_total_consumption' in unique_ids
    assert 'bills_cod_111_last_bill_amount' in unique_ids
    assert 'bills_cod_222_last_bill_amount' in unique_ids


def test_gas_contract_uses_m3_and_gas_device_class():
    coordinator = _make_coordinator({'usage': {}, 'bills': [], 'contracts': []})
    total_desc = next(d for d in SENSOR_DESCRIPTIONS if d.key == 'total_consumption')
    avg_desc = next(d for d in SENSOR_DESCRIPTIONS if d.key == 'average_daily')

    gas_total = GruppoHeraSensor(coordinator, total_desc, 'c_gas', 'GAS', 'Via Gas 1', 10.0)
    gas_avg = GruppoHeraSensor(coordinator, avg_desc, 'c_gas', 'GAS', 'Via Gas 1', 0.5)
    elec_total = GruppoHeraSensor(coordinator, total_desc, 'c_el', 'ELECTRIC', 'Via El 1', 50.0)

    assert gas_total._attr_native_unit_of_measurement == 'm³'
    assert gas_total._attr_device_class == _SensorDeviceClass.GAS
    assert gas_avg._attr_native_unit_of_measurement == 'm³'
    assert not hasattr(elec_total, '_attr_native_unit_of_measurement')


def test_sensor_names_and_icons():
    coordinator = _make_coordinator({'usage': {}, 'bills': [], 'contracts': []})
    total_desc = next(d for d in SENSOR_DESCRIPTIONS if d.key == 'total_consumption')
    f1_desc = next(d for d in SENSOR_DESCRIPTIONS if d.key == 'consumption_f1')
    f3_desc = next(d for d in SENSOR_DESCRIPTIONS if d.key == 'consumption_f3')
    bill_desc = next(d for d in SENSOR_DESCRIPTIONS if d.key == 'last_bill_amount')

    elec = GruppoHeraSensor(coordinator, total_desc, '1001', 'ELECTRIC', 'Via A', 0)
    gas = GruppoHeraSensor(coordinator, total_desc, '2002', 'GAS', 'Via B', 0)
    f1 = GruppoHeraSensor(coordinator, f1_desc, '1001', 'ELECTRIC', 'Via A', 0, band='F1')
    f3 = GruppoHeraSensor(coordinator, f3_desc, '1001', 'ELECTRIC', 'Via A', 0, band='F3')
    bill = GruppoHeraSensor(coordinator, bill_desc, None, 'BILLS', 'All Bills', 0, profile_id='cod_99')

    assert elec._attr_name == 'Luce 1001 - Consumo Totale'
    assert elec._attr_icon == 'mdi:lightning-bolt'
    assert gas._attr_name == 'Gas 2002 - Consumo Totale'
    assert gas._attr_icon == 'mdi:fire'
    assert f1._attr_name == 'Luce 1001 - Consumo F1'
    assert f1._attr_icon == 'mdi:weather-sunny'
    assert f3._attr_icon == 'mdi:weather-night'
    assert bill._attr_name == 'Bollette cod_99 - Importo Ultima Bolletta'
    assert bill._attr_icon == 'mdi:receipt-text-outline'


def test_enriched_extra_state_attributes():
    data = {
        'contracts': [{
            'id': 'c1',
            'profileId': 'cod_1',
            'serviceType': 'ELECTRIC',
            'status': 'ACTIVE',
            'supplyAddress': 'Via Roma 10, Bologna',
            'pod': 'IT001E12345678',
        }],
        'usage': {
            'c1': {
                'list': [
                    {
                        'usageFromDate': '2026-10-01',
                        'usageToDate': '2026-10-31',
                        'totalUsage': 210.5,
                        'averageUsage': 6.79,
                        'readType': 'REAL',
                    },
                    {
                        'usageFromDate': '2026-09-01',
                        'usageToDate': '2026-09-30',
                        'totalUsage': 195.0,
                        'averageUsage': 6.5,
                        'readType': 'REAL',
                    },
                ]
            }
        },
        'bills': [],
        'bills_by_profile': {
            'cod_1': [{
                'id': 'bill_42',
                'amount': 88.40,
                'emissionDate': '2026-11-05',
                'paymentStatus': 'PAID',
            }]
        },
    }
    coord = _make_coordinator(data)
    total_desc = next(d for d in SENSOR_DESCRIPTIONS if d.key == 'total_consumption')
    bill_desc = next(d for d in SENSOR_DESCRIPTIONS if d.key == 'last_bill_amount')

    elec = GruppoHeraSensor(coord, total_desc, 'c1', 'ELECTRIC', 'Via Roma 10', 0, profile_id='cod_1')
    bill = GruppoHeraSensor(coord, bill_desc, None, 'BILLS', 'All Bills', 0, profile_id='cod_1')

    assert elec.extra_state_attributes['pod'] == 'IT001E12345678'
    assert elec.extra_state_attributes['contract_status'] == 'ACTIVE'
    assert elec.extra_state_attributes['supply_address'] == 'Via Roma 10, Bologna'
    assert elec.extra_state_attributes['period_from'] == '2026-10-01'
    assert elec.extra_state_attributes['period_to'] == '2026-10-31'
    assert elec.extra_state_attributes['read_type'] == 'REAL'
    assert len(elec.extra_state_attributes['monthly_history']) == 2
    assert elec.extra_state_attributes['monthly_history'][1]['total'] == 195.0

    assert bill.extra_state_attributes['bill_id'] == 'bill_42'
    assert bill.extra_state_attributes['payment_status'] == 'PAID'
    assert bill.extra_state_attributes['emission_date'] == '2026-11-05'


def test_device_grouping_by_profile_id():
    coordinator = _make_coordinator({'usage': {}, 'bills': [], 'contracts': []})
    total_desc = next(d for d in SENSOR_DESCRIPTIONS if d.key == 'total_consumption')
    bill_desc = next(d for d in SENSOR_DESCRIPTIONS if d.key == 'last_bill_amount')

    elec = GruppoHeraSensor(coordinator, total_desc, '1001', 'ELECTRIC', 'Via A', 0, profile_id='cod_1')
    gas = GruppoHeraSensor(coordinator, total_desc, '2002', 'GAS', 'Via A', 0, profile_id='cod_1')
    bill = GruppoHeraSensor(coordinator, bill_desc, None, 'BILLS', 'All Bills', 0, profile_id='cod_1')
    other = GruppoHeraSensor(coordinator, total_desc, '3003', 'WATER', 'Via B', 0, profile_id='cod_2')

    # Same profile_id -> grouped under the same device identifier
    assert elec._attr_device_info['identifiers'] == gas._attr_device_info['identifiers'] == bill._attr_device_info['identifiers']
    assert elec._attr_device_info['identifiers'] != other._attr_device_info['identifiers']
    assert elec._attr_device_info['name'] == 'Gruppo Hera (cod_1)'
    assert other._attr_native_unit_of_measurement == 'm³'
    assert other._attr_device_class == _SensorDeviceClass.WATER


def test_descriptions_dict_matches_sensor_descriptions():
    assert set(_DESCRIPTIONS.keys()) == {d.key for d in SENSOR_DESCRIPTIONS}


async def test_dynamic_entities_added_and_removed_on_refresh():
    coordinator = _make_coordinator({
        'contracts': [{'id': 'c1', 'profileId': 'cod_1', 'serviceType': 'ELECTRIC', 'supplyAddress': 'Via A'}],
        'bills': [],
        'bills_by_profile': {},
        'usage': {'c1': {'list': [{'totalUsage': 10.0, 'averageUsage': 1.0, 'reads': []}]}},
    })
    listeners = []
    coordinator.async_add_listener = lambda cb: listeners.append(cb) or (lambda: None)

    hass = MagicMock()
    entry = MagicMock()
    entry.entry_id = 'entry_1'
    hass.data = {DOMAIN: {'entry_1': coordinator}}

    added = []
    await async_setup_entry(hass, entry, lambda entities, update_before_add=True: added.extend(entities))
    assert {s._attr_unique_id for s in added} == {'c1_total_consumption', 'c1_average_daily'}
    assert len(listeners) == 1

    # Simulate refresh: c1 removed, c2 added
    coordinator.data = {
        'contracts': [{'id': 'c2', 'profileId': 'cod_1', 'serviceType': 'GAS', 'supplyAddress': 'Via A'}],
        'bills': [],
        'bills_by_profile': {},
        'usage': {'c2': {'list': [{'totalUsage': 25.0, 'averageUsage': 2.0, 'reads': []}]}},
    }
    listeners[0]()

    unique_ids = {s._attr_unique_id for s in added}
    assert 'c2_total_consumption' in unique_ids
    assert 'c2_average_daily' in unique_ids
    c1_sensor = next(s for s in added if s._attr_unique_id == 'c1_total_consumption')
    assert c1_sensor.available is False
