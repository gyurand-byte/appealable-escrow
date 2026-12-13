#!/usr/bin/env python3
"""Local state-machine test for AppealableEscrow with a stubbed genlayer.

No network, no Studio: injects a fake `genlayer` module (TreeMap=dict,
u256=int, recorded emit_transfer payouts, scripted LLM answers, controllable
clock) and drives all paths: happy confirm, dispute->REFUND->finalize after
window, appeal OVERTURN (bond returned), appeal UPHOLD (bond forfeited),
unparseable verdicts, and the guard rails (wrong caller, small bond, late
appeal, early finalize).

Run: python3 tests/test_local.py
"""

import importlib.util
import json
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GEN = 10**18
BUYER = "0x" + "11" * 20
SELLER = "0x" + "22" * 20
OUTSIDER = "0x" + "33" * 20

# ---------------- stub genlayer ----------------
transfers = []          # (to, amount)
llm_answers = []        # scripted exec_prompt replies, FIFO
clock = {"iso": "2026-12-13T00:00:00+00:00"}


class _Address(str):
    pass


class _UserError(Exception):
    pass


def _decorator(*a, **k):
    def wrap(fn):
        return fn
    return wrap


class _Public:
    view = staticmethod(lambda fn: fn)

    class write:
        def __new__(cls, fn=None):
            return fn if fn else (lambda f: f)

        @staticmethod
        def payable(fn):
            return fn


class _WalletStub:
    def __init__(self, to):
        self.to = str(to)

    def emit_transfer(self, value=0):
        transfers.append((self.to, int(value)))


class _Message:
    sender_address = _Address(BUYER)
    value = 0


class _Contract:
    def __init_subclass__(cls, **kw):
        super().__init_subclass__(**kw)
        orig_init = cls.__init__

        def __init__(self, *a, **k):
            for name, ann in getattr(cls, "__annotations__", {}).items():
                if ann is dict or str(ann).startswith("dict"):
                    setattr(self, name, {})
            orig_init(self, *a, **k)

        cls.__init__ = __init__


gl = types.SimpleNamespace(
    Contract=_Contract,
    public=_Public,
    evm=types.SimpleNamespace(contract_interface=lambda cls: _WalletStub),
    vm=types.SimpleNamespace(UserError=_UserError),
    message=_Message(),
    message_raw={"datetime": clock["iso"]},
    nondet=types.SimpleNamespace(exec_prompt=lambda prompt: llm_answers.pop(0)),
    eq_principle=types.SimpleNamespace(
        prompt_comparative=lambda fn, principle=None: fn()
    ),
)

stub = types.ModuleType("genlayer")
stub.__all__ = ["gl", "TreeMap", "u256", "Address", "allow_storage"]
stub.gl = gl
stub.TreeMap = dict
stub.u256 = int
stub.Address = _Address
stub.allow_storage = lambda cls: cls
sys.modules["genlayer"] = stub

spec = importlib.util.spec_from_file_location(
    "AppealableEscrow", ROOT / "contract" / "AppealableEscrow.py"
)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def as_sender(addr, value=0):
    gl.message.sender_address = _Address(addr)
    gl.message.value = value


def set_clock(iso):
    gl.message_raw["datetime"] = iso


def expect_error(fn, label):
    try:
        fn()
    except _UserError:
        return
    raise AssertionError(f"{label}: expected UserError")


def fresh(window=300):
    transfers.clear()
    llm_answers.clear()
    set_clock("2026-12-13T00:00:00+00:00")
    return mod.AppealableEscrow(window)


def disputed_deal(c, verdict_json):
    as_sender(BUYER, GEN)
    deal_id = c.create_deal(SELLER, "Summarize Hamlet in 3 sentences.")
    as_sender(SELLER)
    c.deliver(deal_id, "garbage output")
    as_sender(BUYER)
    c.dispute(deal_id, "off-topic")
    llm_answers.append(verdict_json)
    as_sender(OUTSIDER)
    c.judge(deal_id)
    return deal_id


