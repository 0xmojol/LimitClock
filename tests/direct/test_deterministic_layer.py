"""Deterministic layer: rule profiles, the calendar, and derived status.

Every model answer here is mocked, so what is under test is the arithmetic
and the schema the contract owns: which rule profiles are accepted, how a
period is added to an accrual date (month clamping, leap years), how the
business-day roll moves a weekend deadline, and how a stored deadline is
read back as OPEN / EXPIRING_SOON / EXPIRED for any caller-supplied day.
"""

import json

import pytest


JUR = "DEMO-CIVIL"

RULES = {
    "name": "Illustrative civil deadlines (teaching table)",
    "soon_days": 60,
    "claim_types": {
        "WRITTEN_CONTRACT": {"period_days": 1460, "accrual": "BREACH", "roll": "BUSINESS"},
        "ORAL_CONTRACT": {"period_days": 1095, "accrual": "BREACH", "roll": "BUSINESS"},
        "FRAUD": {"period_days": 1460, "accrual": "DISCOVERY", "roll": "BUSINESS"},
        "SHORT_NOTICE": {"period_months": 3, "accrual": "BREACH", "roll": "NONE"},
        "ONE_MONTH": {"period_months": 1, "accrual": "BREACH", "roll": "NONE"},
        "FAST_CLAIM": {"period_days": 1, "accrual": "BREACH", "roll": "BUSINESS"},
        "FAST_NO_ROLL": {"period_days": 1, "accrual": "BREACH", "roll": "NONE"},
    },
}

NOTE = (
    "On 2024-03-15 the supplier delivered goods under written contract SC-77 "
    "but the buyer never paid the invoice. The breach date is 2024-03-15."
)

EXTRACT_OK = {
    "claim_type": "WRITTEN_CONTRACT",
    "breach_date": "2024-03-15",
    "discovery_date": None,
    "tolling_days": 0,
}


@pytest.fixture()
def clock(direct_deploy):
    return direct_deploy("contracts/limit_clock.py")


def register(clock, rules=None, jur=JUR):
    payload = RULES if rules is None else rules
    if not isinstance(payload, str):
        payload = json.dumps(payload)
    return json.loads(clock.register_jurisdiction(jur, payload))


def mock_extract(direct_vm, extraction):
    direct_vm.clear_mocks()
    direct_vm.mock_llm(r"LIMIT_CLOCK_EXTRACT", json.dumps(extraction))


def open_matter(clock, direct_vm, matter_id="m-1", extraction=None, note=NOTE):
    mock_extract(direct_vm, EXTRACT_OK if extraction is None else extraction)
    return json.loads(clock.open_matter(matter_id, JUR, note))


def explain(clock, claim_type, breach="", discovery="", tolling=0, jur=JUR):
    return json.loads(clock.explain_deadline(jur, claim_type, breach, discovery, tolling))


# ---------------------------------------------------------------------------
# the rule table, readable without any note
# ---------------------------------------------------------------------------


def test_a_registered_profile_is_readable_back(clock):
    payload = register(clock)
    assert payload["name"] == RULES["name"]
    assert payload["soon_days"] == 60
    rows = payload["claim_types"]
    assert rows["WRITTEN_CONTRACT"] == {
        "period_days": 1460,
        "accrual": "BREACH",
        "roll": "BUSINESS",
    }
    assert rows["SHORT_NOTICE"]["period_months"] == 3
    assert len(rows) == 7


def test_registering_the_same_jurisdiction_twice_is_rejected(clock, direct_vm):
    register(clock)
    with direct_vm.expect_revert("jurisdiction already exists"):
        clock.register_jurisdiction(JUR, json.dumps(RULES))


def test_a_lowercase_jurisdiction_id_is_rejected(clock, direct_vm):
    with direct_vm.expect_revert("jurisdiction_id must match"):
        clock.register_jurisdiction("demo-civil", json.dumps(RULES))


def test_a_jurisdiction_id_over_the_cap_is_rejected(clock, direct_vm):
    with direct_vm.expect_revert("jurisdiction_id must match"):
        clock.register_jurisdiction("J" * 33, json.dumps(RULES))


def test_a_jurisdiction_id_with_a_space_is_rejected(clock, direct_vm):
    with direct_vm.expect_revert("jurisdiction_id must match"):
        clock.register_jurisdiction("DEMO CIVIL", json.dumps(RULES))


