"""The rules of moving numbers in from another provider (docs/PORTING.md), without a database or Telnyx: which numbers may be asked for, where a transfer stands, what
is still missing, the days and the deadlines, and which papers count. CRITICAL module (100% branch coverage)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import AbstractSet, Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from app.carrier import shown, telnyx_ports
from app.compiler.classes import HIGH_COST_NANP, PREMIUM_NPA, TOLL_FREE_NPA
from app.document.model import E164

NUMBERS_MAX = 50                                 # Telnyx names only the first 50 numbers of an order when it is read
LETTER_DAYS, BILL_DAYS = 60, 30                  # 47 CFR 64.1130(j) for the letter; what Telnyx asks of the bill
CHANGE_BEFORE, CANCEL_BEFORE = timedelta(hours=72), timedelta(hours=48)
REFUSAL_ENDS, DRAFT_ENDS = timedelta(days=14), timedelta(days=30)        # when Telnyx ends one that nobody goes on with
PAPER_MAX = 5 * 1024 * 1024
EASTERN = ZoneInfo("America/New_York")           # a day of the move, and "today" for a signature, are Photon's
CANADA = frozenset("""204 226 236 249 250 257 263 289 306 343 354 365 367 368 382 387 403 416 418 428 431 437 438 450 460 468 474 506 514 519 537 548 568 579 581 584 587 600
604 613 622 639 647 672 683 705 709 742 753 778 780 782 807 819 825 867 873 879 902 905 942""".split())
# The worst first: a transfer is what the worst of its orders is.
WORST = ("attention", "moving", "canceling", "waiting", "confirmed", "draft", "done", "canceled")
OVER = ("done", "canceled")
SEND = ("draft", "exception")                    # Telnyx's words for an order that waits for us: only such a one is ever sent
DELETED, MISSING = "deleted", "missing"          # our words where Telnyx has none any more: a draft that is gone, and an order it stopped showing


@dataclass(frozen=True)
class Wrong:
    number: str
    reason: str

    def body(self) -> Dict[str, str]:
        return {"number": self.number, "reason": self.reason}


def read_numbers(typed: Sequence[str]) -> Tuple[List[str], List[Wrong]]:
    """What somebody pasted, as numbers, and what is wrong with it before anybody is asked: no number, not a US one, toll-free, or there twice."""
    good: List[str] = []
    wrong: List[Wrong] = []
    for raw in typed:
        n = telnyx_ports.e164(raw)
        npa = n[2:5]
        if not re.fullmatch(E164, n):
            wrong.append(Wrong(str(raw).strip()[:40], "This isn't a phone number of ten digits."))
        elif npa in TOLL_FREE_NPA:
            wrong.append(Wrong(n, "Toll-free numbers can't be moved in here yet: they move in another way."))
        elif npa in CANADA or npa in HIGH_COST_NANP or npa in PREMIUM_NPA:
            wrong.append(Wrong(n, "Only US local numbers can be moved in here."))
        elif n in good:
            wrong.append(Wrong(n, "This number is in the list twice."))
        else:
            good.append(n)
    return good, wrong


# ---- where it stands ----

def order_state(status: str, problems: Iterable[Mapping[str, Any]]) -> str:
    """Our word for an order. A status nobody knows needs somebody to look, and so does a code nobody knows on an order that is under way."""
    state = telnyx_ports.STATUSES.get(status) or ("canceled" if status == DELETED else "attention")
    unknown = any(p["code"] not in telnyx_ports.CODES for p in problems)
    return "attention" if unknown and state in ("waiting", "confirmed") else state


def overall(states: Iterable[str]) -> str:
    there = set(states)
    return next((w for w in WORST if w in there), "draft")


def ends_on(state: str, created_at: datetime, problem_since: Iterable[Optional[datetime]]) -> Optional[date]:
    """The day Telnyx ends it by itself, or None."""
    if state == "draft":
        return (created_at + DRAFT_ENDS).astimezone(EASTERN).date()
    since = [t for t in problem_since if t is not None]
    return (min(since) + REFUSAL_ENDS).astimezone(EASTERN).date() if since else None


# ---- days ----

def offered(per_order: Sequence[Sequence[Tuple[datetime, datetime]]]) -> List[Tuple[datetime, datetime]]:
    """The times that every order of a transfer may move at: its numbers move together where they can. Monday to Friday only."""
    found: List[Tuple[datetime, datetime]] = list(per_order[0]) if per_order else []
    for other in per_order[1:]:
        found = [(max(a, c), min(b, d)) for a, b in found for c, d in other if max(a, c) < min(b, d)]
    return [(a, b) for a, b in found if weekday(a)]


def weekday(at: datetime) -> bool:
    return at.astimezone(EASTERN).weekday() < 5


def is_offered(at: datetime, windows: Iterable[Tuple[datetime, datetime]]) -> bool:
    return weekday(at) and any(a <= at < b for a, b in windows)


def said_day(at: datetime) -> str:
    """A day in words, where Photon is: "Tuesday, January 5"."""
    t = at.astimezone(EASTERN)
    return f"{t:%A, %B} {t.day}"


# ---- papers ----

def paper_type(content: bytes) -> Optional[str]:
    """What a file is by its first bytes, never by its name: PDF, JPEG or PNG, or None."""
    return ("application/pdf" if content.startswith(b"%PDF-") else "image/jpeg" if content.startswith(b"\xff\xd8\xff")
            else "image/png" if content.startswith(b"\x89PNG\r\n\x1a\n") else None)


def today(now: datetime) -> date:
    return now.astimezone(EASTERN).date()


def too_old_on(kind: str, signed_on: date) -> date:
    """The first day on which it doesn't count any more."""
    return signed_on + timedelta(days=LETTER_DAYS if kind == "letter" else BILL_DAYS)


