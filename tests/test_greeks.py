"""Pricing, the implied-volatility solve, and position and book risk: pure arithmetic, no TWS."""

import math
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from ngv_tws_mcp import greeks
from ngv_tws_mcp.greeks import OptionInputs, OptionValue, Position, Right

F, K, T, VOL, RATE, DIV = 5000.0, 4950.0, 0.25, 0.18, 0.04, 0.015
S, SK, SVOL = 190.0, 185.0, 0.3
RIGHTS: list[Right] = ["C", "P"]

Pricer = Callable[[Right, float], OptionValue]


def fut(right: Right, vol: float = VOL, strike: float = K, years: float = T) -> OptionValue:
    return greeks.black76(OptionInputs(right, F, strike, years, RATE), vol)


def stock(right: Right, vol: float = SVOL) -> OptionValue:
    return greeks.black_scholes(OptionInputs(right, S, SK, T, RATE, DIV), vol)


# Known values. Inputs are from Hull, "Options, Futures, and Other Derivatives". The four-decimal
# references were computed independently of this module, with 40-digit Decimal arithmetic and a
# Maclaurin series for the normal CDF, because the book prints two decimals. The book's own
# roundings (4.76, 0.81, 51.83, 1.12) agree.


def test_black_scholes_matches_hull_stock_option() -> None:
    # Hull, S=42, K=40, r=10%, vol=20%, T=0.5, no dividend: c=4.76, p=0.81.
    call = greeks.black_scholes(OptionInputs("C", 42.0, 40.0, 0.5, 0.10), 0.2)
    put = greeks.black_scholes(OptionInputs("P", 42.0, 40.0, 0.5, 0.10), 0.2)
    assert call.price == pytest.approx(4.7594, abs=5e-5)
    assert put.price == pytest.approx(0.8086, abs=5e-5)


def test_black_scholes_matches_hull_dividend_yield_option() -> None:
    # Hull index option, S=930, K=900, r=8%, q=3%, vol=20%, T=2/12: c=51.83.
    call = greeks.black_scholes(OptionInputs("C", 930.0, 900.0, 2 / 12, 0.08, 0.03), 0.2)
    put = greeks.black_scholes(OptionInputs("P", 930.0, 900.0, 2 / 12, 0.08, 0.03), 0.2)
    assert call.price == pytest.approx(51.8330, abs=5e-5)
    assert put.price == pytest.approx(14.5510, abs=5e-5)


def test_black76_matches_hull_futures_option() -> None:
    # Hull, European futures option, F=20, K=20, r=9%, vol=25%, T=4/12: 1.1166 for call and put.
    call = greeks.black76(OptionInputs("C", 20.0, 20.0, 4 / 12, 0.09), 0.25)
    put = greeks.black76(OptionInputs("P", 20.0, 20.0, 4 / 12, 0.09), 0.25)
    assert call.price == pytest.approx(1.1166, abs=5e-5)
    assert put.price == pytest.approx(1.1166, abs=5e-5)


# Parity and signs


def test_black76_put_call_parity() -> None:
    assert fut("C").price - fut("P").price == pytest.approx(math.exp(-RATE * T) * (F - K))


def test_black_scholes_put_call_parity_with_dividend_yield() -> None:
    lhs = stock("C").price - stock("P").price
    assert lhs == pytest.approx(S * math.exp(-DIV * T) - SK * math.exp(-RATE * T))


@pytest.mark.parametrize("make", [fut, stock])
def test_call_delta_between_zero_and_one(make: Pricer) -> None:
    assert 0.0 < make("C").delta < 1.0
    assert -1.0 < make("P").delta < 0.0


@pytest.mark.parametrize("make", [fut, stock])
@pytest.mark.parametrize("right", RIGHTS)
def test_vega_and_gamma_positive_and_theta_negative(make: Pricer, right: Right) -> None:
    value = make(right)
    assert value.vega > 0 and value.gamma > 0 and value.theta < 0


def test_deep_itm_european_put_theta_can_be_positive() -> None:
    # Not every long option loses value each day: a deep ITM European put earns carry. Pinned so
    # nobody "fixes" the formula into always-negative theta.
    value = greeks.black76(OptionInputs("P", 100.0, 200.0, 1.0, 0.10), 0.1)
    assert value.theta > 0


# Greeks against finite differences of the price: checks every formula and unit at once.


@pytest.mark.parametrize("right", RIGHTS)
def test_black76_greeks_match_finite_differences(right: Right) -> None:
    def price(f: float = F, t: float = T, vol: float = VOL) -> float:
        return greeks.black76(OptionInputs(right, f, K, t, RATE), vol).price

    g, h, dt = fut(right), 0.01, 1e-6
    assert g.delta == pytest.approx((price(f=F + h) - price(f=F - h)) / (2 * h), rel=1e-6)
    assert g.gamma == pytest.approx((price(f=F + h) - 2 * price() + price(f=F - h)) / h**2, rel=1e-4)
    assert g.vega == pytest.approx((price(vol=VOL + 1e-5) - price(vol=VOL - 1e-5)) / 2e-5 / 100, rel=1e-6)
    # Theta is yearly time decay in the model, scaled to a calendar day.
    assert g.theta == pytest.approx((price(t=T - dt) - price(t=T + dt)) / (2 * dt) / 365, rel=1e-5)


