"""Command adapter: mac-geek <operation> field=value ..."""
import contextlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import registry


def written_as_json(text):
   """Fields given as one JSON table. Numbers and lists become the text that field=value would hold."""
   try:
      rows = json.loads(text, object_pairs_hook=lambda pairs: pairs)
      table = json.loads(text)
   except (ValueError, RecursionError):
      return None

   if not isinstance(table, dict) or len(rows) != len(table):
      return None

   return {name: value if isinstance(value, (str, bool)) or value is None else json.dumps(value, ensure_ascii=False) for name, value in table.items()}


def parse(pairs):
   if len(pairs) == 1 and pairs[0].lstrip().startswith("{"):
      return written_as_json(pairs[0])

   fields = {}
   for pair in pairs:
      name, separator, value = pair.partition("=")
      is_repeated = name in fields

      if not separator or is_repeated:
         return None

      fields[name] = value

   return fields


def main(arguments):
   if not arguments:
      print(registry.encode(registry.tool_definitions()))
      return 0

   result, is_error = registry.respond(arguments[0], parse(arguments[1:]))
   print(registry.encode(result), flush=True)
   with contextlib.suppress(Exception):
      import engine

      engine.begin(arguments[0])

   return 2 if is_error else 0


if __name__ == "__main__":
   sys.exit(main(sys.argv[1:]))
