"""The way out to the internet. Addresses are only ever named by class, and networks never by name."""
import ipaddress
import json
import os
import re

from diagnosis import programs
from diagnosis.rules import Rule, say
from observe import Unread, label, run

TUNNELS = ("utun", "ppp", "ipsec")
NAME_ASKED = "apple.com"
SHOWN = 5
LEAST_BYTES = 100
TRAFFIC_HEADER = ",bytes_in,bytes_out,"
TRAFFIC_COVERS = "the last second, without traffic that stays on this Mac"


def address_class(text):
   try:
      address = ipaddress.ip_address(text.split("%")[0])
   except ValueError:
      return "none"

   if address.is_loopback:
      return "this Mac"

   return "private" if address.is_private or address.is_link_local else "public"


def default_route():
   """Return the router and the interface. Routes marked I serve one interface only and are no way out."""
   output = run("/usr/sbin/netstat", "-rn")
   if "Destination" not in output:
      raise Unread("unavailable")

   listed = [line.split() for line in output.splitlines() if line.startswith("default")]
   rows = [row for row in listed if "I" not in row[2]]
   if not rows:
      return "none", "none"

   return rows[0][1], next(word for word in rows[0][3:] if re.fullmatch(r"[a-z]+\d+", word))


def route():
   router, interface = default_route()

   return {"default_route": "none" if interface == "none" else "present", "router": address_class(router)}


def name_servers():
   output = run("/usr/sbin/scutil", "--dns")
   if "DNS configuration" not in output:
      raise Unread("unavailable")

   first = output.partition("resolver #1")[2].partition("resolver #2")[0]
   servers = re.findall(r"nameserver\[\d+\] : (\S+)", first)

   return {"dns_servers": [address_class(server) for server in servers], "dns_server_count": len(servers)}


def proxy():
   output = run("/usr/sbin/scutil", "--proxy")
   if "<dictionary>" not in output:
      raise Unread("unavailable")

   return {"proxy": "on" if re.search(r"(Enable|EnableProxy) : 1", output) else "off"}


def vpn():
   listed = run("/usr/sbin/scutil", "--nc", "list")
   if "Available network connection services" not in listed:
      raise Unread("unavailable")

   is_connected = "(Connected)" in listed or default_route()[1].startswith(TUNNELS)

   return {"vpn": "connected" if is_connected else "not connected"}


def connection():
   interface = default_route()[1]
   if interface == "none":
      return {"connection": "none"}

   if interface.startswith(TUNNELS):
      return {"connection": "vpn"}

   services = json.loads(run("/usr/sbin/system_profiler", "SPNetworkDataType", "-json"))["SPNetworkDataType"]
   hardware = next((service["hardware"] for service in services if service.get("interface") == interface), "other")

   return {"connection": {"AirPort": "wi-fi", "Ethernet": "ethernet"}.get(hardware, "other")}


def listening():
   """Programs of this account that wait for connections, and whether another device could reach them."""
   output = run("/usr/sbin/lsof", "+c0", "-nP", "-a", "-u", str(os.getuid()), "-iTCP", "-sTCP:LISTEN", "-Fcn")
   name, found = "", {}
   for line in output.splitlines():
      if line.startswith("c"):
         name = label(re.sub(r"\\x([0-9a-f]{2})", lambda code: chr(int(code.group(1), 16)), line[1:]))
      elif line.startswith("n"):
         host, _, port = line[1:].rpartition(":")
         is_open = address_class(host.strip("[]")) != "this Mac"
         found[name, int(port)] = found.get((name, int(port)), False) or is_open

   if not found:
      raise Unread("unavailable")

   return {"listening": [{"name": name, "port": port, "reached_from": "the network" if is_open else "this Mac only"} for (name, port), is_open in sorted(found.items())]}


def parse_traffic(output):
   """The first block of nettop holds totals since each program connected. Only the second is the window."""
   blocks = output.split(TRAFFIC_HEADER)
   if len(blocks) < 3:
      raise Unread("unavailable")

   rows = []
   for line in blocks[-1].splitlines():
      row = re.fullmatch(r"(.*)\.(\d+),(\d+),(\d+),", line)
      if row:
         name, identifier, received, sent = row.groups()
         rows.append({"pid": int(identifier), "name": name, "received": int(received), "sent": int(sent)})

   return rows


