"""PhotonVox's GDMS client (app/gdms/client.py) against the fake GDMS (tests/fake_gdms.py), which checks every signature the way the
reference describes and refuses as GDMS does."""
import pytest

from app.gdms.client import UNREADABLE_REFUSAL, Credentials, GdmsClient, bare, colon
from app.gdms.errors import GdmsError, plain, transient
from tests.fake_gdms import FakeGdms

MAC, SN = "000B82ED16CF", "20EYZK0JA0ED16CF"


@pytest.fixture()
def fake():
    return FakeGdms()


def make(fake, org=True, **kw):
    creds = Credentials(host="www.gdms.cloud", client_id=fake.client_id, client_secret=fake.client_secret, username=fake.username,
                        password_hash=fake.password_hash, org_id=fake.org_id if org else None)
    waits = []
    c = GdmsClient(creds, transport=fake, clock=fake.clock, sleep=waits.append, **kw)
    c.waits = waits
    return c


def test_the_credentials_never_show_their_secrets(fake):
    shown = repr(make(fake).creds)
    assert fake.client_secret not in shown and fake.password_hash not in shown and "100000" in shown


def test_a_token_by_the_password_grant_is_kept_until_shortly_before_it_ends_then_refreshed(fake):
    c = make(fake)
    assert c.org_list()[0]["id"] == fake.org_id
    first = c._token
    c.site_list()
    assert c._token == first and [x for x in fake.calls if x[1] == "oauth/token"] == [("GET", "oauth/token")]
    fake.advance(fake.token_expires_in - 60)     # inside REFRESH_EARLY_S: renewed with the refresh token
    c.site_list()
    assert c._token != first and len(fake.refresh) == 1


def test_a_refused_refresh_falls_back_to_a_fresh_login(fake):
    c = make(fake)
    c.org_list()
    fake.refresh.clear()
    fake.advance(fake.token_expires_in)
    c.org_list()
    assert c._token in fake.tokens


def test_bad_client_credentials_are_refused_without_echoing_anything(fake):
    c = make(fake)
    object.__setattr__(c.creds, "client_secret", "wrong")
    with pytest.raises(GdmsError) as e:
        c.org_list()
    assert e.value.code == 401 and not e.value.transient and "wrong" not in str(e.value)


def test_a_bad_password_is_refused(fake):
    c = make(fake)
    object.__setattr__(c.creds, "password_hash", "0" * 64)
    with pytest.raises(GdmsError):
        c.org_list()


def test_a_token_gdms_ended_early_means_one_fresh_login_and_the_call_again(fake):
    c = make(fake)
    c.org_list()
    fake.fail.append(("org/list", 401))
    assert c.org_list()
    assert c.waits == [0.5]


def test_an_unreachable_gdms_is_tried_three_times_with_backoff_then_reported(fake):
    c = make(fake)
    fake.fail += [("site/list", "down")] * 3
    with pytest.raises(GdmsError) as e:
        c.site_list()
    assert e.value.code is None and e.value.transient and c.waits == [0.5, 1.5]
    assert plain(None).startswith("PhotonVox can't reach GDMS")


def test_a_server_error_or_a_page_that_is_not_json_may_pass_on_a_retry(fake):
    c = make(fake)
    fake.fail.append(("site/list", 500))
    assert c.site_list() == []


def test_a_refusal_is_raised_with_its_code_and_not_retried(fake):
    c = make(fake)
    fake.fail.append(("org/list", 14009))
    with pytest.raises(GdmsError) as e:
        c.org_list()
    assert e.value.code == 14009 and not e.value.transient and c.waits == []


def test_gdms_own_errors_are_retried(fake):
    c = make(fake)
    fake.fail.append(("org/list", 50004))
    assert c.org_list() and c.waits == [0.5]
    assert transient(50004) and not transient(30010) and not transient(12345)


def test_a_wrong_clock_is_refused_as_gdms_would(fake):
    c = make(fake, retries=0)
    c.org_list()
    c.clock = lambda: fake.clock() + 3600
    with pytest.raises(GdmsError) as e:
        c.org_list()
    assert e.value.code == 40002


def test_without_orgid_in_the_body_gdms_refuses_an_organizations_call(fake):
    c = make(fake, org=False)
    with pytest.raises(GdmsError) as e:
        c.site_list()
    assert e.value.code == 14007
    c.subscribe()
    assert fake.subscription == {"device": {"voip": {"orgType": 0, "contents": ["deviceStatus", "accountStatus"]}}}