def test_rules_that_are_not_json_are_rejected(clock, direct_vm):
    with direct_vm.expect_revert("rules_json is not valid JSON"):
        clock.register_jurisdiction("OTHER-JUR", "not json at all")


def test_rules_missing_a_field_are_rejected(clock, direct_vm):
    broken = {"name": "x" * 10, "claim_types": RULES["claim_types"]}
    with direct_vm.expect_revert("exactly name, soon_days, claim_types"):
        clock.register_jurisdiction("OTHER-JUR", json.dumps(broken))


def test_rules_with_an_extra_field_are_rejected(clock, direct_vm):
    broken = dict(RULES, version=2)
    with direct_vm.expect_revert("exactly name, soon_days, claim_types"):
        clock.register_jurisdiction("OTHER-JUR", json.dumps(broken))


def test_an_empty_claim_type_table_is_rejected(clock, direct_vm):
    broken = dict(RULES, claim_types={})
    with direct_vm.expect_revert("1-12 entries"):
        clock.register_jurisdiction("OTHER-JUR", json.dumps(broken))


def test_too_many_claim_types_are_rejected(clock, direct_vm):
    rows = {
        "CLAIM_%02d" % i: {"period_days": 30, "accrual": "BREACH", "roll": "NONE"}
        for i in range(13)
    }
    broken = dict(RULES, claim_types=rows)
    with direct_vm.expect_revert("1-12 entries"):
        clock.register_jurisdiction("OTHER-JUR", json.dumps(broken))


def test_a_lowercase_claim_type_name_is_rejected(clock, direct_vm):
    row = RULES["claim_types"]["WRITTEN_CONTRACT"]
    broken = dict(RULES, claim_types={"written_contract": row})
    with direct_vm.expect_revert("claim type must match"):
        clock.register_jurisdiction("OTHER-JUR", json.dumps(broken))


def test_a_claim_type_with_a_hyphen_is_rejected(clock, direct_vm):
    row = RULES["claim_types"]["WRITTEN_CONTRACT"]
    broken = dict(RULES, claim_types={"WRITTEN-CONTRACT": row})
    with direct_vm.expect_revert("claim type must match"):
        clock.register_jurisdiction("OTHER-JUR", json.dumps(broken))


def test_both_period_fields_are_rejected(clock, direct_vm):
    row = {"period_days": 1460, "period_months": 48, "accrual": "BREACH", "roll": "NONE"}
    broken = dict(RULES, claim_types={"WRITTEN_CONTRACT": row})
    with direct_vm.expect_revert("exactly one of period_days, period_months"):
        clock.register_jurisdiction("OTHER-JUR", json.dumps(broken))


def test_neither_period_field_is_rejected(clock, direct_vm):
    row = {"accrual": "BREACH", "roll": "NONE"}
    broken = dict(RULES, claim_types={"WRITTEN_CONTRACT": row})
    with direct_vm.expect_revert("exactly one of period_days, period_months"):
        clock.register_jurisdiction("OTHER-JUR", json.dumps(broken))


def test_a_zero_period_is_rejected(clock, direct_vm):
    row = {"period_days": 0, "accrual": "BREACH", "roll": "NONE"}
    broken = dict(RULES, claim_types={"WRITTEN_CONTRACT": row})
    with direct_vm.expect_revert("period_days must be between"):
        clock.register_jurisdiction("OTHER-JUR", json.dumps(broken))


def test_a_period_over_the_cap_is_rejected(clock, direct_vm):
    row = {"period_days": 36526, "accrual": "BREACH", "roll": "NONE"}
    broken = dict(RULES, claim_types={"WRITTEN_CONTRACT": row})
    with direct_vm.expect_revert("period_days must be between"):
        clock.register_jurisdiction("OTHER-JUR", json.dumps(broken))


def test_a_float_period_is_rejected(clock, direct_vm):
    row = {"period_days": 1460.5, "accrual": "BREACH", "roll": "NONE"}
    broken = dict(RULES, claim_types={"WRITTEN_CONTRACT": row})
    with direct_vm.expect_revert("period_days must be an integer"):
        clock.register_jurisdiction("OTHER-JUR", json.dumps(broken))


def test_a_boolean_period_is_rejected(clock, direct_vm):
    row = {"period_days": True, "accrual": "BREACH", "roll": "NONE"}
    broken = dict(RULES, claim_types={"WRITTEN_CONTRACT": row})
    with direct_vm.expect_revert("period_days must be an integer"):
        clock.register_jurisdiction("OTHER-JUR", json.dumps(broken))


