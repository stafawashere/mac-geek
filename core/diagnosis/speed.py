"""What makes this Mac slow now: load, memory, heat, the busiest programs and what one of them is doing."""
import os
import time

from diagnosis import activity, programs
from diagnosis.rules import Rule, say
from observe import Unread, label, run
from readings import baseline, heat as sensed_heat, memory, power, space

GROWTH_SECONDS = 6
GROWTH_MIB = 50
GRAPHICS_BUSY_PERCENT = 80
GRAPHICS_LEADER_PERCENT = 50
DISK_BUSY_MB_S = 100


def load():
   return {"load_per_core": round(os.getloadavg()[0] / os.cpu_count(), 2), "cores": os.cpu_count()}


def heat():
   return {name: power.heat()[name] for name in ("thermal_state", "low_power_mode")}


def sensed():
   facts = {}
   for names, reader in ((("cpu_hottest_c", "gpu_hottest_c"), sensed_heat.temperatures), (("fans",), sensed_heat.fans)):
      try:
         values = reader()
      except Unread as error:
         values = dict.fromkeys(names, error)

      facts.update((name, values[name]) for name in names)

   return facts


def fans_taken_over(rows):
   is_manual = rows != "none" and any(row["manual"] for row in rows)

   return say(is_manual, "Another app controls the fans.")


def working(row):
   return {"name": programs.name_of(row), "cpu_percent": row["cpu"], **programs.app_of(row), **programs.lifetime(row["pid"])}


def describe(row):
   """One busy program in a sentence, with its average when it could be read."""
   source = " from " + row["app"] if "app" in row else ""
   past = ", and averaged %s over the %s minutes the Mac was awake since it started" % (round(row["average_percent"]), row["awake_minutes"]) if "average_percent" in row else ""

   return "%s%s is using %s percent of one processor core%s." % (row["name"], source, round(row["cpu_percent"]), past)


def graphics_heavy(percent, rows):
   """Only when one program accounts for most of a busy graphics processor."""
   is_busy = percent >= GRAPHICS_BUSY_PERCENT
   has_leader = bool(rows) and rows[0]["percent_of_window"] >= GRAPHICS_LEADER_PERCENT
   if not (is_busy and has_leader):
      return None

   source = " from " + rows[0]["app"] if "app" in rows[0] else ""
   drawing = " It draws on screen for every app, so another app can be behind it." if rows[0]["name"] == "WindowServer" else ""

   return "%s%s used the graphics processor for %s percent of the last second.%s" % (rows[0]["name"], source, round(rows[0]["percent_of_window"]), drawing)


def disk_heavy(read, written, rows):
   total = read + written
   if total < DISK_BUSY_MB_S:
      return None

   moved = "The disk moved %s MB a second just now" % round(total)
   leader = rows[0]["read_mb_s"] + rows[0]["written_mb_s"] if rows else 0
   if leader < total / 2:
      return moved + ". The program behind it is not known, as it can be a macOS service or one that just started."

   return "%s, mostly for %s." % (moved, rows[0]["name"])


def busy():
   rows, span = programs.current(programs.TOP_SECONDS)

   return {
      "cpu_measured_over": span,
      "top_cpu": [working(row) for row in programs.highest(rows, "cpu")],
      "top_memory": [{"name": programs.name_of(row), "memory_mib": round(row["bytes"] / 1024**2)} for row in programs.highest(rows, "bytes") if row["bytes"]],
      "busiest_cpu_percent": programs.highest(rows, "cpu")[0]["cpu"],
      "processor_percent_in_use": round(sum(row["cpu"] for row in rows) / os.cpu_count()),
   }


def background():
   """Jobs macOS keeps running for this account that are neither an app nor its own."""
   lines = run("/bin/launchctl", "list").splitlines()
   if not lines or not lines[0].startswith("PID"):
      raise Unread("unavailable")

   rows = []
   for process, _, title in (line.split("\t") for line in lines[1:]):
      is_theirs = not title.startswith(("com.apple.", "application."))
      size = programs.footprint(int(process)) if process.isdigit() and is_theirs else None
      if size is not None:
         rows.append({"name": label(title), "memory_mib": round(size / 1024**2)})

   return {"background_jobs": sorted(rows, key=lambda row: -row["memory_mib"]), "background_job_count": len(rows)}


