# LimitClock

A reusable GenLayer Intelligent Contract for **legal deadlines** (statute-of-limitations
style): the calculation a case file needs the day it is opened. The jurisdiction's rule
profile is registered as data under a strict schema, the model only reports which claim
the note describes and which dates the note states, and every date calculation is
integer calendar arithmetic a validator can reproduce exactly.

The output is not a verdict on a note. It is a computed deadline: the accrual date, the
raw deadline before any weekend rule, the rolled deadline, and a status for any day the
caller asks about. Nothing is rounded away, nothing is estimated, and no calendar
question is left to the model.

```
register_jurisdiction("DEMO-CIVIL", …)   → frozen: 1460-day written contract, 3-month notice, 1-day fast claim
open_matter("m-1", "DEMO-CIVIL", note)   → WRITTEN_CONTRACT, accrual 2024-03-15, raw 2028-03-14 (Tue), deadline 2028-03-14
add_tolling("m-1", note)                 → +30 days of tolling, raw 2028-04-13 (Thu), deadline 2028-04-13, event 1 of 5
status_as_of("m-1", "2028-01-14")        → EXPIRING_SOON, 60 days remaining
explain_deadline(…)                      → the same arithmetic with no note, no write and no model
```

## What the code owns and what the model does

| Owned by code | Owned by the model |
|---|---|
| the rule profile: claim types, periods, accrual rule, weekend roll | which claim type the note describes |
| leap years, month lengths, month clamping, weekday arithmetic | which dates the note states (breach / discovery) |
| the accrual lookup, the tolling addition, the Sat/Sun → Mon roll | whole days of tolling the note states |
| the status thresholds and every guard | nothing else |

The model never computes a date. It cannot invent a claim type, change a period, or
extend a window with outside knowledge. Both prompts wrap the note as untrusted data
between markers and tell the model to ignore anything inside it, so text in a note
cannot change the closed list or the arithmetic.

## The rule profile

A registered jurisdiction is a frozen table, validated field by field:

| field | meaning | bounds |
|---|---|---|
| `name` | profile title | 3-80 characters |
| `soon_days` | window that turns a deadline into `EXPIRING_SOON` | 0-3650 |
| `claim_types` | the closed list of claim rows | 1-12 rows |

Each claim row carries exactly one period and two rules:

| field | values |
|---|---|
| `period_days` **xor** `period_months` | 1-36525 days, or 1-1200 months |
| `accrual` | `BREACH` (clock runs from the breach date) or `DISCOVERY` (from the discovery date) |
| `roll` | `NONE` (keep the calendar day) or `BUSINESS` (Saturday/Sunday → next Monday) |

Unknown fields, a float or a boolean period, both periods at once, a zero period, an
out-of-range bound, a lowercase claim type: every one of them is rejected at
registration, before any note exists. The profile used in the tests and examples is an
illustrative teaching table, not any jurisdiction's actual statute.

## Deterministic layer vs consensus layer

Deterministic, with no model involved:

- registration and every schema guard above;
- the calendar: leap years, month addition with end-of-month clamping
  (2024-01-31 + 1 month → 2024-02-29, 2025-01-31 + 1 month → 2025-02-28),
  the civil epoch-day conversion, the weekday and the Sat/Sun → Mon roll;
- `_consequence()` — the only place a deadline is produced;
- `status_as_of` for any caller-supplied day, and `explain_deadline` as a dry run
  that writes nothing and runs no model;
- every caller guard: unknown ids, reused matter id, note length and word caps, the
  five-event tolling cap.

Consensus, through `gl.vm.run_nondet_unsafe` with a leader and a validator:

1. the leader reads the case note and returns canonical
   `{"matter", "jurisdiction", "extraction"}` where the extraction is the claim type,
   the breach date, the discovery date and the whole tolling days — or null when the
   note yields nothing usable;
2. the validator refuses a claim type outside its own closed list, a malformed or
   impossible date, a tolling count outside bounds, a non-canonical payload, and any
   disagreement on the matter, the jurisdiction, or — for tolling — the sequence
   number and the prior deadline, so a reading cannot be replayed onto a different
   record;
3. the validator re-reads the note with its own prompt, derives the full record from
   its own reading — claim type, accrual rule, accrual date, raw deadline, rolled
   deadline, both dates and the tolling count — and compares it field by field with
   the record the leader derived.

Agreement is on the consequence, not on the parse: reordered JSON keys agree, a
different reading of a single date does not.

## Refusal policy

A note that resolves to no usable matter aborts and stores nothing: no sequence
number moves, no half-record remains. The same holds for a tolling note. A note whose
accrual date is missing, or whose deadline would fall outside the supported year
range, fails with a precise reason rather than a wrong date. Everything else about a
bad call is rejected with `[EXPECTED]`: unknown jurisdiction, reused matter id, a note
under 8 or over 600 characters, more than 80 words, a fifth tolling event, a boolean
or out-of-range tolling count.

## Verification

```bash
pip install -r requirements.txt
genvm-lint check contracts/limit_clock.py
pytest tests/direct -q
glsim --host 0.0.0.0 --port 4000 --validators 5   # second terminal
gltest tests/integration -v -s
```

