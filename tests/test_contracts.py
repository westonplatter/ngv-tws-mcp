"""Month parsing, the futures table and contract resolution against the fake."""

import pytest

from ngv_tws_mcp import contracts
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
# Left out on purpose; see docs/tws-findings.md. Ids: kept out of output, Weston to confirm.
LEFT_OUT_IDS = {"id", "current_expiration", "call_contract_id_ex", "call_contract_id", "put_contract_id_ex", "put_contract_id"}
# No TWS source (regular, the descriptions) or a different value under the same name (exchanges).
LEFT_OUT_NO_SOURCE = {"regular", "call_description", "put_description", "exchanges"}
LEFT_OUT = LEFT_OUT_IDS | LEFT_OUT_NO_SOURCE


async def test_option_chain_has_the_ibkr_connector_fields(fake: FakeIB) -> None:
    # The hosted connector's get_option_parameters and get_option_data, called 2026-12-19. Ours may add, never rename.
    out = await contracts.option_chains(fake, "MES")
    theirs_top = (IBKR_PARAMETERS | IBKR_DATA) - LEFT_OUT - {"contracts"}
    assert theirs_top <= set(out)
    assert set(out) - theirs_top == {"symbol", "sec_type", "note"}  # note only when there is something to say
    for row in out["expirations"]:
        theirs_row = (IBKR_EXPIRATION | {"contracts"}) - LEFT_OUT
        assert theirs_row <= set(row)
        assert set(row) - theirs_row == {"days_to_expiry", "multiplier", "underlying", "underlying_price", "strikes_verified"}
        for contract in row["contracts"]:
            assert set(contract) == IBKR_CONTRACT - LEFT_OUT
    named = set(out) | {key for row in out["expirations"] for key in row} | {key for row in out["expirations"] for c in row["contracts"] for key in c}
    assert named.isdisjoint(LEFT_OUT)


async def test_option_chain_walks_futures_months_nearest_first(fake: FakeIB) -> None:
    out = await contracts.option_chains(fake, "/mes")
    assert (out["symbol"], out["sec_type"], out["exchange"], out["current_exchange"], out["currency"]) == ("MES", "FOP", "CME", "CME", "USD")
    rows = out["expirations"]
    assert [(r["date"], r["trading_class"], r["underlying"]) for r in rows] == [
        ("20261211", "MS2E", "MESZ6"),
        ("20261214", "MS2A", "MESZ6"),
        ("20261218", "MES", "MESZ6"),
        ("20261224", "MS4E", "MESH7"),
        ("20270115", "MS3E", "MESH7"),
        ("20270122", "MS4E", "MESH7"),
    ]
    assert [r["days_to_expiry"] for r in rows] == [2, 5, 9, 15, 37, 44]
    assert {r["multiplier"] for r in rows} == {5.0}
    assert [r["strikes_verified"] for r in rows] == [True, True, True, False, False, False]
    assert rows[0]["underlying_price"] == 7206.25 and rows[3]["underlying_price"] is None  # the fake has no MESH7 price
    assert rows[3]["contracts"] == [] and "no price for MESH7 within 4 seconds" in out["note"]
    assert [con_id for *_, con_id in fake.chain_requests] == [400000002, 400000003]


async def test_option_chain_strike_window(fake: FakeIB) -> None:
    rows = (await contracts.option_chains(fake, "MES"))["expirations"]
    strikes = [c["strike"] for c in rows[0]["contracts"]]
    assert len(strikes) == 21 and strikes[0] == "6950" and strikes[10] == "7200" and strikes[-1] == "7450"
    assert [c["strike"] for c in rows[1]["contracts"]][::8] == ["7000", "7200", "7400"]  # clipped at the list's ends
    narrow = (await contracts.option_chains(fake, "MES", strikes_around_atm=0))["expirations"]
    assert [r["contracts"] for r in narrow[:1]] == [[{"strike": "7200"}]]


async def test_option_chain_expiry_cap_stops_the_walk(fake: FakeIB) -> None:
    out = await contracts.option_chains(fake, "MES", max_expiries=2)
    assert [r["date"] for r in out["expirations"]] == ["20261211", "20261214"]
    assert len(fake.chain_requests) == 1
    assert "note" not in out  # every row is a single-expiry class


async def test_option_chain_class_filter(fake: FakeIB) -> None:
    rows = (await contracts.option_chains(fake, "MES", trading_class="ms4e"))["expirations"]
    assert [(r["date"], r["trading_class"]) for r in rows] == [("20261224", "MS4E"), ("20270122", "MS4E")]


async def test_option_chain_unknown_class_names_the_classes(fake: FakeIB) -> None:
    with pytest.raises(contracts.ContractError, match="MES has no option trading class XYZ on MESZ6, MESH7. Classes listed there: MES, MS2A, MS2E, MS3E, MS4E"):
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
    assert [(r["date"], r["trading_class"], r["underlying"]) for r in rows] == [("20270108", "LO2", "CLG7"), ("20270114", "LO", "CLG7")]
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
    assert rows[0]["multiplier"] == 100.0 and rows[0]["underlying"] == "AAPL" and not rows[0]["strikes_verified"]
    assert [c["strike"] for c in rows[0]["contracts"]] == ["345", "347.5", "350"]
    assert fake.chain_requests == [("AAPL", "", "STK", 345678901)]


async def test_option_chain_returns_no_con_ids(fake: FakeIB) -> None:
    text = repr(await contracts.option_chains(fake, "MES")) + repr(await contracts.option_chains(fake, "AAPL"))
    assert not any(str(con_id) in text for con_id in (400000002, 400000003, 345678901))


@pytest.mark.parametrize(
    ("kwargs", "message"), [({"max_expiries": 0}, "max_expiries must be between 1 and 50"), ({"strikes_around_atm": -1}, "strikes_around_atm")]
)
async def test_option_chain_rejects_bad_counts(fake: FakeIB, kwargs: dict[str, int], message: str) -> None:
    with pytest.raises(contracts.ContractError, match=message):
        await contracts.option_chains(fake, "MES", **kwargs)


@pytest.mark.parametrize(("strike", "text"), [(6800.0, "6800"), (55.5, "55.5"), (70.75, "70.75"), (342.5, "342.5"), (0.05, "0.05")])
def test_strike_text_matches_the_connector(strike: float, text: str) -> None:
    assert contracts.strike_text(strike) == text
