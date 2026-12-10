"""The listing-day call: up, down or flat.

When the grey market expects a gain smaller than FLAT_BAND either way, the honest call is "flat" rather than a
forced up/down guess. A flat call is right if the IPO lists within FLAT_BAND of its issue price.

Ledger entries logged before this rule existed have no stored call; they keep being scored by the old rule
(chance of gain >= 50% means up), so no past result changes.
"""
FLAT_BAND = 2.0  # percent, either side of the issue price


def call_for(gain_mid, p_positive):
    """'up', 'down' or 'flat' from a prediction, or None when there is no grey market price."""
    if gain_mid is None or p_positive is None:
        return None
    if abs(gain_mid) < FLAT_BAND:
        return "flat"
    return "up" if p_positive >= 0.5 else "down"


def call_right(model, actual):
    """Was the stored call right, given the actual listing gain %? None when there was no call."""
    call = model.get("call")
    if call is None:  # entry logged before calls were stored: the original rule
        return None if model.get("p_positive") is None else (model["p_positive"] >= 0.5) == (actual > 0)
    if call == "flat":
        return abs(actual) <= FLAT_BAND
    return (actual > 0) if call == "up" else (actual <= 0)
