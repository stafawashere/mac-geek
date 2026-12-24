"""Which Mac this is, which macOS it runs and how long it has been up."""
import ctypes
import os
import re
import time

from observe import label, sysctl, sysctl_number, sysctl_text


def version():
   return {"macos": sysctl_text("kern.osproductversion") or None}


def build():
   return {"build": sysctl_text("kern.osversion") or None}


def model():
   return {"model": label(sysctl_text("hw.model")) or None}


def chip():
   brand = sysctl_text("machdep.cpu.brand_string")
   name = " ".join(re.sub(r"\((?:R|TM)\)|\bCPU\b|@", " ", brand).split())
   is_apple_silicon = name.startswith("Apple")

   return {"chip": label(name) or None, "architecture": "arm64" if is_apple_silicon else os.uname().machine}


def memory():
   return {"memory_gib": round(sysctl_number("hw.memsize") / 1024**3)}


def uptime():
   started = sysctl("kern.boottime", (ctypes.c_int64 * 2)())[0]

   return {"uptime_days": round((time.time() - started) / 86400, 1)}


READERS = (
   (("macos",), version),
   (("build",), build),
   (("model",), model),
   (("chip", "architecture"), chip),
   (("memory_gib",), memory),
   (("uptime_days",), uptime),
)
