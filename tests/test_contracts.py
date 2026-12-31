"""Month parsing, the futures table and contract resolution against the fake."""

import asyncio
from datetime import date
from typing import Any

import pytest
from ib_async import IB, Contract, ContractDetails

from ngv_tws_mcp import contracts
from tests import fake_ib
from tests.fake_ib import FakeIB


@pytest.mark.parametrize(
    ("text", "spec"),
    [
        ("202603", contracts.MonthSpec(year=2026, month=3)),
        ("2026-03", contracts.MonthSpec(year=2026, month=3)),
        ("Mar26", contracts.MonthSpec(year=2026, month=3)),
        ("mar-2026", contracts.MonthSpec(year=2026, month=3)),
        ("H6", contracts.MonthSpec(year=6, month=3, year_digits=1)),
        ("MESH6", contracts.MonthSpec(year=6, month=3, year_digits=1)),
        ("NGF27", contracts.MonthSpec(year=27, month=1, year_digits=2)),
        ("front", contracts.MonthSpec(front=True)),
        (None, contracts.MonthSpec(front=True)),
    ],
)
def test_parse_month(text: str | None, spec: contracts.MonthSpec) -> None:
    assert contracts.parse_month(text) == spec


@pytest.mark.parametrize("bad", ["2026-13", "Foo26", "march", "A6", ""])
def test_parse_month_rejects_bad_input(bad: str) -> None:
    if bad == "":
        assert contracts.parse_month(bad).front  # empty means front, like None
        return
    with pytest.raises(contracts.ContractError, match="Cannot read month"):
        contracts.parse_month(bad)


@pytest.mark.parametrize("root", sorted(contracts.FUTURES_EXCHANGES))
def test_every_root_has_an_exchange(root: str) -> None:
    assert contracts.futures_exchange(root) in {"CME", "CBOT", "NYMEX", "COMEX"}


def test_aliases_and_detection() -> None:
    assert contracts.normalize_symbol(" /cl ") == "CL"
    assert contracts.normalize_symbol("6E") == "EUR"
    assert contracts.detect_sec_type("MES") == "FUT"
    assert contracts.detect_sec_type("AAPL") == "STK"
    assert contracts.detect_sec_type("SPX", "ind") == "IND"
    with pytest.raises(contracts.ContractError, match="sec_type must be"):
        contracts.detect_sec_type("AAPL", "OPT")


async def test_front_skips_expired_and_sorts(fake: FakeIB) -> None:
    rows = await contracts.search_contracts(fake, "MES")
    assert [r["local_symbol"] for r in rows] == ["MESZ6", "MESH7"]
    assert rows[0]["multiplier"] == 5.0
    assert (await contracts.resolve_underlying(fake, "MES")).contract.localSymbol == "MESZ6"


@pytest.mark.parametrize(("month", "local"), [("H7", "MESH7"), ("Mar27", "MESH7"), ("202612", "MESZ6"), ("MESZ6", "MESZ6")])
async def test_resolve_month_forms(fake: FakeIB, month: str, local: str) -> None:
    assert (await contracts.resolve_underlying(fake, "MES", month=month)).contract.localSymbol == local


async def test_contract_month_not_last_trade_month(fake: FakeIB) -> None:
    # CLF7 is the January 2027 contract but last trades in December 2026.
    assert (await contracts.resolve_underlying(fake, "CL", month="202701")).contract.localSymbol == "CLF7"


async def test_two_digit_year_local_symbol(fake: FakeIB) -> None:
    assert (await contracts.resolve_underlying(fake, "NG", month="NGF27")).contract.localSymbol == "NGF27"


async def test_unlisted_month_lists_available(fake: FakeIB) -> None:
    with pytest.raises(contracts.ContractError, match=r"MES has no contract for 202601\. Listed: MESZ6 \(202612\), MESH7 \(202703\)"):
        await contracts.resolve_underlying(fake, "MES", month="202601")


async def test_prefers_trading_class_named_after_root(fake: FakeIB) -> None:
    assert (await contracts.resolve_underlying(fake, "SI")).contract.localSymbol == "SIZ6"


async def test_alias_resolves(fake: FakeIB) -> None:
    assert (await contracts.resolve_underlying(fake, "6E")).contract.localSymbol == "6EZ6"


async def test_unknown_root_needs_exchange(fake: FakeIB) -> None:
    with pytest.raises(contracts.ContractError, match="not in the futures table"):
        await contracts.search_contracts(fake, "XYZ", sec_type="FUT")
    rows = await contracts.search_contracts(fake, "XYZ", sec_type="FUT", exchange="CME")
    assert rows[0]["local_symbol"] == "XYZZ6"