def too_old(kind: str, signed_on: date, now: datetime) -> bool:
    return too_old_on(kind, signed_on) <= today(now)


# ---- what is missing before it can be sent ----

@dataclass(frozen=True)
class Facts:
    """What `missing` looks at. `account_number` only says whether there is one."""
    holder: Mapping[str, Any]
    account_number: bool
    scope: Mapping[str, Any]
    numbers: Sequence[str]
    without_order: Sequence[str]                 # its numbers that no order at Telnyx has
    not_held: Sequence[str]                      # its numbers whose stock row is not this transfer's any more
    has_orders: bool
    letter_signed_on: Optional[date]             # None: no letter
    bill: bool
    bill_dated: Optional[date]
    unlinked: AbstractSet[str]                   # papers an order to be sent doesn't have at Telnyx: letter, bill
    wished: Optional[datetime]
    others_on_account: Sequence[str]             # numbers the old provider's record names besides these


ADDRESS = (("street", "the street"), ("city", "the city"), ("state", "the state"), ("zip", "the ZIP code"))


def listed(numbers: Sequence[str]) -> str:
    """One number in full, or the first and how many more."""
    return shown(numbers[0]) + (f" and {len(numbers) - 1} more" if len(numbers) > 1 else "")


def missing_holder(holder: Mapping[str, Any], account_number: bool) -> List[Dict[str, str]]:
    address = holder.get("address") or {}
    lacking = [words for key, words in ADDRESS if not address.get(key)]
    return [{"what": f"holder.{key}", "text": text} for key, there, text in (
        ("name", holder.get("name"), "Fill in the name on the old provider's account."),
        ("signer", holder.get("signer"), "Fill in who may sign for the account."),
        ("billing_number", holder.get("billing_number"), "Fill in the main billing number of the account."),
        ("account_number", account_number, "Fill in the account number at the old provider."),
        ("address", not lacking, f"The service address lacks {' and '.join(filter(None, [', '.join(lacking[:-1]), *lacking[-1:]]))}. Write it exactly as in the old provider's record.")) if not there]


def missing(f: Facts, now: datetime) -> List[Dict[str, str]]:
    """What still stops it from being sent, in the order of the page's steps, each in a sentence."""
    out: List[Dict[str, str]] = []

    def say(what: str, text: str) -> None:
        out.append({"what": what, "text": text})
    if f.not_held:
        say("numbers", f"{listed(f.not_held)}: Photon's number stock doesn't have it on its way for this organization any more. Cancel this transfer and start again.")
    if not f.has_orders:
        say("orders", "Telnyx hasn't confirmed yet that it has this transfer. PhotonVox looks every few minutes.")
    elif f.without_order:
        say("numbers", f"Telnyx made no order for {listed(f.without_order)}. Cancel this transfer and start again, or ask Telnyx's porting team.")
    out += missing_holder(f.holder, f.account_number)
    kind, rest = f.scope.get("type"), f.scope.get("rest")
    if kind is None:
        say("scope", "Say whether all of the account's numbers move, or only these.")
    elif kind == "full" and f.others_on_account:
        say("scope", f"The old provider's record has {listed(f.others_on_account)} on this account, not in this transfer: with \"all numbers\" they could be cut off. Add them in a "
                     "transfer of their own, or say that only these move, and what happens to the rest.")
    elif kind == "partial" and rest is None:
        say("scope", "Say what happens to the numbers that stay: they are kept, or the old provider ends them.")
    elif kind == "partial" and rest == "keep" and f.holder.get("billing_number") in f.numbers and not f.scope.get("new_billing_number"):
        say("scope.new_billing_number", "The account's main billing number moves away. Say which of the numbers that stay takes its place.")
    if f.letter_signed_on is None:
        say("papers.letter", "Upload the signed letter.")
    elif too_old("letter", f.letter_signed_on, now):
        say("papers.letter", f"The letter was signed {LETTER_DAYS} days ago or longer. It must be signed again.")
    elif "letter" in f.unlinked:
        say("papers.letter", "Telnyx doesn't have the letter for every part of this transfer. Upload it again.")
    if not f.bill:
        say("papers.bill", "Upload the latest bill from the old provider.")
    elif f.bill_dated is not None and too_old("bill", f.bill_dated, now):
        say("papers.bill", f"The bill is {BILL_DAYS} days old or older. Upload the latest one.")
    elif "bill" in f.unlinked:
        say("papers.bill", "Telnyx doesn't have the bill for every part of this transfer. Upload it again.")
    if f.wished is None:
        say("day", "Choose the day.")
    elif f.wished <= now:
        say("day", "The chosen day has passed. Choose another one.")
    return out