@pytest.mark.parametrize("right", RIGHTS)
def test_black_scholes_greeks_match_finite_differences(right: Right) -> None:
    def price(s: float = S, t: float = T, vol: float = SVOL) -> float:
        return greeks.black_scholes(OptionInputs(right, s, SK, t, RATE, DIV), vol).price

    g, h, dt = stock(right), 0.001, 1e-6
    assert g.delta == pytest.approx((price(s=S + h) - price(s=S - h)) / (2 * h), rel=1e-6)
    assert g.gamma == pytest.approx((price(s=S + h) - 2 * price() + price(s=S - h)) / h**2, rel=1e-4)
    assert g.vega == pytest.approx((price(vol=SVOL + 1e-5) - price(vol=SVOL - 1e-5)) / 2e-5 / 100, rel=1e-6)
    assert g.theta == pytest.approx((price(t=T - dt) - price(t=T + dt)) / (2 * dt) / 365, rel=1e-5)


# Bad inputs raise; the solve never does.


PRICERS = [greeks.black76, greeks.black_scholes]
MODELS: list[greeks.Model] = ["black76", "black_scholes"]
NON_FINITE = [math.nan, math.inf, -math.inf]


@pytest.mark.parametrize("price_fn", PRICERS)
@pytest.mark.parametrize(
    ("inputs", "vol"),
    [
        (OptionInputs("X", F, K, T, RATE), VOL),  # type: ignore[arg-type]
        (OptionInputs("C", 0.0, K, T, RATE), VOL),
        (OptionInputs("C", F, K, 0.0, RATE), VOL),
        (OptionInputs("C", F, K, T, RATE), 0.0),
    ],
)
def test_pricing_rejects_bad_inputs(price_fn: Callable[[OptionInputs, float], OptionValue], inputs: OptionInputs, vol: float) -> None:
    with pytest.raises(ValueError):
        price_fn(inputs, vol)


def _with(field: str, value: float) -> OptionInputs:
    """Valid futures-option inputs with one field replaced."""
    fields = {"right": "C", "underlying": F, "strike": K, "years": T, "rate": RATE, "dividend_yield": DIV}
    fields[field] = value
    return OptionInputs(**fields)  # type: ignore[arg-type]


INPUT_FIELDS = ["underlying", "strike", "years", "rate", "dividend_yield"]


@pytest.mark.parametrize("price_fn", PRICERS)
@pytest.mark.parametrize("field", INPUT_FIELDS)
@pytest.mark.parametrize("bad", NON_FINITE)
def test_pricing_rejects_non_finite_inputs(price_fn: Callable[[OptionInputs, float], OptionValue], field: str, bad: float) -> None:
    with pytest.raises(ValueError, match=field):
        price_fn(_with(field, bad), VOL)


@pytest.mark.parametrize("price_fn", PRICERS)
@pytest.mark.parametrize("bad", NON_FINITE)
def test_pricing_rejects_non_finite_vol(price_fn: Callable[[OptionInputs, float], OptionValue], bad: float) -> None:
    with pytest.raises(ValueError, match="vol"):
        price_fn(OptionInputs("C", F, K, T, RATE), bad)


# Implied volatility


@pytest.mark.parametrize("right", RIGHTS)
@pytest.mark.parametrize("vol", [0.05, 0.18, 0.6, 2.5])
def test_black76_solve_round_trips_the_volatility(right: Right, vol: float) -> None:
    result = greeks.implied_greeks("black76", OptionInputs(right, F, K, T, RATE), fut(right, vol).price)
    assert result.reason is None and result.iv == pytest.approx(vol, abs=1e-8)
    assert result.value is not None and result.value.delta == pytest.approx(fut(right, vol).delta)


@pytest.mark.parametrize("right", RIGHTS)
def test_black_scholes_solve_round_trips_the_volatility(right: Right) -> None:
    result = greeks.implied_greeks("black_scholes", OptionInputs(right, S, SK, T, RATE, DIV), stock(right, 0.42).price)
    assert result.reason is None and result.iv == pytest.approx(0.42, abs=1e-8)


def test_solve_is_null_at_or_under_discounted_intrinsic() -> None:
    intrinsic = math.exp(-RATE * T) * (F - 4000.0)
    for mid in (intrinsic, intrinsic - 1.0):
        result = greeks.implied_greeks("black76", OptionInputs("C", F, 4000.0, T, RATE), mid)
        assert result.iv is None and result.value is None
        assert result.reason is not None and "intrinsic" in result.reason


def test_solve_is_null_at_or_over_the_upper_bound() -> None:
    result = greeks.implied_greeks("black76", OptionInputs("C", F, K, T, RATE), F)
    assert result.value is None and result.reason is not None and "upper" in result.reason


def test_solve_is_null_outside_the_volatility_bounds() -> None:
    # At the money, a mid under what 0.01% volatility is worth: needs a volatility under 0.01%.
    low = greeks.implied_greeks("black76", OptionInputs("C", F, F, T, RATE), 0.001)
    assert low.value is None and low.reason is not None and "0.01%" in low.reason
    # Just under the upper bound: needs a volatility over 1,000%.
    near_cap = math.exp(-RATE * T) * F - 1e-6
    high = greeks.implied_greeks("black76", OptionInputs("C", F, K, T, RATE), near_cap)
    assert high.value is None and high.reason is not None and "1,000%" in high.reason


@pytest.mark.parametrize("years", [0.0, -0.01])
def test_solve_is_null_at_or_past_expiry(years: float) -> None:
    result = greeks.implied_greeks("black76", OptionInputs("C", F, K, years, RATE), 100.0)
    assert result.iv is None and result.value is None
    assert result.reason == "option is at or past expiry"


