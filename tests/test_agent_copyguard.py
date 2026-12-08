import torch

from alethic.agent.copyguard import CopyGuard, in_body, prose
from alethic.agent.engine import Engine
from test_agent_engine import FakeSP

HIST = "<user>\nhi\n</user>\n<assistant>\nabcde\n</assistant>\n<user>\nnext\n</user>\n<assistant>\n"


class Tie:
    """Prefers the 'copy' char by 1.0 over 'z' (0.5): only a copy penalty can flip it."""
    def __init__(self, copy, p):
        self.copy, self.p = copy, p

    def logits(self, ids):
        out = torch.zeros(256)
        if len(ids) - self.p >= len(self.copy):
            out[2] = 10.0
            return out
        out[ord(self.copy[len(ids) - self.p])] = 1.0
        out[ord("z")] = 0.5
        return out


def gen(penalty):
    e = Engine(Tie("abcde", len(HIST)), FakeSP(), max_seq_len=10_000, copy_penalty=penalty)
    return e.generate(HIST, stop=lambda t: False, max_new=20, on_text=lambda s: None)


def test_off_copies_the_earlier_answer():
    assert gen(0) == "abcde"


def test_on_breaks_the_copy_after_two_tokens():
    assert gen(1.5).startswith("abz")


def test_results_and_file_bodies_are_not_prose():
    t = "<plan> p </plan>\n<call> write(a.py) </call>\nCODE\n<call> shell(x) </call>\n<result>\nOUT\n</result>\nDONE\n"
    assert "CODE" not in prose(t) and "OUT" not in prose(t) and "DONE" in prose(t)


def test_no_penalty_inside_a_write_body():
    g = CopyGuard(FakeSP(), HIST)
    body = "<call> write(a.py) </call>\nab"
    assert in_body(body) and g.banned(FakeSP().encode(body), body) == set()


def test_the_current_user_turn_is_not_a_copy_source():
    g = CopyGuard(FakeSP(), "<user>\nxyzw\n</user>\n<assistant>\n")
    assert g.old == {}
