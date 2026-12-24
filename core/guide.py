"""Curated support cards."""
import json
import os

import registry


HOW = "These steps are yours to do with mac-geek. Read and open what they name unasked, then show one change and ask for a yes. Leave to the person only what needs hands, a password or a privacy switch."


def guide(topic):
   with open(os.path.join(registry.CARDS, topic + ".json"), encoding="utf-8") as saved:
      card = json.load(saved)

   return {"status": "ok", "topic": topic, **card, "how": HOW}