def test_solve_is_null_for_a_non_positive_mid() -> None:
    result = greeks.implied_greeks("black_scholes", OptionInputs("P", S, SK, T, RATE), 0.0)
    assert result.iv is None and result.value is None
    assert result.reason == "underlying, strike and mid must be positive"


# ib_async reports a missing bid, ask or last as NaN: every such input gives a null and a reason,
# never a made-up volatility or finite-looking Greeks.


@pytest.mark.parametrize("model", MODELS)
@pytest.mark.parametrize("bad", NON_FINITE)
def test_solve_is_null_for_a_non_finite_mid(model: greeks.Model, bad: float) -> None:
    result = greeks.implied_greeks(model, OptionInputs("C", F, K, T, RATE), bad)
    assert result.iv is None and result.value is None
    assert result.reason == "inputs must be finite numbers; missing or non-finite: mid"


@pytest.mark.parametrize("model", MODELS)
@pytest.mark.parametrize("field", INPUT_FIELDS)
@pytest.mark.parametrize("bad", NON_FINITE)
def test_solve_is_null_for_a_non_finite_input(model: greeks.Model, field: str, bad: float) -> None:
    result = greeks.implied_greeks(model, _with(field, bad), 400.0)
    assert result.iv is None and result.value is None
    assert result.reason == f"inputs must be finite numbers; missing or non-finite: {field}"


def test_solve_names_every_non_finite_input() -> None:
    result = greeks.implied_greeks("black76", OptionInputs("C", math.nan, K, T, RATE), math.nan)
    assert result.reason == "inputs must be finite numbers; missing or non-finite: mid, underlying"


@pytest.mark.parametrize("model", ["blackscholes", "Black76", "bs", ""])
def test_solve_raises_on_an_unknown_model(model: str) -> None:
    with pytest.raises(ValueError, match="model"):
        greeks.implied_greeks(model, OptionInputs("C", F, K, T, RATE), 400.0)  # type: ignore[arg-type]


def test_solve_raises_on_a_bad_right_before_any_market_check() -> None:
    # A bad right is a programming error, raised even when the market data is also bad.
    with pytest.raises(ValueError, match="right"):
        greeks.implied_greeks("black76", OptionInputs("X", F, K, T, RATE), math.nan)  # type: ignore[arg-type]


def test_years_to_expiry_is_calendar_days_over_365() -> None:
    now = datetime(2026, 12, 19, 15, 0, tzinfo=timezone.utc)
    assert greeks.years_to_expiry(now + timedelta(days=73), now) == pytest.approx(0.2)
    assert greeks.years_to_expiry(now - timedelta(hours=1), now) < 0


def test_years_to_expiry_across_time_zones() -> None:
    # A 16:00 New York expiry (UTC-5 in December) against a UTC clock: 21:00 UTC, six hours on.
    new_york = timezone(timedelta(hours=-5))
    expiry = datetime(2026, 12, 19, 16, 0, tzinfo=new_york)
    now = datetime(2026, 12, 19, 15, 0, tzinfo=timezone.utc)
    assert greeks.years_to_expiry(expiry, now) == pytest.approx(6 * 3600 / greeks.SECONDS_PER_YEAR)


# Position and book risk. Every figure below is made up; multipliers are passed in as TWS would send them.

MES_PX, CL_PX, AAPL_PX = 6000.0, 70.0, 200.0


def future(label: str, root: str, quantity: float, multiplier: float, price: float | None, currency: str = "USD") -> Position:
    return Position(label, root, "FUT", currency, quantity, multiplier, multiplier, price)


def option(  # noqa: PLR0913 - one argument per input of the position formulas
    label: str,
    root: str,
    quantity: float,
    multiplier: float,
    price: float | None,
    per_contract: tuple[float, float, float, float] | None,
    sec_type: str = "FOP",
    underlying_multiplier: float | None = None,
    reason: str | None = None,
) -> Position:
    delta, gamma, theta, vega = per_contract or (None, None, None, None)
    under = multiplier if underlying_multiplier is None else underlying_multiplier
    return Position(label, root, sec_type, "USD", quantity, multiplier, under, price, delta, gamma, theta, vega, reason)


def mixed_book() -> list[Position]:
    """Long and short futures, options and shares on MES, ES, CL and AAPL, in no particular order."""
    return [
        future("MESH7", "MES", 3, 5.0, MES_PX),
        option("AAPL C210", "AAPL", -2, 100.0, AAPL_PX, (0.6, 0.02, -0.1, 0.3), "OPT", 1.0),
        future("ESH7", "ES", -1, 50.0, MES_PX),
        option("LOG7 C72", "CL", -1, 1000.0, CL_PX, (0.5, 0.05, -0.04, 0.1)),
        option("MES C6100", "MES", -2, 5.0, MES_PX, (0.4, 0.002, -1.5, 6.0)),
        Position("AAPL", "AAPL", "STK", "USD", 100, 1.0, 1.0, AAPL_PX),
        option("ES P5800", "ES", 1, 50.0, MES_PX, (-0.3, 0.001, -2.0, 8.0)),
        future("CLG7", "CL", 2, 1000.0, CL_PX),
    ]


def rows_by_root(result: dict) -> dict[str, dict]:
    return {row["underlying"]: row for row in result["underlyings"]}