def test_an_unknown_accrual_rule_is_rejected(clock, direct_vm):
    row = {"period_days": 1460, "accrual": "WHEN_EVER", "roll": "NONE"}
    broken = dict(RULES, claim_types={"WRITTEN_CONTRACT": row})
    with direct_vm.expect_revert("accrual must be BREACH or DISCOVERY"):
        clock.register_jurisdiction("OTHER-JUR", json.dumps(broken))


def test_an_unknown_roll_rule_is_rejected(clock, direct_vm):
    row = {"period_days": 1460, "accrual": "BREACH", "roll": "WEEKEND"}
    broken = dict(RULES, claim_types={"WRITTEN_CONTRACT": row})
    with direct_vm.expect_revert("roll must be NONE or BUSINESS"):
        clock.register_jurisdiction("OTHER-JUR", json.dumps(broken))


def test_an_unknown_field_in_a_claim_row_is_rejected(clock, direct_vm):
    row = {"period_days": 1460, "accrual": "BREACH", "roll": "NONE", "grace_days": 10}
    broken = dict(RULES, claim_types={"WRITTEN_CONTRACT": row})
    with direct_vm.expect_revert("claim type row has unknown fields"):
        clock.register_jurisdiction("OTHER-JUR", json.dumps(broken))


def test_a_too_short_profile_name_is_rejected(clock, direct_vm):
    broken = dict(RULES, name="ab")
    with direct_vm.expect_revert("name must be 3-80 characters"):
        clock.register_jurisdiction("OTHER-JUR", json.dumps(broken))


def test_a_negative_soon_window_is_rejected(clock, direct_vm):
    broken = dict(RULES, soon_days=-1)
    with direct_vm.expect_revert("soon_days must be between"):
        clock.register_jurisdiction("OTHER-JUR", json.dumps(broken))


# ---------------------------------------------------------------------------
# the calendar
# ---------------------------------------------------------------------------


def test_a_day_period_runs_from_the_breach_date(clock):
    register(clock)
    payload = explain(clock, "WRITTEN_CONTRACT", breach="2024-03-15")
    assert payload["status"] == "COMPUTED"
    assert payload["accrual_rule"] == "BREACH"
    assert payload["accrual_date"] == "2024-03-15"
    # 2024-03-15 + 1460 days = 2028-03-14, a Tuesday: the roll does not move it.
    assert payload["raw_deadline"] == "2028-03-14"
    assert payload["deadline_date"] == "2028-03-14"
    assert payload["roll"] == "BUSINESS"


def test_tolling_days_are_added_after_the_period(clock):
    register(clock)
    payload = explain(clock, "WRITTEN_CONTRACT", breach="2024-03-15", tolling=30)
    assert payload["tolling_days"] == 30
    # 2028-03-14 + 30 = 2028-04-13, a Thursday: still no roll.
    assert payload["raw_deadline"] == "2028-04-13"
    assert payload["deadline_date"] == "2028-04-13"


def test_a_three_month_period_clamps_to_april(clock):
    register(clock)
    payload = explain(clock, "SHORT_NOTICE", breach="2024-01-31")
    # 31 Jan + 3 months lands in April, which has 30 days.
    assert payload["deadline_date"] == "2024-04-30"


def test_a_one_month_period_clamps_to_leap_february(clock):
    register(clock)
    payload = explain(clock, "ONE_MONTH", breach="2024-01-31")
    assert payload["deadline_date"] == "2024-02-29"


def test_a_one_month_period_clamps_to_plain_february(clock):
    register(clock)
    payload = explain(clock, "ONE_MONTH", breach="2025-01-31")
    assert payload["deadline_date"] == "2025-02-28"


def test_a_leap_day_accrual_date_is_accepted(clock):
    register(clock)
    payload = explain(clock, "ONE_MONTH", breach="2024-02-29")
    assert payload["accrual_date"] == "2024-02-29"
    assert payload["deadline_date"] == "2024-03-29"


def test_the_discovery_rule_ignores_the_breach_date(clock):
    register(clock)
    payload = explain(clock, "FRAUD", breach="2024-01-01", discovery="2024-06-01")
    assert payload["accrual_rule"] == "DISCOVERY"
    assert payload["accrual_date"] == "2024-06-01"
    # 2024-06-01 + 1460 days = 2028-05-31, a Wednesday.
    assert payload["deadline_date"] == "2028-05-31"


