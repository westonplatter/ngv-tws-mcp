"""Local option pricing and Greeks: the fallback when TWS sends no model Greeks.

Futures options use Black-76 on the futures price. Stock options use Black-Scholes with a
continuous dividend yield. Both are European models: they ignore early exercise, so the
numbers are approximate for American options, most of all deep in the money.

Units follow TWS: vega per 1 volatility point, theta per calendar day. Time is in years
(calendar days over 365). Plain `math`, no TWS calls; inputs are numbers.
"""

import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

Right = Literal["C", "P"]
Model = Literal["black76", "black_scholes"]

# Implied-volatility search bounds, as decimals: 0.01% to 1,000%.
VOL_MIN = 0.0001
VOL_MAX = 10.0
SECONDS_PER_YEAR = 365 * 24 * 3600
_SQRT_2PI = math.sqrt(2.0 * math.pi)


@dataclass(frozen=True)
class OptionInputs:
    """Everything the models need except the volatility. Rates and yields are decimals.

    `underlying` is the futures price for Black-76 and the spot for Black-Scholes. `years` is
    time to expiry in years. `dividend_yield` is used by Black-Scholes only.
    """

    right: Right
    underlying: float
    strike: float
    years: float
    rate: float
    dividend_yield: float = 0.0


@dataclass(frozen=True)
class OptionValue:
    """A model price and its Greeks, per one unit of the underlying."""

    price: float
    delta: float
    gamma: float
    theta: float  # per calendar day
    vega: float  # per 1 volatility point


@dataclass(frozen=True)
class ImpliedResult:
    """Outcome of an implied-volatility solve. `value` and `iv` are None when `reason` is set."""

    iv: float | None
    value: OptionValue | None
    reason: str | None


def _pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / _SQRT_2PI


def _cdf(x: float) -> float:
    return 0.5 * math.erfc(-x / math.sqrt(2.0))


def _check_right(inp: OptionInputs) -> None:
    if inp.right not in ("C", "P"):
        raise ValueError(f"right must be 'C' or 'P', got {inp.right!r}")


def _non_finite(inp: OptionInputs, **extra: float) -> list[str]:
    """Names of the numeric inputs that are NaN or infinite. `ib_async` sends NaN for no quote."""
    values = {
        **extra,
        "underlying": inp.underlying,
        "strike": inp.strike,
        "years": inp.years,
        "rate": inp.rate,
        "dividend_yield": inp.dividend_yield,
    }
    return [name for name, value in values.items() if not math.isfinite(value)]


def _check(inp: OptionInputs, vol: float) -> None:
    _check_right(inp)
    bad = _non_finite(inp, vol=vol)
    if bad:
        raise ValueError(f"inputs must be finite numbers, got non-finite {', '.join(bad)}")
    if inp.underlying <= 0 or inp.strike <= 0:
        raise ValueError("underlying and strike must be positive")
    if inp.years <= 0:
        raise ValueError("years to expiry must be positive")
    if vol <= 0:
        raise ValueError("volatility must be positive")


def years_to_expiry(expiry: datetime, now: datetime) -> float:
    """Calendar years from `now` to the expiry timestamp, over 365 days. Negative once past.

    Pass timezone-aware datetimes for both. Mixing a naive and an aware value raises TypeError,
    and two naive values in different zones give a silently wrong answer.
    """
    return (expiry - now).total_seconds() / SECONDS_PER_YEAR


def black76(inp: OptionInputs, vol: float) -> OptionValue:
    """Black-76 price and Greeks for a European option on a futures price.

    Ignores early exercise, so the result is approximate for American futures options.
    Raises ValueError on a bad `right` or a non-finite, zero or negative input.
    """
    _check(inp, vol)
    fut, strike, years, rate = inp.underlying, inp.strike, inp.years, inp.rate
    sqrt_t = math.sqrt(years)
    d1 = (math.log(fut / strike) + 0.5 * vol * vol * years) / (vol * sqrt_t)
    d2 = d1 - vol * sqrt_t
    disc = math.exp(-rate * years)
    pdf = _pdf(d1)
    if inp.right == "C":
        price = disc * (fut * _cdf(d1) - strike * _cdf(d2))
        delta = disc * _cdf(d1)
    else:
        price = disc * (strike * _cdf(-d2) - fut * _cdf(-d1))
        delta = -disc * _cdf(-d1)
    gamma = disc * pdf / (fut * vol * sqrt_t)
    vega = fut * disc * pdf * sqrt_t
    theta = rate * price - fut * disc * pdf * vol / (2.0 * sqrt_t)
    return OptionValue(price, delta, gamma, theta / 365.0, vega / 100.0)


