"""Stdio MCP adapter over the same registry as the command. Tested, and not part of the shipped plugin manifest."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "core"))
import registry

MODERN = "2026-07-28"
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26")
VERSION_KEY = "io.modelcontextprotocol/protocolVersion"
IDENTITY = {"name": "mac-geek", "version": registry.VERSION}
INSTRUCTIONS = "Facts about this Mac, support steps, and Dock or Finder settings with undo. Show a preview and wait for a yes before any change."
CACHE = {"ttlMs": 3600000, "cacheScope": "public"}
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
NO_METHOD = -32601
INVALID_PARAMS = -32602
UNSUPPORTED_VERSION = -32022


class ProtocolError(Exception):
   def __init__(self, code, message, data=None):
      super().__init__(message)
      self.code = code
      self.data = data


def tools():
   listed = registry.tool_definitions()
   for tool in listed:
      if not tool["annotations"]["readOnlyHint"]:
         tool["_meta"] = {"anthropic/requiresUserInteraction": True}

   return {"tools": listed}


def call(params):
   name = params.get("name")
   if not isinstance(name, str):
      raise ProtocolError(INVALID_PARAMS, "A tool name is required")

   result, is_error = registry.respond(name, params.get("arguments", {}))

   return {"content": [{"type": "text", "text": registry.encode(result)}], "isError": is_error}


def answer(method, params):
   details = params.get("_meta", {})
   requested = details.get(VERSION_KEY) if isinstance(details, dict) else None
   is_modern = requested is not None

   if is_modern and requested != MODERN:
      raise ProtocolError(UNSUPPORTED_VERSION, "Unsupported protocol version", {"supported": [MODERN], "requested": requested})

   if method == "initialize":
      offered = params.get("protocolVersion")
      chosen = offered if offered in LEGACY else LEGACY[0]
      return {"protocolVersion": chosen, "capabilities": {"tools": {}}, "serverInfo": IDENTITY, "instructions": INSTRUCTIONS}

   if method == "server/discover":
      result = {
         "supportedVersions": [MODERN],
         "capabilities": {"tools": {}},
         "instructions": INSTRUCTIONS,
         "_meta": {"io.modelcontextprotocol/serverInfo": IDENTITY},
         **CACHE,
      }
   elif method == "tools/list":
      result = {**tools(), **(CACHE if is_modern else {})}
   elif method == "tools/call":
      result = call(params)
   elif method == "ping":
      result = {}
   else:
      raise ProtocolError(NO_METHOD, "Method not found")

   return {"resultType": "complete", **result} if is_modern else result


def failure(identifier, code, message, data=None):
   error = {"code": code, "message": message}
   if data:
      error["data"] = data

   return {"jsonrpc": "2.0", "id": identifier, "error": error}


def handle(line):
   try:
      request = json.loads(line)
   except (ValueError, RecursionError):
      return failure(None, PARSE_ERROR, "Parse error")

   is_request = isinstance(request, dict) and isinstance(request.get("method"), str)
   if not is_request or not isinstance(request.get("params", {}), dict):
      return failure(None, INVALID_REQUEST, "Invalid request")

   if "id" not in request:
      return None

   try:
      return {"jsonrpc": "2.0", "id": request["id"], "result": answer(request["method"], request.get("params", {}))}
   except ProtocolError as error:
      return failure(request["id"], error.code, str(error), error.data)


if __name__ == "__main__":
   for line in sys.stdin:
      reply = handle(line)
      if reply is not None:
         sys.stdout.write(json.dumps(reply, separators=(",", ":")) + "\n")
         sys.stdout.flush()
