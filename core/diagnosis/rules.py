"""One conclusion a reading can support. The engine calls judge only when every needed fact was read."""
import collections

Rule = collections.namedtuple("Rule", "name level needs judge next")
Rule.__new__.__defaults__ = (None,)


def say(is_true, sentence):
   return sentence if is_true else None
