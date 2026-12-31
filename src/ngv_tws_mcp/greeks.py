"""Local option pricing and Greeks, and the position and book arithmetic on top of them.

Pricing is the fallback when TWS sends no model Greeks.

Futures options use Black-76 on the futures price. Stock options use Black-Scholes with a
continuous dividend yield. Both are European models: they ignore early exercise, so the
numbers are approximate for American options, most of all deep in the money.

Units follow TWS: vega per 1 volatility point, theta per calendar day. Time is in years
(calendar days over 365). Plain `math`, no TWS calls; inputs are numbers.

`position_greeks` scales per-contract Greeks to one position and `book_risk` nets positions per
underlying and in total. Every multiplier is an input from TWS contract details; none is a
constant here.
"""

import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

Right = Literal["C", "P"]
Model = Literal["black76", "black_scholes"]

# Implied-volatility search bounds, as decimals: 0.01% to 1,000%.
VOL_MIN = 0.0001
VOL_MAX = 10.0
SECONDS_PER_YEAR = 365 * 24 * 3600
_SQRT_2PI = math.sqrt(2.0 * math.pi)
# TWS security types whose risk is the underlying itself: delta 1 per contract or share, no other Greek.
LINEAR_SEC_TYPES = ("FUT", "STK")
# The currency of the book's total row. Rows in another currency are reported but not added in.
TOTAL_CURRENCY = "USD"
# Decimal places of every figure `book_risk` returns: enough to add rows up, no float noise.
RISK_DECIMALS = 6
_OPTION_GREEKS = ("delta", "gamma", "theta", "vega")
_ROW_FIELDS = ("delta", "gamma", "dollar_delta", "dollar_theta", "dollar_vega")
_TOTAL_FIELDS = ("dollar_delta", "dollar_theta", "dollar_vega")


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


# Position and book risk


@dataclass(frozen=True)
class Position:
    """One position as the risk maths needs it. Every number comes from TWS; nothing is looked up.

    `label` names the position in the output when it has to be called out, such as a local
    symbol. `underlying` is the underlying root TWS reports (MES, CL, AAPL) and is what rows
    group by. `sec_type` is TWS's: FUT and STK are delta 1 and need no Greeks; anything else
    needs them. `quantity` is signed, negative for a short. `multiplier` is the position's own
    contract multiplier (1 for a stock) and `underlying_multiplier` the underlying's (the
    future's for a futures option, 1 for a stock option, its own for a future or a stock).
    `underlying_price` is the futures price or the spot.

    `delta`, `gamma`, `theta` and `vega` are per contract in TWS units (theta per calendar day,
    vega per 1 volatility point), from TWS or the local model. Leave them None when neither gave
    any and put why in `reason`.
    """

    label: str
    underlying: str
    sec_type: str
    currency: str
    quantity: float
    multiplier: float
    underlying_multiplier: float
    underlying_price: float | None = None
    delta: float | None = None
    gamma: float | None = None
    theta: float | None = None
    vega: float | None = None
    reason: str | None = None


@dataclass(frozen=True)
class PositionGreeks:
    """Greeks of one whole position. A figure is None when an input it needs is missing.

    `delta` is in underlying units: futures contracts for a futures root, shares for a stock.
    `gamma` is the change in `delta` for a one-point move in the underlying. `dollar_delta` is
    `delta` valued at the underlying price, `dollar_theta` is per calendar day and `dollar_vega`
    per 1 volatility point, all in the position's own currency. A short position has the sign
    of its quantity. `reason` says in words what was missing, or is None when nothing was.
    """

    delta: float | None
    gamma: float | None
    dollar_delta: float | None
    dollar_theta: float | None
    dollar_vega: float | None
    reason: str | None


def _finite(value: float | None) -> float | None:
    """The value, or None when it is missing, NaN or infinite."""
    return value if value is not None and math.isfinite(value) else None


def _positive(value: float | None) -> float | None:
    """The value, or None when it is missing, non-finite, zero or negative."""
    checked = _finite(value)
    return checked if checked is not None and checked > 0 else None