def test_adding_a_root_is_one_line(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(contracts.FUTURES_EXCHANGES, "XYZ", "CME")
    assert contracts.detect_sec_type("XYZ") == "FUT"
    assert contracts.futures_exchange("XYZ") == "CME"


async def test_stock_and_index(fake: FakeIB) -> None:
    stock = (await contracts.search_contracts(fake, "AAPL"))[0]
    assert stock["sec_type"] == "STK" and stock["multiplier"] is None and stock["primary_exchange"] == "NASDAQ"
    assert (await contracts.resolve_underlying(fake, "SPX", sec_type="IND")).contract.exchange == "CBOE"


async def test_ambiguous_names_candidates(fake: FakeIB) -> None:
    with pytest.raises(contracts.ContractError, match="DUAL is ambiguous: DUAL NYSE USD, DUAL TSE USD"):
        await contracts.resolve_underlying(fake, "DUAL")


async def test_unknown_stock(fake: FakeIB) -> None:
    with pytest.raises(contracts.ContractError, match="no STK contract for XYZQ"):
        await contracts.search_contracts(fake, "XYZQ")


# Option chains. TODAY is 2026-12-09: MESZ6 is the front MES future and CLF7 the front CL future.

IBKR_EXPIRATION = {"id", "date", "regular", "trading_class"}  # get_option_parameters, expirations[]
IBKR_PARAMETERS = {"exchanges", "current_exchange", "expirations", "current_expiration"}  # get_option_parameters
IBKR_DATA = {"currency", "exchange", "contracts"}  # get_option_data
IBKR_CONTRACT = {"strike", "call_contract_id_ex", "call_contract_id", "call_description", "put_contract_id_ex", "put_contract_id", "put_description"}
# Left out on purpose; see docs/tws-findings.md. *_contract_id_ex: skipped by Weston (2026-12-19).
# exchanges: TWS lists 22 venues for AAPL where the connector lists 2, a different value under the same name.
LEFT_OUT = {"call_contract_id_ex", "put_contract_id_ex", "exchanges"}
# Returned since 2026-12-19, by Weston's decision: the numeric ids and IBKR's description text, from TWS contract
# details; and regular (derived by is_regular, not a TWS field), id and current_expiration, composed as IBKR does.
RETURNED = {"call_contract_id", "put_contract_id", "call_description", "put_description"}
RETURNED_EXPIRATION = {"id", "regular"}


async def test_option_chain_has_the_ibkr_connector_fields(fake: FakeIB) -> None:
    # The hosted connector's get_option_parameters and get_option_data, called 2026-12-19. Ours may add, never rename.
    out = await contracts.option_chains(fake, "MES")
    theirs_top = (IBKR_PARAMETERS | IBKR_DATA) - LEFT_OUT - {"contracts"}
    assert theirs_top <= set(out) and "current_expiration" in theirs_top
    assert set(out) - theirs_top == {"symbol", "sec_type", "note"}  # note only when there is something to say
    for row in out["expirations"]:
        theirs_row = (IBKR_EXPIRATION | {"contracts"}) - LEFT_OUT
        assert theirs_row <= set(row) and RETURNED_EXPIRATION <= set(row)
        assert set(row) - theirs_row == {"days_to_expiry", "multiplier", "underlying", "underlying_price", "strikes_verified"}
        for contract in row["contracts"]:
            assert set(contract) == IBKR_CONTRACT - LEFT_OUT
            assert RETURNED <= set(contract)
    named = set(out) | {key for row in out["expirations"] for key in row} | {key for row in out["expirations"] for c in row["contracts"] for key in c}
    assert named.isdisjoint(LEFT_OUT)
    assert any(row["contracts"] for row in out["expirations"])  # the contract fields were checked on at least one row


async def test_option_chain_walks_futures_months_nearest_first(fake: FakeIB) -> None:
    out = await contracts.option_chains(fake, "/mes")
    assert (out["symbol"], out["sec_type"], out["exchange"], out["current_exchange"], out["currency"]) == ("MES", "FOP", "CME", "CME", "USD")
    rows = out["expirations"]
    assert [(r["date"], r["trading_class"], r["underlying"]) for r in rows] == [
        ("20261211", "MS2E", "MESZ6"),
        ("20261214", "MS2A", "MESZ6"),
        ("20261218", "MS3E", "MESH7"),
        ("20261224", "MS4E", "MESH7"),
        ("20270115", "MS3E", "MESH7"),
        ("20270122", "MS4E", "MESH7"),
    ]
    assert [r["days_to_expiry"] for r in rows] == [2, 5, 9, 15, 37, 44]
    assert {r["multiplier"] for r in rows} == {5.0}
    assert [r["strikes_verified"] for r in rows] == [True, True, False, False, False, False]
    assert rows[0]["underlying_price"] == 7206.25 and rows[2]["underlying_price"] is None  # the fake has no MESH7 price
    assert rows[2]["contracts"] == [] and "no price for MESH7 within 4 seconds" in out["note"]
    assert [con_id for *_, con_id in fake.chain_requests] == [400000002, 400000003]


async def test_option_chain_strike_window(fake: FakeIB) -> None:
    rows = (await contracts.option_chains(fake, "MES"))["expirations"]
    strikes = [c["strike"] for c in rows[0]["contracts"]]
    assert len(strikes) == 21 and strikes[0] == "6950" and strikes[10] == "7200" and strikes[-1] == "7450"
    assert [c["strike"] for c in rows[1]["contracts"]][::8] == ["7000", "7200", "7400"]  # clipped at the list's ends
    assert len(fake.option_requests) == 21 + 17 and {c.right for c in fake.option_requests} == {""}  # one request per strike, both rights
    narrow = (await contracts.option_chains(fake, "MES", strikes_around_atm=0))["expirations"]
    assert narrow[0]["contracts"] == [  # MS2E's 7200 is listed with a call only
        {
            "strike": "7200",
            "call_contract_id": fake_ib.option_con_id("MS2E", "20261211", 7200.0, "C"),
            "call_description": "MES (MS2E) Dec11'26 7200 Call Fut.Option(5) @CME",
            "put_contract_id": None,
            "put_description": None,
        }
    ]


async def test_option_chain_expiry_cap_keeps_the_nearest(fake: FakeIB) -> None:
    out = await contracts.option_chains(fake, "MES", max_expiries=2)
    assert [r["date"] for r in out["expirations"]] == ["20261211", "20261214"]
    assert len(fake.chain_requests) == 2  # every month is read before the cut
    assert "note" not in out  # every row is a single-expiry class from the priced front month


async def test_option_chain_class_filter(fake: FakeIB) -> None:
    rows = (await contracts.option_chains(fake, "MES", trading_class="ms4e"))["expirations"]
    assert [(r["date"], r["trading_class"]) for r in rows] == [("20261224", "MS4E"), ("20270122", "MS4E")]


async def test_option_chain_unknown_class_names_the_classes(fake: FakeIB) -> None:
    with pytest.raises(contracts.ContractError, match="MES has no option trading class XYZ on MESZ6, MESH7. Classes listed there: MS2A, MS2E, MS3E, MS4E"):
        await contracts.option_chains(fake, "MES", trading_class="XYZ")


async def test_option_chain_no_price_lists_expirations_without_strikes(fake: FakeIB) -> None:
    fake.hang.add("reqTickersAsync")
    out = await contracts.option_chains(fake, "MES", price_wait=0.01)
    assert len(out["expirations"]) == 6
    assert all(r["underlying_price"] is None and r["contracts"] == [] for r in out["expirations"])
    assert "no price for MESZ6, MESH7 within 0.01 seconds" in out["note"] and "strikes_verified" not in out["note"]


async def test_option_chain_empty_front_month_walks_on(fake: FakeIB) -> None:
    out = await contracts.option_chains(fake, "CL")
    rows = out["expirations"]
    assert [(r["date"], r["trading_class"], r["underlying"]) for r in rows] == [
        ("20270108", "LO2", "CLG7"),
        ("20270114", "LO", "CLG7"),
        ("20270114", "XL2", "CLH7"),
        ("20270217", "LO", "CLH7"),
    ]
    assert rows[0]["multiplier"] == 1000.0 and rows[0]["underlying_price"] == 57.2  # close only, as on a closed market
    assert [c["strike"] for c in (await contracts.option_chains(fake, "CL", strikes_around_atm=2))["expirations"][0]["contracts"]] == [
        "56",
        "56.5",
        "57",
        "57.5",
        "58",
    ]


async def test_option_chain_month_is_that_future_only(fake: FakeIB) -> None:
    rows = (await contracts.option_chains(fake, "CL", month="202702"))["expirations"]
    assert {r["underlying"] for r in rows} == {"CLG7"}
    with pytest.raises(contracts.ContractError, match="TWS lists no unexpired options for CL on CLF7. Try a later month."):
        await contracts.option_chains(fake, "CL", month="202701")


async def test_option_chain_stock_uses_smart_only(fake: FakeIB) -> None:
    out = await contracts.option_chains(fake, "AAPL", max_expiries=10, strikes_around_atm=1)
    assert (out["sec_type"], out["exchange"], out["currency"]) == ("OPT", "SMART", "USD")
    rows = out["expirations"]
    assert [r["date"] for r in rows] == ["20261211", "20261218", "20261224", "20270115"]  # not repeated per exchange
    assert rows[0]["multiplier"] == 100.0 and rows[0]["underlying"] == "AAPL" and all(r["strikes_verified"] for r in rows)
    assert [c["strike"] for c in rows[0]["contracts"]] == ["345", "350"]  # 347.5 is listed but has no contract on Dec 11
    assert [c["strike"] for c in rows[1]["contracts"]] == ["345", "347.5", "350"]
    assert fake.chain_requests == [("AAPL", "", "STK", 345678901)]


async def test_option_chain_con_ids_only_in_id_fields(fake: FakeIB) -> None:
    fake.silent_option_classes.add("MS2A")
    outs = [
        await contracts.option_chains(fake, "MES", budget=0.5),
        await contracts.option_chains(fake, "AAPL"),
        await contracts.option_chains(fake, "CL", month="H7"),
    ]
    assert all("note" in out for out in outs[::2])
    for out in outs:  # the ids are returned on purpose; nothing else, the note included, carries a conId
        out.pop("current_expiration")
        for row in out["expirations"]:
            row.pop("id")
            row["contracts"] = [{k: v for k, v in c.items() if not k.endswith("_contract_id")} for c in row["contracts"]]
    con_ids = (400000002, 400000003, 400000007, 400000011, 345678901, *fake_ib.OPTION_IDS.values())
    assert not any(str(con_id) in repr(outs) for con_id in con_ids)


@pytest.mark.parametrize(
    ("sec_type", "trading_class", "expiry", "listed", "regular"),
    [
        ("FOP", "LO", "20270114", [], True),  # a class with no digit in its name is the monthly, on any date
        ("FOP", "EW", "20261231", [], True),  # ES end of month: regular at IBKR
        ("FOP", "OCD", "20261224", [], True),  # ZC short-dated new crop: regular at IBKR
        ("FOP", "LO2", "20270108", [], False),  # a digit: a weekly
        ("FOP", "MS3E", "20270115", [], False),  # even on the third Friday
        ("OPT", "AAPL", "20270115", [], True),  # the third Friday
        ("OPT", "AAPL", "20270122", [], False),  # a weekly Friday
        ("OPT", "AAPL", "20261211", [], False),
        ("OPT", "AAPL", "20270617", ["20270617"], True),  # the Friday (June 18) is a holiday and not listed
        ("OPT", "AAPL", "20270617", ["20270617", "20270618"], False),  # the Friday is listed: a weekly Thursday
        ("OPT", "AAPL", "20261224", [], False),  # a Thursday outside days 14 to 20
        ("OPT", "AAPL", "20270120", [], False),  # a Wednesday
        ("OPT", "2NVDA", "20270115", [], False),  # the third Friday of a class with a digit
    ],
)
def test_is_regular(sec_type: str, trading_class: str, expiry: str, listed: list[str], regular: bool) -> None:
    assert contracts.is_regular(sec_type, trading_class, expiry, listed) is regular


async def test_option_chain_expiration_ids(fake: FakeIB) -> None:
    mes = (await contracts.option_chains(fake, "MES"))["expirations"]
    assert [(r["id"], r["regular"]) for r in mes[:3]] == [
        ("400000002@CME/FOP/CME/20261211/MS2E/0", False),
        ("400000002@CME/FOP/CME/20261214/MS2A/0", False),
        ("400000003@CME/FOP/CME/20261218/MS3E/0", False),  # the underlying is the future whose chain lists the date
    ]
    aapl = (await contracts.option_chains(fake, "AAPL", strikes_around_atm=0))["expirations"]
    assert [(r["id"], r["regular"]) for r in aapl] == [
        ("345678901@SMART/OPT/SMART/20261211/AAPL/0", False),
        ("345678901@SMART/OPT/SMART/20261218/AAPL/1", True),
        ("345678901@SMART/OPT/SMART/20261224/AAPL/0", False),
        ("345678901@SMART/OPT/SMART/20270115/AAPL/1", True),
    ]


@pytest.mark.parametrize(
    ("symbol", "kwargs", "current"),
    [
        ("AAPL", {}, "345678901@SMART/OPT/SMART/20261218/AAPL/1"),  # the first regular expiration
        ("AAPL", {"max_expiries": 1}, "345678901@SMART/OPT/SMART/20261218/AAPL/1"),  # outside the rows returned
        ("CL", {}, "400000007@NYMEX/FOP/NYMEX/20270114/LO/1"),
        ("CL", {"trading_class": "LO2"}, "400000007@NYMEX/FOP/NYMEX/20270114/LO/1"),  # IBKR has no class filter
        ("MES", {}, "400000002@CME/FOP/CME/20261211/MS2E/0"),  # none regular: the first expiration, as IBKR does
        ("MES", {"trading_class": "MS4E"}, "400000002@CME/FOP/CME/20261211/MS2E/0"),
        ("ZC", {}, f"{fake_ib.ZCZ7}@CBOT/FOP/CBOT/20261224/OCD/1"),  # a shared date: IBKR's class order, OCD before OZC
        ("ZC", {"trading_class": "OZC", "max_expiries": 1}, f"{fake_ib.ZCZ7}@CBOT/FOP/CBOT/20261224/OCD/1"),
    ],
)
async def test_option_chain_current_expiration(fake: FakeIB, symbol: str, kwargs: dict[str, Any], current: str) -> None:
    out = await contracts.option_chains(fake, symbol, **kwargs)
    assert out["current_expiration"] == current and "current_expiration" not in out.get("note", "")


async def test_option_chain_current_expiration_null_when_none_is_regular_past_the_walk(fake: FakeIB, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(contracts, "MAX_FUTURES_WALKED", 1)  # MESH7 is not read: IBKR's first expiration could be on it
    out = await contracts.option_chains(fake, "MES")
    assert out["current_expiration"] is None and "no expiration read is regular" in out["note"] and "more than 1 months are listed" in out["note"]


async def test_option_chain_current_expiration_past_the_walk_rests_on_the_nearest_months(fake: FakeIB, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(contracts, "MAX_FUTURES_WALKED", 1)  # only ZCH7 is read; a regular one there is returned
    out = await contracts.option_chains(fake, "ZC")
    # IBKR's is OCD on ZCZ7, the unread later future: the assumption the docstring and docs record, shown wrong here
    assert out["current_expiration"] == f"{fake_ib.ZCH7}@CBOT/FOP/CBOT/20261224/OZC/1" and "current_expiration" not in out.get("note", "")


async def test_option_chain_current_expiration_null_when_months_are_missing(fake: FakeIB) -> None:
    out = await contracts.option_chains(fake, "CL", month="H7")  # IBKR's spans every month; one was read
    assert out["current_expiration"] is None and "current_expiration is null" in out["note"] and "only the chosen month" in out["note"]
    fake.silent_chains.add(400000003)  # MESH7: the walk stops, and MESZ6 lists no regular expiration
    out = await contracts.option_chains(fake, "MES", budget=0.5)
    assert out["current_expiration"] is None and "the walk stopped." in out["note"]


async def test_option_chain_future_ids_and_descriptions(fake: FakeIB) -> None:
    rows = (await contracts.option_chains(fake, "CL", month="202702", strikes_around_atm=0))["expirations"]
    assert [(r["trading_class"], r["contracts"]) for r in rows] == [
        (
            tc,
            [
                {
                    "strike": "57",
                    "call_contract_id": fake_ib.option_con_id(tc, expiry, 57.0, "C"),
                    "call_description": f"CL ({tc}) {when} 57 Call Fut.Option(1000) @NYMEX",
                    "put_contract_id": fake_ib.option_con_id(tc, expiry, 57.0, "P"),
                    "put_description": f"CL ({tc}) {when} 57 Put Fut.Option(1000) @NYMEX",
                }
            ],
        )
        for tc, expiry, when in (("LO2", "20270108", "Jan08'27"), ("LO", "20270114", "Feb'27"))  # LO settles into Feb: month form
    ]
    assert all(isinstance(c["call_contract_id"], int) for r in rows for c in r["contracts"])  # a JSON number, as IBKR sends


async def test_option_chain_stock_ids_and_descriptions(fake: FakeIB) -> None:
    row = (await contracts.option_chains(fake, "AAPL", strikes_around_atm=0))["expirations"][1]
    assert row["contracts"] == [
        {
            "strike": "347.5",
            "call_contract_id": fake_ib.option_con_id("AAPL", "20261218", 347.5, "C"),
            "call_description": "AAPL DEC 18 '26 347.5 Call",
            "put_contract_id": fake_ib.option_con_id("AAPL", "20261218", 347.5, "P"),
            "put_description": "AAPL DEC 18 '26 347.5 Put",
        }
    ]


async def test_option_chain_late_contracts_give_nulls_and_a_note_inside_the_budget(fake: FakeIB) -> None:
    fake.silent_option_classes.add("AAPL")
    loop = asyncio.get_running_loop()
    start = loop.time()
    out = await contracts.option_chains(fake, "AAPL", max_expiries=2, strikes_around_atm=1, budget=0.5)
    assert loop.time() - start < 0.5
    rows = out["expirations"]
    assert [c["strike"] for c in rows[0]["contracts"]] == ["345", "347.5", "350"]  # listed strikes kept, unchecked
    assert not any(r["strikes_verified"] for r in rows)
    assert {v for r in rows for c in r["contracts"] for k, v in c.items() if k != "strike"} == {None}
    assert "TWS did not send every option contract for AAPL 20261211, AAPL 20261218 within" in out["note"]
    assert "Where strikes_verified is false" in out["note"]
    assert not any(str(con_id) in out["note"] for con_id in fake_ib.OPTION_IDS.values())


async def test_option_chain_one_late_class_keeps_the_others_ids(fake: FakeIB) -> None:
    fake.silent_option_classes.add("MS2E")
    out = await contracts.option_chains(fake, "MES", max_expiries=2, strikes_around_atm=0, budget=0.5)
    ms2e, ms2a = out["expirations"]
    assert ms2e["contracts"] == [{"strike": "7200", "call_contract_id": None, "call_description": None, "put_contract_id": None, "put_description": None}]
    assert ms2e["strikes_verified"]  # the class lists this one expiry, so its strike list is the date's
    assert ms2a["contracts"][0]["call_description"] == "MES (MS2A) Dec14'26 7200 Call Fut.Option(5) @CME"
    assert "for MS2E 20261211 within" in out["note"] and "MS2A" not in out["note"]


async def test_option_chain_unverified_description_is_null_with_a_note(fake: FakeIB, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(fake_ib.CHAINS, 345678901, [fake_ib._chain("SMART", 345678901, "AAPL", "10", ["20261218"], fake_ib._AAPL)])
    out = await contracts.option_chains(fake, "AAPL", strikes_around_atm=0)
    (contract,) = out["expirations"][0]["contracts"]
    assert contract["call_contract_id"] and contract["put_contract_id"] and contract["call_description"] is None and contract["put_description"] is None
    assert "A null description beside a contract id means IBKR's text for that kind of contract has not been verified" in out["note"]
    assert not any(str(con_id) in out["note"] for con_id in fake_ib.OPTION_IDS.values())


def _details(sec_type: str, symbol: str, tc: str, expiry: str, strike: float, right: str, mult: str, exch: str, month: str = "") -> ContractDetails:
    c = Contract(
        secType=sec_type, symbol=symbol, tradingClass=tc, lastTradeDateOrContractMonth=expiry, strike=strike, right=right, multiplier=mult, exchange=exch
    )
    return ContractDetails(contract=c, contractMonth=month or expiry[:6])


@pytest.mark.parametrize(
    ("details", "text"),
    [  # the shapes the connector showed on paper, 2026-12-19, with made-up strikes
        (_details("FOP", "MES", "MS4E", "20261224", 6800.0, "C", "5", "CME"), "MES (MS4E) Dec24'26 6800 Call Fut.Option(5) @CME"),
        (_details("FOP", "ES", "EW3", "20270115", 6812.5, "P", "50", "CME"), "ES (EW3) Jan15'27 6812.5 Put Fut.Option(50) @CME"),
        (_details("FOP", "CL", "LO", "20270114", 55.5, "C", "1000", "NYMEX", "202702"), "CL (LO) Feb'27 55.5 Call Fut.Option(1000) @NYMEX"),
        (_details("FOP", "ZN", "OZN", "20261224", 112.25, "P", "1000", "CBOT", "202701"), "ZN (OZN) Jan'27 112.25 Put Fut.Option(1000) @CBOT"),
        (_details("FOP", "GC", "OG", "20261224", 4000.0, "C", "100", "COMEX", "202701"), "GC (OG) Jan'27 4000 Call Fut.Option @COMEX"),
        (_details("OPT", "AAPL", "AAPL", "20270108", 345.0, "C", "100", "SMART"), "AAPL JAN 08 '27 345 Call"),
        (_details("OPT", "NVDA", "2NVDA", "20270115", 142.5, "P", "100", "SMART"), "NVDA (2NVDA) JAN 15 '27 142.5 Put"),
        (_details("OPT", "XYZ", "XYZ", "20270115", 10.0, "C", "10", "SMART"), None),  # never seen: not guessed
        (_details("FOP", "MES", "MS4E", "20261224", 6800.0, "", "5", "CME"), None),  # no right
    ],
)
def test_option_description_matches_the_connector(details: ContractDetails, text: str | None) -> None:
    assert contracts.option_description(details) == text


def test_option_description_strike_is_in_chain_units() -> None:
    d = _details("FOP", "ZC", "3CA", "20261221", 4.425, "C", "5000", "CBOT")
    d.priceMagnifier = 100  # ZC's option details: strike 4.425 dollars, 442.5 in the chain and in IBKR's text
    assert contracts.option_description(d) == "ZC (3CA) Dec21'26 442.5 Call Fut.Option(5000) @CBOT"


async def test_option_chain_one_silent_month_keeps_the_others_strikes(fake: FakeIB) -> None:
    fake.silent_tickers.add("MESH7")
    out = await contracts.option_chains(fake, "MES", price_wait=0.05)
    rows = out["expirations"]
    assert [len(r["contracts"]) for r in rows] == [21, 17, 0, 0, 0, 0]  # MS2A lists fewer strikes
    assert "no price for MESH7 within 0.05 seconds" in out["note"] and "MESZ6" not in out["note"]


async def test_option_chain_months_sharing_a_date_both_appear(fake: FakeIB) -> None:
    rows = (await contracts.option_chains(fake, "CL", max_expiries=3))["expirations"]
    assert [(r["date"], r["trading_class"], r["underlying"]) for r in rows] == [
        ("20270108", "LO2", "CLG7"),
        ("20270114", "LO", "CLG7"),
        ("20270114", "XL2", "CLH7"),
    ]


async def test_option_chain_cap_keeps_a_later_months_earlier_expiry(fake: FakeIB, monkeypatch: pytest.MonkeyPatch) -> None:
    # Not seen on paper, where months only touched: CLH7 listing a date before CLG7's last. CLG7 alone fills the cap.
    monkeypatch.setitem(fake_ib.CHAINS, 400000011, [fake_ib._chain("NYMEX", 400000011, "XL1", "1000", ["20270111"], fake_ib._CL)])
    rows = (await contracts.option_chains(fake, "CL", max_expiries=2))["expirations"]
    assert [(r["date"], r["underlying"]) for r in rows] == [("20270108", "CLG7"), ("20270111", "CLH7")]


async def test_option_chain_drops_past_dates_and_keeps_today(fake: FakeIB, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(contracts, "today", lambda: date(2026, 12, 14))
    rows = (await contracts.option_chains(fake, "MES", max_expiries=2))["expirations"]
    assert [(r["date"], r["days_to_expiry"]) for r in rows] == [("20261214", 0), ("20261218", 4)]  # MS2E's Dec 11 is gone


async def test_option_chain_class_with_only_past_dates_says_so(fake: FakeIB, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(contracts, "today", lambda: date(2026, 12, 14))
    with pytest.raises(contracts.ContractError, match="MES option trading class MS2E lists only past expirations on MESZ6, MESH7. Try a later month."):
        await contracts.option_chains(fake, "MES", trading_class="MS2E")


async def test_option_chain_reads_at_most_the_walk_cap(fake: FakeIB, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(contracts, "MAX_FUTURES_WALKED", 1)
    rows = (await contracts.option_chains(fake, "MES", max_expiries=50))["expirations"]
    assert {r["underlying"] for r in rows} == {"MESZ6"} and len(rows) == 2
    assert [con_id for *_, con_id in fake.chain_requests] == [400000002]


async def test_option_chain_silent_month_ends_the_walk_inside_the_budget(fake: FakeIB) -> None:
    fake.silent_chains.add(400000003)  # MESH7
    loop = asyncio.get_running_loop()
    start = loop.time()
    out = await contracts.option_chains(fake, "MES", price_wait=0.1, budget=0.5)
    assert loop.time() - start < 0.5
    assert [r["underlying"] for r in out["expirations"]] == ["MESZ6", "MESZ6"]
    assert "TWS did not send the option chain for MESH7 within" in out["note"] and "later expirations may be missing" in out["note"]


async def test_option_chain_silent_month_keeps_the_class_list_error(fake: FakeIB) -> None:
    fake.silent_chains.add(400000003)
    with pytest.raises(contracts.ContractError, match=r"no option trading class XYZ on MESZ6\. Classes listed there: MS2A, MS2E\. TWS did not send .* MESH7"):
        await contracts.option_chains(fake, "MES", trading_class="XYZ", budget=0.3)


async def test_option_chain_price_wait_fits_inside_the_budget(fake: FakeIB) -> None:
    fake.hang.add("reqTickersAsync")
    loop = asyncio.get_running_loop()
    start = loop.time()
    out = await contracts.option_chains(fake, "MES", price_wait=10, budget=0.3)
    assert loop.time() - start < 0.3
    assert all(r["contracts"] == [] for r in out["expirations"]) and "TWS sent no price for MESZ6, MESH7" in out["note"]


@pytest.mark.parametrize(
    ("price", "each_side", "window"),
    [
        (5.0, 1, [4.0, 5.0, 6.0]),
        (100.0, 2, [8.0, 9.0, 10.0]),  # beyond the top: the last strike and two below it
        (-5.0, 2, [1.0, 2.0, 3.0]),  # beyond the bottom
        (2.5, 0, [2.0]),  # exactly between two strikes: the lower one
        (None, 3, []),
    ],
)
def test_strike_window_edges(price: float | None, each_side: int, window: list[float]) -> None:
    assert contracts.strike_window([float(k) for k in range(10, 0, -1)], price, each_side) == window


@pytest.mark.parametrize(
    ("kwargs", "message"), [({"max_expiries": 0}, "max_expiries must be between 1 and 50"), ({"strikes_around_atm": -1}, "strikes_around_atm")]
)
async def test_option_chain_rejects_bad_counts(fake: FakeIB, kwargs: dict[str, int], message: str) -> None:
    with pytest.raises(contracts.ContractError, match=message):
        await contracts.option_chains(fake, "MES", **kwargs)


@pytest.mark.parametrize(("strike", "text"), [(6800.0, "6800"), (55.5, "55.5"), (70.75, "70.75"), (342.5, "342.5"), (0.05, "0.05")])
def test_strike_text_matches_the_connector(strike: float, text: str) -> None:
    assert contracts.strike_text(strike) == text


async def test_option_chain_magnified_strikes_are_ibkrs(fake: FakeIB) -> None:
    out = await contracts.option_chains(fake, "ZC", trading_class="OZC", max_expiries=1, strikes_around_atm=1)
    (row,) = out["expirations"]
    assert row["underlying_price"] == 441.5  # cents, like the chain: the window is centred on 440
    assert [c["strike"] for c in row["contracts"]] == ["4.35", "4.4", "4.45"]  # IBKR's strike: the chain's over the magnifier
    assert [c.strike for c in fake.option_requests] == [435.0, 440.0, 445.0]  # asked in chain units, as TWS needs
    assert row["contracts"][1]["call_description"] == "ZC (OZC) Mar'27 440 Call Fut.Option(5000) @CBOT"  # the chain's units
    assert row["contracts"][1]["put_contract_id"] == fake_ib.option_con_id("OZC", "20261224", 440.0, "P")


async def test_option_chain_magnified_strikes_without_answers(fake: FakeIB) -> None:
    fake.silent_option_classes.add("OZC")  # unanswered rows take the magnifier from the future's details
    out = await contracts.option_chains(fake, "ZC", trading_class="OZC", max_expiries=1, strikes_around_atm=0, budget=0.5)
    assert out["expirations"][0]["contracts"] == [
        {"strike": "4.4", "call_contract_id": None, "call_description": None, "put_contract_id": None, "put_description": None}
    ]


async def test_option_chain_shared_dates_in_ibkrs_class_order(fake: FakeIB) -> None:
    rows = (await contracts.option_chains(fake, "ZC", strikes_around_atm=0))["expirations"]
    assert [(r["date"], r["trading_class"], r["underlying"]) for r in rows] == [
        ("20261224", "OCD", "ZCZ7"),  # the later future first: IBKR orders a shared date by class name
        ("20261224", "OZC", "ZCH7"),
        ("20270108", "CN2", "ZCZ7"),
        ("20270108", "ZC2", "ZCH7"),
        ("20270122", "OZC", "ZCH7"),
    ]
    cut = (await contracts.option_chains(fake, "ZC", max_expiries=1, strikes_around_atm=0))["expirations"]
    assert [(r["date"], r["trading_class"]) for r in cut] == [("20261224", "OCD")]


async def test_option_chain_shared_date_lists_the_regular_class_first(fake: FakeIB, monkeypatch: pytest.MonkeyPatch) -> None:
    aapl = fake_ib._chain("SMART", 345678901, "AAPL", "100", ["20261211", "20261218"], fake_ib._AAPL)
    weekly = fake_ib._chain("SMART", 345678901, "2AAPL", "100", ["20261211", "20261218"], fake_ib._AAPL)
    monkeypatch.setitem(fake_ib.CHAINS, 345678901, [aapl, weekly])
    rows = (await contracts.option_chains(fake, "AAPL", strikes_around_atm=0))["expirations"]
    assert [(r["date"], r["trading_class"]) for r in rows] == [  # as IBKR lists NVDA and 2NVDA
        ("20261211", "2AAPL"),  # neither regular: by class name
        ("20261211", "AAPL"),
        ("20261218", "AAPL"),  # the third Friday: the regular class first
        ("20261218", "2AAPL"),
    ]


async def test_option_chain_refusal_other_than_no_definition_keeps_the_strike(fake: FakeIB) -> None:
    fake.option_refusals[("AAPL", "20261218", 347.5)] = 162  # anything but 200 says nothing about the strike
    fake.option_noise = [(-1, 2104), (999999, 162)]  # errors for no request and for another request are not ours
    out = await contracts.option_chains(fake, "AAPL", max_expiries=2, strikes_around_atm=1)
    dec11, dec18 = out["expirations"]
    assert [c["strike"] for c in dec11["contracts"]] == ["345", "350"] and dec11["strikes_verified"]  # 347.5: error 200, so none
    assert [c["strike"] for c in dec18["contracts"]] == ["345", "347.5", "350"] and not dec18["strikes_verified"]
    assert {v for k, v in dec18["contracts"][1].items() if k != "strike"} == {None}
    assert "TWS refused some option contract requests for AAPL 20261218 (error 162)" in out["note"]
    assert "did not send every option contract" not in out["note"] and "AAPL 20261211" not in out["note"]


async def test_option_chain_unreadable_request_id_counts_as_unanswered(fake: FakeIB, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(contracts, "_next_req_id", lambda _ib: None)  # an empty answer can then not be told from a refusal
    row = (await contracts.option_chains(fake, "AAPL", max_expiries=1, strikes_around_atm=1))["expirations"][0]
    assert [c["strike"] for c in row["contracts"]] == ["345", "347.5", "350"] and not row["strikes_verified"]


def test_ib_async_still_keeps_the_next_request_id() -> None:
    assert contracts._next_req_id(IB()) == IB().client._reqIdSeq  # ib_async 3.1.0; an upgrade that drops it fails here


async def test_option_chain_several_matches_for_one_right(fake: FakeIB) -> None:
    fake.option_extras[("AAPL", "20261218", 347.5)] = [("C", "100")]  # two calls alike: no way to choose
    fake.option_extras[("AAPL", "20261218", 350.0)] = [("P", "150")]  # an adjusted put: the chain's multiplier picks
    out = await contracts.option_chains(fake, "AAPL", max_expiries=2, strikes_around_atm=1)
    k347, k350 = out["expirations"][1]["contracts"][1:]
    assert k347["call_contract_id"] is None and k347["call_description"] is None and k347["put_contract_id"] is not None
    assert k350["put_contract_id"] == fake_ib.option_con_id("AAPL", "20261218", 350.0, "P") and k350["put_description"] == "AAPL DEC 18 '26 350 Put"
    assert "TWS sent several contracts for AAPL 20261218 347.5 call, none of them alone the one asked for" in out["note"]
    assert "350" not in out["note"]


async def test_option_chain_worker_failure_raises(fake: FakeIB, monkeypatch: pytest.MonkeyPatch) -> None:
    real = fake_ib.option_details

    def failing(wanted: Contract) -> list[ContractDetails]:
        if wanted.strike == 347.5:
            raise RuntimeError("boom")
        return real(wanted)

    monkeypatch.setattr(fake_ib, "option_details", failing)
    with pytest.raises(RuntimeError, match="boom"):
        await contracts.option_chains(fake, "AAPL", max_expiries=1, strikes_around_atm=1, budget=0.5)
    assert fake.errorEvent.handlers == []  # the error handler is removed


async def test_option_chain_no_fan_out_below_the_floor(fake: FakeIB, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(contracts, "ID_FLOOR", 10.0)  # less time left than the floor: nothing is sent
    out = await contracts.option_chains(fake, "AAPL", max_expiries=1, strikes_around_atm=1, budget=5.0)
    assert fake.option_requests == []
    assert [c["strike"] for c in out["expirations"][0]["contracts"]] == ["345", "347.5", "350"]
    assert "TWS did not send every option contract for AAPL 20261211 within" in out["note"]


# --- get_option_quotes: building and resolving the contracts ---


def test_option_for_builds_a_futures_option_or_a_stock_option() -> None:
    mes = fake_ib.CONTRACT_DETAILS[("FUT", "MES", "CME")][1].contract
    aapl = fake_ib.CONTRACT_DETAILS[("STK", "AAPL", "SMART")][0].contract
    assert mes is not None and aapl is not None
    fop = contracts.option_for(mes, "20261211", 7200.0, "C", trading_class="MS2E")
    assert (fop.secType, fop.symbol, fop.exchange, fop.strike, fop.right, fop.tradingClass) == ("FOP", "MES", "CME", 7200.0, "C", "MS2E")
    assert fop.multiplier == ""  # never set here: TWS fills it in
    opt = contracts.option_for(aapl, "20261218", 350.0)
    assert (opt.secType, opt.exchange, opt.right, opt.tradingClass, opt.currency) == ("OPT", "SMART", "", "", "USD")


@pytest.mark.parametrize(("text", "expiry"), [("20270115", "20270115"), ("2027-01-15", "20270115"), (" 20270115 ", "20270115")])
def test_parse_expiry(text: str, expiry: str) -> None:
    assert contracts.parse_expiry(text) == expiry


@pytest.mark.parametrize("text", ["202701", "Jan27", "20271340", ""])
def test_parse_expiry_bad_input_points_at_the_chain(text: str) -> None:
    with pytest.raises(contracts.ContractError, match="get_option_chain"):
        contracts.parse_expiry(text)


def test_parse_strikes_takes_the_chains_strings_and_drops_repeats() -> None:
    assert contracts.parse_strikes(["7225", 7200, 7225.0, "4.42"]) == [4.42, 7200.0, 7225.0]
    assert contracts.parse_strikes("7200") == [7200.0]
    for bad in ([], ["abc"], [0], [-5], [float("nan")], None):
        with pytest.raises(contracts.ContractError, match="strike"):
            contracts.parse_strikes(bad)


def test_parse_right() -> None:
    assert contracts.parse_right(None) == contracts.parse_right("both") == ("C", "P")
    assert contracts.parse_right("c") == contracts.parse_right("Call") == ("C",)
    assert contracts.parse_right("P") == ("P",)
    with pytest.raises(contracts.ContractError, match="C, P or both"):
        contracts.parse_right("X")


def _rows(found: list[ContractDetails]) -> list[tuple[float, str]]:
    return [(d.contract.strike, d.contract.right) for d in found if d.contract]


def _unders(out: contracts.OptionSet) -> list[str]:
    """The underlying each option settles into, by local symbol, one per option."""
    return [out.underlyings[d.underConId].localSymbol for d in out.found]


def _classes(out: contracts.OptionSet) -> list[str]:
    return [d.contract.tradingClass for d in out.found if d.contract]


async def test_resolve_options_orders_by_strike_calls_first(fake: FakeIB) -> None:
    out = await contracts.resolve_options(fake, "MES", "20261211", ["7225", 7175])
    assert _rows(out.found) == [(7175.0, "C"), (7175.0, "P"), (7225.0, "C"), (7225.0, "P")]
    assert _unders(out) == ["MESZ6"] * 4 and out.skipped == []
    assert [(c.strike, c.right, c.tradingClass) for c in fake.option_requests] == [(7175.0, "", ""), (7225.0, "", "")]  # one request per strike, both rights


async def test_resolve_options_one_right_asks_for_that_right(fake: FakeIB) -> None:
    out = await contracts.resolve_options(fake, "MES", "2026-12-11", [7175], "P")
    assert _rows(out.found) == [(7175.0, "P")]
    assert [c.right for c in fake.option_requests] == ["P"]


async def test_resolve_options_skips_what_tws_does_not_list(fake: FakeIB) -> None:
    # 7210 is not a strike; MS2E's 7200 has a call and no put (fake_ib.ONE_SIDED).
    out = await contracts.resolve_options(fake, "MES", "20261211", [7175, 7200, 7210])
    assert _rows(out.found) == [(7175.0, "C"), (7175.0, "P"), (7200.0, "C")]
    assert [(row["strike"], row["right"]) for row in out.skipped] == [("7200", "P"), ("7210", "C"), ("7210", "P")]
    assert all("no contract at that strike on that date" in row["reason"] for row in out.skipped)


async def test_resolve_options_nothing_listed_is_a_readable_error(fake: FakeIB) -> None:
    with pytest.raises(contracts.ContractError, match=r"lists no MES options expiring 20261212 at strike 7175, 7200\. Use get_option_chain"):
        await contracts.resolve_options(fake, "MES", "20261212", [7175, 7200])
    with pytest.raises(contracts.ContractError, match="lists no MES ZZ9 options expiring 20261211"):
        await contracts.resolve_options(fake, "MES", "20261211", [7175], trading_class="zz9")


async def test_resolve_options_too_many_contracts_is_refused_unsent(fake: FakeIB) -> None:
    strikes = fake_ib._MES[:21]
    with pytest.raises(contracts.ContractError, match="21 strikes of calls and puts is 42 contracts; one call quotes at most 40"):
        await contracts.resolve_options(fake, "MES", "20261211", strikes)
    assert fake.option_requests == [] and fake.requests == []
    out = await contracts.resolve_options(fake, "MES", "20261211", strikes, "C")  # 21 of one right fit
    assert len(out.found) == 21


async def test_resolve_options_takes_the_chains_strike_for_a_magnified_root(fake: FakeIB) -> None:
    # ZC: the chain tool returns 4.4; TWS must be asked 440 and answers with strike 4.4.
    out = await contracts.resolve_options(fake, "ZC", "20270122", ["4.4"])
    assert [c.strike for c in fake.option_requests] == [440.0]
    assert _rows(out.found) == [(4.4, "C"), (4.4, "P")] and {d.priceMagnifier for d in out.found} == {100}
    assert _unders(out) == ["ZCH7", "ZCH7"]
    assert out.skipped == []


async def test_resolve_options_returns_every_class_that_lists_the_date(fake: FakeIB) -> None:
    # Dec 24 is listed by OCD on ZCZ7 and by OZC on ZCH7; Jan 14 by CL's LO on CLG7 and XL2 on CLH7.
    out = await contracts.resolve_options(fake, "ZC", "20261224", [4.4])
    assert _classes(out) == ["OCD", "OCD", "OZC", "OZC"] and _unders(out) == ["ZCZ7", "ZCZ7", "ZCH7", "ZCH7"]
    out = await contracts.resolve_options(fake, "CL", "20270114", [57.5, 57])
    assert _classes(out) == ["LO"] * 4 + ["XL2"] * 4  # by class, then strike, calls before puts
    assert _rows(out.found) == [(57.0, "C"), (57.0, "P"), (57.5, "C"), (57.5, "P")] * 2
    assert _unders(out) == ["CLG7"] * 4 + ["CLH7"] * 4 and out.skipped == []
    out = await contracts.resolve_options(fake, "CL", "20270114", [57], trading_class="lo")
    assert _classes(out) == ["LO", "LO"] and _unders(out) == ["CLG7", "CLG7"]


async def test_resolve_options_counts_every_class_against_the_cap(fake: FakeIB) -> None:
    strikes = fake_ib._CL[:11]  # 22 contracts in one class, 44 across LO and XL2
    with pytest.raises(
        contracts.ContractError, match=r"That is 44 contracts across the option classes LO, XL2; one call quotes at most 40\. Pass trading_class"
    ):
        await contracts.resolve_options(fake, "CL", "20270114", strikes)
    out = await contracts.resolve_options(fake, "CL", "20270114", strikes, trading_class="XL2")
    assert len(out.found) == 22


async def test_resolve_options_month_keeps_the_options_on_that_future(fake: FakeIB) -> None:
    out = await contracts.resolve_options(fake, "CL", "20270114", [57], month="H7")
    assert _classes(out) == ["XL2", "XL2"] and _unders(out) == ["CLH7", "CLH7"]
    with pytest.raises(contracts.ContractError, match="lists no CL LO options expiring 20270114 that settle into CLH7 at strike 57"):
        await contracts.resolve_options(fake, "CL", "20270114", [57], month="H7", trading_class="LO")


async def test_resolve_options_stock(fake: FakeIB) -> None:
    # AAPL's Dec 11 has whole fives only (fake_ib.REAL_STRIKES).
    out = await contracts.resolve_options(fake, "AAPL", "20261211", [350, 352.5], "C")
    assert _rows(out.found) == [(350.0, "C")] and out.found[0].contract is not None and out.found[0].contract.secType == "OPT"
    assert [c.secType for c in out.underlyings.values()] == ["STK"] and _unders(out) == ["AAPL"]
    assert out.skipped == [{"strike": "352.5", "right": "C", "reason": "TWS lists no contract at that strike on that date."}]


async def test_resolve_options_all_strikes_late_is_a_readable_error(fake: FakeIB) -> None:
    fake.silent_option_classes.add("MS2E")
    with pytest.raises(contracts.ContractError, match=r"TWS did not send the MES MS2E options expiring 20261211 within 0\.3 seconds\. Try again"):
        await contracts.resolve_options(fake, "MES", "20261211", [7175], trading_class="MS2E", seconds=0.3)


async def test_resolve_options_a_refused_strike_is_skipped_with_its_code(fake: FakeIB) -> None:
    fake.option_refusals[("", "20261211", 7200.0)] = 321
    out = await contracts.resolve_options(fake, "MES", "20261211", [7175, 7200])
    assert _rows(out.found) == [(7175.0, "C"), (7175.0, "P")]
    assert [row["right"] for row in out.skipped] == ["C", "P"] and all("error 321" in row["reason"] for row in out.skipped)
    fake.option_refusals[("", "20261211", 7175.0)] = 321
    with pytest.raises(contracts.ContractError, match=r"TWS refused the requests for MES options expiring 20261211 \(error 321\)"):
        await contracts.resolve_options(fake, "MES", "20261211", [7175, 7200])


async def test_resolve_options_several_contracts_in_one_class_are_not_guessed(fake: FakeIB) -> None:
    fake.option_extras[("", "20261218", 350.0)] = [("C", "50")]  # an adjusted call beside the standard one, in class AAPL
    out = await contracts.resolve_options(fake, "AAPL", "20261218", [350])
    assert _rows(out.found) == [(350.0, "P")]
    assert out.skipped == [
        {"strike": "350", "right": "C", "reason": "TWS lists several contracts at that strike and date in class AAPL; none is chosen for you."}
    ]


async def _ids(fake: FakeIB, *asks: tuple[str, str, float, str]) -> list[int]:
    """Contract ids as get_option_chain would hand them out, one per (symbol, expiry, strike, right)."""
    ids = []
    for sym, expiry, strike, right in asks:
        out = await contracts.resolve_options(fake, sym, expiry, [strike], right)
        ids.append(out.found[0].contract.conId)  # type: ignore[union-attr]
    fake.option_requests.clear()
    return ids


async def test_resolve_option_ids_keeps_the_order_and_mixes_underlyings(fake: FakeIB) -> None:
    ids = await _ids(fake, ("AAPL", "20261211", 350, "C"), ("MES", "20261211", 7175, "P"), ("ZC", "20270122", 4.4, "C"))
    out = await contracts.resolve_option_ids(fake, [*ids, ids[0], str(ids[1])])  # repeats are asked once
    assert [d.contract.conId for d in out.found if d.contract] == ids and out.skipped == []
    assert [d.contract.secType for d in out.found if d.contract] == ["OPT", "FOP", "FOP"]
    assert _unders(out) == ["AAPL", "MESZ6", "ZCH7"] and [d.priceMagnifier for d in out.found] == [1, 1, 100]
    assert fake.id_requests[:3] == ids and len(fake.id_requests) == 6 and fake.option_requests == []  # three options, then three underlyings


async def test_resolve_option_ids_refuses_an_id_that_is_not_an_option(fake: FakeIB) -> None:
    future = fake_ib.CONTRACT_DETAILS[("FUT", "MES", "CME")][0].contract
    assert future is not None
    (option,) = await _ids(fake, ("MES", "20261211", 7175, "C"))
    with pytest.raises(contracts.ContractError, match=rf"Contract id {future.conId} is {future.localSymbol} \(FUT\), not an option\. Give option contract ids"):
        await contracts.resolve_option_ids(fake, [option, future.conId])


async def test_resolve_option_ids_skips_an_unknown_or_refused_id(fake: FakeIB) -> None:
    good, refused = await _ids(fake, ("MES", "20261211", 7175, "C"), ("MES", "20261211", 7175, "P"))
    fake.id_refusals[refused] = 321
    out = await contracts.resolve_option_ids(fake, [7, good, refused])
    assert [d.contract.conId for d in out.found if d.contract] == [good]
    assert out.skipped == [
        {"contract_id": 7, "reason": "TWS lists no contract with that id."},
        {"contract_id": refused, "reason": "TWS refused the request for this contract id (error 321)."},
    ]
    with pytest.raises(contracts.ContractError, match="TWS lists no contract for any of those ids"):
        await contracts.resolve_option_ids(fake, [7, 8])
    with pytest.raises(contracts.ContractError, match=r"TWS refused the requests for those contract ids \(error 321\)"):
        await contracts.resolve_option_ids(fake, [refused])


async def test_resolve_option_ids_late_answers(fake: FakeIB) -> None:
    good, late = await _ids(fake, ("MES", "20261211", 7175, "C"), ("MES", "20261211", 7175, "P"))
    fake.silent_ids.add(late)
    out = await contracts.resolve_option_ids(fake, [good, late], seconds=0.3)
    assert out.skipped == [{"contract_id": late, "reason": "TWS did not answer for this contract id in time."}]
    with pytest.raises(contracts.ContractError, match=r"TWS did not send the contracts for those ids within 0\.3 seconds"):
        await contracts.resolve_option_ids(fake, [late], seconds=0.3)


async def test_resolve_option_ids_without_the_underlying_still_resolves(fake: FakeIB) -> None:
    (good,) = await _ids(fake, ("MES", "20261211", 7175, "C"))
    under = fake_ib.OPTIONS_BY_ID[good].underConId
    fake.silent_ids.add(under)
    out = await contracts.resolve_option_ids(fake, [good], seconds=0.6)
    assert len(out.found) == 1 and out.underlyings == {}


def test_parse_contract_ids() -> None:
    assert contracts.parse_contract_ids(["12", 7, 12]) == [12, 7]
    for bad in ([], ["abc"], [0], [-5], None):
        with pytest.raises(contracts.ContractError, match="contract id"):
            contracts.parse_contract_ids(bad)
    with pytest.raises(contracts.ContractError, match="41 contract ids were given; one call quotes at most 40"):
        contracts.parse_contract_ids(range(1, 42))


def test_option_expiry_uses_the_contracts_own_time_and_zone() -> None:
    c = Contract(secType="FOP", lastTradeDateOrContractMonth="20270106")
    when, exact = contracts.option_expiry(ContractDetails(contract=c, lastTradeTime="15:00:00", timeZoneId="US/Central"))
    assert exact and when.isoformat() == "2027-01-06T15:00:00-06:00"
    for at, zone in (("", ""), ("15:00:00", ""), ("15:00:00", "Mars/Olympus"), ("soon", "US/Central")):
        when, exact = contracts.option_expiry(ContractDetails(contract=c, lastTradeTime=at, timeZoneId=zone))
        assert not exact and when.isoformat() == "2027-01-06T16:00:00-05:00"  # 16:00 New York, an assumption
