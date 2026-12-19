"""Pricing and implied-volatility solve: pure arithmetic, no TWS."""

import math
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

import pytest

from ngv_tws_mcp import greeks
from ngv_tws_mcp.greeks import OptionInputs, OptionValue, Right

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