def traffic():
   rows = parse_traffic(run("/usr/bin/nettop", "-P", "-n", "-d", "-L", "2", "-s", "1", "-x", "-t", "external", "-J", "bytes_in,bytes_out"))
   moving = [row for row in rows if row["received"] + row["sent"] >= LEAST_BYTES]
   busiest = sorted(moving, key=lambda row: row["received"] + row["sent"], reverse=True)[:SHOWN]
   found = [{"name": programs.name_of(row), **programs.app_of(row), "received_kb": round(row["received"] / 1000, 1), "sent_kb": round(row["sent"] / 1000, 1)} for row in busiest]

   return {"top_network": found, "network_measured_over": TRAFFIC_COVERS}


def wifi():
   """macOS scans for networks to answer this, which can take over ten seconds."""
   answer = json.loads(run("/usr/sbin/system_profiler", "SPAirPortDataType", "-json", seconds=30))["SPAirPortDataType"][0]
   current = [card["spairport_current_network_information"] for card in answer.get("spairport_airport_interfaces", ()) if "spairport_current_network_information" in card]
   if not current:
      return {"wifi_signal_dbm": "none", "wifi_noise_dbm": "none", "wifi_rate_mbps": "none"}

   signal, noise = re.findall(r"-?\d+", current[0]["spairport_signal_noise"])

   return {"wifi_signal_dbm": int(signal), "wifi_noise_dbm": int(noise), "wifi_rate_mbps": current[0].get("spairport_network_rate")}


def router_answers():
   router = default_route()[0]
   if address_class(router) == "none":
      return {"router_answers_of_4": "none"}

   output = run("/sbin/ping", "-c", "4", "-i", "0.3", "-t", "5", router, accept=(0, 2))
   received = re.search(r"(\d+) packets received", output)

   return {"router_answers_of_4": int(received.group(1)) if received else None}


def name_lookup():
   """dig asks the server itself, so an old answer kept on this Mac cannot pass for a working one. Exit 9 means no reply."""
   output = run("/usr/bin/dig", "+noall", "+comments", "+time=3", "+tries=1", NAME_ASKED, accept=(0, 9))

   if "status: NOERROR" in output:
      return {"name_lookup": "answered"}

   did_fail = "status: " in output or "no servers could be reached" in output

   return {"name_lookup": "no answer" if did_fail else None}


READERS = {
   "glance": ((("default_route", "router"), route), (("dns_servers", "dns_server_count"), name_servers), (("proxy",), proxy), (("vpn",), vpn)),
   "check": ((("connection",), connection), (("listening",), listening), (("top_network", "network_measured_over"), traffic)),
   "trace": (
      (("router_answers_of_4",), router_answers),
      (("name_lookup",), name_lookup),
      (("traffic_sent",), lambda: {"traffic_sent": "4 pings to the router and 1 name lookup for " + NAME_ASKED}),
      (("wifi_signal_dbm", "wifi_noise_dbm", "wifi_rate_mbps"), wifi),
   ),
}
RULES = (
   Rule("no-route", "act", ("default_route",), lambda state: say(state == "none", "The Mac has no way out to a network, so Wi-Fi or the cable is not connected."), "guide topic=wifi"),
   Rule("no-dns", "act", ("default_route", "dns_server_count"), lambda state, count: say(state != "none" and count == 0, "The network gave no DNS server, so names of sites cannot be found."), "guide topic=wifi"),
   Rule("router-silent", "watch", ("router_answers_of_4",), lambda count: say(count == 0, "The router did not answer a ping. Some routers never do."), "follow problem=no-internet"),
   Rule("lookup-failed", "act", ("name_lookup",), lambda state: say(state == "no answer", "The DNS server did not answer a name lookup."), "follow problem=no-internet"),
   Rule("weak-wifi", "watch", ("wifi_signal_dbm",), lambda signal: say(isinstance(signal, int) and signal < -72, "The Wi-Fi signal is weak at %s dBm." % signal), "guide topic=wifi"),
   Rule("vpn-on", "watch", ("vpn",), lambda state: say(state == "connected", "A VPN is connected and carries the traffic.")),
   Rule("proxy-on", "watch", ("proxy",), lambda state: say(state == "on", "A proxy is set, and pages stop loading if it is not running.")),
)
