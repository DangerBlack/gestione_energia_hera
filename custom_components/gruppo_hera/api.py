"""
Gruppo Hera API Module
Ported from Node.js api.js - Pure Python, no external dependencies
"""
from contextlib import asynccontextmanager
import json
import os
import re
from typing import Dict, List, Optional, Any, Tuple
from pathlib import Path

try:
    import aiohttp
except ImportError:
    raise ImportError("aiohttp is required: pip install aiohttp")

from .auth import get_cookie_header, load_cookies

# API Base URLs (matching Node.js api.js)
API_BASE = 'https://myhera.gruppohera.it'
SERVIZIONLINE_BASE = 'https://servizionline.gruppohera.it'
USER_AGENT = 'Mozilla/5.0 (X11; Linux x86_64; rv:109.0) Gecko/20100101 Firefox/115.0'


def _get_auth_context() -> Tuple[str, Optional[str]]:
    """Return (cookie_header, auth_header) or raise if not authenticated."""
    cookie_header = get_cookie_header()
    if not cookie_header:
        raise Exception("Not authenticated. Please login first.")
    cookies = load_cookies()
    auth_header = f"Bearer {cookies['accessToken']}" if cookies and cookies.get('accessToken') else None
    return cookie_header, auth_header


def _with_profile_cookie(cookie_header: str, profile_id: str) -> str:
    """Return cookie_header with profile=<profile_id> set or replaced."""
    cleaned = re.sub(r'(?:^|;\s*)profile=[^;]*', '', cookie_header).lstrip('; ').strip()
    return f"{cleaned}; profile={profile_id}" if cleaned else f"profile={profile_id}"


@asynccontextmanager
async def _get_session(session: Optional[aiohttp.ClientSession] = None):
    """Yield a shared aiohttp session or create a temporary one."""
    if session is not None:
        yield session
    else:
        async with aiohttp.ClientSession() as temp_session:
            yield temp_session


async def get_profiles(session: Optional[aiohttp.ClientSession] = None) -> List[Dict]:
    """Get all profiles (codici cliente) for the authenticated user."""
    cookie_header, auth_header = _get_auth_context()

    async with _get_session(session) as client:
        async with client.get(
            f"{API_BASE}/api/mw/v1/profile/list",
            headers={
                'Cookie': cookie_header,
                'Authorization': auth_header,
                'User-Agent': USER_AGENT,
                'Accept': 'application/json',
            }
        ) as resp:
            if not resp.ok:
                raise Exception(f"Failed to get profile list: {resp.status}")

            data = await resp.json()
            return data.get('list', [])


async def get_profile_id(session: Optional[aiohttp.ClientSession] = None) -> str:
    """Get the authenticated user's default/first profile ID."""
    cookie_header, _ = _get_auth_context()

    # Try environment variable first
    env_profile_id = os.getenv('HERA_PROFILE_ID')
    if env_profile_id:
        return env_profile_id

    # Extract from cookie if available
    profile_match = re.search(r'profile=([^;]+)', cookie_header)
    if profile_match:
        return profile_match.group(1).strip()

    # Fetch from API as fallback
    profiles = await get_profiles(session=session)
    if not profiles:
        raise Exception("No profiles found for this user")

    # Return default or first profile
    default_profile = next((p for p in profiles if p.get('isDefault')), None)
    return (default_profile or profiles[0])['id']


async def get_bills(
    profile_id: Optional[str] = None,
    session: Optional[aiohttp.ClientSession] = None,
) -> List[Dict]:
    """Get list of bills for the authenticated user (optionally for a specific profile)."""
    cookie_header, auth_header = _get_auth_context()
    if profile_id is None:
        profile_id = await get_profile_id(session=session)

    async with _get_session(session) as client:
        async with client.get(
            f"{API_BASE}/api/mw/v1/profile/{profile_id}/bill/list",
            headers={
                'Cookie': _with_profile_cookie(cookie_header, profile_id),
                'Authorization': auth_header,
                'User-Agent': USER_AGENT,
                'Accept': 'application/json',
                'Referer': 'https://servizionline.gruppohera.it/bill/list',
            }
        ) as resp:
            if not resp.ok:
                error_text = await resp.text()
                raise Exception(f"Failed to get bills: {resp.status} {error_text}")

            data = await resp.json()
            return data.get('list', [])


