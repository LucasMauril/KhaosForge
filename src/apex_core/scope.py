import ipaddress
import json
import os
import re
from pathlib import Path
from typing import List, Tuple, Union
from urllib.parse import urlsplit

Network = Union[ipaddress.IPv4Network, ipaddress.IPv6Network]

_LABEL = r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?"
_HOSTNAME = re.compile(rf"{_LABEL}(?:\.{_LABEL})*")

class ScopeViolationError(PermissionError):
    """Raised when an operation attempts to target an unauthorized host, IP, or network."""
    pass

def _network(text: str) -> Network:
    if "%" in text:  # an IPv6 zone id may hold arbitrary text
        raise ValueError("IPv6 zone ids are not supported")
    return ipaddress.ip_network(text, strict=False)

def _url_host(host: Union[Network, str]) -> str:
    if isinstance(host, str):
        return host
    text = str(host.network_address) if host.num_addresses == 1 else str(host)
    return f"[{text}]" if host.version == 6 and host.num_addresses == 1 else text

def parse_target(target: str) -> Tuple[Union[Network, str], str]:
    """
    Returns (host, origin). host is an IP network or a hostname; origin is rebuilt
    from scheme, host and port only, so nothing unchecked reaches a tool.
    """
    text = target.strip().lower()
    if not re.fullmatch(r"[!-~]+", text) or "\\" in text:
        raise ValueError(f"Invalid target '{target}'")
    try:
        network = _network(text)
        return network, _url_host(network)
    except ValueError:
        pass

    parts = urlsplit(text if "://" in text else f"//{text}")
    if parts.scheme not in ("", "http", "https") or "@" in parts.netloc:
        raise ValueError(f"Unsupported scheme or embedded credentials in '{target}'")
    port = parts.port
    name = (parts.hostname or "").removesuffix(".")
    try:
        host = _network(name)
    except ValueError:
        if not _HOSTNAME.fullmatch(name):
            raise ValueError(f"Invalid host in '{target}'")
        host = name
    origin = _url_host(host)
    if parts.scheme:
        origin = f"{parts.scheme}://{origin}"
    if port is not None:
        origin = f"{origin}:{port}"
    return host, origin

def scope_path() -> Path:
    return Path(os.environ.get("KHAOS_SCOPE") or Path.home() / ".khaos" / "scope.json")

class ScopeGuard:
    """
    Enforces strict rules of engagement boundaries.
    Validates targets before any network probe, scanner, or tool is invoked.
    """
    def __init__(self, allowed_domains: List[str] = None, allowed_cidrs: List[str] = None):
        self.allowed_domains = [d.lower().strip() for d in (allowed_domains or [])]
        for domain in self.allowed_domains:
            if not _HOSTNAME.fullmatch(domain):
                raise ValueError(f"Invalid domain '{domain}': use a plain name such as 'target.com' (subdomains are included)")
        self.allowed_networks = []
        for cidr in (allowed_cidrs or []):
            try:
                self.allowed_networks.append(ipaddress.ip_network(cidr.strip(), strict=False))
            except ValueError as err:
                raise ValueError(f"Invalid CIDR block '{cidr}': {err}")

    @classmethod
    def from_file(cls) -> "ScopeGuard":
        """Loads the operator-owned scope file. Any problem with it denies everything."""
        path = scope_path()
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            lists = [data["allowed_domains"], data["allowed_cidrs"]]
            if not all(isinstance(items, list) and all(isinstance(i, str) for i in items) for items in lists):
                raise ValueError("'allowed_domains' and 'allowed_cidrs' must be lists of strings")
            return cls(*lists)
        except (OSError, ValueError, KeyError, TypeError) as err:
            raise ScopeViolationError(f"[SCOPE VIOLATION] No valid scope file at {path}: {err!r}") from err

    def is_allowed(self, target: str) -> bool:
        try:
            host, _ = parse_target(target)
        except ValueError:
            return False
        if isinstance(host, str):
            return any(host == d or host.endswith("." + d) for d in self.allowed_domains)
        return any(host.version == net.version and host.subnet_of(net) for net in self.allowed_networks)

    def enforce(self, target: str):
        if not self.is_allowed(target):
            raise ScopeViolationError(
                f"[SCOPE VIOLATION] Target '{target}' is not in authorized scope. Aborting execution."
            )
