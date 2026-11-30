"""Unit tests for GruppoHeraDataUpdateCoordinator multi-profile support."""
import base64
import json
import time
from unittest.mock import AsyncMock, MagicMock, patch

import gruppo_hera as gh
from gruppo_hera.const import CONF_EMAIL, CONF_PASSWORD, CONF_PROFILE_IDS


def _make_jwt(exp_offset: int) -> str:
    header = base64.urlsafe_b64encode(b'{"alg":"RS256"}').decode().rstrip("=")
    payload = base64.urlsafe_b64encode(
        json.dumps({"exp": int(time.time()) + exp_offset}).encode()
    ).decode().rstrip("=")
    return f"{header}.{payload}.sig"


def _make_coordinator(options=None, data=None):
    hass = MagicMock()
    hass.async_add_executor_job = AsyncMock(return_value={"profile": "cod_111"})

    entry = MagicMock()
    entry.data = {CONF_EMAIL: "user@example.com", CONF_PASSWORD: "secret", **(data or {})}
    entry.options = options or {}

    return gh.GruppoHeraDataUpdateCoordinator(hass, entry)


async def test_resolve_profile_ids_discovers_all_profiles():
    coord = _make_coordinator()
    with patch.object(gh, "get_profiles", AsyncMock(return_value=[
        {"id": "cod_111", "isDefault": True},
        {"id": "cod_222", "isDefault": False},
    ])):
        result = await coord._resolve_profile_ids()

    assert result == ["cod_111", "cod_222"]


async def test_resolve_profile_ids_uses_configured_csv_option():
    coord = _make_coordinator(options={CONF_PROFILE_IDS: "cod_222, cod_333"})
    with patch.object(gh, "get_profiles", AsyncMock(side_effect=AssertionError("should not call API"))):
        result = await coord._resolve_profile_ids()

    assert result == ["cod_222", "cod_333"]


async def test_resolve_profile_ids_caches_profiles():
    coord = _make_coordinator()
    mock_get_profiles = AsyncMock(return_value=[{"id": "cod_111"}])
    with patch.object(gh, "get_profiles", mock_get_profiles):
        first = await coord._resolve_profile_ids()
        second = await coord._resolve_profile_ids()

    assert first == second == ["cod_111"]
    assert mock_get_profiles.await_count == 1


def test_token_is_expired_checks_jwt_exp():
    assert gh._token_is_expired(_make_jwt(3600)) is False
    assert gh._token_is_expired(_make_jwt(100)) is True  # inside 300s buffer
    assert gh._token_is_expired(_make_jwt(-10)) is True
    assert gh._token_is_expired("not-a-jwt") is True
    assert gh._token_is_expired("") is True


async def test_update_data_skips_login_when_token_valid():
    coord = _make_coordinator()
    valid_token = _make_jwt(3600)
    shared_session = MagicMock()

    with (
        patch.object(gh, "load_cookies", return_value={"accessToken": valid_token}),
        patch.object(gh, "async_get_clientsession", return_value=shared_session),
        patch.object(gh, "get_profiles", AsyncMock(return_value=[{"id": "cod_1"}])),
        patch.object(gh, "get_contracts", AsyncMock(return_value=[])),
        patch.object(gh, "get_bills", AsyncMock(return_value=[])),
    ):
        data = await coord._async_update_data()

    coord.hass.async_add_executor_job.assert_not_called()
    assert data["profiles"] == ["cod_1"]


async def test_update_data_aggregates_multiple_profiles():
    coord = _make_coordinator()

    async def fake_contracts(profile_id=None, session=None):
        return [{"id": f"c_{profile_id}", "serviceType": "ELECTRIC"}]

    async def fake_bills(profile_id=None, session=None):
        return [{"id": f"b_{profile_id}", "amount": 50.0}]

    async def fake_usage(contract_id, page_number=0, page_size=10, profile_id=None, session=None):
        return {"list": [{"totalUsage": 123.0, "profile": profile_id}]}

    with (
        patch.object(gh, "load_cookies", return_value=None),
        patch.object(gh, "get_profiles", AsyncMock(return_value=[{"id": "cod_1"}, {"id": "cod_2"}])),
        patch.object(gh, "get_contracts", side_effect=fake_contracts),
        patch.object(gh, "get_bills", side_effect=fake_bills),
        patch.object(gh, "get_usage", side_effect=fake_usage),
    ):
        data = await coord._async_update_data()

    assert data["profiles"] == ["cod_1", "cod_2"]
    assert [c["id"] for c in data["contracts"]] == ["c_cod_1", "c_cod_2"]
    assert [c["profileId"] for c in data["contracts"]] == ["cod_1", "cod_2"]
    assert len(data["bills"]) == 2
    assert list(data["bills_by_profile"].keys()) == ["cod_1", "cod_2"]
    assert data["usage"]["c_cod_1"]["list"][0]["profile"] == "cod_1"
    assert data["usage"]["c_cod_2"]["list"][0]["profile"] == "cod_2"


async def test_update_data_survives_single_profile_failure():
    coord = _make_coordinator()

    async def fake_contracts(profile_id=None, session=None):
        if profile_id == "cod_bad":
            raise Exception("500 error")
        return [{"id": f"c_{profile_id}", "serviceType": "GAS"}]

    async def fake_bills(profile_id=None, session=None):
        return [{"id": f"b_{profile_id}", "amount": 30.0}]

    async def fake_usage(contract_id, page_number=0, page_size=10, profile_id=None, session=None):
        return {"list": []}

    with (
        patch.object(gh, "load_cookies", return_value=None),
        patch.object(gh, "get_profiles", AsyncMock(return_value=[{"id": "cod_bad"}, {"id": "cod_ok"}])),
        patch.object(gh, "get_contracts", side_effect=fake_contracts),
        patch.object(gh, "get_bills", side_effect=fake_bills),
        patch.object(gh, "get_usage", side_effect=fake_usage),
    ):
        data = await coord._async_update_data()

    assert [c["id"] for c in data["contracts"]] == ["c_cod_ok"]
    assert "cod_ok" in data["bills_by_profile"]
    assert "cod_bad" not in data["bills_by_profile"]
