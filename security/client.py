"""Who is asking: the channel and the device behind a request."""
from __future__ import annotations

import ipaddress
from dataclasses import dataclass

from alerts.utils import get_client_ip, parse_user_agent

from .models import Channel


@dataclass
class Client:
    channel: str
    device_uuid: str = ""
    name: str = ""
    model: str = ""
    os_version: str = ""
    app_version: str = ""
    user_agent: str = ""
    ip: str | None = None

    @property
    def is_app(self):
        return self.channel != Channel.WEB


def client_ip(request):
    address = (get_client_ip(request) or "").strip()
    try:
        ipaddress.ip_address(address)
    except ValueError:
        return None
    return address


def _header(request, name, limit):
    return request.META.get(name, "").strip()[:limit]


def app_client(request) -> Client:
    """The phone, from the headers the app sends. An older app sends none of them."""
    platform = _header(request, "HTTP_X_PHONE_OS", 10).lower()
    return Client(
        channel=Channel.IOS if platform == "ios" else Channel.ANDROID,
        device_uuid=_header(request, "HTTP_X_PHONE_ID", 64),
        name=_header(request, "HTTP_X_PHONE_NAME", 120),
        model=_header(request, "HTTP_X_PHONE_MODEL", 120),
        os_version=_header(request, "HTTP_X_OS_VERSION", 40),
        app_version=_header(request, "HTTP_X_APP_VERSION", 20),
        user_agent=_header(request, "HTTP_USER_AGENT", 512),
        ip=client_ip(request),
    )


def web_client(request, browser_key: str) -> Client:
    agent = _header(request, "HTTP_USER_AGENT", 512)
    browser, system, _ = parse_user_agent(agent)
    return Client(
        channel=Channel.WEB,
        device_uuid=browser_key,
        name=f"{browser} on {system}" if browser else "Web browser",
        model=browser,
        os_version=system,
        user_agent=agent,
        ip=client_ip(request),
    )
