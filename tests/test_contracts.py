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