def growth():
   """Programs of this account whose memory grew between two looks."""
   before = {pid: size for pid in programs.identifiers() for size in [programs.footprint(pid)] if size is not None}
   if not before:
      raise Unread("denied")

   time.sleep(GROWTH_SECONDS)
   grown = {pid: ((programs.footprint(pid) or 0) - size) / 1024**2 for pid, size in before.items()}
   rows = [{"name": programs.program(pid, "unknown"), "grew_mib": round(size)} for pid, size in grown.items() if size >= GROWTH_MIB]

   return {"memory_growth": sorted(rows, key=lambda row: -row["grew_mib"]), "growth_seconds": GROWTH_SECONDS}


def busiest():
   return {"sampled": programs.sample_busiest()}


READERS = {
   "glance": (
      (("load_per_core", "cores"), load),
      (("pressure",), memory.pressure),
      (("swap_used_gb",), memory.swap),
      (("installed_gib",), memory.installed),
      (("thermal_state", "low_power_mode"), heat),
      (("free_gb", "total_gb"), space.volume),
      (("uptime_days",), baseline.uptime),
   ),
   "check": (
      (activity.FIELDS, activity.measured),
      (("top_cpu", "top_memory", "busiest_cpu_percent", "processor_percent_in_use", "cpu_measured_over"), busy),
      (("background_jobs", "background_job_count"), background),
      (("cpu_hottest_c", "gpu_hottest_c", "fans"), sensed),
   ),
   "trace": ((("memory_growth", "growth_seconds"), growth), (("sampled",), busiest)),
}
RULES = (
   Rule("memory-critical", "act", ("pressure",), lambda pressure: say(pressure == "critical", "Memory is critically short, so close the biggest app you do not need."), "observe kind=memory"),
   Rule("memory-warning", "watch", ("pressure",), lambda pressure: say(pressure == "warning", "Memory is getting short."), "observe kind=memory"),
   Rule("hot", "act", ("thermal_state",), lambda state: say(state in ("serious", "critical"), "The Mac is slowing itself down because it is hot."), "guide topic=heat"),
   Rule("fans-manual", "watch", ("fans",), fans_taken_over),
   Rule("disk-nearly-full", "act", ("free_gb", "total_gb"), lambda free, total: say(free < 10 or free < total * 0.03, "The disk is nearly full, with %s GB free, which slows everything." % free), "diagnose area=storage depth=check"),
   Rule("one-busy-program", "watch", ("top_cpu", "busiest_cpu_percent"), lambda top, percent: say(percent >= 90, describe(top[0]))),
   Rule("busy", "watch", ("load_per_core",), lambda load: say(load >= 1.5, "More work is waiting than the processor can start at once.")),
   Rule("graphics-busy", "watch", ("gpu_percent", "top_gpu"), graphics_heavy),
   Rule("disk-busy", "watch", ("disk_read_mb_s", "disk_written_mb_s", "top_disk"), disk_heavy),
   Rule("much-swap", "watch", ("swap_used_gb", "installed_gib"), lambda used, size: say(used >= size / 2, "%s GB of memory was moved to the disk, so going back to an app left open can be slow." % used), "observe kind=processes"),
   Rule("long-uptime", "watch", ("uptime_days",), lambda days: say(days >= 30, "The Mac has run %s days without a restart, which is an easy thing to try." % round(days))),
   Rule("low-power", "watch", ("low_power_mode",), lambda is_on: say(is_on, "Low Power Mode is on, which lowers speed.")),
   Rule("growing", "watch", ("memory_growth", "growth_seconds"), lambda rows, seconds: say(rows, "%s gained %s MiB of memory in %s seconds." % (rows[0]["name"], rows[0]["grew_mib"], seconds) if rows else None)),
)
