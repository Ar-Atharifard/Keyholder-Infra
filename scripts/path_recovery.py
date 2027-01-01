"""Require independent confirmations before changing DNS or recycling a stalled link."""


def select(current, healthy, state, now):
    target = next((i for i, ok in enumerate(healthy) if ok), None)
    if target is None or target == current:
        state.pop("candidate", None)
        return None
    if state.get("candidate") != [current, target] or now - state.get("seen", 0) > 160:
        state.update(candidate=[current, target], count=0)
    state.update(count=state["count"] + 1, seen=now)
    recovering = healthy[current]
    if state["count"] < (8 if recovering else 3):
        return None
    if recovering and now - state.get("switched", 0) < 900:
        return None
    return target


def stalled(paths, profiles, state, now):
    candidates = []
    for name, suffix in (("frp", "T2"), ("forward", "T3")):
        group = [v for k, v in profiles.items() if k.endswith(" | " + suffix)]
        if paths.get(name) != "DOWN" or len(group) != 3:
            continue
        if not all(p["healthy"] is False and p["failures"] >= 2 for p in group):
            continue
        if now - state.get(name, 0) >= 600:
            candidates.append(name)
    if candidates and now - state.get("restart", 0) >= 180:
        return min(candidates, key=lambda n: state.get(n, 0))
    return None


def combine(paths, downloads):
    if len(paths) != 3 or any(type(value) is not bool for value in paths):
        raise ValueError("Invalid reachability report")
    edge, gate, direct = paths
    cdn_download, gate_download, origin_download = downloads
    # Gate forwards TLS unchanged. Its origin 404 proves the relay works even
    # when the foreign host cannot initiate a connection to Gate.
    return [
        edge and cdn_download,
        gate and (gate_download or origin_download),
        direct and origin_download,
    ]
