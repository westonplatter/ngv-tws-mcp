# Parity loop

How each tool is compared with the hosted IBKR connector.

**The rule (Weston, 2026-12-19): parity first, then decorate.** Where IBKR's
connector has the tool, ours returns the same fields with the same names and
meanings. Anything of ours is added on top, only where it has value, and never
replaces or renames a field of theirs.

Read this before building any tool in the epic
[#12](https://github.com/westonplatter/ngv-tws-mcp/issues/12). It says how to
study IBKR's tool, how to build ours to match, and when to stop and ask. The
build loop in [status.md](status.md) (preflight, probe, fake, tool, pull
request) still applies; this file wraps around it.

These are directions, not a script. Every tool so far has surprised us at
least once, so follow the intent of each step and adapt when the tool in front
of you does not fit. When you adapt, write down what you did and why.

## The pass at a glance

| Step | What you do                                                                 | Needs          |
| ---- | --------------------------------------------------------------------------- | -------------- |
| 1    | Find IBKR's counterpart and read its schema                                 | IBKR connector |
| 2    | Call it and note its inputs, fields and shape                               | IBKR connector |
| 3    | Probe paper TWS for where each of those fields lives                        | Paper TWS      |
| 4    | Decide each field: match, add on top, or cannot source                      | Nothing        |
| 5    | Build against the fake, with a test that pins IBKR's field set              | Nothing        |
| 6    | Call both tools again and compare, values included if you can               | Both           |
| 7    | Record what matched, what was added and what is unproven                    | Nothing        |
| 8    | Have the pull request reviewed, the feedback resolved, and a verdict posted | Nothing        |

One tool per pass, one pull request per pass.

## 1. Find IBKR's counterpart

The connector appears in a Claude session as "claude.ai Interactive Brokers
(IBKR)". List its tools and load the schema of the one that does the same job
as yours. Read the description and every input.

- **Match on the job, not the name.** The connector's names are not all what
  our specs assumed. Read the candidates before you settle on one; two of
  theirs may cover one of ours, or the reverse.
- **If nothing does the same job,** the tool is ours alone. There is nothing
  to match, so skip to step 3 and follow the `get_` naming style.
- **If the same job has a different name from the brief's,** stop and ask
  Weston. The ten tool names are fixed, and the brief also says to use IBKR's
  name exactly. Only he can settle which gives way.
- **If the connector is not signed in,** ask Weston to run `/mcp` and sign in.
  If that cannot happen in your session, IBKR's Web API documentation is a
  fair stand-in for field names: the balances tool's fields turned out to be
  the ledger endpoint's. Build on that, and mark the tool "not compared" in
  [status.md](status.md) so the comparison is not forgotten.

Likely counterparts, from the connector's tool list on 2026-12-19. Only the
rows marked Compared have been read and compared; treat the rest as leads.

| Ours                    | IBKR's, by name                                    | State                 |
| ----------------------- | -------------------------------------------------- | --------------------- |
| `get_account_balances`  | `get_account_balances`                             | Compared              |
| `get_account_summary`   | `get_account_summary`                              | Built, not compared   |
| `search_contracts`      | `search_contracts`, perhaps `search_futures` too   | Built, not compared   |
| `get_price_snapshot`    | `get_price_snapshot`                               | Built, not compared   |
| `get_connection_status` | None seen                                          | Ours alone            |
| `get_price_history`     | `get_price_history`                                | Built, not compared   |
| `get_option_chain`      | `get_option_parameters` plus `get_option_data`     | Compared              |
| `get_option_quotes`     | `get_price_snapshot` on option contracts           | Built; no output seen |
| `get_account_positions` | `get_account_positions`                            | Not built             |
| `get_portfolio_risk`    | None seen; `get_pa_allocation` is about allocation | Probably ours alone   |

IBKR's `get_option_data` returns contract structure only, with no prices or
Greeks. Option prices come from its `get_price_snapshot`, given the option
contracts `get_option_data` lists.

`get_option_quotes` returns the Greeks flat, under names the positions and
risk tools share. From IBKR's: `implied_vol` is `iv`; `option_greeks.delta`,
`.gamma`, `.theta` and `.vega` keep their names; `option_greeks.option_price`
is `model_price`; `option_midpoint_iv` is not available from TWS. `bid_iv`
and `ask_iv` are TWS's own and have no IBKR counterpart.

## 2. Call IBKR's tool

Call it with the smallest input that shows the shape, using the instruments
you will test locally (MES, CL, AAPL).

- **Only tools that read.** The connector can also create, change and delete
  order instructions, alerts, watchlists and screeners. Never call one of
  those, whatever the reason.
- **Know which account you are looking at.** The connector signs into an
  account of its own choosing, paper or live. If its figures equal what paper
  TWS shows, it is the paper account and values can be compared. Otherwise
  treat every value as real account data: read names and shapes, keep nothing.
- **Note more than field names.** Units, nesting, row order, what a missing
  value looks like, what an error looks like, and what the tool leaves out.
  For balances the order mattered: a `BASE` row comes first.
- **Vary the input when the shape might change.** A future against a stock,
  one result against many, a bad symbol.

- **Keep its price tools away from a running TWS probe.** IBKR serves a
  user's market data to one session at a time. On 2026-12-31 paper TWS sent
  no ticks and no error for 16 minutes; the confirmed cause was a live
  session opened elsewhere, and two connector `get_price_snapshot` calls at
  the same minute are not ruled out. Call the connector's price tools only
  when no probe or other session depends on TWS market data, and check TWS
  afterwards. See [tws-findings.md](tws-findings.md).

Nothing the connector returns goes into a file. Write down names and shapes
only.

## 3. Probe paper TWS

Run `uv run python scripts/probe.py preflight`, then the raw probe for the
pass, and add a probe mode if none shows what you need. You are looking for
the TWS source of every field IBKR returns, and for anything useful TWS has
that IBKR leaves out.

- **Doubt the issue.** Issues were written before their probes and state
  guesses as facts. The balances issue said no new TWS request was needed; the
  probe showed settled cash was on a different request altogether.
- **Ask twice.** Tools are called repeatedly. A repeat account-updates request
  never answered, and that shaped the design.
- **Mind the clock.** A weekend probe could not separate two cash tags because
  futures P&L was zero. If a question needs an open market, say so and come
  back to it.
- **Check the mask.** Raw output replaces account ids, and it once missed a
  prefix. Look at the output before you paste it anywhere.

Findings go into [tws-findings.md](tws-findings.md) before any code.

## 4. Decide each field

| The field is                             | Do this                                                                  |
| ---------------------------------------- | ------------------------------------------------------------------------ |
| IBKR's, and TWS has it                   | Return it under IBKR's name, in IBKR's shape and units                   |
| IBKR's, and TWS has several candidates   | Pick the one whose value equals IBKR's; say how many comparisons back it |
| IBKR's, and TWS cannot give it           | Stop and ask Weston; do not return a guess under their name              |
| Ours, and worth having                   | Add it under a name IBKR does not use                                    |
| Ours, and only there because it was easy | Leave it out                                                             |

The same goes for inputs. Keep IBKR's argument names and meanings; ours may
add optional arguments, as `account` was added to the account tools because
TWS can manage several accounts.

A field of ours must never change what a field of theirs means. When the two
servers would give different numbers under one name, theirs wins the name and
ours becomes a separate field. Settled cash went this way: `settled_cash`
matches the connector, and `settled_cash_by_date` carries the detail.

## 5. Build

Put the shapes TWS sent into `tests/fake_ib.py`, then write the logic and the
thin wrapper. Add one test that pins parity: IBKR's field set is a subset of
ours, and the difference is exactly the additions you chose.
`test_balances_have_the_ibkr_connector_fields` in `tests/test_account.py` is
the model. It makes a later rename or removal fail loudly.

## 6. Compare again

Call both tools with the same input and go field by field.

- **Same account:** compare values. A matching name with a different number is
  the most useful thing this step finds.
- **Different accounts:** compare names, shapes and units only.
- **When a value differs,** look for which TWS figure equals IBKR's before
  changing anything. If one does, use it and record that the match rests on
  that many observations. If several do, say so, and describe the experiment
  that would separate them: usually a trade settling, an open market or a
  second currency. Experiments that need a trade are Weston's to run.
- **When nothing in TWS equals theirs,** read IBKR's documentation for the
  field, then ask Weston. Do not ship a number you cannot explain under
  IBKR's name.

## 7. Record

| Where                               | What                                                                         |
| ----------------------------------- | ---------------------------------------------------------------------------- |
| [tws-findings.md](tws-findings.md)  | A table of IBKR's fields beside ours with the outcome of each                |
| [status.md](status.md)              | The tool's row, and anything unproven under "Open and deferred"              |
| The pull request                    | What matches, what was added, and what rests on how many observations        |
| The table in section 1 of this file | The tool's state                                                             |
| `scripts/capability_map_svg.py`     | Add the tool to `BUILT` and re-run it, so the README image shows it as built |

Say plainly what was not verified. "Matches on one comparison" is a finding;
"matches" alone is a claim.

## 8. Review, resolve, verdict

Every pass ends this way, once the pull request is open and CI is green. The
agent that built the tool coordinates; it does not review its own work.

1. **Review.** Start an Opus subagent that runs
   `/compound-engineering:ce-code-review` on the pull request and posts its
   report there as one comment. The verdict comes first, then the findings,
   each with a severity and `file:line`. Label findings F1, F2 and so on:
   GitHub turns `#1` into a link to issue 1.
2. **Resolve.** When that comment is up, start a different Opus subagent that
   runs `/compound-engineering:ce-resolve-pr-feedback` on it. It judges each
   finding against the source, fixes the valid ones with tests against the
   fake, pushes, and posts on the pull request what it did about each finding.
3. **Verdict.** The coordinator checks the resolver's commits itself (diff,
   `uv run pytest`, `task lint`, CI), then posts a review on the pull request
   whose first line is `Verdict: APPROVE` or `Verdict: REQUEST CHANGES`. A
   verdict is posted every time the review runs, including a second run after
   more changes.