def _product(*factors: float | None) -> float | None:
    """The product of the factors, or None when any of them is missing."""
    result = 1.0
    for factor in factors:
        if factor is None:
            return None
        result *= factor
    return result


def _missing_reason(position: Position, inputs: Mapping[str, float | None]) -> str | None:
    """In words, which inputs of a position were missing or unusable. None when all were there."""
    greeks = [name for name in _OPTION_GREEKS if inputs[name] is None]
    others = [name for name in inputs if name not in _OPTION_GREEKS and inputs[name] is None]
    parts: list[str] = []
    if len(greeks) == len(_OPTION_GREEKS):
        parts.append(f"no Greeks: {position.reason}" if position.reason else "no Greeks")
    elif greeks:
        parts.append(f"no {', '.join(greeks)}")
    if others:
        parts.append(f"no usable {', '.join(others)}")
    return "; ".join(parts) or None


def position_greeks(position: Position) -> PositionGreeks:
    """Scale per-contract Greeks to a whole position.

    With per-contract delta, gamma, theta and vega, quantity q, multiplier m, underlying
    multiplier m_u and underlying price S: `delta` = delta q m / m_u, `gamma` = gamma q m / m_u,
    `dollar_delta` = delta q m S, `dollar_theta` = theta q m, `dollar_vega` = vega q m. A future
    counts as delta 1 per contract and a stock as delta 1 per share, with no gamma, theta or
    vega; Greeks passed for either are ignored.

    Never raises on bad market data. A figure whose inputs are missing, NaN or infinite, or
    whose multiplier is zero or negative, is None and `reason` says which input it was. A zero
    is only ever a computed zero. Option Greeks from the local model ignore early exercise, so
    what is scaled here is approximate for American options.
    """
    if position.sec_type in LINEAR_SEC_TYPES:
        per_contract: tuple[float | None, ...] = (1.0, 0.0, 0.0, 0.0)
    else:
        per_contract = (position.delta, position.gamma, position.theta, position.vega)
    delta, gamma, theta, vega = (_finite(value) for value in per_contract)
    quantity = _finite(position.quantity)
    multiplier = _positive(position.multiplier)
    under_multiplier = _positive(position.underlying_multiplier)
    price = _finite(position.underlying_price)
    per_underlying = None if under_multiplier is None else 1.0 / under_multiplier
    inputs = {
        "delta": delta,
        "gamma": gamma,
        "theta": theta,
        "vega": vega,
        "quantity": quantity,
        "multiplier": multiplier,
        "underlying_multiplier": under_multiplier,
        "underlying_price": price,
    }
    return PositionGreeks(
        delta=_product(delta, quantity, multiplier, per_underlying),
        gamma=_product(gamma, quantity, multiplier, per_underlying),
        dollar_delta=_product(delta, quantity, multiplier, price),
        dollar_theta=_product(theta, quantity, multiplier),
        dollar_vega=_product(vega, quantity, multiplier),
        reason=_missing_reason(position, inputs),
    )


def _net(values: list[float | None]) -> float | None:
    """The sum of the figures that exist. None when every one of them was missing.

    An empty list sums to zero: no position is no risk. A list of nothing but missing figures
    is unknown, not zero.
    """
    present = [value for value in values if value is not None]
    if values and not present:
        return None
    return round(math.fsum(present), RISK_DECIMALS)


def _left_out(label: str, greeks: PositionGreeks, fields: tuple[str, ...]) -> dict[str, Any] | None:
    """The entry that names a position missing from some of `fields`, or None when it is in all."""
    absent = [name for name in fields if getattr(greeks, name) is None]
    if not absent:
        return None
    return {"position": label, "reason": greeks.reason, "left_out_of": absent}


def _micro_equivalent(delta: float | None, own: float | None, micro: float | None) -> float | None:
    """A delta restated in micro contracts, by the ratio of the two TWS multipliers."""
    if delta is None or own is None or micro is None:
        return None
    return round(delta * own / micro, RISK_DECIMALS)


