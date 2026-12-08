"""Copy guard: stops Alethic from re-typing its earlier answers in a long session.

Two n-gram tables, both built from token ids:
  old  - prose from EARLIER assistant turns (plans and answers; tool results and file bodies are left out,
         because re-reading or re-editing a file is normal). n = 3: catches "kichik, | shuning uchun" at the first copied token.
  self - prose generated in THIS turn. n = 8, so normal phrases may repeat but whole lines/blocks can't loop.
While the model is inside a write/edit body (code), no penalty applies: code repeats on purpose.

Engine use:  guard = CopyGuard(sp, history); ...; for t in guard.banned(gen_ids, gen_text): logits[t] -= penalty
"""
from __future__ import annotations

import re

RESULT = re.compile(r"<result>.*?</result>\n?", re.S)
BODY = re.compile(r"<call>\s*(?:write|edit)\(.*?(?=<call>|</assistant>|$)", re.S)   # call line + file text
CALL = re.compile(r"<call>.*?</call>\n?", re.S)
TURN = re.compile(r"<assistant>\n(.*?)</assistant>", re.S)


def prose(turn: str) -> str:
    """The parts of an assistant turn the model wrote as language: no results, no calls, no file bodies."""
    return CALL.sub("", BODY.sub("", RESULT.sub("", turn)))


def in_body(text: str) -> bool:
    """True when the text generated so far ends inside a write/edit body."""
    i = text.rfind("<call>")
    if i < 0:
        return False
    head = text[i:]
    return bool(re.match(r"<call>\s*(?:write|edit)\(", head)) and "</call>" in head


def _table(ids: list, n: int) -> dict:
    t = {}
    for i in range(len(ids) - n + 1):
        t.setdefault(tuple(ids[i:i + n - 1]), set()).add(ids[i + n - 1])
    return t


class CopyGuard:
    def __init__(self, sp, history: str, n_old: int = 3, n_self: int = 8):
        self.n_old, self.n_self = n_old, n_self
        last = history.rfind("<user>")
        earlier = history[:last] if last >= 0 else ""
        old = {}
        for turn in TURN.findall(earlier):
            text = prose(turn).strip()
            if text:
                for k, v in _table(sp.encode(text), n_old).items():
                    old.setdefault(k, set()).update(v)
        self.old = old

    def banned(self, gen_ids: list, gen_text: str) -> set:
        """Token ids that would copy an earlier answer (3-gram) or loop this answer (8-gram)."""
        if in_body(gen_text):
            return set()
        out = set()
        k = tuple(gen_ids[-(self.n_old - 1):])
        if len(k) == self.n_old - 1:
            out |= self.old.get(k, set())
        if len(gen_ids) >= self.n_self:
            k8 = tuple(gen_ids[-(self.n_self - 1):])
            for i in range(len(gen_ids) - self.n_self + 1):
                if tuple(gen_ids[i:i + self.n_self - 1]) == k8:
                    out.add(gen_ids[i + self.n_self - 1])
        return out
