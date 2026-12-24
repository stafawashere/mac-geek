"""Command adapter: mac-geek <operation> field=value ..."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import registry


def parse(pairs):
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
   print(registry.encode(result))

   return 2 if is_error else 0


if __name__ == "__main__":
   sys.exit(main(sys.argv[1:]))