def test_position_greeks_follow_the_brief_formulas() -> None:
    # delta q m / m_u, gamma q m / m_u, delta q m S, theta q m, vega q m, with m different from m_u.
    position = option("X C100", "X", 4, 250.0, 80.0, (0.5, 0.01, -0.2, 0.3), underlying_multiplier=50.0)
    result = greeks.position_greeks(position)
    assert result.delta == pytest.approx(0.5 * 4 * 250 / 50)
    assert result.gamma == pytest.approx(0.01 * 4 * 250 / 50)
    assert result.dollar_delta == pytest.approx(0.5 * 4 * 250 * 80)
    assert result.dollar_theta == pytest.approx(-0.2 * 4 * 250)
    assert result.dollar_vega == pytest.approx(0.3 * 4 * 250)
    assert result.reason is None


def test_a_future_is_delta_one_per_contract_and_a_stock_one_per_share() -> None:
    fut_result = greeks.position_greeks(future("CLG7", "CL", 2, 1000.0, CL_PX))
    stock_result = greeks.position_greeks(Position("AAPL", "AAPL", "STK", "USD", 100, 1.0, 1.0, AAPL_PX))
    assert (fut_result.delta, fut_result.dollar_delta) == (2.0, 2 * 1000 * CL_PX)
    assert (stock_result.delta, stock_result.dollar_delta) == (100.0, 100 * AAPL_PX)
    for result in (fut_result, stock_result):
        assert (result.gamma, result.dollar_theta, result.dollar_vega, result.reason) == (0.0, 0.0, 0.0, None)


def test_a_stock_option_delta_is_in_shares() -> None:
    result = greeks.position_greeks(option("AAPL C210", "AAPL", 3, 100.0, AAPL_PX, (0.6, 0.02, -0.1, 0.3), "OPT", 1.0))
    assert result.delta == pytest.approx(180.0)
    assert result.dollar_delta == pytest.approx(180.0 * AAPL_PX)


def test_shorts_are_negative() -> None:
    short_future = greeks.position_greeks(future("ESH7", "ES", -2, 50.0, MES_PX))
    assert short_future.delta == -2.0 and short_future.dollar_delta == -2 * 50 * MES_PX
    per_contract = (0.4, 0.002, -1.5, 6.0)
    long_call = greeks.position_greeks(option("MES C6100", "MES", 2, 5.0, MES_PX, per_contract))
    short_call = greeks.position_greeks(option("MES C6100", "MES", -2, 5.0, MES_PX, per_contract))
    for name in ("delta", "gamma", "dollar_delta", "dollar_theta", "dollar_vega"):
        assert getattr(short_call, name) == -getattr(long_call, name)
    # A short call: short delta, short gamma and vega, and it collects theta.
    assert short_call.delta < 0 and short_call.gamma < 0 and short_call.dollar_vega < 0 and short_call.dollar_theta > 0


def test_greeks_passed_for_a_future_are_ignored() -> None:
    position = Position("MESH7", "MES", "FUT", "USD", 1, 5.0, 5.0, MES_PX, delta=0.5, gamma=9.0, theta=9.0, vega=9.0)
    result = greeks.position_greeks(position)
    assert (result.delta, result.gamma, result.dollar_theta, result.dollar_vega) == (1.0, 0.0, 0.0, 0.0)


def test_an_option_without_greeks_has_no_figures_and_says_why() -> None:
    result = greeks.position_greeks(option("ES P5800", "ES", 1, 50.0, MES_PX, None, reason="option is at or past expiry"))
    assert (result.delta, result.gamma, result.dollar_delta, result.dollar_theta, result.dollar_vega) == (None,) * 5
    assert result.reason == "no Greeks: option is at or past expiry"
    assert greeks.position_greeks(option("ES P5800", "ES", 1, 50.0, MES_PX, None)).reason == "no Greeks"


@pytest.mark.parametrize("price", [None, math.nan, math.inf])
def test_no_underlying_price_leaves_out_dollar_delta_only(price: float | None) -> None:
    result = greeks.position_greeks(option("MES C6100", "MES", -2, 5.0, price, (0.4, 0.002, -1.5, 6.0)))
    assert result.dollar_delta is None
    assert result.delta == pytest.approx(-0.8) and result.dollar_theta == pytest.approx(15.0)
    assert result.reason == "no usable underlying_price"


def test_one_missing_greek_leaves_out_only_its_own_figure() -> None:
    position = Position("MES C6100", "MES", "FOP", "USD", 1, 5.0, 5.0, MES_PX, delta=0.4, gamma=0.002, theta=math.nan, vega=6.0)
    result = greeks.position_greeks(position)
    assert result.dollar_theta is None and result.reason == "no theta"
    assert result.delta == pytest.approx(0.4) and result.dollar_vega == pytest.approx(30.0)


@pytest.mark.parametrize("bad", [0.0, -5.0, math.nan, math.inf])
def test_an_unusable_multiplier_gives_no_figure_and_never_raises(bad: float) -> None:
    result = greeks.position_greeks(future("MESH7", "MES", 1, bad, MES_PX))
    assert (result.delta, result.dollar_delta, result.dollar_theta) == (None, None, None)
    assert result.reason == "no usable multiplier, underlying_multiplier"
    # Only the underlying's multiplier unusable: the dollar figures still stand.
    partial = greeks.position_greeks(option("MES C6100", "MES", 1, 5.0, MES_PX, (0.4, 0.002, -1.5, 6.0), underlying_multiplier=bad))
    assert partial.delta is None and partial.gamma is None
    assert partial.dollar_delta == pytest.approx(0.4 * 5 * MES_PX) and partial.reason == "no usable underlying_multiplier"