Run the integration suite against a freshly started simulator. In glsim 0.29.2 a
second deploy of the same code within one simulator session fails on a class-cache
quirk of its own (it caches the calldata proxy instead of the contract class), so
restart `glsim` between integration runs.

Current status on this machine (2026-12-20): `genvm-lint` → lint + validation passed,
8 methods (5 view, 3 write); `pytest tests/direct` → **105 passed** (63 deterministic,
42 consensus); deploy on a local 5-validator network (GLSim) → `FINALIZED`, execution
`SUCCESS`, 5/5 validators `agree`. The GLSim address is local-only and is not evidence;
the Studionet run is recorded below. Coverage of the two layers:

* `tests/direct/test_deterministic_layer.py` — 63 cases over the rule schema and the
  calendar: month clamping, leap-day accruals, the Saturday and the Sunday roll,
  `ROLL_NONE` keeping a weekend deadline, the two indeterminate reasons, and the
  status boundaries at exactly 60, 61, 0 and -1 days remaining.
* `tests/direct/test_consensus_layer.py` — 42 cases over agreement and refusal:
  forged matter and jurisdiction bindings, a claim type outside the closed list,
  impossible dates, out-of-range tolling, a leader that gave up while the validator
  could read, two readings that disagree on a single date, both sides unusable, and
  the tolling replay guards (sequence number, prior deadline).

If the first `pytest tests/direct` run fails with `HTTP Error 404` while downloading
the GenVM bundle (the release asset was renamed upstream), seed the cache once:

```bash
mkdir -p ~/.cache/gltest-direct
curl -L -o ~/.cache/gltest-direct/genvm-universal-v0.3.0-rc7.tar.xz \
  https://github.com/genlayerlabs/genvm/releases/download/v0.3.0-rc7/genvm-runners-all.tar.xz
```

## Deployed evidence (Studionet)

Deployed from GenLayer Studio on 20 Dec 2026. Contract address:
[`0x302e17d23D3851B18da72bc6450F815D8d790634`](https://explorer-studio.genlayer.com/address/0x302e17d23D3851B18da72bc6450F815D8d790634)
(<https://explorer-studio.genlayer.com/address/0x302e17d23D3851B18da72bc6450F815D8d790634>).
The deploy reached `FINALIZED` with consensus `Accepted`, 5 validators, and the code
on chain is identical to `contracts/limit_clock.py`.

| # | transaction | method | what the contract returned |
|---|---|---|---|
| 0 | [`0x0f40ef9b…d7497e`](https://explorer-studio.genlayer.com/tx/0x0f40ef9bae2bd8b4f7d1a932c00bc98e6060c9f97b11ca103a124a3df8d7497e) | deploy | `FINALIZED` · `Accepted` · 5 validators |
| 1 | [`0x75fe8adc…f5630b`](https://explorer-studio.genlayer.com/tx/0x75fe8adccc44e220ce4651582bf59a000e5ff42ec7263ba07e2effe59ff5630b) | `register_jurisdiction` | frozen profile: 4 claim types, `soon_days` 60 |
| 2 | [`0xfd193912…6550b4`](https://explorer-studio.genlayer.com/tx/0xfd193912d0727d26d7288f5fb0bd20b1488fc569dc2f21526d004304d76550b4) | `open_matter` | `WRITTEN_CONTRACT`, accrual `2024-03-15`, deadline `2028-03-14`, seq 1; equivalence output shows the agreed extraction |
| 3 | [`0x240c71a7…ec5730`](https://explorer-studio.genlayer.com/tx/0x240c71a7245a2c9e8d595881a326ab9e69838170e3d9fbda74dfda04f1ec5730) | `add_tolling` | +30 days, deadline `2028-04-13`, event 1 of 5; equivalence output pins `prior_raw`/`prior_deadline` |
| 4 | view | `status_as_of` | `EXPIRING_SOON`, `days_remaining` 30 as of `2028-03-14` (against the extended deadline `2028-04-13`) |
| 5 | view | `explain_deadline` | `COMPUTED`, deadline `2028-03-14` — the dry run writes nothing and runs no model |

Every write returned `Execution Result: SUCCESS` with consensus `Accepted`.

## Methods

```
write   register_jurisdiction(jurisdiction_id, rules_json)   freeze the rule profile
write   open_matter(matter_id, jurisdiction_id, note)        read a note, store the deadline
write   add_tolling(matter_id, note)                         extend a stored deadline
view    get_jurisdiction(jurisdiction_id)                    the frozen profile
view    get_matter(matter_id)                                the full record
view    status_as_of(matter_id, as_of_date)                  OPEN / EXPIRING_SOON / EXPIRED
view    explain_deadline(jurisdiction_id, claim_type, …)     dry run of the calendar
view    get_counts()                                         jurisdictions and matters
```

State is two `TreeMap[str, str]` maps (jurisdictions, matters) plus a `u256` counter.
Nothing is deleted, and a matter keeps every tolling event it was extended by.

## Limitation

The rule profiles and case notes in this file are illustrative teaching material.
This contract is not legal advice, not a court filing date, and not proof that any
date in a note is true. The roll moves Saturday and Sunday deadlines to Monday; there
is no public-holiday table. It demonstrates a shape: a computed deadline, priced by
the code, with validators agreeing on the calendar arithmetic rather than on the
wording.