def test_an_account_made_by_photonvox_carries_the_voicemail_code_unless_another_is_given(fake):
    from app.gdms.client import VOICEMAIL_ACCESS_NUMBER
    c = make(fake)
    server = c.sip_server_add("k3x9q2.sip.photoninfra.xyz", "k3x9q2.sip.photoninfra.xyz", None, 0)
    assert VOICEMAIL_ACCESS_NUMBER == "*97"
    assert fake.accounts[c.sip_account_add(server, "101", "pw", "Ada Front")]["voiceMailAccessNumber"] == "*97"
    assert fake.accounts[c.sip_account_add(server, "102", "pw", "Bo Side", voicemail="*98")]["voiceMailAccessNumber"] == "*98"


def test_the_calls_enrollment_makes(fake):
    c = make(fake)
    top = c.site_add("Cedar Works", None)
    site = c.site_add("Main office", top, "PhotonVox")
    assert c.site_list()[0]["children"][0]["id"] == site
    server = c.sip_server_add("k3x9q2.sip.photoninfra.xyz", "k3x9q2.sip.photoninfra.xyz", "sip-a.example", 2)
    assert fake.servers[server]["sipTransport"] == "2" and c.sip_server_list()[0]["id"] == server
    acct = c.sip_account_add(server, "101", "pw-1", "Ada Front")
    c.sip_account_edit(acct, server, "101", "pw-2", "Ada Front")
    assert fake.accounts[acct]["sipAuthenticationPassword"] == "pw-2" and c.sip_account_list()[0]["sipUserId"] == "101"
    assert fake.accounts[acct]["voiceMailAccessNumber"] == "*97"                  # checks the fake only (it keeps keys an edit omits); that the real v1.0.0 edit does too is unproven, see docs/GDMS.md
    c.device_add(MAC, SN, site, "101 Ada Front")
    assert fake.devices[MAC]["deviceType"] == "GRP2602"
    c.assign_line(MAC, acct)
    assert c.account_status(MAC)["sipAccountInfoList"][0]["sipUserId"] == "101"
    assert [d["mac"] for d in c.device_list(MAC)] == ["00:0B:82:ED:16:CF"]
    assert c.device_delete(MAC) is None and c.device_delete(MAC) == 30000
    c.set_callback("https://api.vox.example/integrations/gdms/v1/notify/t")
    c.subscribe()
    assert fake.callback.endswith("/notify/t") and fake.subscription["device"]["voip"]["subscrList"][0]["orgId"] == fake.org_id


@pytest.mark.parametrize("serial,code", [("20EYZK0JA0AAAAAA", 30010), ("20EYZK0JA0ED16CF", 30011)])
def test_a_device_gdms_refuses_is_raised_with_its_code(fake, serial, code):
    c = make(fake)
    site = c.site_add("S", None)
    if code == 30011:
        fake.foreign.add(MAC)
    else:
        fake.serials["000B82ED16CF"] = "20EYZK0JA0ED16CF"      # GDMS knows another serial for this MAC
    with pytest.raises(GdmsError) as e:
        c.device_add(MAC, serial, site, "x")
    assert e.value.code == code and not e.value.transient


def test_gdms_takes_a_real_ten_character_serial_unrelated_to_the_mac_and_refuses_a_malformed_one(fake):
    c = make(fake)
    site = c.site_add("S", None)
    c.device_add("EC74D76CE70E", "34C04Y06FC", site, "x")        # the GRP2602G box label of 2026-12-17
    assert fake.devices["EC74D76CE70E"]["sn"] == "34C04Y06FC"
    for bad in ("", "short", "34C04Y-06FC"):
        with pytest.raises(GdmsError) as e:
            c.device_add("EC74D76CE584", bad, site, "x")
        assert e.value.code == 30010


def test_an_unsupported_model_and_an_unreadable_code(fake):
    c = make(fake)
    site = c.site_add("S", None)
    fake.models[MAC] = "GXP1000"
    with pytest.raises(GdmsError) as e:
        c.device_add(MAC, SN, site, "x")
    assert e.value.code == 30012 and "does not support this model" in plain(30012)
    # a "success" whose device list holds an unreadable code
    orig = fake.op_device_add
    fake.op_device_add = lambda d, q: {"total": 1, "success": 0, "failure": 1, "errorDeviceList": [{"errorMsg": "boom"}]}
    with pytest.raises(GdmsError) as e:
        c.device_add(MAC, SN, site, "x")
    assert e.value.code is None
    fake.op_device_add = orig