def test_book_groups_a_mixed_book_by_underlying_root() -> None:
    result = greeks.book_risk(mixed_book())
    # One row per root, alphabetical; ES and MES stay separate.
    assert [row["underlying"] for row in result["underlyings"]] == ["AAPL", "CL", "ES", "MES"]
    expected = {
        "AAPL": (-20.0, -4.0, -4000.0, 20.0, -60.0),
        "CL": (1.5, -0.05, 105000.0, 40.0, -100.0),
        "ES": (-1.3, 0.001, -390000.0, -100.0, 400.0),
        "MES": (2.2, -0.004, 66000.0, 15.0, -60.0),
    }
    for root, row in rows_by_root(result).items():
        got = tuple(row[name] for name in ("delta", "gamma", "dollar_delta", "dollar_theta", "dollar_vega"))
        assert got == pytest.approx(expected[root]), root
        assert (row["currency"], row["positions"], row["incomplete"], row["missing"], row["in_total"]) == ("USD", 2, False, [], True)


def test_book_rows_carry_the_underlying_multiplier_from_the_positions() -> None:
    rows = rows_by_root(greeks.book_risk(mixed_book()))
    # The underlying's multiplier, not the option's: AAPL options are 100 a contract on a 1-multiplier stock.
    assert {root: row["multiplier"] for root, row in rows.items()} == {"AAPL": 1.0, "CL": 1000.0, "ES": 50.0, "MES": 5.0}
    # With it a reader converts between related roots: -1.3 ES is -13 MES.
    assert rows["ES"]["delta"] * rows["ES"]["multiplier"] / rows["MES"]["multiplier"] == pytest.approx(-13.0)
    # Positions that give none leave it null: never a guess.
    assert greeks.book_risk([future("MESH7", "MES", 1, math.nan, MES_PX)])["underlyings"][0]["multiplier"] is None


def test_book_total_row_is_dollar_delta_theta_and_vega() -> None:
    result = greeks.book_risk(mixed_book())
    total = result["total"]
    assert total == {
        "currency": "USD",
        "positions": 8,
        "dollar_delta": pytest.approx(-223000.0),
        "dollar_theta": pytest.approx(-25.0),
        "dollar_vega": pytest.approx(180.0),
        "incomplete": False,
        "missing": [],
        "excluded": [],
    }
    # Gamma and the per-underlying delta do not add across underlyings, so the total has neither.
    assert "gamma" not in total and "delta" not in total
    for name in ("dollar_delta", "dollar_theta", "dollar_vega"):
        assert total[name] == pytest.approx(sum(row[name] for row in result["underlyings"]))


def test_book_result_does_not_depend_on_position_order() -> None:
    book = mixed_book()
    assert greeks.book_risk(reversed(book)) == greeks.book_risk(book)


def test_book_nets_related_roots_by_dollar_delta_not_contract_equivalents() -> None:
    # Short one ES, long seven MES: the same index at 50 and at 5 dollars a point.
    book = [future("ESH7", "ES", -1, 50.0, MES_PX), future("MESH7", "MES", 7, 5.0, MES_PX)]
    result = greeks.book_risk(book)
    rows = rows_by_root(result)
    assert (rows["ES"]["dollar_delta"], rows["MES"]["dollar_delta"]) == (-300000.0, 210000.0)
    # Dollar delta is what nets the two: short 90,000 dollars of index, three MES short of flat.
    assert rows["ES"]["dollar_delta"] + rows["MES"]["dollar_delta"] == result["total"]["dollar_delta"] == -90000.0
    # The rows stay apart in contracts, and nothing restates one root in another's contracts.
    assert (rows["ES"]["delta"], rows["MES"]["delta"]) == (-1.0, 7.0)
    assert not [key for row in result["underlyings"] for key in row if key.endswith("_equivalent")]
    assert not [key for row in greeks.book_risk(mixed_book())["underlyings"] for key in row if key.endswith("_equivalent")]


def test_book_names_a_position_without_greeks_and_leaves_it_out() -> None:
    book = [*mixed_book(), option("ES C6200", "ES", -4, 50.0, MES_PX, None, reason="mid is at or under discounted intrinsic value")]
    result = greeks.book_risk(book)
    complete = greeks.book_risk(mixed_book())
    row, was = rows_by_root(result)["ES"], rows_by_root(complete)["ES"]
    reason = "no Greeks: mid is at or under discounted intrinsic value"
    figures = ["delta", "gamma", "dollar_delta", "dollar_theta", "dollar_vega"]
    assert row["incomplete"] is True and row["positions"] == 3
    assert row["missing"] == [{"position": "ES C6200", "reason": reason, "left_out_of": figures}]
    # The sums are those of the positions that have Greeks: the option is not in them as a zero.
    assert [row[name] for name in figures] == [was[name] for name in figures]
    total = result["total"]
    assert total["incomplete"] is True and total["positions"] == 9
    assert total["missing"] == [{"underlying": "ES", "position": "ES C6200", "reason": reason, "left_out_of": figures[2:]}]
    assert total["dollar_delta"] == complete["total"]["dollar_delta"]
    # The other rows are untouched.
    assert all(not other["incomplete"] for root, other in rows_by_root(result).items() if root != "ES")


