"""Поиск OPC UA серверов: FindServers/GetEndpoints и сканирование подсети."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
from urllib.parse import urlparse

from asyncua import Client
from pydantic import BaseModel, Field

log = logging.getLogger(__name__)

DEFAULT_PORT = 4840
MAX_SCAN_HOSTS = 4096


class DiscoveryError(Exception):
    """Ошибка обнаружения/подключения к OPC UA серверу."""


class EndpointInfo(BaseModel):
    url: str
    security_policy: str = "None"
    security_mode: str = "None"
    security_level: int = 0
    user_tokens: list[str] = Field(default_factory=list)


class ServerInfo(BaseModel):
    application_name: str = ""
    application_uri: str = ""
    product_uri: str = ""
    discovery_url: str = ""
    endpoints: list[EndpointInfo] = Field(default_factory=list)


class DiscoveryResult(BaseModel):
    found: list[ServerInfo] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    scanned: int = 0
    open_hosts: list[str] = Field(default_factory=list)


def normalize_endpoint(text: str) -> str:
    """Привести адрес к виду opc.tcp://host:port[/path] (порт по умолчанию 4840)."""
    s = (text or "").strip()
    if not s:
        raise ValueError("Не задан адрес OPC UA сервера")
    if "://" not in s:
        s = "opc.tcp://" + s
    parsed = urlparse(s)
    if not parsed.hostname:
        raise ValueError(f"Некорректный адрес OPC UA: {text!r}")
    if parsed.port is None:
        host = parsed.hostname
        if ":" in host:  # IPv6
            host = f"[{host}]"
        s = f"opc.tcp://{host}:{DEFAULT_PORT}{parsed.path or ''}"
    return s


def _policy_name(uri: str) -> str:
    return (uri or "").rsplit("#", 1)[-1] or "None"


def _mode_name(mode) -> str:
    return getattr(mode, "name", str(mode)).rstrip("_")


def _endpoint_info(ep) -> EndpointInfo:
    tokens = []
    for tok in getattr(ep, "UserIdentityTokens", None) or []:
        try:
            tokens.append(tok.TokenType.name)
        except Exception:
            pass
    return EndpointInfo(
        url=ep.EndpointUrl,
        security_policy=_policy_name(ep.SecurityPolicyUri),
        security_mode=_mode_name(ep.SecurityMode),
        security_level=int(getattr(ep, "SecurityLevel", 0) or 0),
        user_tokens=tokens,
    )


def _server_from_endpoints(endpoints, discovery_url: str) -> ServerInfo:
    first = endpoints[0]
    app = first.Server
    name = ""
    try:
        name = app.ApplicationName.Text or ""
    except Exception:
        pass
    return ServerInfo(
        application_name=name or getattr(app, "ApplicationUri", "") or discovery_url,
        application_uri=getattr(app, "ApplicationUri", "") or "",
        product_uri=getattr(app, "ProductUri", "") or "",
        discovery_url=discovery_url,
        endpoints=[_endpoint_info(ep) for ep in endpoints],
    )


async def probe_endpoint(url: str, timeout: float = 3.0) -> ServerInfo:
    """Запросить GetEndpoints у конкретного endpoint URL (без сессии)."""
    url = normalize_endpoint(url)
    client = Client(url, timeout=timeout)
    try:
        endpoints = await asyncio.wait_for(
            client.connect_and_get_server_endpoints(), timeout + 1.0
        )
    except asyncio.TimeoutError as exc:
        raise DiscoveryError(f"{url}: превышен таймаут {timeout:g} с") from exc
    except Exception as exc:
        raise DiscoveryError(f"{url}: {_short(exc)}") from exc
    if not endpoints:
        raise DiscoveryError(f"{url}: сервер не вернул ни одного endpoint")
    return _server_from_endpoints(endpoints, url)


async def find_servers(host: str, port: int = DEFAULT_PORT, timeout: float = 3.0):
    """FindServers через LDS или сам сервер. Возвращает ApplicationDescription."""
    client = Client(f"opc.tcp://{host}:{port}", timeout=timeout)
    try:
        return await asyncio.wait_for(client.connect_and_find_servers(), timeout + 1.0)
    except asyncio.TimeoutError as exc:
        raise DiscoveryError(f"{host}:{port}: превышен таймаут {timeout:g} с") from exc
    except Exception as exc:
        raise DiscoveryError(f"{host}:{port}: {_short(exc)}") from exc


def _short(exc: Exception) -> str:
    text = str(exc).strip() or type(exc).__name__
    return text.splitlines()[0][:300]


async def _tcp_open(host: str, port: int, timeout: float) -> bool:
    try:
        _reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout
        )
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
        return True
    except Exception:
        return False