def black_scholes(inp: OptionInputs, vol: float) -> OptionValue:
    """Black-Scholes price and Greeks with a continuous dividend yield.

    Ignores early exercise, so the result is approximate for American stock options, which is
    what listed stock options are. Raises ValueError on a bad `right` or a non-finite, zero or
    negative input.
    """
    _check(inp, vol)
    spot, strike, years, rate = inp.underlying, inp.strike, inp.years, inp.rate
    div = inp.dividend_yield
    sqrt_t = math.sqrt(years)
    d1 = (math.log(spot / strike) + (rate - div + 0.5 * vol * vol) * years) / (vol * sqrt_t)
    d2 = d1 - vol * sqrt_t
    div_disc = math.exp(-div * years)
    disc = math.exp(-rate * years)
    pdf = _pdf(d1)
    decay = -spot * div_disc * pdf * vol / (2.0 * sqrt_t)
    if inp.right == "C":
        price = spot * div_disc * _cdf(d1) - strike * disc * _cdf(d2)
        delta = div_disc * _cdf(d1)
        theta = decay - rate * strike * disc * _cdf(d2) + div * spot * div_disc * _cdf(d1)
    else:
        price = strike * disc * _cdf(-d2) - spot * div_disc * _cdf(-d1)
        delta = -div_disc * _cdf(-d1)
        theta = decay + rate * strike * disc * _cdf(-d2) - div * spot * div_disc * _cdf(-d1)
    gamma = div_disc * pdf / (spot * vol * sqrt_t)
    vega = spot * div_disc * pdf * sqrt_t
    return OptionValue(price, delta, gamma, theta / 365.0, vega / 100.0)


_PRICERS: dict[str, Callable[[OptionInputs, float], OptionValue]] = {
    "black76": black76,
    "black_scholes": black_scholes,
}


def _price_bounds(model: Model, inp: OptionInputs) -> tuple[float, float]:
    """Discounted intrinsic value and the upper bound of a European option price."""
    disc = math.exp(-inp.rate * inp.years)
    if model == "black76":
        carried = inp.underlying * disc
    else:
        carried = inp.underlying * math.exp(-inp.dividend_yield * inp.years)
    discounted_strike = inp.strike * disc
    if inp.right == "C":
        return max(carried - discounted_strike, 0.0), carried
    return max(discounted_strike - carried, 0.0), discounted_strike


def _non_finite_reason(inp: OptionInputs, mid: float) -> str | None:
    bad = _non_finite(inp, mid=mid)
    return f"inputs must be finite numbers; missing or non-finite: {', '.join(bad)}" if bad else None


def _reject_reason(model: Model, inp: OptionInputs, mid: float) -> str | None:
    """Why no volatility can price this mid, from cheap checks, or None. Inputs are finite."""
    if inp.years <= 0:
        return "option is at or past expiry"
    if min(inp.underlying, inp.strike, mid) <= 0:
        return "underlying, strike and mid must be positive"
    intrinsic, upper = _price_bounds(model, inp)
    if mid <= intrinsic:
        return "mid is at or under discounted intrinsic value"
    if mid >= upper:
        return "mid is at or over the model's upper price bound"
    return None


def implied_greeks(model: Model, inp: OptionInputs, mid: float) -> ImpliedResult:
    """Solve implied volatility from a mid price, then price and Greek the option.

    `model` is "black76" (`inp.underlying` is the futures price) or "black_scholes"
    (`inp.underlying` is the spot; `inp.dividend_yield` applies). Never raises on bad market
    data: it returns null `iv` and `value` with a `reason` in words when any number is NaN or
    infinite (`ib_async` reports a missing quote as NaN), any price is zero or negative, expiry
    has been reached, the mid is at or under discounted intrinsic value or at or over the
    model's upper bound, or no volatility between 0.01% and 1,000% prices it. An unknown
    `model` or a `right` other than "C" or "P" is a programming error and raises ValueError.

    The solve is a bisection on that bracket, so it cannot diverge. Where the price barely
    moves with volatility (vega near zero, such as deep in the money close to expiry or a very
    high volatility over years), the repriced value still matches the mid but the reported IV
    can sit anywhere in a wide flat range. Ignores early exercise; approximate for American
    options.
    """
    if model not in _PRICERS:
        raise ValueError(f"model must be 'black76' or 'black_scholes', got {model!r}")
    _check_right(inp)
    reason = _non_finite_reason(inp, mid) or _reject_reason(model, inp, mid)
    if reason is not None:
        return ImpliedResult(None, None, reason)
    price_fn = _PRICERS[model]
    low, high = VOL_MIN, VOL_MAX
    if mid < price_fn(inp, low).price or mid > price_fn(inp, high).price:
        return ImpliedResult(None, None, "no volatility between 0.01% and 1,000% prices this mid")
    for _ in range(200):
        vol = 0.5 * (low + high)
        if price_fn(inp, vol).price < mid:
            low = vol
        else:
            high = vol
        if high - low < 1e-12:
            break
    iv = 0.5 * (low + high)
    return ImpliedResult(iv, price_fn(inp, iv), None)
