"""Read-only live smoke test of TinCanApiClient. Never prints secrets."""

from __future__ import annotations

import asyncio
import os
import sys

import aiohttp

sys.path.insert(0, "/workspace/ha-tincan")
from custom_components.tincan.api import TinCanApiClient
from custom_components.tincan.coordinator import TinCanStatusData, normalize_call
from custom_components.tincan.entity import (
    availability_state,
    device_online,
    pending_contacts,
    quiet_mode_enabled,
    wifi_rssi,
)

EMAIL = "jerrit.pruyn@gmail.com"


async def main() -> int:
    password = os.environ.get("TINCAN_PASSWORD")
    if not password:
        print("TINCAN_PASSWORD not set")
        return 2
    device_file = "/workspace/tincan-apk/live/.device_id"
    from pathlib import Path

    device_id = Path(device_file).read_text().strip()
    updates: list[str] = []

    async with aiohttp.ClientSession() as session:
        client = TinCanApiClient(
            session, device_id, on_token_update=lambda t: updates.append("rotated")
        )
        tokens = await client.login(EMAIL, password)
        print("login: ok; token_expires type:", type(tokens.token_expires).__name__)

        user = await client.get_user()
        print(
            "get_user: keys", len(user), "time_zone set:", bool(user.get("time_zone"))
        )

        subs = await client.get_subscriptions()
        print("get_subscriptions:", len(subs))
        sub_id = subs[0]["subscription_id"]

        sub = await client.get_subscription(sub_id)
        print(
            "get_subscription: dnd_enabled =",
            quiet_mode_enabled(sub),
            "dnd_until present:",
            "dnd_until" in sub,
        )

        devices = await client.get_devices(sub_id)
        status = TinCanStatusData(subscription=sub, devices=devices)
        print(
            "get_devices:",
            len(devices),
            "online =",
            device_online(status),
            "sip =",
            status.telemetry.get("sip_status"),
            "wifi_rssi =",
            wifi_rssi(status),
            "fw =",
            status.telemetry.get("firmware_version"),
        )

        avail = await client.get_availability(sub_id)
        print("get_availability:", availability_state(avail))

        conds = await client.get_time_conditions(sub_id)
        print(
            "get_time_conditions:",
            len(conds),
            "active:",
            sum(1 for c in conds if c.get("active")),
        )

        contacts = await client.get_contacts(sub_id)
        print(
            "get_contacts:", len(contacts), "pending:", len(pending_contacts(contacts))
        )

        cdrs = await client.get_cdrs(sub_id, page=1, limit=20)
        records = cdrs.get("records") or []
        calls = [normalize_call(r, sub_id) for r in records]
        print(
            "get_cdrs: records",
            len(records),
            "total",
            cdrs.get("total"),
            "directions",
            sorted({c["direction"] for c in calls}),
            "statuses",
            sorted({str(c["status"]) for c in calls}),
            "all have call_id:",
            all(c["call_id"] for c in calls),
        )
        if calls:
            last = calls[0]
            print(
                "latest call: direction",
                last["direction"],
                "status",
                last["status"],
                "has name:",
                bool(last["caller_name"]),
                "missed:",
                last["missed"],
            )

        # Force a refresh to confirm rotation + callback, then read again.
        before = client.tokens.refresh_token
        new = await client.refresh()
        print(
            "refresh: ok; refresh token rotated:",
            new.refresh_token != before,
            "callback fired:",
            updates == ["rotated"],
        )
        subs2 = await client.get_subscriptions()
        print("get_subscriptions after refresh:", len(subs2))

        # Force the 401 path by corrupting only the in-memory access token.
        client._tokens.token = "invalid"
        user2 = await client.get_user()
        print("401 retry path: recovered =", bool(user2), "callbacks:", len(updates))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