async def download_bill(
    bill_id: str,
    profile_id: Optional[str] = None,
    session: Optional[aiohttp.ClientSession] = None,
) -> bytes:
    """Download a specific bill as PDF."""
    cookie_header, auth_header = _get_auth_context()
    if profile_id is None:
        profile_id = await get_profile_id(session=session)

    url = f"{SERVIZIONLINE_BASE}/profile/{profile_id}/bill/export/pdf/{bill_id}"
    full_cookie = _with_profile_cookie(cookie_header, profile_id)

    async with _get_session(session) as client:
        async with client.get(
            url,
            headers={
                'Cookie': full_cookie,
                'Authorization': auth_header,
                'User-Agent': USER_AGENT,
                'Accept': 'application/pdf',
                'Referer': 'https://servizionline.gruppohera.it/',
                'X-Bwb-PlatformId': 'web',
                'X-Bwb-Referer': 'HERA',
                'attachment': 'true',
            },
            allow_redirects=True
        ) as resp:
            if not resp.ok:
                error_text = await resp.text()
                raise Exception(f"Failed to download bill {bill_id}: {resp.status} {error_text}")

            return await resp.read()


async def get_contracts(
    profile_id: Optional[str] = None,
    session: Optional[aiohttp.ClientSession] = None,
) -> List[Dict]:
    """Get list of contracts (electricity and gas) for a profile."""
    cookie_header, auth_header = _get_auth_context()
    if profile_id is None:
        profile_id = await get_profile_id(session=session)

    async with _get_session(session) as client:
        async with client.get(
            f"{API_BASE}/api/mw/v1/profile/{profile_id}/contract/list",
            headers={
                'Cookie': _with_profile_cookie(cookie_header, profile_id),
                'Authorization': auth_header,
                'User-Agent': USER_AGENT,
                'Accept': 'application/json',
                'Referer': 'https://servizionline.gruppohera.it/contracts/list',
            }
        ) as resp:
            if not resp.ok:
                error_text = await resp.text()
                raise Exception(f"Failed to get contracts: {resp.status} {error_text}")

            data = await resp.json()
            return data.get('list', [])


async def get_usage(
    contract_id: str,
    page_number: int = 0,
    page_size: int = 10,
    profile_id: Optional[str] = None,
    session: Optional[aiohttp.ClientSession] = None,
) -> Dict:
    """Get usage/consumption data for a specific contract."""
    cookie_header, auth_header = _get_auth_context()
    if profile_id is None:
        profile_id = await get_profile_id(session=session)

    url = f"{SERVIZIONLINE_BASE}/api/profile/{profile_id}/contract/{contract_id}/usage?pageNumber={page_number}&pageSize={page_size}"
    full_cookie = _with_profile_cookie(cookie_header, profile_id)

    async with _get_session(session) as client:
        async with client.get(
            url,
            headers={
                'Cookie': full_cookie,
                'Authorization': auth_header,
                'User-Agent': USER_AGENT,
                'Accept': 'application/json',
                'Referer': 'https://servizionline.gruppohera.it/usage/energy/',
                'X-Bwb-PlatformId': 'web',
                'X-Bwb-Referer': 'HERA',
            }
        ) as resp:
            if not resp.ok:
                error_text = await resp.text()
                raise Exception(f"Failed to get usage data: {resp.status} {error_text}")

            return await resp.json()


async def get_usage_export(
    contract_id: str,
    usage_type: str = 'ELECTRIC',
    profile_id: Optional[str] = None,
    session: Optional[aiohttp.ClientSession] = None,
) -> bytes:
    """Export usage data to Excel."""
    cookie_header, auth_header = _get_auth_context()
    if profile_id is None:
        profile_id = await get_profile_id(session=session)

    url = f"{SERVIZIONLINE_BASE}/profile/{profile_id}/read/archive/{usage_type}/export/xls?contractId={contract_id}"
    full_cookie = _with_profile_cookie(cookie_header, profile_id)

    async with _get_session(session) as client:
        async with client.get(
            url,
            headers={
                'Cookie': full_cookie,
                'Authorization': auth_header,
                'User-Agent': USER_AGENT,
                'Accept': 'application/vnd.ms-excel',
                'Referer': 'https://servizionline.gruppohera.it/usage/energy/',
                'X-Bwb-PlatformId': 'web',
                'X-Bwb-Referer': 'HERA',
                'attachment': 'true',
            },
            allow_redirects=True
        ) as resp:
            if not resp.ok:
                error_text = await resp.text()
                raise Exception(f"Failed to export usage data: {resp.status} {error_text}")

            return await resp.read()