def book_risk(
    positions: Iterable[Position],
    *,
    micro_roots: Mapping[str, str] | None = None,
    multipliers: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    """Net the book's Greeks per underlying and in total.

    Returns `underlyings`, one row per underlying root and currency in alphabetical order, and
    `total`. A row holds `underlying`, `currency`, `multiplier`, `positions` (how many), the five
    figures of `PositionGreeks` summed over its positions, `incomplete`, `missing` and `in_total`.
    `multiplier` is the underlying's, as TWS gave it on the row's positions: dollars per point for
    one unit of `delta`, so rows on related roots can be compared. It is None when the positions
    give none or disagree. ES and MES are different roots, so they are different rows. `total` holds `currency`, `positions`,
    `dollar_delta`, `dollar_theta`, `dollar_vega`, `incomplete`, `missing` and `excluded`. Gamma
    is not in the total: it does not add across underlyings.

    A position that lacks a figure is left out of that sum and never counted as zero. Its row,
    and the total if the figure is one of the total's, is marked `incomplete`, and `missing`
    names the position with the reason and the sums it is `left_out_of`. A sum no position
    could contribute to is None.

    A row not in USD is reported in its own currency with `in_total` false, and `total` lists
    it under `excluded`. Nothing is converted.

    `micro_roots` maps a full-size futures root to its micro (`contracts.MICRO_ROOTS`). Both
    rows of a pair get a column named for the micro, `mes_equivalent` for ES and MES: the row's
    `delta` in micro contracts, so the column adds across the pair. The ratio is the row's
    underlying multiplier over the micro's, both from TWS: taken from the positions, or from
    `multipliers` (root to multiplier) for a root the book does not hold. The column is None
    when either multiplier is unknown.
    """
    pairs = dict(micro_roots or {})
    known = {root: value for root, raw in (multipliers or {}).items() if (value := _positive(raw)) is not None}
    groups: dict[tuple[str, str], list[tuple[Position, PositionGreeks]]] = {}
    for position in positions:
        groups.setdefault((position.underlying, position.currency), []).append((position, position_greeks(position)))
        under_multiplier = _positive(position.underlying_multiplier)
        if under_multiplier is not None:
            known[position.underlying] = under_multiplier

    rows: list[dict[str, Any]] = []
    totalled: list[tuple[Position, PositionGreeks]] = []
    excluded: list[dict[str, Any]] = []
    for (underlying, currency), members in sorted(groups.items()):
        under_multipliers = {value for position, _ in members if (value := _positive(position.underlying_multiplier)) is not None}
        row: dict[str, Any] = {
            "underlying": underlying,
            "currency": currency,
            "multiplier": under_multipliers.pop() if len(under_multipliers) == 1 else None,
            "positions": len(members),
        }
        for name in _ROW_FIELDS:
            row[name] = _net([getattr(greeks, name) for _, greeks in members])
        micro = pairs.get(underlying, underlying if underlying in pairs.values() else None)
        if micro is not None:
            row[f"{micro.lower()}_equivalent"] = _micro_equivalent(row["delta"], known.get(underlying), known.get(micro))
        missing = [entry for position, greeks in members if (entry := _left_out(position.label, greeks, _ROW_FIELDS))]
        row["incomplete"] = bool(missing)
        row["missing"] = missing
        row["in_total"] = currency == TOTAL_CURRENCY
        rows.append(row)
        if currency == TOTAL_CURRENCY:
            totalled.extend(members)
        else:
            excluded.append({"underlying": underlying, "currency": currency, "reason": f"not in {TOTAL_CURRENCY}; no currency conversion"})

    total: dict[str, Any] = {"currency": TOTAL_CURRENCY, "positions": len(totalled)}
    for name in _TOTAL_FIELDS:
        total[name] = _net([getattr(greeks, name) for _, greeks in totalled])
    total_missing = [
        {"underlying": position.underlying, **entry} for position, greeks in totalled if (entry := _left_out(position.label, greeks, _TOTAL_FIELDS))
    ]
    total["incomplete"] = bool(total_missing)
    total["missing"] = total_missing
    total["excluded"] = excluded
    return {"underlyings": rows, "total": total}