def test_book_row_with_no_usable_position_is_null_not_zero() -> None:
    book = [option("LOG7 C72", "CL", -1, 1000.0, CL_PX, None), future("MESH7", "MES", 1, 5.0, MES_PX)]
    result = greeks.book_risk(book)
    row = rows_by_root(result)["CL"]
    assert (row["delta"], row["gamma"], row["dollar_delta"], row["dollar_theta"], row["dollar_vega"]) == (None,) * 5
    assert row["incomplete"] is True and row["missing"][0]["position"] == "LOG7 C72"
    assert result["total"]["dollar_delta"] == 5 * MES_PX and result["total"]["incomplete"] is True
    # Nothing in the book usable at all: the total is unknown too.
    alone = greeks.book_risk(book[:1])["total"]
    assert (alone["dollar_delta"], alone["dollar_theta"], alone["dollar_vega"], alone["incomplete"]) == (None, None, None, True)


def test_book_position_without_a_price_is_left_out_of_dollar_delta_only() -> None:
    book = [future("MESH7", "MES", 3, 5.0, MES_PX), option("MES C6100", "MES", -2, 5.0, None, (0.4, 0.002, -1.5, 6.0))]
    result = greeks.book_risk(book)
    row, entry = result["underlyings"][0], {"position": "MES C6100", "reason": "no usable underlying_price", "left_out_of": ["dollar_delta"]}
    assert row["delta"] == pytest.approx(2.2) and row["dollar_theta"] == pytest.approx(15.0)
    assert row["dollar_delta"] == pytest.approx(3 * 5 * MES_PX)
    assert row["incomplete"] is True and row["missing"] == [entry]
    assert result["total"]["incomplete"] is True and result["total"]["missing"] == [{"underlying": "MES", **entry}]


def test_book_row_incomplete_in_contracts_only_does_not_mark_the_total() -> None:
    # Delta in contracts needs the underlying's multiplier; the dollar figures do not.
    book = [option("MES C6100", "MES", 1, 5.0, MES_PX, (0.4, 0.002, -1.5, 6.0), underlying_multiplier=math.nan)]
    result = greeks.book_risk(book)
    assert result["underlyings"][0]["incomplete"] is True and result["underlyings"][0]["delta"] is None
    assert result["total"]["incomplete"] is False and result["total"]["dollar_delta"] == pytest.approx(0.4 * 5 * MES_PX)


def test_book_non_usd_row_is_reported_and_left_out_of_the_total() -> None:
    euro_option = replace(option("OESX C5100", "ESTX50", 1, 10.0, 5000.0, (0.5, 0.001, -1.0, 4.0)), currency="EUR")
    euro = [future("FESXH7", "ESTX50", 2, 10.0, 5000.0, "EUR"), euro_option]
    result = greeks.book_risk([*mixed_book(), *euro])
    row = rows_by_root(result)["ESTX50"]
    # The row is whole, in its own currency.
    assert (row["currency"], row["in_total"], row["incomplete"]) == ("EUR", False, False)
    assert row["delta"] == pytest.approx(2.5) and row["dollar_delta"] == pytest.approx(2.5 * 10 * 5000.0)
    assert row["dollar_theta"] == pytest.approx(-10.0)
    # The total is the USD book's, says what it left out, and is not incomplete for it.
    total, usd_only = result["total"], greeks.book_risk(mixed_book())["total"]
    assert total["excluded"] == [{"underlying": "ESTX50", "currency": "EUR", "multiplier": 10.0, "reason": "not in USD; no currency conversion"}]
    assert {**total, "excluded": []} == usd_only


def test_book_same_root_in_two_currencies_stays_two_rows() -> None:
    book = [Position("XYZ", "XYZ", "STK", "USD", 10, 1.0, 1.0, 50.0), Position("XYZ", "XYZ", "STK", "CAD", 5, 1.0, 1.0, 68.0)]
    result = greeks.book_risk(book)
    assert [(row["underlying"], row["currency"], row["delta"]) for row in result["underlyings"]] == [("XYZ", "CAD", 5.0), ("XYZ", "USD", 10.0)]
    assert result["total"]["dollar_delta"] == 500.0


def test_book_empty() -> None:
    assert greeks.book_risk([]) == {
        "underlyings": [],
        "total": {
            "currency": "USD",
            "positions": 0,
            "dollar_delta": 0.0,
            "dollar_theta": 0.0,
            "dollar_vega": 0.0,
            "incomplete": False,
            "missing": [],
            "excluded": [],
        },
    }


def test_book_figures_carry_no_float_noise() -> None:
    book = [option(f"MES C{strike}", "MES", 1, 5.0, MES_PX, (0.1, 0.001, -0.1, 0.1)) for strike in (6000, 6100, 6200)]
    row = greeks.book_risk(book)["underlyings"][0]
    assert row["delta"] == 0.3 and row["gamma"] == 0.003 and row["dollar_theta"] == -1.5


FIGURES = ("delta", "gamma", "dollar_delta", "dollar_theta", "dollar_vega")


def is_negative_zero(value: object) -> bool:
    return isinstance(value, float) and value == 0.0 and math.copysign(1.0, value) < 0


def test_book_stock_and_future_sharing_a_name_are_separate_rows() -> None:
    # ES is a listed stock as well as a futures root: 100 shares and 1 contract are not 101 of anything.
    book = [Position("ES", "ES", "STK", "USD", 100, 1.0, 1.0, 60.0), future("ESH7", "ES", 1, 50.0, MES_PX)]
    result = greeks.book_risk(book)
    rows = result["underlyings"]
    assert [(row["underlying"], row["multiplier"], row["positions"], row["delta"]) for row in rows] == [("ES", 1.0, 1, 100.0), ("ES", 50.0, 1, 1.0)]
    assert [row["dollar_delta"] for row in rows] == [6000.0, 300000.0]
    assert all(not row["incomplete"] and row["in_total"] for row in rows)
    assert result["total"]["dollar_delta"] == 306000.0 and result["total"]["positions"] == 2
    assert greeks.book_risk(reversed(book)) == result