async def discover_host(
    host: str, port: int = DEFAULT_PORT, timeout: float = 3.0
) -> tuple[list[ServerInfo], str | None]:
    """Найти OPC UA серверы на одном хосте.

    Сначала проверяется TCP-порт (быстро отсекает хосты без сервера), затем
    GetEndpoints по целевому URL и FindServers (LDS) с опросом найденных
    DiscoveryUrls. Возвращает (список серверов, текст ошибки или None).
    """
    if not await _tcp_open(host, port, min(timeout, 2.0)):
        return [], None

    target = f"opc.tcp://{host}:{port}"
    servers: list[ServerInfo] = []
    seen_uris: set[str] = set()
    errors: list[str] = []

    try:
        info = await probe_endpoint(target, timeout)
        servers.append(info)
        seen_uris.add(info.application_uri)
    except DiscoveryError as exc:
        errors.append(str(exc))

    # LDS/FindServers может вернуть другие приложения (в т.ч. на других портах/хостах)
    try:
        apps = await find_servers(host, port, timeout)
    except DiscoveryError:
        apps = []
    probe_urls: list[str] = []
    for app in apps:
        uri = getattr(app, "ApplicationUri", "") or ""
        if uri and uri in seen_uris:
            continue
        for url in getattr(app, "DiscoveryUrls", None) or []:
            if url.lower().startswith("opc.tcp://") and url not in probe_urls:
                probe_urls.append(url)
    for url in probe_urls[:8]:
        try:
            info = await probe_endpoint(url, timeout)
        except DiscoveryError as exc:
            errors.append(str(exc))
            continue
        if info.application_uri and info.application_uri in seen_uris:
            # тот же сервер, но могли найтись дополнительные endpoint'ы
            for existing in servers:
                if existing.application_uri == info.application_uri:
                    known = {e.url for e in existing.endpoints}
                    existing.endpoints.extend(e for e in info.endpoints if e.url not in known)
            continue
        servers.append(info)
        if info.application_uri:
            seen_uris.add(info.application_uri)

    if servers:
        return servers, None
    return [], errors[0] if errors else None


async def discover_url(url: str, timeout: float = 3.0) -> DiscoveryResult:
    """Обследовать один endpoint URL (может быть с нестандартным путём)."""
    url = normalize_endpoint(url)
    parsed = urlparse(url)
    host, port = parsed.hostname or "", parsed.port or DEFAULT_PORT
    result = DiscoveryResult(scanned=1)
    try:
        info = await probe_endpoint(url, timeout)
        result.found.append(info)
        result.open_hosts.append(f"{host}:{port}")
    except DiscoveryError as exc:
        result.errors.append(str(exc))
    return result


def expand_targets(target: str) -> list[str]:
    """Развернуть цель сканирования: IP, hostname, CIDR или диапазон 192.168.1.10-20."""
    t = (target or "").strip()
    if not t:
        raise ValueError("Не задан адрес для поиска")
    if "/" in t:
        try:
            net = ipaddress.ip_network(t, strict=False)
        except ValueError as exc:
            raise ValueError(f"Некорректная сеть: {t!r}") from exc
        if net.num_addresses > MAX_SCAN_HOSTS:
            raise ValueError(
                f"Слишком большая сеть ({net.num_addresses} адресов), максимум {MAX_SCAN_HOSTS}"
            )
        hosts = [str(ip) for ip in net.hosts()]
        if not hosts and net.num_addresses == 1:
            hosts = [str(net.network_address)]
        return hosts
    if "-" in t and "." in t:
        base, _, tail = t.rpartition(".")
        if "-" in tail:
            start_s, end_s = tail.split("-", 1)
            try:
                start, end = int(start_s), int(end_s)
                ipaddress.ip_address(f"{base}.{start}")
                ipaddress.ip_address(f"{base}.{end}")
            except ValueError as exc:
                raise ValueError(f"Некорректный диапазон: {t!r}") from exc
            if end < start or end - start + 1 > MAX_SCAN_HOSTS:
                raise ValueError(f"Некорректный диапазон: {t!r}")
            return [f"{base}.{i}" for i in range(start, end + 1)]
    # Похоже на IPv4-литерал (только цифры и точки) — проверяем корректность
    if t.replace(".", "").isdigit() and t.count(".") == 3:
        try:
            ipaddress.IPv4Address(t)
        except ValueError as exc:
            raise ValueError(f"Некорректный IP-адрес: {t!r}") from exc
    return [t]


async def scan_network(
    target: str,
    port: int = DEFAULT_PORT,
    timeout: float = 1.5,
    concurrency: int = 64,
) -> DiscoveryResult:
    """Просканировать хост/подсеть/диапазон на наличие OPC UA серверов."""
    result = DiscoveryResult()
    if "://" in target:
        return await discover_url(target, timeout=max(timeout, 3.0))

    hosts = expand_targets(target)
    result.scanned = len(hosts)
    semaphore = asyncio.Semaphore(max(1, min(concurrency, 256)))

    async def worker(host: str):
        async with semaphore:
            return host, await discover_host(host, port, timeout)

    tasks = [asyncio.create_task(worker(h)) for h in hosts]
    for fut in asyncio.as_completed(tasks):
        host, (servers, error) = await fut
        if servers:
            result.found.extend(servers)
            result.open_hosts.append(f"{host}:{port}")
            for srv in servers:
                for ep in srv.endpoints:
                    pass
        elif error and len(result.errors) < 20:
            result.errors.append(error)
    result.errors = result.errors[:20]
    return result
