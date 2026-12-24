"""Memory size, how strained it is, and how much has moved to disk."""
import ctypes

from observe import gigabytes, sysctl, sysctl_number

PRESSURE = {1: "normal", 2: "warning", 4: "critical"}


class SwapUsage(ctypes.Structure):
   _fields_ = [
      ("total", ctypes.c_uint64),
      ("available", ctypes.c_uint64),
      ("used", ctypes.c_uint64),
      ("page_size", ctypes.c_uint32),
      ("is_encrypted", ctypes.c_uint32),
   ]


def installed():
   return {"installed_gib": round(sysctl_number("hw.memsize") / 1024**3)}


def pressure():
   return {"pressure": PRESSURE.get(sysctl_number("kern.memorystatus_vm_pressure_level", ctypes.c_int32))}


def available():
   return {"available_percent": sysctl_number("kern.memorystatus_level", ctypes.c_int32)}


def swap():
   return {"swap_used_gb": gigabytes(sysctl("vm.swapusage", SwapUsage()).used)}


READERS = (
   (("installed_gib",), installed),
   (("pressure",), pressure),
   (("available_percent",), available),
   (("swap_used_gb",), swap),
)
