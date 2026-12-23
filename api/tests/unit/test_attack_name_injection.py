"""ATTACK (Dec audit, local security test): a display name reaches FusionPBX columns
(effective_caller_id_name, directory_first_name, voicemail_description) that FreeSWITCH
expands. A name such as ${system(id)} or $${...} could run an API function or substitute
variables on the shared engine. The compiler already keeps names out of the dial plan for
this reason (app/engine/fusionpbx.py, `page`); the stored name must not carry the triggers.
"""
import copy
import json
import pathlib

import pytest
from pydantic import ValidationError

from app.document.model import PhoneSystem

SAMPLE = json.loads((pathlib.Path(__file__).resolve().parents[3] / "contract/phone-system/small-office.sample.json").read_text())


def _with_user_name(name):
    d = copy.deepcopy(SAMPLE)
    d["users"]["u-ada"]["name"] = name
    return PhoneSystem.model_validate(d)


@pytest.mark.parametrize("bad", ["${system(id)}", "a${foo}b", "Ada $${domain}", "x$$y"])
def test_names_with_engine_expansion_are_refused(bad):
    with pytest.raises(ValidationError):
        _with_user_name(bad)


@pytest.mark.parametrize("ok", ["Ada Front", "A$AP", "Price $5 Desk", "Ada (Front)", "O'Hara"])
def test_ordinary_names_are_still_allowed(ok):
    assert _with_user_name(ok).users["u-ada"].name == ok
