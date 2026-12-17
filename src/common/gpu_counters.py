"""Load and video memory of a card that nvidia-smi does not know (AMD, Intel), read from the operating system.

    Windows  <- the "GPU Engine" and "GPU Adapter Memory" performance counters (the numbers of the Task Manager),
                read through pdh.dll. Works for every card with a WDDM 2.x driver, NVIDIA included.
    Linux    <- /sys/class/drm/card*/device/gpu_busy_percent and mem_info_vram_* (the amdgpu driver)

The card shown is the one with the most video memory in use: the one the model sits on. Its total memory is not in
these counters; it comes from llama.cpp's Vulkan library (gpu_backend.devices()) when that is loaded.
"""

import glob
import logging
import os
import re
import sys
import threading

logger = logging.getLogger(__name__)

_ENGINE = r"\GPU Engine(*)\Utilization Percentage"
_MEMORY = r"\GPU Adapter Memory(*)\Dedicated Usage"
_LUID = re.compile(r"luid_(0x[0-9a-fA-F]+_0x[0-9a-fA-F]+)")
_ENGTYPE = re.compile(r"engtype_(.+)$")


class _Pdh:
    """A PDH query with wildcard counters. Utilization is a rate: it needs two collections, so keep one instance."""

    PDH_MORE_DATA = 0x800007D2
    PDH_FMT_DOUBLE = 0x00000200
    PDH_FMT_NOCAP100 = 0x00008000

    def __init__(self, paths):
        import ctypes
        from ctypes import wintypes

        class Value(ctypes.Structure):
            _fields_ = [("CStatus", wintypes.DWORD), ("doubleValue", ctypes.c_double)]

        class Item(ctypes.Structure):
            _fields_ = [("szName", wintypes.LPWSTR), ("FmtValue", Value)]

        self._ctypes, self._Item = ctypes, Item
        pdh = ctypes.WinDLL("pdh")
        pdh.PdhOpenQueryW.restype = wintypes.DWORD
        pdh.PdhOpenQueryW.argtypes = [wintypes.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(wintypes.HANDLE)]
        pdh.PdhAddEnglishCounterW.restype = wintypes.DWORD
        pdh.PdhAddEnglishCounterW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, ctypes.c_size_t,
                                              ctypes.POINTER(wintypes.HANDLE)]
        pdh.PdhCollectQueryData.restype = wintypes.DWORD
        pdh.PdhCollectQueryData.argtypes = [wintypes.HANDLE]
        pdh.PdhGetFormattedCounterArrayW.restype = wintypes.DWORD
        pdh.PdhGetFormattedCounterArrayW.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                                     ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        self._pdh = pdh
        self._query = wintypes.HANDLE()
        if pdh.PdhOpenQueryW(None, 0, ctypes.byref(self._query)):
            raise OSError("PdhOpenQuery failed")
        self._counters = {}
        for key, path in paths.items():
            handle = wintypes.HANDLE()
            if pdh.PdhAddEnglishCounterW(self._query, path, 0, ctypes.byref(handle)) == 0:
                self._counters[key] = handle
        if not self._counters:
            raise OSError("no GPU performance counters on this system")
        pdh.PdhCollectQueryData(self._query)

    def collect(self):
        self._pdh.PdhCollectQueryData(self._query)

    def values(self, key):
        """{instance name: value} of one wildcard counter from the last collection; {} when it has none."""
        ctypes = self._ctypes
        handle = self._counters.get(key)
        if handle is None:
            return {}
        size, count = ctypes.c_ulong(0), ctypes.c_ulong(0)
        fmt = self.PDH_FMT_DOUBLE | self.PDH_FMT_NOCAP100
        status = self._pdh.PdhGetFormattedCounterArrayW(handle, fmt, ctypes.byref(size), ctypes.byref(count), None)
        if status != self.PDH_MORE_DATA or not size.value:
            return {}
        buffer = ctypes.create_string_buffer(size.value)
        if self._pdh.PdhGetFormattedCounterArrayW(handle, fmt, ctypes.byref(size), ctypes.byref(count), buffer):
            return {}
        items = ctypes.cast(buffer, ctypes.POINTER(self._Item))
        found = {}
        for i in range(count.value):
            item = items[i]
            if item.FmtValue.CStatus in (0, 1):          # PDH_CSTATUS_VALID_DATA, PDH_CSTATUS_NEW_DATA
                found[item.szName] = item.FmtValue.doubleValue
        return found