def test_lists_are_read_page_by_page(fake):
    c = make(fake)
    site = c.site_add("S", None)
    for i in range(120):
        mac = f"000B82{i:06X}"
        c.device_add(mac, "20EYZK0JA0" + mac[-6:], site, "x")
    assert len(c.device_list()) == 120 and sum(1 for x in fake.calls if x[1] == "device/list") == 3


def test_macs_in_gdms_form():
    assert colon("000b82ed16cf") == "00:0B:82:ED:16:CF" and bare("00-0b-82-ed-16-cf") == "000B82ED16CF"


def test_a_sip_account_is_deleted_by_id_and_a_missing_one_is_the_accounts_own_error(fake):
    c = make(fake)
    server = c.sip_server_add("HUEPC", "huepc.example.test", None, 0)
    a, b = c.sip_account_add(server, "103", "pw-one", "Visitor"), c.sip_account_add(server, "104", "pw-two", "Other")
    assert c.sip_account_delete(a) is None and sorted(fake.accounts) == [b]
    assert c.sip_account_delete(a) == 50025                          # "this data does not exist": the caller counts it as gone
    assert ("POST", "sip/account/delete") in fake.calls


def test_a_refusal_of_an_account_delete_that_is_not_a_number_is_never_taken_for_a_delete(fake):
    c = make(fake)
    server = c.sip_server_add("HUEPC", "huepc.example.test", None, 0)
    a = c.sip_account_add(server, "103", "pw-one", "Visitor")
    fake.account_delete_refusals[a] = "account is in use"                  # the reference does not rule out a message in words
    assert c.sip_account_delete(a) == UNREADABLE_REFUSAL and UNREADABLE_REFUSAL not in (None, 50025, 31000) and sorted(fake.accounts) == [a]


def test_a_reboot_task_is_asked_for_one_device_and_a_phone_gdms_does_not_have_is_refused(fake):
    c = make(fake)
    site = c.site_add("Hickory", None)
    c.device_add(MAC, SN, site, "Visitor")
    c.reboot(MAC)
    assert ("POST", "task/add") in fake.calls
    with pytest.raises(GdmsError) as e:
        c.reboot("000B82FFFFFF")
    assert e.value.code == 30050


# ---- factory reset tasks, as the fake models them (and the three things nobody knows yet) ----

def phone(fake, c, mac=MAC, sn=SN, online=True):
    site = c.site_add("Hickory", None) if not fake.sites else next(iter(fake.sites))
    c.device_add(mac, sn, site, "Visitor")
    if online:
        fake.power_on(mac)


def test_a_reset_of_an_online_phone_finishes_after_its_latency_and_the_phone_forgets_what_it_held(fake):
    c = make(fake)
    server = c.sip_server_add("d.example.test", "d.example.test", None, 0)
    account = c.sip_account_add(server, "103", "pw-103", "Visitor")
    phone(fake, c)
    c.assign_line(MAC, account, 1)
    assert fake.held(MAC) == "pw-103"
    task = c.factory_reset(MAC)
    assert c.task_status(task) == 2 and not fake.was_reset(MAC)            # running (what the real task read inside its window): the phone has it, not done
    fake.advance(6)
    assert c.task_status(task) == 3 and fake.was_reset(MAC) and fake.held(MAC) is None
    assert c.device_list(MAC)[0]["status"] == 0 and c.device_list(MAC)[0]["isSynchronized"] == 0     # restarting, blank


