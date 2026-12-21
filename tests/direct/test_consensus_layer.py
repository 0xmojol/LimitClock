"""Consensus layer: what the leader proposes, what a validator re-derives.

The model never computes a deadline. It only reports which claim type a
case note describes and which dates the note states. Tests here mock the
model with one answer at a time and then drive the captured validator
directly through vm.run_validator():

    honest reading, reordered JSON, different key case      -> agreement
    forged matter / jurisdiction / claim type / date        -> refusal
    leader gave up but the validator could read             -> refusal
    two readings that disagree on any stored field          -> refusal
    both readings unusable                                 -> agreement
    any unusable write                                     -> abort, no state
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
    },
}

NOTE = (
    "On 2024-03-15 the supplier delivered goods under written contract SC-77 "
    "but the buyer never paid the invoice. The breach date is 2024-03-15."
)

TOLL_NOTE = (
    "The parties agreed on 2025-02-01 to suspend the claim deadline while "
    "mediation ran. The note states the clock was tolled for 30 days."
)

EXTRACT_OK = {
    "claim_type": "WRITTEN_CONTRACT",
    "breach_date": "2024-03-15",
    "discovery_date": None,
    "tolling_days": 0,
}

EXTRACT_FRAUD = {
    "claim_type": "FRAUD",
    "breach_date": "2024-01-01",
    "discovery_date": "2024-06-01",
    "tolling_days": 0,
}


@pytest.fixture()
def clock(direct_deploy):
    return direct_deploy("contracts/limit_clock.py")


def register(clock, jur=JUR):
    return json.loads(clock.register_jurisdiction(jur, json.dumps(RULES)))


def mock_extract(direct_vm, extraction):
    direct_vm.clear_mocks()
    direct_vm.mock_llm(r"LIMIT_CLOCK_EXTRACT", json.dumps(extraction))


def mock_tolling(direct_vm, days):
    direct_vm.clear_mocks()
    direct_vm.mock_llm(r"LIMIT_CLOCK_TOLLING", json.dumps({"tolling_days": days}))


def open_matter(clock, direct_vm, matter_id="m-1", extraction=None, note=NOTE):
    mock_extract(direct_vm, EXTRACT_OK if extraction is None else extraction)
    return json.loads(clock.open_matter(matter_id, JUR, note))


_MISSING = object()


def forged_open(matter="m-1", jurisdiction=JUR, extraction=_MISSING):
    """A synthetic leader payload the test hands straight to the validator."""
    if extraction is _MISSING:
        extraction = EXTRACT_OK
    return json.dumps(
        {"matter": matter, "jurisdiction": jurisdiction, "extraction": extraction},
        sort_keys=True,
    )


def forged_tolling(matter="m-1", seq=1, prior_raw="2028-03-14",
                   prior_deadline="2028-03-14", days=30):
    return json.dumps(
        {
            "matter": matter,
            "tolling_seq": seq,
            "prior_raw": prior_raw,
            "prior_deadline": prior_deadline,
            "event": {"tolling_days": days},
        },
        sort_keys=True,
    )


# ---------------------------------------------------------------------------
# agreement
# ---------------------------------------------------------------------------


def test_a_valid_note_stores_the_computed_deadline(clock, direct_vm):
    register(clock)
    record = open_matter(clock, direct_vm)
    assert record["matter_seq"] == "1"
    assert record["claim_type"] == "WRITTEN_CONTRACT"
    assert record["accrual_rule"] == "BREACH"
    assert record["accrual_date"] == "2024-03-15"
    assert record["raw_deadline"] == "2028-03-14"
    assert record["deadline_date"] == "2028-03-14"
    assert record["tolling_count"] == "0"
    assert record["tolling_log"] == []
    assert record["opened_by"]


def test_the_captured_validator_agrees_on_the_honest_reading(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    mock_extract(direct_vm, EXTRACT_OK)
    assert direct_vm.run_validator() is True


def test_the_validator_agrees_on_a_reordered_leader_payload(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    # Same facts, different key order: the validator compares parsed data.
    payload = {
        "extraction": {
            "tolling_days": 0,
            "breach_date": "2024-03-15",
            "claim_type": "WRITTEN_CONTRACT",
            "discovery_date": None,
        },
        "jurisdiction": JUR,
        "matter": "m-1",
    }
    mock_extract(direct_vm, EXTRACT_OK)
    assert direct_vm.run_validator(leader_result=json.dumps(payload)) is True


def test_the_validator_agrees_on_a_discovery_accrual_claim(clock, direct_vm):
    register(clock)
    mock_extract(direct_vm, EXTRACT_FRAUD)
    clock.open_matter("m-2", JUR, NOTE)
    mock_extract(direct_vm, EXTRACT_FRAUD)
    assert direct_vm.run_validator() is True


def test_the_validator_agrees_when_tolling_days_are_nonzero(clock, direct_vm):
    register(clock)
    extraction = dict(EXTRACT_OK, tolling_days=30)
    open_matter(clock, direct_vm, extraction=extraction)
    mock_extract(direct_vm, extraction)
    assert direct_vm.run_validator() is True


def test_two_matters_open_independently_with_sequential_ids(clock, direct_vm):
    register(clock)
    first = open_matter(clock, direct_vm, matter_id="m-1")
    second = open_matter(clock, direct_vm, matter_id="m-2")
    assert first["matter_seq"] == "1"
    assert second["matter_seq"] == "2"
    counts = json.loads(clock.get_counts())
    assert counts["matters"] == 2


# ---------------------------------------------------------------------------
# forged leader payloads
# ---------------------------------------------------------------------------


def test_a_leader_payload_bound_to_another_matter_is_refused(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    mock_extract(direct_vm, EXTRACT_OK)
    forged = forged_open(matter="someone-elses-matter")
    assert direct_vm.run_validator(leader_result=forged) is False


def test_a_leader_payload_bound_to_another_jurisdiction_is_refused(clock, direct_vm):
    register(clock)
    clock.register_jurisdiction("OTHER-JUR", json.dumps(RULES))
    open_matter(clock, direct_vm)
    mock_extract(direct_vm, EXTRACT_OK)
    forged = forged_open(jurisdiction="OTHER-JUR")
    assert direct_vm.run_validator(leader_result=forged) is False


def test_a_claim_type_outside_the_closed_list_is_refused(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    mock_extract(direct_vm, EXTRACT_OK)
    forged = forged_open(extraction=dict(EXTRACT_OK, claim_type="PROPERTY_DISPUTE"))
    assert direct_vm.run_validator(leader_result=forged) is False


def test_an_extraction_with_a_missing_field_is_refused(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    mock_extract(direct_vm, EXTRACT_OK)
    partial = {
        "claim_type": "WRITTEN_CONTRACT",
        "breach_date": "2024-03-15",
        "tolling_days": 0,
    }
    forged = forged_open(extraction=partial)
    assert direct_vm.run_validator(leader_result=forged) is False


def test_an_extraction_with_an_impossible_date_is_refused(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    mock_extract(direct_vm, EXTRACT_OK)
    forged = forged_open(extraction=dict(EXTRACT_OK, breach_date="2025-02-29"))
    assert direct_vm.run_validator(leader_result=forged) is False


def test_an_extraction_with_out_of_range_tolling_is_refused(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    mock_extract(direct_vm, EXTRACT_OK)
    forged = forged_open(extraction=dict(EXTRACT_OK, tolling_days=99999))
    assert direct_vm.run_validator(leader_result=forged) is False


def test_a_non_canonical_claim_type_case_is_refused(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    mock_extract(direct_vm, EXTRACT_OK)
    forged = forged_open(extraction=dict(EXTRACT_OK, claim_type="written_contract"))
    assert direct_vm.run_validator(leader_result=forged) is False


def test_a_non_object_payload_is_refused(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    mock_extract(direct_vm, EXTRACT_OK)
    assert direct_vm.run_validator(leader_result=json.dumps([1, 2, 3])) is False


def test_a_non_json_payload_is_refused(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    mock_extract(direct_vm, EXTRACT_OK)
    assert direct_vm.run_validator(leader_result="not json at all") is False


def test_a_payload_that_is_not_even_a_return_is_refused(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    mock_extract(direct_vm, EXTRACT_OK)
    assert direct_vm.run_validator(leader_error=Exception("node dropped")) is False


def test_the_validator_refuses_when_the_leader_gave_up_but_it_can_read(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    # Leader side: no usable extraction. Validator side: a clean reading.
    forged = forged_open(extraction=None)
    mock_extract(direct_vm, EXTRACT_OK)
    assert direct_vm.run_validator(leader_result=forged) is False


def test_the_validator_refuses_when_the_two_readings_differ(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    # The leader stored 2024-03-15; the validator now reads 2024-03-16.
    mock_extract(direct_vm, dict(EXTRACT_OK, breach_date="2024-03-16"))
    assert direct_vm.run_validator() is False


def test_the_validator_refuses_when_its_own_reading_is_unusable(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    # Leader read a date; the validator's own prompt now returns garbage.
    direct_vm.clear_mocks()
    direct_vm.mock_llm(r"LIMIT_CLOCK_EXTRACT", "not json at all")
    assert direct_vm.run_validator() is False


def test_both_sides_agreeing_the_note_is_unusable_is_not_agreement_on_a_deadline(
    clock, direct_vm
):
    register(clock)
    direct_vm.clear_mocks()
    direct_vm.mock_llm(r"LIMIT_CLOCK_EXTRACT", "not json at all")
    with direct_vm.expect_revert("note resolved to no usable matter"):
        clock.open_matter("m-1", JUR, NOTE)
    # The validator captured for that failed write also sees no usable matter.
    assert direct_vm.run_validator() is True


# ---------------------------------------------------------------------------
# unusable writes abort and leave nothing behind
# ---------------------------------------------------------------------------


def test_garbage_model_output_aborts_and_keeps_state_empty(clock, direct_vm):
    register(clock)
    direct_vm.clear_mocks()
    direct_vm.mock_llm(r"LIMIT_CLOCK_EXTRACT", "not json at all")
    with direct_vm.expect_revert("note resolved to no usable matter"):
        clock.open_matter("m-1", JUR, NOTE)
    assert json.loads(clock.get_counts())["matters"] == 0
    with direct_vm.expect_revert("matter not found"):
        clock.get_matter("m-1")


def test_a_claim_type_the_model_invents_aborts(clock, direct_vm):
    register(clock)
    mock_extract(direct_vm, dict(EXTRACT_OK, claim_type="PROPERTY_DISPUTE"))
    with direct_vm.expect_revert("note resolved to no usable matter"):
        clock.open_matter("m-1", JUR, NOTE)
    assert json.loads(clock.get_counts())["matters"] == 0


def test_an_impossible_date_from_the_model_aborts(clock, direct_vm):
    register(clock)
    mock_extract(direct_vm, dict(EXTRACT_OK, breach_date="2025-02-29"))
    with direct_vm.expect_revert("note resolved to no usable matter"):
        clock.open_matter("m-1", JUR, NOTE)
    assert json.loads(clock.get_counts())["matters"] == 0


def test_an_out_of_range_tolling_answer_from_the_model_aborts(clock, direct_vm):
    register(clock)
    mock_extract(direct_vm, dict(EXTRACT_OK, tolling_days=99999))
    with direct_vm.expect_revert("note resolved to no usable matter"):
        clock.open_matter("m-1", JUR, NOTE)
    assert json.loads(clock.get_counts())["matters"] == 0


def test_a_null_claim_type_from_the_model_aborts(clock, direct_vm):
    register(clock)
    mock_extract(direct_vm, dict(EXTRACT_OK, claim_type=None))
    with direct_vm.expect_revert("note resolved to no usable matter"):
        clock.open_matter("m-1", JUR, NOTE)
    assert json.loads(clock.get_counts())["matters"] == 0


def test_a_note_without_the_accrual_date_aborts_with_a_precise_reason(clock, direct_vm):
    register(clock)
    mock_extract(direct_vm, dict(EXTRACT_OK, breach_date=None))
    with direct_vm.expect_revert("note does not state the accrual date"):
        clock.open_matter("m-1", JUR, NOTE)
    assert json.loads(clock.get_counts())["matters"] == 0


def test_a_deadline_beyond_the_year_range_aborts_with_a_precise_reason(clock, direct_vm):
    register(clock)
    mock_extract(direct_vm, dict(EXTRACT_OK, breach_date="9999-06-01"))
    with direct_vm.expect_revert("deadline would fall outside the supported year range"):
        clock.open_matter("m-1", JUR, NOTE)
    assert json.loads(clock.get_counts())["matters"] == 0


def test_the_matter_id_is_reusable_after_a_failed_open(clock, direct_vm):
    register(clock)
    direct_vm.clear_mocks()
    direct_vm.mock_llm(r"LIMIT_CLOCK_EXTRACT", "not json at all")
    with direct_vm.expect_revert("note resolved to no usable matter"):
        clock.open_matter("m-1", JUR, NOTE)
    # The sequence was not consumed: a later honest open still gets id 1.
    record = open_matter(clock, direct_vm, matter_id="m-1")
    assert record["matter_seq"] == "1"


# ---------------------------------------------------------------------------
# tolling: a second consensus round over a stored deadline
# ---------------------------------------------------------------------------


def test_a_tolling_event_extends_the_stored_deadline(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    mock_tolling(direct_vm, 30)
    record = json.loads(clock.add_tolling("m-1", TOLL_NOTE))
    assert record["tolling_count"] == "1"
    assert record["tolling_days"] == 30
    # 2028-03-14 + 30 = 2028-04-13 (Thursday): no roll needed.
    assert record["raw_deadline"] == "2028-04-13"
    assert record["deadline_date"] == "2028-04-13"
    assert len(record["tolling_log"]) == 1
    entry = record["tolling_log"][0]
    assert entry["tolling_seq"] == "1"
    assert entry["tolling_days"] == 30
    assert entry["raw_deadline"] == "2028-04-13"
    assert entry["deadline_date"] == "2028-04-13"


def test_a_tolling_event_rolls_a_weekend_result_to_monday(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    mock_tolling(direct_vm, 4)
    record = json.loads(clock.add_tolling("m-1", TOLL_NOTE))
    # 2028-03-14 (Tue) + 4 = 2028-03-18 (Sat); BUSINESS roll -> 2028-03-20.
    assert record["raw_deadline"] == "2028-03-18"
    assert record["deadline_date"] == "2028-03-20"


def test_two_tolling_events_accumulate(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    mock_tolling(direct_vm, 10)
    first = json.loads(clock.add_tolling("m-1", TOLL_NOTE))
    mock_tolling(direct_vm, 20)
    second = json.loads(clock.add_tolling("m-1", TOLL_NOTE))
    assert second["tolling_count"] == "2"
    assert second["tolling_days"] == 30
    assert len(second["tolling_log"]) == 2
    # 2028-03-14 + 10 = 2028-03-24, then + 20 = 2028-04-13.
    assert first["raw_deadline"] == "2028-03-24"
    assert second["raw_deadline"] == "2028-04-13"


def test_the_tolling_limit_is_five_events(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    for days in (1, 2, 3, 4, 5):
        mock_tolling(direct_vm, days)
        clock.add_tolling("m-1", TOLL_NOTE)
    mock_tolling(direct_vm, 10)
    with direct_vm.expect_revert("tolling event limit reached"):
        clock.add_tolling("m-1", TOLL_NOTE)


def test_garbage_tolling_output_aborts_and_leaves_the_record_untouched(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    direct_vm.clear_mocks()
    direct_vm.mock_llm(r"LIMIT_CLOCK_TOLLING", "not json at all")
    with direct_vm.expect_revert("note resolved to no usable tolling event"):
        clock.add_tolling("m-1", TOLL_NOTE)
    record = json.loads(clock.get_matter("m-1"))
    assert record["tolling_count"] == "0"
    assert record["deadline_date"] == "2028-03-14"
    assert record["tolling_log"] == []


def test_a_zero_day_tolling_answer_is_unusable(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    mock_tolling(direct_vm, 0)
    with direct_vm.expect_revert("note resolved to no usable tolling event"):
        clock.add_tolling("m-1", TOLL_NOTE)
    record = json.loads(clock.get_matter("m-1"))
    assert record["tolling_count"] == "0"


def test_tolling_on_an_unknown_matter_is_rejected(clock, direct_vm):
    with direct_vm.expect_revert("matter_id not found"):
        clock.add_tolling("nope", TOLL_NOTE)


def test_a_too_short_tolling_note_is_rejected(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    with direct_vm.expect_revert("note must be 8-600 characters"):
        clock.add_tolling("m-1", "hi")


# ---------------------------------------------------------------------------
# the captured tolling validator
# ---------------------------------------------------------------------------


def test_the_captured_tolling_validator_agrees(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    mock_tolling(direct_vm, 30)
    clock.add_tolling("m-1", TOLL_NOTE)
    mock_tolling(direct_vm, 30)
    assert direct_vm.run_validator() is True


def test_the_tolling_validator_refuses_a_wrong_sequence_number(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    mock_tolling(direct_vm, 30)
    clock.add_tolling("m-1", TOLL_NOTE)
    mock_tolling(direct_vm, 30)
    forged = forged_tolling(seq=99)
    assert direct_vm.run_validator(leader_result=forged) is False


def test_the_tolling_validator_refuses_a_replayed_prior_deadline(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    mock_tolling(direct_vm, 30)
    clock.add_tolling("m-1", TOLL_NOTE)
    mock_tolling(direct_vm, 30)
    forged = forged_tolling(prior_raw="2027-01-01", prior_deadline="2027-01-01")
    assert direct_vm.run_validator(leader_result=forged) is False


def test_the_tolling_validator_refuses_a_wrong_matter(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    mock_tolling(direct_vm, 30)
    clock.add_tolling("m-1", TOLL_NOTE)
    mock_tolling(direct_vm, 30)
    forged = forged_tolling(matter="someone-elses-matter")
    assert direct_vm.run_validator(leader_result=forged) is False


def test_the_tolling_validator_refuses_when_the_two_readings_differ(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    mock_tolling(direct_vm, 30)
    clock.add_tolling("m-1", TOLL_NOTE)
    # The leader stored 30 days; the validator now reads 10.
    mock_tolling(direct_vm, 10)
    assert direct_vm.run_validator() is False


def test_the_tolling_validator_refuses_when_the_leader_gave_up(clock, direct_vm):
    register(clock)
    open_matter(clock, direct_vm)
    mock_tolling(direct_vm, 30)
    clock.add_tolling("m-1", TOLL_NOTE)
    # Leader side: no usable event. Validator side: a clean reading.
    forged = json.dumps(
        {
            "matter": "m-1",
            "tolling_seq": 2,
            "prior_raw": "2028-04-13",
            "prior_deadline": "2028-04-13",
            "event": None,
        },
        sort_keys=True,
    )
    mock_tolling(direct_vm, 5)
    assert direct_vm.run_validator(leader_result=forged) is False
