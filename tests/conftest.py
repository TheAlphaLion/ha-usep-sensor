"""Fixtures for the USEP tests."""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from .helpers import csv_text, day_rows, url


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Let Home Assistant load custom_components/usep."""
    return


@pytest.fixture(autouse=True)
def fixed_fetch_second():
    """Pin the random :02:SS / :32:SS second to 30 so tests know when it fires."""
    with patch("custom_components.usep.coordinator.random.randint", return_value=30):
        yield


class FakeEMC:
    """Serves synthetic NEMS data through Home Assistant's aiohttp mocker."""

    def __init__(self, mock: AiohttpClientMocker) -> None:
        self.mock = mock
        self.days: dict[date, list[dict]] = {}
        self.json_down = False
        self.csv_down = False

    def set_day(self, day: date, settled_through: int | None, **kwargs) -> None:
        """Rows for `day`; periods 0..settled_through are settled."""
        self.days[day] = day_rows(day, settled_through, **kwargs)

    def publish(self) -> None:
        """(Re)register every endpoint with the mocker and clear call history."""
        self.mock.clear_requests()
        for day, rows in self.days.items():
            self._register(10, day, rows)
            next_rows = self.days.get(day + timedelta(days=1)) or day_rows(
                day + timedelta(days=1), None
            )
            # value=12: today's last 24 periods + tomorrow's 48
            self._register(12, day, rows[24:] + next_rows)

    def _register(self, value: int, day: date, rows: list[dict]) -> None:
        if self.json_down:
            self.mock.get(url("json", value, day), exc=TimeoutError())
        else:
            self.mock.get(url("json", value, day), json=rows)
        if self.csv_down:
            self.mock.get(url("csv", value, day), exc=TimeoutError())
        else:
            self.mock.get(url("csv", value, day), text=csv_text(rows))

    def requests(self, value: int | None = None) -> list[str]:
        """URLs requested since the last publish(), optionally for one endpoint."""
        urls = [str(call[1]) for call in self.mock.mock_calls]
        if value is not None:
            urls = [u for u in urls if f"value={value}&" in u]
        return urls


@pytest.fixture
def emc(aioclient_mock: AiohttpClientMocker) -> FakeEMC:
    """A fake EMC server."""
    return FakeEMC(aioclient_mock)
