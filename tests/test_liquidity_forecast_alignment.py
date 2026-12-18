from decimal import Decimal

from scripts.check_liquidity_forecasts import align


def test_cumulative_flows_are_carried_over_weekend():
    flows = list(map(Decimal, ("-9", "-20.4", "-8.9", "0", "0", "16.2", "7.7")))
    close, opening = align(flows)
    cumulative_close = list(
        map(Decimal, ("-9", "-29.4", "-38.3", "-38.3", "-38.3", "-22.1", "-14.4"))
    )
    assert close == sum(cumulative_close) / 7
    assert opening == sum(cumulative_close[:-1]) / 7
    assert close.quantize(Decimal(".001")) == Decimal("-27.114")
