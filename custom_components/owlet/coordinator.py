"""Owlet integration coordinator class."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import logging
import time

from aiohttp import ClientError
from pyowletapi.const import REGION_INFO
from pyowletapi.exceptions import (
    OwletAuthenticationError,
    OwletConnectionError,
    OwletError,
)
from pyowletapi.sock import Sock

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_REGION
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    ACCOUNTS_API,
    ANDROID_HEADERS,
    CONF_OWLET_REFRESH,
    DOMAIN,
    FIREBASE_TOKEN_URL,
    SLEEP_WINDOW_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)


def parse_sleep_window(payload: dict) -> tuple[datetime, datetime] | None:
    """Return the predicted window, or None when Owlet has no prediction."""
    try:
        start = datetime.fromisoformat(payload["startTime"])
        end = datetime.fromisoformat(payload["endTime"])
    except (KeyError, TypeError, ValueError):
        return None
    if start.tzinfo is None or end.tzinfo is None or end <= start:
        return None
    # Without a prediction (e.g. during a sleep session) the API sends this window.
    if (
        not payload.get("predictionId")
        and (start.month, start.day, start.hour, start.minute) == (1, 1, 0, 0)
        and end - start == timedelta(hours=3)
    ):
        return None
    return start, end


class OwletSleepWindowCoordinator(DataUpdateCoordinator):
    """Read each sock profile's next sleep window from the Owlet app API."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialise the read-only sleep window poller."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} sleep window",
            update_interval=SLEEP_WINDOW_INTERVAL,
        )
        self._id_token = None
        self._account = None
        self._token_expiry = 0.0

    async def _request(self, method: str, url: str, **kwargs) -> dict:
        session = async_get_clientsession(self.hass)
        async with session.request(method, url, **kwargs) as response:
            response.raise_for_status()
            return await response.json()

    async def _async_authorization(self) -> dict[str, str]:
        """Exchange the stored Firebase refresh token for an app API token."""
        if time.monotonic() >= self._token_expiry:
            api_key = REGION_INFO[self.config_entry.data[CONF_REGION]]["apiKey"]
            tokens = await self._request(
                "POST",
                f"{FIREBASE_TOKEN_URL}?key={api_key}",
                data={
                    "grantType": "refresh_token",
                    "refreshToken": self.config_entry.data[CONF_OWLET_REFRESH],
                },
                headers=ANDROID_HEADERS,
            )
            self._id_token = tokens["id_token"]
            self._account = tokens["user_id"]
            self._token_expiry = time.monotonic() + int(tokens["expires_in"]) - 60
        return {"Authorization": f"Bearer {self._id_token}"}

    async def _async_update_data(self) -> dict:
        """Return {sock serial: (start, end) or None}."""
        api = ACCOUNTS_API[self.config_entry.data[CONF_REGION]]
        windows = {}
        try:
            async with asyncio.timeout(30):
                headers = await self._async_authorization()
                services = await self._request(
                    "GET", f"{api}/accounts/{self._account}/services", headers=headers
                )
                for service in services["services"]:
                    serial = service.get("device", {}).get("dsn")
                    profiles = service.get("profiles")
                    if service.get("serviceType") == "SERVICE_TYPE_SOCK" and profiles:
                        windows[serial] = parse_sleep_window(
                            await self._request(
                                "GET",
                                f"{api}/{profiles[0]}/sleep-window",
                                headers=headers,
                            )
                        )
        except (ClientError, TimeoutError, KeyError, ValueError) as err:
            raise UpdateFailed("Unable to read the Owlet sleep window") from err
        return windows


class OwletCoordinator(DataUpdateCoordinator):
    """Coordinator is responsible for querying the device at a specified route."""

    def __init__(
        self, hass: HomeAssistant, sock: Sock, interval, entry: ConfigEntry
    ) -> None:
        """Initialise a custom coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=interval),
        )
        self.sock = sock

    @property
    def vitals_updated_at(self) -> datetime | None:
        """Return the V3 cloud sample timestamp, never the local poll time."""
        value = self.sock.raw_properties.get("REAL_TIME_VITALS", {}).get("data_updated_at")
        if not isinstance(value, str):
            return None
        try:
            timestamp = datetime.fromisoformat(value)
        except ValueError:
            return None
        return timestamp if timestamp.tzinfo is not None else None

    @property
    def vitals_fresh(self) -> bool:
        """Reject stale V3 samples; V2 has no shared vitals timestamp."""
        if self.sock.version != 3:
            return True
        timestamp = self.vitals_updated_at
        if timestamp is None:
            return False
        age = (datetime.now(timezone.utc) - timestamp).total_seconds()
        return 0 <= age <= 120

    async def _async_update_data(self) -> None:
        """Fetch the data from the device."""
        try:
            async with asyncio.timeout(30):
                properties = await self.sock.update_properties()
            if "tokens" in properties:
                self.hass.config_entries.async_update_entry(
                    self.config_entry,
                    data={**self.config_entry.data, **properties["tokens"]},
                )
        except OwletAuthenticationError as err:
            raise ConfigEntryAuthFailed(
                "Owlet authentication expired; reauthenticate the account"
            ) from err
        except (OwletError, OwletConnectionError, ClientError, TimeoutError) as err:
            raise UpdateFailed("Unable to update Owlet readings") from err