def test_a_saturday_deadline_rolls_forward_to_monday(clock):
    register(clock)
    payload = explain(clock, "FAST_CLAIM", breach="2024-03-15")
    # Friday + 1 day = Saturday 2024-03-16; BUSINESS roll moves it to Monday.
    assert payload["raw_deadline"] == "2024-03-16"
    assert payload["deadline_date"] == "2024-03-18"


def test_a_sunday_deadline_also_rolls_to_monday(clock):
    register(clock)
    payload = explain(clock, "FAST_CLAIM", breach="2024-03-16")
    # Saturday + 1 day = Sunday 2024-03-17; BUSINESS roll moves it to Monday.
    assert payload["raw_deadline"] == "2024-03-17"
    assert payload["deadline_date"] == "2024-03-18"


def test_roll_none_keeps_a_weekend_deadline(clock):
    register(clock)
    payload = explain(clock, "FAST_NO_ROLL", breach="2024-03-15")
    assert payload["raw_deadline"] == "2024-03-16"
    assert payload["deadline_date"] == "2024-03-16"


def test_a_missing_accrual_date_is_indeterminate_not_wrong(clock):
    register(clock)
    payload = explain(clock, "WRITTEN_CONTRACT", breach="")
    assert payload["status"] == "INDETERMINATE"
    assert payload["reason"] == "MISSING_ACCRUAL_DATE"


def test_the_discovery_rule_without_a_discovery_date_is_indeterminate(clock):
    register(clock)
    payload = explain(clock, "FRAUD", breach="2024-01-01", discovery="")
    assert payload["status"] == "INDETERMINATE"
    assert payload["reason"] == "MISSING_ACCRUAL_DATE"


def test_a_period_that_overflows_the_year_range_is_indeterminate(clock):
    register(clock)
    payload = explain(clock, "WRITTEN_CONTRACT", breach="9999-06-01")
    assert payload["status"] == "INDETERMINATE"
    assert payload["reason"] == "PERIOD_OUT_OF_RANGE"


def test_an_impossible_date_is_rejected(clock, direct_vm):
    register(clock)
    with direct_vm.expect_revert("breach_date must be YYYY-MM-DD"):
        explain(clock, "WRITTEN_CONTRACT", breach="2025-02-29")


def test_a_malformed_date_is_rejected(clock, direct_vm):
    register(clock)
    with direct_vm.expect_revert("breach_date must be YYYY-MM-DD"):
        explain(clock, "WRITTEN_CONTRACT", breach="2024-3-15")


def test_a_non_date_string_is_rejected(clock, direct_vm):
    register(clock)
    with direct_vm.expect_revert("breach_date must be YYYY-MM-DD"):
        explain(clock, "WRITTEN_CONTRACT", breach="banana")


def test_a_month_thirty_one_that_does_not_exist_is_rejected(clock, direct_vm):
    register(clock)
    with direct_vm.expect_revert("breach_date must be YYYY-MM-DD"):
        explain(clock, "WRITTEN_CONTRACT", breach="2024-04-31")


def test_an_unknown_claim_type_is_rejected(clock, direct_vm):
    register(clock)
    with direct_vm.expect_revert("unknown claim_type"):
        explain(clock, "PROPERTY_DISPUTE", breach="2024-03-15")


def test_an_unknown_jurisdiction_is_rejected(clock, direct_vm):
    register(clock)
    with direct_vm.expect_revert("jurisdiction not found"):
        explain(clock, "WRITTEN_CONTRACT", breach="2024-03-15", jur="NOPE-JUR")


def test_a_boolean_tolling_count_is_rejected(clock, direct_vm):
    register(clock)
    with direct_vm.expect_revert("tolling_days must be an integer"):
        explain(clock, "WRITTEN_CONTRACT", breach="2024-03-15", tolling=True)


def test_a_negative_tolling_count_is_rejected(clock, direct_vm):
    register(clock)
    with direct_vm.expect_revert("tolling_days must be between"):
        explain(clock, "WRITTEN_CONTRACT", breach="2024-03-15", tolling=-1)


def test_a_tolling_count_over_the_cap_is_rejected(clock, direct_vm):
    register(clock)
    with direct_vm.expect_revert("tolling_days must be between"):
        explain(clock, "WRITTEN_CONTRACT", breach="2024-03-15", tolling=3651)


# ---------------------------------------------------------------------------
# status for any day the caller asks about
# ---------------------------------------------------------------------------