Rules for all three:

- **In sequence, never together.** The resolver needs the posted review.
- **Two different subagents.** The one that fixes is not the one that found.
- **No external model CLI,** for the review or anything else.
- **Check every comment before posting it.** Run the data scan on the text
  and read it: no account id, conId or balance figure, no local path.
- **Paper only.** The resolver may run the preflight and the tool on paper as
  a regression check. Figures it sees stay in its session.
- **Leave the owner's calls alone.** A finding the review marks as Weston's
  decision is listed for him, not changed.
- **What cannot be verified is said, not assumed.** A fix that depends on TWS
  behaviour nobody could observe must be safe either way, and the findings
  file says what is still unknown.

GitHub refuses an approve or request-changes review from the account that
opened the pull request. While agents open and review under one account, the
verdict goes up as a comment-type review with the verdict line first; it shows
in the review timeline but does not set GitHub's approval status.

## When to stop and ask Weston

- The probe contradicts the issue's scope, such as a new TWS request.
- IBKR's name for the same job differs from the brief's.
- TWS cannot supply a field IBKR returns.
- Matching IBKR would mean dropping something the brief asks for.
- Closing a question needs a trade, a second currency or a live account.
- Anything would touch the read-only lock.

Give a recommendation with the question, and carry on with whatever does not
depend on the answer.