def test_taking_an_account_off_a_line_empties_the_line_keeps_the_account_and_the_phone_keeps_what_it_holds_until_it_reloads(fake):
    """Proven on the real GDMS and a real phone, 2026-12-21: the null id is accepted, the status then lists nothing, the account stays, the phone shows it until it reloads;
    the empty list is refused 50005."""
    from app.gdms.errors import GdmsError
    c = make(fake)
    server = c.sip_server_add("d.example.test", "d.example.test", None, 0)
    account = c.sip_account_add(server, "103", "pw-103", "Visitor")
    other = c.sip_account_add(server, "104", "pw-104", "Other")
    phone(fake, c)
    c.assign_line(MAC, account, 1)
    c.assign_line(MAC, other, 2)
    assert [x["account"] for x in c.account_status(MAC)["sipAccountInfoList"]] == [1, 2]
    c.unassign_line(MAC)
    assert [x["account"] for x in c.account_status(MAC)["sipAccountInfoList"]] == [2] and fake.unassigned == [(MAC, 1)]
    assert account in fake.accounts and fake.held(MAC) == "pw-103"                       # the account stays; the phone still shows it until it reloads
    fake.sync(MAC)
    assert fake.held(MAC) is None and fake.held(MAC, 2) == "pw-104"
    c.unassign_line(MAC)                                                               # a line with nothing on it: accepted (as the fake does; the real answer for it was not tried)
    with pytest.raises(GdmsError) as err:
        fake.fail.append(("device/account/configuration", 50005))
        c.unassign_line(MAC)
    assert err.value.code == 50005 and not err.value.transient
    with pytest.raises(GdmsError) as err:
        c.call("POST", "device/account/configuration", c._org({"mac": "00:0B:82:ED:16:CF", "sipAccountDeviceList": []}))        # the empty list: refused on the real GDMS
    assert err.value.code == 50005
    with pytest.raises(GdmsError) as err:
        c.unassign_line("EC74D7999999")
    assert err.value.code == 30000


def test_a_phone_that_restarts_after_a_reset_comes_back_with_the_lines_gdms_still_holds_for_it(fake):
    c = make(fake)
    server = c.sip_server_add("d.example.test", "d.example.test", None, 0)
    account = c.sip_account_add(server, "103", "pw-103", "Visitor")
    phone(fake, c)
    c.assign_line(MAC, account, 1)
    fake.returns_after_reset_s = 10
    c.factory_reset(MAC)
    fake.advance(6)
    assert fake.held(MAC) is None and c.device_list(MAC)[0]["status"] == 0                  # wiped, restarting
    fake.advance(20)
    assert fake.held(MAC) == "pw-103" and c.device_list(MAC)[0]["status"] == 1             # back, with the account GDMS still holds for it


def test_a_phone_that_restarts_after_a_reset_with_its_line_cleared_or_its_device_deleted_comes_back_blank(fake):
    c = make(fake)
    server = c.sip_server_add("d.example.test", "d.example.test", None, 0)
    account = c.sip_account_add(server, "103", "pw-103", "Visitor")
    phone(fake, c)
    c.assign_line(MAC, account, 1)
    fake.returns_after_reset_s = 10
    c.unassign_line(MAC)
    c.factory_reset(MAC)
    fake.advance(6)
    fake.advance(40)
    assert fake.held(MAC) is None and c.device_list(MAC)[0]["status"] == 1 and c.account_status(MAC)["sipAccountInfoList"] == []
    # a phone whose device GDMS no longer has comes back online and fetches nothing
    c.assign_line(MAC, account, 1)
    c.factory_reset(MAC)
    fake.advance(6)
    assert c.device_delete(MAC) is None
    fake.advance(40)
    assert fake.held(MAC) is None and fake.was_reset(MAC) and fake.graveyard[MAC]["status"] == 1


def test_a_reset_that_fails_leaves_the_phone_as_it_was(fake):
    c = make(fake)
    phone(fake, c)
    fake.fail_reset = True
    task = c.factory_reset(MAC)
    fake.advance(6)
    assert c.task_status(task) == 4 and not fake.was_reset(MAC) and c.device_list(MAC)[0]["status"] == 1


def test_a_reset_for_a_phone_that_was_offline_waits_for_it_only_if_gdms_applies_it_on_connect(fake):
    c = make(fake)
    phone(fake, c, online=False)
    task = c.factory_reset(MAC)
    fake.advance(60)
    assert c.task_status(task) == 1                                         # waiting for the phone
    fake.power_on(MAC)
    fake.advance(6)
    assert c.task_status(task) == 1 and not fake.was_reset(MAC)             # off: the task is never applied, and ends with its window
    fake.advance(300)
    assert c.task_status(task) == 4
    fake.apply_pending_on_connect = True                                    # Connor's hypothesis: a pending reset is applied as soon as the phone connects
    fake.power_on(MAC)
    other = c.factory_reset(MAC)
    assert c.task_status(other) in (2, 3)
    c.device_delete(MAC)
    phone_two = "000B82A1B2C3"
    c.device_add(phone_two, "20EYZK0JA0A1B2C3", next(iter(fake.sites)), "Two")
    late = c.factory_reset(phone_two)
    fake.advance(1)
    fake.power_on(phone_two)
    fake.advance(6)
    assert c.task_status(late) == 3 and fake.was_reset(phone_two)


