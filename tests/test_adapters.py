import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from unittest import mock

import helper
import registry

sys.path.insert(0, os.path.join(helper.ROOT, "adapters"))
import cli
import mcp_server

SERVER = os.path.join(helper.ROOT, "adapters", "mcp_server.py")
MODERN = {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}


def serve(*messages, **environment):
   lines = "".join((message if isinstance(message, str) else json.dumps(message)) + "\n" for message in messages)
   done = subprocess.run(
      ["/usr/bin/python3", "-I", "-B", SERVER],
      input=lines,
      capture_output=True,
      text=True,
      timeout=30,
      env={**os.environ, **environment},
   )

   return [json.loads(line) for line in done.stdout.splitlines()]


def request(method, **params):
   return {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}


def through_server(name, arguments, **environment):
   reply = serve(request("tools/call", name=name, arguments=arguments, _meta=MODERN), **environment)[0]["result"]

   return json.loads(reply["content"][0]["text"]), reply["isError"]


def through_command(name, arguments, **environment):
   result, code = helper.mac_geek(name, *(field + "=" + value for field, value in arguments.items()), **environment)

   return result, code != 0


class SameResultTest(helper.DataFolder):
   def folders(self):
      parent = os.path.dirname(self.data)

      return ({"MAC_GEEK_DATA": os.path.join(parent, name)} for name in ("command", "server"))

   def assert_same(self, name, arguments):
      command, server = self.folders()
      first = through_command(name, arguments, **command)
      self.assertEqual(first, through_server(name, arguments, **server), name)

      return first[0]

   def test_stable_operations_return_the_same_result(self):
      self.assert_same("guide", {"topic": "audio"})
      self.assert_same("preview_setting", {"setting": "path-bar", "value": "on"})
      self.assertEqual(self.assert_same("undo", {"change": "00000000"})["status"], "unknown_change")

      self.assertEqual(self.assert_same("remember", {"field": "tone", "value": "brief"})["status"], "ok")
      fix = {"field": "problem", "value": "slow tabs", "tried": "closed tabs", "result": "fixed"}
      self.assertEqual(self.assert_same("remember", fix)["status"], "ok")
      self.assertEqual(self.assert_same("recall", {})["preferences"]["tone"]["value"], "brief")
      self.assertEqual(self.assert_same("forget", {"scope": "all"})["status"], "ok")
      self.assertEqual(self.assert_same("observe", {"kind": "nothing"})["status"], "refused")

   def test_changes_return_the_same_result(self):
      """Runs both adapters over settings held in memory, so no real preference can be written."""
      steps = (
         ("apply_setting", {"setting": "path-bar", "value": "on", "expect": "off"}, "conflict"),
         ("apply_setting", {"setting": "path-bar", "value": "on", "expect": "unset"}, "applied"),
         ("apply_setting", {"setting": "path-bar", "value": "on", "expect": "on"}, "already_set"),
         ("undo", {"change": "0a0a0a0a"}, "undone"),
      )
      results = []
      for folder, call in zip(self.folders(), (self.command_in_process, self.server_in_process)):
         held = {}

         def write(setting, value):
            held[setting] = value
            return True

         with mock.patch.dict(os.environ, folder), mock.patch("secrets.token_hex", return_value="0a0a0a0a"):
            with mock.patch("preferences.read", lambda setting: held.get(setting, "unset")), mock.patch("preferences.write", write):
               results.append([call(name, arguments) for name, arguments, _ in steps])

         self.assertEqual(held, {"path-bar": "unset"})

      self.assertEqual(results[0], results[1])
      self.assertEqual([json.loads(text)["status"] for text, _ in results[0]], [status for _, _, status in steps])

   def command_in_process(self, name, arguments):
      printed = io.StringIO()
      with redirect_stdout(printed):
         code = cli.main([name, *(field + "=" + value for field, value in arguments.items())])

      return printed.getvalue().strip(), code != 0

   def server_in_process(self, name, arguments):
      reply = mcp_server.call({"name": name, "arguments": arguments})

      return reply["content"][0]["text"], reply["isError"]

   def test_live_readings_have_the_same_status_and_fields(self):
      for kind in registry.KINDS:
         with self.subTest(kind=kind):
            command, server = (call("observe", {"kind": kind})[0] for call in (through_command, through_server))
            self.assertEqual((command["status"], command["missing"]), (server["status"], server["missing"]))
            self.assertEqual(set(command["facts"]), set(server["facts"]))

   def test_both_pass_the_registry_result_through_unchanged(self):
      for result, is_error in (({"status": "partial", "facts": {"a": None, "b": "\u00e9"}}, False), ({"status": "busy"}, True)):
         for name, operation in registry.OPERATIONS.items():
            with self.subTest(name=name, is_error=is_error), mock.patch("registry.respond", return_value=(result, is_error)):
               printed = io.StringIO()
               with redirect_stdout(printed):
                  code = cli.main([name])

               reply = mcp_server.call({"name": name, "arguments": {}})
               self.assertEqual(printed.getvalue().strip(), reply["content"][0]["text"])
               self.assertEqual(code != 0, reply["isError"])


class ProtocolTest(unittest.TestCase):
   def test_older_clients_get_the_handshake_they_asked_for(self):
      replies = serve(request("initialize", protocolVersion="2025-06-18"), request("initialize", protocolVersion="1999-01-01"))
      self.assertEqual([reply["result"]["protocolVersion"] for reply in replies], ["2025-06-18", "2025-11-25"])
      self.assertNotIn("resultType", replies[0]["result"])

   def test_current_version_is_answered_per_request(self):
      reply = serve(request("server/discover", _meta=MODERN))[0]["result"]
      self.assertEqual((reply["supportedVersions"], reply["resultType"]), (["2026-07-28"], "complete"))

   def test_odd_request_id_does_not_stop_the_server(self):
      replies = serve('{"jsonrpc":"2.0","id":"\\ud800","method":"ping"}', request("ping"))
      self.assertEqual([reply["result"] for reply in replies], [{}, {}])

   def test_unknown_version_names_the_supported_one(self):
      meta = {"io.modelcontextprotocol/protocolVersion": "2099-01-01"}
      error = serve(request("tools/list", _meta=meta))[0]["error"]
      self.assertEqual((error["code"], error["data"]["supported"]), (-32022, ["2026-07-28"]))

   def test_bad_messages_do_not_stop_the_server(self):
      replies = serve("not json", [], request("nothing"), request("tools/call"), {"jsonrpc": "2.0", "method": "ping"}, request("ping"))
      codes = [reply.get("error", {}).get("code") for reply in replies]
      self.assertEqual(codes, [-32700, -32600, -32601, -32602, None])

   def test_operations_that_write_ask_the_person(self):
      listed = serve(request("tools/list"))[0]["result"]["tools"]
      asks = {tool["name"] for tool in listed if tool.get("_meta", {}).get("anthropic/requiresUserInteraction")}
      self.assertEqual(asks, {"apply_setting", "undo", "remember", "forget", "open_app", "press", "type_text", "choose_menu", "arrange_window", "batch", "baseline", "run_recipe", "teach", "set_fans", "fans_automatic"})
      self.assertEqual({tool["name"] for tool in listed}, set(registry.OPERATIONS))


if __name__ == "__main__":
   unittest.main()