def test_book_two_multipliers_on_one_root_are_separate_rows() -> None:
    book = [
        future("XB", "X", 1, 50.0, MES_PX),
        future("XA", "X", 1, 5.0, MES_PX),
        option("XA C6100", "X", 2, 5.0, MES_PX, (0.5, 0.002, -1.5, 6.0)),
    ]
    rows = greeks.book_risk(book)["underlyings"]
    # The option joins the future whose multiplier its underlying has; the other future stays apart.
    assert [(row["underlying"], row["multiplier"], row["positions"], row["delta"]) for row in rows] == [("X", 5.0, 2, 2.0), ("X", 50.0, 1, 1.0)]


def test_book_positions_without_an_underlying_multiplier_are_their_own_row() -> None:
    book = [
        future("MESH7", "MES", 3, 5.0, MES_PX),
        option("MES C6100", "MES", 1, 5.0, MES_PX, (0.4, 0.002, -1.5, 6.0), underlying_multiplier=math.nan),
    ]
    result = greeks.book_risk(book)
    known, unknown = result["underlyings"]
    assert (known["multiplier"], known["delta"], known["incomplete"]) == (5.0, 3.0, False)
    # Not merged into the known row: no contract figure, named, and its dollars still count.
    assert (unknown["multiplier"], unknown["delta"], unknown["gamma"], unknown["incomplete"]) == (None, None, None, True)
    assert unknown["missing"] == [{"position": "MES C6100", "reason": "no usable underlying_multiplier", "left_out_of": ["delta", "gamma"]}]
    assert unknown["dollar_delta"] == pytest.approx(0.4 * 5 * MES_PX)
    assert result["total"]["dollar_delta"] == pytest.approx(3 * 5 * MES_PX + 0.4 * 5 * MES_PX)


def test_a_negative_underlying_price_is_used_as_given() -> None:
    # A future can trade below zero. The caller passes None, not a sentinel, when it has no price.
    result = greeks.position_greeks(future("CLK0", "CL", 2, 1000.0, -37.0))
    assert (result.delta, result.dollar_delta, result.reason) == (2.0, -74000.0, None)
    row = greeks.book_risk([future("CLK0", "CL", 2, 1000.0, -37.0)])["underlyings"][0]
    assert (row["dollar_delta"], row["incomplete"]) == (-74000.0, False)
    at_zero = greeks.position_greeks(future("CLK0", "CL", 2, 1000.0, 0.0))
    assert (at_zero.dollar_delta, at_zero.reason) == (0.0, None)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf, "", "n/a", "nan", "inf"])
def test_a_non_finite_or_unreadable_underlying_price_is_null_with_a_reason(bad: float | str) -> None:
    result = greeks.position_greeks(future("CLG7", "CL", 2, 1000.0, bad))  # type: ignore[arg-type]
    assert result.dollar_delta is None and result.reason == "no usable underlying_price"
    assert result.delta == 2.0


@pytest.mark.parametrize("quantity", [-2, -2.0, 0, -0.0])
def test_position_figures_are_never_negative_zero(quantity: float) -> None:
    positions = [
        future("ESH7", "ES", quantity, 50.0, MES_PX),
        Position("AAPL", "AAPL", "STK", "USD", quantity, 1.0, 1.0, AAPL_PX),
        option("ES P5800", "ES", quantity, 50.0, MES_PX, (0.0, 0.0, 0.0, 0.0)),
        future("CLK0", "CL", quantity, 1000.0, -0.0),
    ]
    for position in positions:
        result = greeks.position_greeks(position)
        assert not [name for name in FIGURES if is_negative_zero(getattr(result, name))], position.label


def test_book_figures_are_never_negative_zero() -> None:
    # A sum that rounds to zero from below, and a short future's zero Greeks.
    tiny = option("MES C6100", "MES", -1, 5.0, MES_PX, (1e-12, 1e-12, 1e-12, 1e-12))
    result = greeks.book_risk([tiny, future("ESH7", "ES", -2, 50.0, MES_PX)])
    for row in result["underlyings"]:
        assert not [name for name in FIGURES if is_negative_zero(row[name])], row["underlying"]
    assert not [name for name in FIGURES[2:] if is_negative_zero(result["total"][name])]
    assert result["underlyings"][1]["dollar_theta"] == 0.0


def test_numeric_strings_from_tws_are_read_as_numbers() -> None:
    # TWS sends a contract multiplier as a string.
    as_strings = Position("MES C6100", "MES", "FOP", "USD", "-2", "5", " 5.0 ", "6000", "0.4", "0.002", "-1.5", "6.0")
    as_numbers = option("MES C6100", "MES", -2, 5.0, MES_PX, (0.4, 0.002, -1.5, 6.0))
    assert greeks.position_greeks(as_strings) == greeks.position_greeks(as_numbers)
    assert greeks.book_risk([as_strings]) == greeks.book_risk([as_numbers])


@pytest.mark.parametrize("bad", ["", "  ", "abc", None, True, [5.0], 10**400])
def test_an_unreadable_multiplier_is_unknown_with_a_reason_and_never_raises(bad: object) -> None:
    # The empty string is what TWS gives for a stock's multiplier.
    position = Position("AAPL", "AAPL", "STK", "USD", 100, bad, bad, AAPL_PX)  # type: ignore[arg-type]
    result = greeks.position_greeks(position)
    assert (result.delta, result.gamma, result.dollar_delta, result.dollar_theta, result.dollar_vega) == (None,) * 5
    assert result.reason == "no usable multiplier, underlying_multiplier"
    row = greeks.book_risk([position])["underlyings"][0]
    assert (row["multiplier"], row["dollar_delta"], row["incomplete"]) == (None, None, True)