@pytest.mark.parametrize("cancels", [True, False])
def test_deleting_the_device_cancels_a_pending_task_or_the_task_survives_it(fake, cancels):
    c = make(fake)
    phone(fake, c, online=False)
    fake.delete_cancels_pending = cancels
    fake.apply_pending_on_connect = True
    task = c.factory_reset(MAC)
    assert c.device_delete(MAC) is None and MAC.replace(":", "") in fake.graveyard
    fake.power_on(MAC)                                                      # the phone in the drawer connects (GDMS no longer manages it)
    fake.advance(6)
    assert c.task_status(task) == (4 if cancels else 3) and fake.was_reset(MAC) == (not cancels)      # orphaned: the task stays in the list and reads 4, as the real one did


def test_task_status_is_found_on_a_later_page_and_a_task_the_list_does_not_hold_is_not_known(fake):
    c = make(fake)
    phone(fake, c)
    ids = [c.factory_reset(MAC) for _ in range(120)]
    assert c.task_status(ids[0]) in (1, 2, 3, 4) and c.task_status(ids[-1]) is not None and c.task_status(1) is None
    assert sum(1 for x in fake.calls if x[1] == "task/list") == 1 + 3 + 3          # the first is on page 1; the last and the missing one read pages 1-3


def test_a_task_beyond_the_pages_looked_at_is_not_known(fake, monkeypatch):
    from app.gdms import client as gdms_client
    monkeypatch.setattr(gdms_client, "TASK_PAGES", 2)
    c = make(fake)
    phone(fake, c)
    ids = [c.factory_reset(MAC) for _ in range(120)]
    assert c.task_status(ids[0]) is not None and c.task_status(ids[-1]) is None                  # on page 3 of 3: only 2 pages are read


def test_the_fake_refuses_what_gdms_does(fake):
    c = make(fake)
    phone(fake, c)
    with pytest.raises(GdmsError) as e:
        c.factory_reset("000B82FFFFFF")
    assert e.value.code == 30050
    with pytest.raises(GdmsError) as e:
        c.call("POST", "task/add", {"taskName": "x", "taskType": 3, "macList": [MAC], "execType": 1, "orgId": fake.org_id})
    assert e.value.code == 80013
    with pytest.raises(GdmsError) as e:
        c.call("POST", "task/add", {"taskName": "x", "taskType": 2, "macList": [MAC], "execType": 2, "orgId": fake.org_id})
    assert e.value.code == 80022
    with pytest.raises(GdmsError) as e:
        c.call("POST", "task/add", {"taskName": "x", "taskType": 2, "macList": [], "execType": 1, "orgId": fake.org_id})
    assert e.value.code == 80016
    fake.power_off(MAC)
    assert c.device_list(MAC)[0]["status"] == 0


def test_a_task_row_is_the_whole_row_with_the_window_in_milliseconds_and_a_missing_one_is_none(fake):
    c = make(fake)
    phone(fake, c)
    task = c.factory_reset(MAC)
    row = c.task_row(task)
    assert (row["id"], row["taskType"], row["status"], row["endTime"] - row["startTime"]) == (task, 2, 2, 300_000) and c.task_row(1) is None


def test_the_lifecycle_of_a_reset_in_the_fake_running_then_finished_or_ended_by_its_window(fake):
    """The statuses as the real API showed them (2 under way, 3 finished, 4 ended), with the window ending a task that was never applied, and a finished reset that
    only reads 3 once its window has closed when `finish_after_window` is on."""
    c = make(fake)
    phone(fake, c)
    fake.finish_after_window = True
    task = c.factory_reset(MAC)
    fake.advance(10)
    assert fake.was_reset(MAC) and c.task_status(task) == 2                 # the phone was wiped; GDMS does not say so yet
    fake.advance(300)
    assert c.task_status(task) == 3
    fake.finish_after_window = False
    fake.fail_reset = False
    other = "000B82A1B2C3"
    phone(fake, c, mac=other, sn="20EYZK0JA0A1B2C3", online=False)
    waiting = c.factory_reset(other)
    assert c.task_status(waiting) == 1
    fake.advance(299)
    assert c.task_status(waiting) == 1
    fake.advance(2)
    assert c.task_status(waiting) == 4 and not fake.was_reset(other)