def summarize(engines, memory):
    """{'util': %, 'mem_used_mb'} of the card with the most dedicated memory in use, from the raw counter values;
    None without any card. Load as in the Task Manager: per engine type the sum over processes, then the busiest type.
    A plain function so the rule is easy to test."""
    used = {}
    for name, value in memory.items():
        match = _LUID.search(name)
        if match:
            used[match.group(1)] = used.get(match.group(1), 0.0) + value
    if not used:
        return None
    card = max(used, key=used.get)
    per_type = {}
    for name, value in engines.items():
        luid, kind = _LUID.search(name), _ENGTYPE.search(name)
        if luid and kind and luid.group(1) == card:
            per_type[kind.group(1)] = per_type.get(kind.group(1), 0.0) + value
    util = min(max(per_type.values(), default=0.0), 100.0)
    return {"util": util, "mem_used_mb": used[card] / 1024 ** 2}


def _read_int(path):
    try:
        with open(path, encoding="utf-8") as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


def linux_stats(root="/sys/class/drm"):
    """amdgpu: {'util', 'mem_used_mb', 'mem_total_mb'} of the card with the most video memory, or None."""
    best = None
    for device in glob.glob(os.path.join(root, "card*", "device")):
        total = _read_int(os.path.join(device, "mem_info_vram_total"))
        used = _read_int(os.path.join(device, "mem_info_vram_used"))
        if not total or used is None:
            continue
        busy = _read_int(os.path.join(device, "gpu_busy_percent"))
        stats = {"util": float(busy or 0), "mem_used_mb": used / 1024 ** 2, "mem_total_mb": total / 1024 ** 2}
        if best is None or stats["mem_total_mb"] > best["mem_total_mb"]:
            best = stats
    return best


_lock = threading.Lock()
_pdh = None
_pdh_failed = False
_total_mb = None


def _windows_counters():
    global _pdh, _pdh_failed
    if _pdh is None and not _pdh_failed:
        try:
            _pdh = _Pdh({"engine": _ENGINE, "memory": _MEMORY})
        except Exception:
            _pdh_failed = True
            logger.debug("Cannot open the GPU performance counters", exc_info=True)
    return _pdh


def _vulkan_total_mb():
    """Size of the card's video memory as llama.cpp's Vulkan library reports it (asked once), or None."""
    global _total_mb
    if _total_mb is None:
        try:
            from common import gpu_backend
            found = gpu_backend.devices() if gpu_backend.current() == "vulkan" else []
            _total_mb = found[0]["vram_gb"] * 1024 if found else 0.0
        except Exception:
            _total_mb = 0.0
    return _total_mb or None


def live_stats():
    """{'util': %, 'mem_used_mb', 'mem_total_mb' (None when unknown), 'temp': None} of the card, or None."""
    try:
        if sys.platform == "win32":
            with _lock:
                pdh = _windows_counters()
                if pdh is None:
                    return None
                pdh.collect()
                stats = summarize(pdh.values("engine"), pdh.values("memory"))
            if stats is None:
                return None
            stats["mem_total_mb"] = _vulkan_total_mb()
        elif sys.platform.startswith("linux"):
            stats = linux_stats()
            if stats is None:
                return None
        else:
            return None
    except Exception:
        logger.debug("Cannot read the GPU counters", exc_info=True)
        return None
    stats["temp"] = None
    return stats


def vram_used_mb():
    """Video memory in use on the card in MB, or None when the system does not tell."""
    stats = live_stats()
    return stats["mem_used_mb"] if stats else None