@pytest.mark.parametrize("bad", ["", "abc", None, True, [1.0]])
def test_an_unreadable_quantity_is_unknown_with_a_reason(bad: object) -> None:
    result = greeks.position_greeks(Position("MESH7", "MES", "FUT", "USD", bad, 5.0, 5.0, MES_PX))  # type: ignore[arg-type]
    assert (result.delta, result.dollar_delta, result.reason) == (None, None, "no usable quantity")


def test_book_sorts_and_groups_a_missing_or_non_string_underlying() -> None:
    book = [
        future("MESH7", "MES", 1, 5.0, MES_PX),
        replace(future("?1", "X", 2, 5.0, MES_PX), underlying=None),
        replace(future("?2", "X", 4, 50.0, MES_PX), underlying=123),  # type: ignore[arg-type]
        future("CLG7", "CL", 1, 1000.0, CL_PX),
    ]
    result = greeks.book_risk(book)
    # Named roots first, the unnamed last; even unnamed, two multipliers are two rows.
    assert [(row["underlying"], row["multiplier"], row["delta"]) for row in result["underlyings"]] == [
        ("CL", 1000.0, 1.0),
        ("MES", 5.0, 1.0),
        (None, 5.0, 2.0),
        (None, 50.0, 4.0),
    ]
    assert result["total"]["positions"] == 4
    assert greeks.book_risk(reversed(book)) == result


def test_figures_too_large_for_a_float_are_null_with_a_reason() -> None:
    huge = future("HUGE1", "X", 1e150, 1e150, 1e150)
    result = greeks.position_greeks(huge)
    assert result.dollar_delta is None and result.reason == "dollar_delta too large to compute"
    assert (result.delta, result.dollar_theta) == (1e150, 0.0)
    # Each position fits in a float, their sum does not.
    big = [future("BIG1", "X", 1e150, 1e150, 1e8), future("BIG2", "X", 1e150, 1e150, 1e8)]
    assert greeks.position_greeks(big[0]).dollar_delta == pytest.approx(1e308)
    book = greeks.book_risk(big)
    row, total = book["underlyings"][0], book["total"]
    entry = {"position": None, "reason": "sum too large to compute", "left_out_of": ["dollar_delta"]}
    assert (row["dollar_delta"], row["delta"], row["incomplete"], row["missing"]) == (None, 2e150, True, [entry])
    assert (total["dollar_delta"], total["dollar_theta"], total["incomplete"]) == (None, 0.0, True)
    assert total["missing"] == [{"underlying": None, **entry}]
    # A multiplier so small its reciprocal overflows.
    tiny = greeks.position_greeks(option("X C1", "X", 1, 5.0, 100.0, (0.5, 0.01, -0.2, 0.3), underlying_multiplier=5e-324))
    assert (tiny.delta, tiny.gamma, tiny.reason) == (None, None, "delta, gamma too large to compute")
    assert tiny.dollar_delta == pytest.approx(250.0)


def test_sec_type_and_currency_are_read_in_any_case() -> None:
    lower = Position("MESH7", "MES", "fut", "usd", 3, 5.0, 5.0, MES_PX)
    upper = future("MESH7", "MES", 3, 5.0, MES_PX)
    # "fut" is a future, not an option without Greeks.
    assert greeks.position_greeks(lower) == greeks.position_greeks(upper)
    assert greeks.position_greeks(lower).reason is None
    result = greeks.book_risk([lower])
    assert result == greeks.book_risk([upper])
    assert (result["underlyings"][0]["currency"], result["underlyings"][0]["in_total"], result["total"]["excluded"]) == ("USD", True, [])
    # Mixed case is one row, and another currency comes out in upper case too.
    assert len(greeks.book_risk([lower, replace(upper, label="MESM7", currency=" Usd ")])["underlyings"]) == 1
    euro = greeks.book_risk([Position("FESXH7", "ESTX50", "Fut", "eur", 2, 10.0, 10.0, 5000.0)])
    assert (euro["underlyings"][0]["currency"], euro["underlyings"][0]["delta"], euro["total"]["excluded"][0]["currency"]) == ("EUR", 2.0, "EUR")


def test_book_with_only_non_usd_rows_has_a_null_total_not_zero() -> None:
    result = greeks.book_risk([future("FESXH7", "ESTX50", 2, 10.0, 5000.0, "EUR")])
    assert result["underlyings"][0]["dollar_delta"] == 100000.0
    assert result["total"] == {
        "currency": "USD",
        "positions": 0,
        "dollar_delta": None,
        "dollar_theta": None,
        "dollar_vega": None,
        "incomplete": False,
        "missing": [],
        "excluded": [{"underlying": "ESTX50", "currency": "EUR", "multiplier": 10.0, "reason": "not in USD; no currency conversion"}],
    }
    # A position with no readable currency is reported and excluded the same way.
    unknown = greeks.book_risk([replace(future("MESH7", "MES", 1, 5.0, MES_PX), currency=None)])  # type: ignore[arg-type]
    assert unknown["underlyings"][0]["currency"] is None and unknown["total"]["dollar_delta"] is None
    assert unknown["total"]["excluded"] == [{"underlying": "MES", "currency": None, "multiplier": 5.0, "reason": "no currency"}]