## Guardrails on every pass

- **Read-only.** The lock tests in `tests/test_readonly.py` pass, and no
  writing tool of the connector is called.
- **Paper only.** Probes use port 7497 or 4002.
- **No account data in the repository.** Output from either server stays in
  the session. Files hold names, shapes and made-up numbers.
- **Scan before staging.** `uv run python scripts/ibkr_sensitive_data_check.py`,
  then read the diff yourself for figures the scan cannot know are real.

## Worked example: get_account_balances

Done on 2026-12-19 in
[#20](https://github.com/westonplatter/ngv-tws-mcp/pull/20). The order was
wrong, which is why this file exists: the tool was built first and compared
afterwards, and most of its output had to be renamed.

| Step | What happened                                                                                                                                      |
| ---- | -------------------------------------------------------------------------------------------------------------------------------------------------- |
| 3    | The probe found no settled cash on the account summary, so the tool moved to account updates. Weston approved it                                   |
| 5    | Built with our own names: `cash`, a separate `total`, settled cash on the earliest date                                                            |
| 2    | IBKR's tool: no input; `balances` with a `BASE` row first; eight fields per row                                                                    |
| 6    | Same paper account, so values were compared. Names and shape differed and four fields were missing; every shared value matched except settled cash |
| 4    | Renamed, reshaped, four fields added from the same TWS rows, settled cash moved to the latest date                                                 |
| 7    | Additions kept: `accrued_interest`, `settled_cash_by_date`. Unproven: which TWS figure IBKR's settled cash reads                                   |

The field table is in [tws-findings.md](tws-findings.md).

## Not built: automating the comparison

The artifact below proposed keeping the comparison in files so CI could
enforce it. None of this exists, and no pass depends on it.

| Piece                        | Purpose                                                  |
| ---------------------------- | -------------------------------------------------------- |
| `parity/ibkr-reference.json` | IBKR's tool names, descriptions and schemas; no output   |
| `parity/mapping.yaml`        | Each IBKR tool and field: same, added, left out, missing |
| `scripts/parity.py`          | Fails when an IBKR tool or field has no mapping entry    |
| CI parity test               | Stops a later change from breaking parity                |

Until then the per-tool parity test from step 5 and the tables in
[tws-findings.md](tws-findings.md) are the record.

## The artifact this comes from

"ngv-tws-mcp parity loop: design and checklist" is a one-page Claude artifact
dated 2026-12-09, private to Weston:
<https://claude.ai/artifact/Nr1Qz5HNp62H2qY7AWDpmt>.

It holds two things:

- **A diagram of the loop** in six steps: capture the IBKR manifest, update the
  mapping, run the diff, build two or three tools with fake tests, review the
  pull request, and repeat until the delta is empty.
- **A checklist of 18 items** under Foundations, Loop components and
  Guardrails, each marked done, partial or open.

This file is the current version of that design. It differs in five ways,
each learned while building `get_account_balances` on 2026-12-19:

| Artifact                                 | This file                                               | Why                                                                                                |
| ---------------------------------------- | ------------------------------------------------------- | -------------------------------------------------------------------------------------------------- |
| Diff, then build                         | A probe step between them                               | The probe changed the design: settled cash was not on the request the issue had assumed            |
| Build two or three tools per pass        | One tool per pass                                       | Each tool needs its own probe and findings                                                         |
| Tools compared by name and schema        | Fields compared too, and a compare step after the build | A tool can be "ported" while every field differs                                                   |
| Differences are ported, missing or out   | A field kept on purpose is recorded with a reason       | `settled_cash_by_date` and `accrued_interest` are ours and have no place in the artifact's mapping |
| Capture schemas, never call IBKR's tools | Call the reading tools and study the output             | The schema has no output fields; only a call shows names, shape and values                         |

The artifact's checklist is out of date. Since 2026-12-09:

- **Done:** `server.py`, `tests/fake_ib.py`, the read-only tests, the 7497
  default, and five of the ten tools.
- **Decided:** IBKR's `get_orders`, `get_trades`, `get_order_instructions` and
  `get_portfolio_allocation` are not in v1 (see the
  [server spec](specs/ngv-tws-mcp-server-spec.md)).
- **Deferred:** `replaceFA` stays outside the order lock (see
  [tws-findings.md](tws-findings.md)).
- **Still open:** the four pieces under "Not built" above, the written stop
  condition, and whether the loop runs as a local agent loop or a scheduled
  workflow.
