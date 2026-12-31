"""Enumerate local NIC addresses without the psutil POSIX crash on getifaddrs() failure."""

from __future__ import annotations

import ctypes
import ctypes.util
import socket
import sys
from functools import lru_cache
from typing import Any, NamedTuple

_ORIGINAL_PSUTIL_NET_IF_ADDRS: Any = None


class InterfaceAddress(NamedTuple):
    family: int
    address: str


class _IfAddrs(ctypes.Structure):
    pass


_IfAddrs._fields_ = [
    ("ifa_next", ctypes.POINTER(_IfAddrs)),
    ("ifa_name", ctypes.c_char_p),
    ("ifa_flags", ctypes.c_uint),
    ("ifa_addr", ctypes.c_void_p),
    ("ifa_netmask", ctypes.c_void_p),
    ("ifa_dstaddr", ctypes.c_void_p),
    ("ifa_data", ctypes.c_void_p),
]


def _sockaddr_family(ptr: int) -> int:
    if sys.platform == "darwin":
        return ctypes.c_uint8.from_address(ptr + 1).value
    return ctypes.c_uint16.from_address(ptr).value


def _parse_sockaddr(ptr: int) -> InterfaceAddress | None:
    family = _sockaddr_family(ptr)
    if family == socket.AF_INET:
        packed = bytes((ctypes.c_ubyte * 4).from_address(ptr + 4))
        return InterfaceAddress(family, socket.inet_ntop(socket.AF_INET, packed))
    if family == socket.AF_INET6:
        packed = bytes((ctypes.c_ubyte * 16).from_address(ptr + 8))
        address = socket.inet_ntop(socket.AF_INET6, packed)
        scope = ctypes.c_uint32.from_address(ptr + 24).value
        if scope:
            try:
                address = f"{address}%{socket.if_indextoname(scope)}"
            except OSError:
                address = f"{address}%{scope}"
        return InterfaceAddress(family, address)
    return None


@lru_cache(maxsize=1)
def _libc() -> ctypes.CDLL:
    if sys.platform == "darwin":
        library = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
    else:
        library_name = ctypes.util.find_library("c") or "libc.so.6"
        library = ctypes.CDLL(library_name, use_errno=True)
    library.getifaddrs.argtypes = [ctypes.POINTER(ctypes.POINTER(_IfAddrs))]
    library.getifaddrs.restype = ctypes.c_int
    library.freeifaddrs.argtypes = [ctypes.POINTER(_IfAddrs)]
    library.freeifaddrs.restype = None
    return library


def getifaddrs_available() -> bool:
    """Return True when a safe getifaddrs() probe succeeds."""
    if sys.platform == "win32":
        return True
    try:
        library = _libc()
    except OSError:
        return False
    head = ctypes.POINTER(_IfAddrs)()
    if library.getifaddrs(ctypes.byref(head)) != 0:
        return False
    if head:
        library.freeifaddrs(head)
    return True


def _posix_net_if_addrs() -> dict[str, list[InterfaceAddress]]:
    try:
        library = _libc()
    except OSError:
        return {}
    head = ctypes.POINTER(_IfAddrs)()
    if library.getifaddrs(ctypes.byref(head)) != 0:
        return {}
    found: dict[str, list[InterfaceAddress]] = {}
    try:
        node = head
        while node:
            item = node.contents
            name = item.ifa_name.decode("utf-8", "replace") if item.ifa_name else ""
            if name and item.ifa_addr:
                parsed = _parse_sockaddr(item.ifa_addr)
                if parsed is not None:
                    found.setdefault(name, []).append(parsed)
            node = item.ifa_next
    finally:
        if head:
            library.freeifaddrs(head)
    return found


def net_if_addrs() -> dict[str, list[InterfaceAddress]]:
    """Return IPv4/IPv6 addresses keyed by interface name.

    psutil 7.x abort()s when getifaddrs() fails, which happens in the Cursor
    macOS sandbox. This path returns {} instead of crashing.
    """
    if sys.platform == "win32":
        import psutil

        source = _ORIGINAL_PSUTIL_NET_IF_ADDRS or psutil.net_if_addrs
        return {
            name: [
                InterfaceAddress(item.family, item.address)
                for item in addresses
                if item.family in {socket.AF_INET, socket.AF_INET6} and item.address
            ]
            for name, addresses in source().items()
        }
    try:
        return _posix_net_if_addrs()
    except (OSError, ValueError, ctypes.ArgumentError):
        return {}


def install_psutil_guard() -> None:
    """Replace psutil.net_if_addrs() with a wrapper that cannot abort the process."""
    global _ORIGINAL_PSUTIL_NET_IF_ADDRS
    try:
        import psutil
    except ImportError:
        return
    current = getattr(psutil, "net_if_addrs", None)
    if getattr(current, "_mydgx_guard", False):
        return
    _ORIGINAL_PSUTIL_NET_IF_ADDRS = current

    def guarded_net_if_addrs() -> dict[str, list[Any]]:
        if sys.platform != "win32" and not getifaddrs_available():
            return {}
        if _ORIGINAL_PSUTIL_NET_IF_ADDRS is None:
            return {}
        return _ORIGINAL_PSUTIL_NET_IF_ADDRS()

    guarded_net_if_addrs._mydgx_guard = True  # type: ignore[attr-defined]
    psutil.net_if_addrs = guarded_net_if_addrs
