"""Which apps crashed, when, and why the newest one did."""
from diagnosis import reports
from diagnosis.rules import Rule, say
from observe import Unread

DAYS = 30


def recent_counts():
   own, unread = reports.recent(reports.PERSON, 7)

   return {"app_crashes_7_days": reports.count(own, unread, "crash")}


def system_counts():
   found, unread = reports.recent(reports.SYSTEM, DAYS)
   week = [report for report in found if report.age <= 7]

   return {
      "system_crashes_7_days": reports.count(week, unread, "crash"),
      "panics_30_days": reports.count(found, unread, "panic"),
      "memory_kills_30_days": reports.count(found, unread, "memory"),
   }


def crashing():
   own, unread = reports.recent(reports.PERSON, DAYS)
   rows = reports.by_app(own)
   is_uncertain = unread and not rows

   return {
      "crashing_apps": Unread("denied") if is_uncertain else rows,
      "app_crashes_30_days": reports.count(own, unread, "crash"),
      "most_crashes_one_app": Unread("denied") if is_uncertain else max((row["count"] for row in rows), default=0),
      "reports_not_read": unread,
   }


def newest():
   own, unread = reports.recent(reports.PERSON, DAYS)
   crashes = sorted((report for report in own if report.kind == "crash"), key=lambda report: report.age)
   if not crashes:
      return {"newest_crash": Unread("denied") if unread else "none"}

   return {"newest_crash": {"app": crashes[0].app, "days_ago": round(crashes[0].age, 1), **reports.explain(crashes[0].path)}}


READERS = {
   "glance": ((("app_crashes_7_days",), recent_counts), (("system_crashes_7_days", "panics_30_days", "memory_kills_30_days"), system_counts)),
   "check": ((("crashing_apps", "app_crashes_30_days", "most_crashes_one_app", "reports_not_read"), crashing),),
   "trace": ((("newest_crash",), newest),),
}
RULES = (
   Rule("panic", "act", ("panics_30_days",), lambda count: say(count, "The whole Mac crashed %s time(s) in the last 30 days." % count), "guide topic=hardware"),
   Rule("one-app", "watch", ("crashing_apps", "most_crashes_one_app"), lambda rows, most: say(most >= 3, "%s crashed at least %s times in the last 30 days." % (rows[0]["name"], most) if rows else None), "follow problem=app-crashes"),
   Rule("memory-kills", "watch", ("memory_kills_30_days",), lambda count: say(count, "macOS closed programs %s time(s) in 30 days because memory ran out." % count), "diagnose area=speed depth=check"),
   Rule("unread-reports", "watch", ("reports_not_read",), lambda count: say(count, "%s crash report(s) could not be read, so the counts may be too low." % count)),
)
