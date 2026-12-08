"""Safety gates for outgoing API calls (design §6.2).

* **Egress allow-list** — the target host must be the environment's base URL
  host, a host of its service map, an ``egress_allow`` entry of the
  environment (``api.example.com``, ``*.example.com``, ``10.0.0.0/8``) or of the
  global ``apiauto.egress_allow`` setting.
* **SSRF** — loopback / private / link-local / CGNAT addresses are refused
  unless the environment sets ``allow_private``; the cloud metadata range
  (169.254.0.0/16) is refused unless it is listed explicitly.
* **Production read-only** — ``production`` environments only allow GET /
  HEAD / OPTIONS; any other method needs an active approval whose scope
  covers the case.
* Redirects are followed manually and every hop is re-checked.
"""

from __future__ import annotations

import fnmatch
import ipaddress
import socket
from typing import Any, Iterable
from urllib.parse import urlsplit

READ_ONLY_METHODS = {"GET", "HEAD", "OPTIONS"}

_METADATA = ipaddress.ip_network("169.254.0.0/16")
_PRIVATE_NETS = [
    ipaddress.ip_network(n)
    for n in (
        "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "0.0.0.0/8",
        "::1/128", "fc00::/7", "fe80::/10", "::/128",
    )
]


class EgressDenied(PermissionError):
    """Raised when a request is blocked by a safety gate (error_kind=blocked)."""


def host_of(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def _match_entry(host: str, ips: list[ipaddress._BaseAddress], entry: str) -> bool:
    entry = entry.strip().lower()
    if not entry:
        return False
    if "://" in entry:
        entry = host_of(entry)
    try:
        net = ipaddress.ip_network(entry, strict=False)
        return any(ip in net for ip in ips) or (host and _is_ip(host) and ipaddress.ip_address(host) in net)
    except ValueError:
        pass
    return fnmatch.fnmatch(host, entry) or host == entry


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def resolve_ips(host: str) -> list[ipaddress._BaseAddress]:
    if _is_ip(host):
        return [ipaddress.ip_address(host)]
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        return []
    out = []
    for info in infos:
        try:
            out.append(ipaddress.ip_address(info[4][0].split("%")[0]))
        except ValueError:
            continue
    return out


class EgressPolicy:
    def __init__(
        self,
        *,
        allowed_hosts: Iterable[str],
        allow_entries: Iterable[str] = (),
        allow_private: bool = False,
        resolver: Any = None,
    ) -> None:
        self.allowed_hosts = {h.lower() for h in allowed_hosts if h}
        self.allow_entries = [e for e in allow_entries if str(e).strip()]
        self.allow_private = allow_private
        self.resolver = resolver or resolve_ips

    def check(self, url: str) -> None:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https"):
            raise EgressDenied(f"scheme not allowed: {parts.scheme or '(none)'}")
        host = (parts.hostname or "").lower()
        if not host:
            raise EgressDenied("URL has no host")
        ips = self.resolver(host)
        explicit = any(_match_entry(host, ips, e) for e in self.allow_entries)
        if host not in self.allowed_hosts and not explicit:
            raise EgressDenied(
                f"host {host} is not in the environment's service map or egress allow-list"
            )
        for ip in ips:
            if ip in _METADATA or (getattr(ip, "ipv4_mapped", None) and ip.ipv4_mapped in _METADATA):
                if not any(_match_entry(host, [ip], e) for e in self.allow_entries if not e.strip().startswith("*")):
                    raise EgressDenied(f"{host} resolves to the link-local / metadata range ({ip})")
            elif any(ip in net for net in _PRIVATE_NETS) and not self.allow_private and not explicit:
                raise EgressDenied(f"{host} resolves to a private / loopback address ({ip}); enable 'allow private' for this environment")


def check_method(method: str, *, protection: str, approvals: list[dict[str, Any]], case_id: int | None) -> dict[str, Any] | None:
    """Production gate. Returns the approval used (for audit) or ``None``."""
    method = method.upper()
    if protection != "production" or method in READ_ONLY_METHODS:
        return None
    for approval in approvals:
        scope = approval.get("scope") or {}
        if scope.get("all") or (case_id is not None and int(case_id) in {int(i) for i in scope.get("case_ids") or []}):
            methods = {m.upper() for m in scope.get("methods") or []}
            if not methods or method in methods:
                return approval
    raise EgressDenied(f"{method} is not allowed on a production environment without an approval")


__all__ = ["EgressDenied", "EgressPolicy", "READ_ONLY_METHODS", "check_method", "host_of", "resolve_ips"]