# 1. Happy path: confirm pays seller, FINAL, no court.
c = fresh()
as_sender(BUYER, GEN)
d = c.create_deal(SELLER, "haiku")
as_sender(SELLER)
c.deliver(d, "moon haiku")
as_sender(BUYER)
c.confirm_delivery(d)
assert c.get_status(d) == "FINAL"
assert transfers == [(SELLER, GEN)], transfers
print("ok 1 happy path")

# 2. Dispute -> REFUND held in JUDGED -> early finalize blocked for winner,
#    late appeal blocked, finalize after window pays buyer.
c = fresh()
d = disputed_deal(c, '{"verdict": "REFUND", "reason": "off-topic"}')
deal = json.loads(c.get_deal(d))
assert deal["status"] == "JUDGED" and deal["verdict"] == "REFUND"
assert transfers == [], "judge must not pay before appeal window"
as_sender(BUYER)  # winner tries to finalize inside window
expect_error(lambda: c.finalize(d), "early finalize by winner")
as_sender(SELLER, GEN // 2)
expect_error(lambda: c.appeal(d, ""), "empty grounds")
as_sender(SELLER, GEN // 4)
expect_error(lambda: c.appeal(d, "please"), "bond below 50%")
as_sender(BUYER, GEN // 2)
expect_error(lambda: c.appeal(d, "winner cannot appeal"), "winner appeal")
set_clock("2026-12-13T00:10:00+00:00")  # past 300s window
as_sender(SELLER, GEN // 2)
expect_error(lambda: c.appeal(d, "too late"), "late appeal")
as_sender(OUTSIDER)
c.finalize(d)
assert c.get_status(d) == "FINAL"
assert transfers == [(BUYER, GEN)], transfers
print("ok 2 refund + window guards + finalize")

# 3. Appeal OVERTURN: escrow flips to seller, bond returned to appellant.
c = fresh()
d = disputed_deal(c, '{"verdict": "REFUND", "reason": "looks off-topic"}')
as_sender(SELLER, GEN // 2)
c.appeal(d, "delivery does summarize Hamlet; first court misread it")
assert c.get_status(d) == "APPEALED"
llm_answers.append('{"appeal_verdict": "OVERTURN", "reason": "first verdict clearly wrong"}')
as_sender(OUTSIDER)
out = json.loads(c.judge_appeal(d))
assert out["appeal_verdict"] == "OVERTURN"
assert c.get_status(d) == "FINAL"
assert transfers == [(SELLER, GEN), (SELLER, GEN // 2)], transfers
print("ok 3 appeal overturn, bond returned")

# 4. Appeal UPHOLD: buyer keeps refund and takes the forfeited bond.
c = fresh()
d = disputed_deal(c, '{"verdict": "REFUND", "reason": "off-topic"}')
as_sender(SELLER, GEN // 2)
c.appeal(d, "trust me")
llm_answers.append('{"appeal_verdict": "UPHOLD", "reason": "first verdict correct"}')
as_sender(OUTSIDER)
c.judge_appeal(d)
assert transfers == [(BUYER, GEN + GEN // 2)], transfers
print("ok 4 appeal uphold, bond forfeited")

# 5. Unparseable round one -> REFUND; unparseable appeal -> UPHOLD.
c = fresh()
d = disputed_deal(c, "I cannot decide, sorry!")
assert json.loads(c.get_deal(d))["verdict"] == "REFUND"
as_sender(SELLER, GEN // 2)
c.appeal(d, "grounds")
llm_answers.append("no json here")
as_sender(OUTSIDER)
out = json.loads(c.judge_appeal(d))
assert out["appeal_verdict"] == "UPHOLD"
assert transfers == [(BUYER, GEN + GEN // 2)], transfers
print("ok 5 unparseable defaults")

# 6. Loser waives appeal: finalize inside window by loser pays winner.
c = fresh()
d = disputed_deal(c, '{"verdict": "RELEASE", "reason": "task completed"}')
as_sender(BUYER)  # buyer lost, waives
c.finalize(d)
assert transfers == [(SELLER, GEN)], transfers
print("ok 6 loser waiver finalize")

print("ALL LOCAL TESTS PASSED")
