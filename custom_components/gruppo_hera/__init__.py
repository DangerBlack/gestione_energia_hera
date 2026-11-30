"""Gruppo Hera integration setup."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import random
import time
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    DOMAIN,
    CONF_EMAIL,
    CONF_PASSWORD,
    CONF_PROFILE_IDS,
    DEFAULT_SCAN_INTERVAL,
    STARTUP_DELAY_MAX,
)
from .auth import login, logout, load_cookies, configure_storage, _authenticate_sync, save_cookies
from .api import get_contracts, get_bills, get_usage, get_profiles, get_profile_id

_LOGGER = logging.getLogger(__name__)

PLATFORMS = ["sensor"]


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up the Gruppo Hera component."""
    hass.data.setdefault(DOMAIN, {})
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Gruppo Hera from a config entry."""

    # Point cookie storage at the HA config directory (safe across updates)
    configure_storage(hass.config.config_dir)

    # Create coordinator
    coordinator = GruppoHeraDataUpdateCoordinator(hass, entry)
    
    # Add random delay on first refresh to spread API load across time
    # This prevents all customers from hitting the API simultaneously after Watchtower updates
    startup_delay = random.randint(0, STARTUP_DELAY_MAX)
    if startup_delay > 0:
        _LOGGER.info(f"Waiting {startup_delay}s before first update (to spread API load)")
        await asyncio.sleep(startup_delay)
    
    await coordinator.async_config_entry_first_refresh()
    
    hass.data[DOMAIN][entry.entry_id] = coordinator

    # Set up platforms
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Reload the entry when options change so the new scan_interval takes effect
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))

    return True


async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload config entry when options are updated."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id)
    
    return unload_ok


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove a config entry."""
    # Clear cached cookies on removal
    await logout()


def _token_is_expired(token: str, buffer_seconds: int = 300) -> bool:
    """Return True if a JWT access token is expired or cannot be decoded."""
    if not token:
        return True
    try:
        payload = token.split(".")[1]
        payload += "=" * (4 - len(payload) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload))
        return time.time() >= claims["exp"] - buffer_seconds
    except Exception:
        return True


class GruppoHeraDataUpdateCoordinator(DataUpdateCoordinator):
    """Class to manage fetching data from Gruppo Hera API."""

    def __init__(self, hass: HomeAssistant, config_entry: ConfigEntry):
        """Initialize."""
        self.config_entry = config_entry
        self.email = config_entry.data.get(CONF_EMAIL, "")
        self.password = config_entry.data.get(CONF_PASSWORD, "")
        self._cached_profile_ids: list[str] | None = None
        
        scan_interval = config_entry.options.get("scan_interval", DEFAULT_SCAN_INTERVAL)
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=scan_interval),
        )

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch data from Gruppo Hera API."""
        try:
            # Reuse cached session token if still valid, otherwise re-authenticate
            cookies = load_cookies()
            access_token = cookies.get("accessToken") if cookies else None
            if not access_token or _token_is_expired(access_token):
                _LOGGER.info("Performing authentication...")
                await self.hass.async_add_executor_job(
                    _do_login, self.email, self.password
                )
                self._cached_profile_ids = None
                _LOGGER.info("Authentication successful")
            else:
                _LOGGER.debug("Reusing valid cached access token")

            session = async_get_clientsession(self.hass)

            # Resolve target profiles (codici cliente)
            profile_ids = await self._resolve_profile_ids(session=session)
            _LOGGER.debug("Fetching data for profiles: %s", profile_ids)

            all_contracts: list[dict[str, Any]] = []
            all_bills: list[dict[str, Any]] = []
            bills_by_profile: dict[str, list[dict[str, Any]]] = {}
            usage_data: dict[str, Any] = {}
            successful_profiles = 0
            last_error: Exception | None = None

            for pid in profile_ids:
                try:
                    contracts, bills = await asyncio.gather(
                        get_contracts(profile_id=pid, session=session),
                        get_bills(profile_id=pid, session=session),
                    )
                    successful_profiles += 1
                except Exception as err:
                    _LOGGER.warning("Failed to fetch data for profile %s: %s", pid, err)
                    last_error = err
                    continue

                for contract in contracts:
                    contract.setdefault("profileId", pid)
                all_contracts.extend(contracts)

                bills_by_profile[pid] = bills
                all_bills.extend(bills)

                # Fetch usage for each contract of this profile
                for contract in contracts:
                    contract_id = contract.get("id")
                    if contract_id:
                        try:
                            usage = await get_usage(
                                contract_id,
                                page_number=0,
                                page_size=10,
                                profile_id=pid,
                                session=session,
                            )
                            usage_data[contract_id] = usage
                        except Exception as err:
                            _LOGGER.warning(f"Failed to fetch usage for {contract_id}: {err}")

            if successful_profiles == 0 and last_error is not None:
                raise last_error

            return {
                "profiles": profile_ids,
                "contracts": all_contracts,
                "bills": all_bills,
                "bills_by_profile": bills_by_profile,
                "usage": usage_data,
                "last_update": datetime.now(),
            }
            
        except Exception as err:
            if "Not authenticated" in str(err) or "authentication" in str(err).lower():
                raise ConfigEntryAuthFailed(f"Authentication failed: {err}")
            raise UpdateFailed(f"Data fetch error: {err}")

    async def _resolve_profile_ids(self, session=None) -> list[str]:
        """Return configured or cached profile IDs, or discover all profiles from the API."""
        configured = (
            self.config_entry.options.get(CONF_PROFILE_IDS)
            or self.config_entry.data.get(CONF_PROFILE_IDS)
        )
        if isinstance(configured, str):
            parsed = [p.strip() for p in configured.split(",") if p.strip()]
            if parsed:
                return parsed
        elif isinstance(configured, list):
            parsed = [str(p).strip() for p in configured if str(p).strip()]
            if parsed:
                return parsed

        if self._cached_profile_ids:
            return self._cached_profile_ids

        try:
            profiles = await get_profiles(session=session)
            profile_ids = [p["id"] for p in profiles if p.get("id")]
            if profile_ids:
                self._cached_profile_ids = profile_ids
                return profile_ids
        except Exception as err:
            _LOGGER.debug("get_profiles() failed, falling back to get_profile_id(): %s", err)

        fallback_id = await get_profile_id(session=session)
        self._cached_profile_ids = [fallback_id]
        return self._cached_profile_ids


def _do_login(email: str, password: str) -> dict:
    """Synchronous login wrapper - runs in executor thread."""
    cookies = _authenticate_sync(email, password)
    save_cookies(cookies)
    return cookies