def test_a_deadline_far_away_is_open(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    payload = json.loads(clock.status_as_of("m-1", "2026-12-20"))
    assert payload["status"] == "OPEN"
    assert payload["deadline_date"] == "2028-03-14"
    assert payload["days_remaining"] > 60


def test_the_last_day_of_the_window_is_expiring_soon(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    # deadline 2028-03-14 minus the 60-day window = 2028-01-14.
    payload = json.loads(clock.status_as_of("m-1", "2028-01-14"))
    assert payload["days_remaining"] == 60
    assert payload["status"] == "EXPIRING_SOON"


def test_one_day_before_the_window_is_still_open(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    payload = json.loads(clock.status_as_of("m-1", "2028-01-13"))
    assert payload["days_remaining"] == 61
    assert payload["status"] == "OPEN"


def test_the_deadline_day_itself_is_still_expiring_soon(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    payload = json.loads(clock.status_as_of("m-1", "2028-03-14"))
    assert payload["days_remaining"] == 0
    assert payload["status"] == "EXPIRING_SOON"


def test_the_day_after_the_deadline_is_expired(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    payload = json.loads(clock.status_as_of("m-1", "2028-03-15"))
    assert payload["days_remaining"] == -1
    assert payload["status"] == "EXPIRED"


def test_an_unknown_matter_has_no_status(clock, direct_vm):
    with direct_vm.expect_revert("matter not found"):
        clock.status_as_of("nope", "2026-12-20")


def test_an_impossible_as_of_date_is_rejected(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    with direct_vm.expect_revert("as_of_date must be a valid"):
        clock.status_as_of("m-1", "2025-02-29")


# ---------------------------------------------------------------------------
# views and the guards that run before any model call
# ---------------------------------------------------------------------------


def test_counts_start_empty_and_move_with_each_write(clock, direct_vm):
    assert json.loads(clock.get_counts()) == {"jurisdictions": 0, "matters": 0}
    register(clock)
    assert json.loads(clock.get_counts()) == {"jurisdictions": 1, "matters": 0}
    open_matter(clock, direct_vm)
    assert json.loads(clock.get_counts()) == {"jurisdictions": 1, "matters": 1}


def test_an_unknown_jurisdiction_view_reverts(clock, direct_vm):
    with direct_vm.expect_revert("jurisdiction not found"):
        clock.get_jurisdiction("NOPE-JUR")


def test_an_unknown_matter_view_reverts(clock, direct_vm):
    with direct_vm.expect_revert("matter not found"):
        clock.get_matter("nope")


def test_a_stored_matter_carries_its_deadline_and_limitation(clock, direct_vm):
    register(clock)
    record = open_matter(clock, direct_vm)
    assert record["matter_seq"] == "1"
    assert record["claim_type"] == "WRITTEN_CONTRACT"
    assert record["accrual_date"] == "2024-03-15"
    assert record["deadline_date"] == "2028-03-14"
    assert record["raw_deadline"] == "2028-03-14"
    assert record["tolling_count"] == "0"
    assert record["tolling_log"] == []
    assert record["opened_by"]
    assert "not legal advice" in record["limitation"]


def test_a_too_short_note_is_rejected_before_any_model_call(clock, direct_vm):
    register(clock)
    with direct_vm.expect_revert("note must be 8-600 characters"):
        clock.open_matter("m-1", JUR, "hi")


def test_a_too_long_note_is_rejected_before_any_model_call(clock, direct_vm):
    register(clock)
    with direct_vm.expect_revert("note must be 8-600 characters"):
        clock.open_matter("m-1", JUR, "x" * 601)


def test_a_note_with_too_many_words_is_rejected(clock, direct_vm):
    register(clock)
    with direct_vm.expect_revert("note has too many words"):
        clock.open_matter("m-1", JUR, " ".join(["word"] * 81))


def test_a_duplicate_matter_id_is_rejected(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    with direct_vm.expect_revert("matter_id already used"):
        clock.open_matter("m-1", JUR, NOTE)


def test_opening_against_an_unregistered_jurisdiction_is_rejected(clock, direct_vm):
    with direct_vm.expect_revert("jurisdiction_id not registered"):
        clock.open_matter("m-1", "NOPE-JUR", NOTE)


def test_an_uppercase_matter_id_is_rejected(clock, direct_vm):
    register(clock)
    with direct_vm.expect_revert("matter_id must match"):
        clock.open_matter("M-1", JUR, NOTE)


def test_a_non_string_note_is_rejected(clock, direct_vm):
    register(clock)
    with direct_vm.expect_revert("must be strings"):
        clock.open_matter("m-1", JUR, 123)
