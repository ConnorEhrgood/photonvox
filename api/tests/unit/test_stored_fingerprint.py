"""The fingerprints kept in a taken-over domain's `adoption` (a hand-built row's hash, the global dial plans' and recordings' baselines) are frozen: a hash
stored by an earlier build must still match the same row read today (review of call handling wave 1: reading FusionPBX's text switches as booleans for the
comparisons changed 132 of Hickory's 801 stored hashes and would have reported its hand-built and global dial plan rows as edited)."""
import datetime as dt
import decimal
import uuid

from app.engine import compare, service

# A row as FusionPBX holds a dial plan detail: its switches are text, numbers come as numbers, JSON as text. The expected hash was computed with the
# fingerprint as it was before wave 1 (sha256 of the sorted JSON of the normalized columns without the bookkeeping and the secrets).
ROW = {"dialplan_detail_uuid": "d1", "dialplan_detail_inline": "true", "dialplan_detail_data": "false", "dialplan_detail_order": "10",
       "dialplan_detail_group": 3, "enabled": True, "x": '{"a":1}', "insert_date": "ignored", "password": "ignored"}
HASH = "0040aeb55f16d867228b6793fad9660f41255997c00d962861c553ec7812e209"


def test_a_row_holding_the_text_true_has_the_fingerprint_it_always_had():
    assert service.extra_hash(ROW) == HASH
    assert service.extra_hash({**ROW, "dialplan_detail_inline": True}) != HASH             # the text and the boolean are different rows to the baseline


def test_the_comparison_reads_the_text_switches_as_booleans_and_the_fingerprint_does_not():
    for text, value in (("true", True), ("t", True), ("false", False), ("f", False)):
        assert compare.norm(text) is value and compare.stored_norm(text) == text
    assert compare.norm(True) is True and compare.stored_norm(True) is True
    for v in (dt.datetime(2026, 12, 1, 9, 30), uuid.UUID(int=7), decimal.Decimal("1.50"), 5, 2.5, '{"a": 1}', "[1]", "{broken", None, "other"):
        assert compare.norm(v) == compare.stored_norm(v)                                        # nothing else differs
