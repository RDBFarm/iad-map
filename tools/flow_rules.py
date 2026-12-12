#!/usr/bin/env python3
"""Which way Dulles lands, hour by hour, and how the farm forecast's direction rules score on it.

Owner, 11-12: keep the way Dulles is landing until the wind clearly changes ("yes, build it"), carry it
through the quiet night and let the forecast wind ahead set it at 5 AM ("make your changes now ... but
reassess later too"). pi/farmcast.py does both; this measures them again as the record grows.

    python3 tools/flow_rules.py add <folder of t/ hour files>   # count their hours into flow-hours.json
    python3 tools/flow_rules.py score                           # the comparisons, from flow-hours.json
    python3 tools/flow_rules.py confidence                      # how often each kind of call came true

flow-hours.json keeps every hour counted ({epoch hour: [flow, landings, near, above, degrees, knots]}),
because live-data keeps only 30 days of t/ files. Winds are KIAD METARs from the Iowa Environmental
Mesonet, the ones that blew, standing in for forecasts.
"""
import collections, glob, json, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "pi"))
import farmcast as C

STORE = os.path.join(ROOT, "tools", "flow-hours.json")


def load_store():
    try:
        with open(STORE) as f:
            return {int(h): r for h, r in json.load(f).items()}
    except OSError:
        return {}


def add(folder):
    starts = {}
    for name in glob.glob(os.path.join(folder, "*.json")):
        try:
            with open(name) as f:
                head = f.read(40)
            if head.startswith('{"start"'):
                starts[int(head.split(":")[1].split(",")[0])] = name
        except (OSError, ValueError):
            pass
    cache = {}

    def load(h):
        if h not in starts:
            return None
        if h not in cache:
            with open(starts[h]) as f:
                cache[h] = json.load(f)
        return cache[h]

    store, new = load_store(), {}
    for h in sorted(starts):
        if h - 3600 in starts and h + 3600 in starts and h not in store:
            new[h] = C.hour_record(h, load)
        for k in [k for k in cache if k < h - 3600]:
            del cache[k]
    if new:
        winds = C.winds_for(sorted(new), C.iem_reports(min(new), max(new)))
        for h, r in new.items():
            store[h] = r + (winds.get(h) or [None, None])
    with open(STORE, "w") as f:
        json.dump({str(h): store[h] for h in sorted(store)}, f, separators=(",", ":"))
    print(f"{len(new)} hours added; {len(store)} in all, {C.local(min(store)):%Y-%m-%d} to {C.local(max(store)):%Y-%m-%d}")


def setup():
    store = load_store()
    rec = {h: r[:4] for h, r in store.items()}
    win = {h: r[4:6] for h, r in store.items() if r[5] is not None}
    m = {"axis_deg": C.AXIS_DEG, "keep": {"to_south_kt": C.TO_SOUTH_KT}}
    m.update(C.model(rec, win, "tools/flow_rules.py"))
    return rec, win, m


def calls(rec, win, m, carry, look, keep=True, only=None):
    """Every (hours ahead, kept, chance of landing south, landed south) the rules give, 1-KEEP_H h ahead of
    each hour, with the winds that blew. kept: the direction came from the way Dulles was landing (0 or 1)."""

    def now_flow(h):
        f = rec[h][0]
        if f in ("S", "N", "M") or not carry:
            return f if f in ("S", "N") else None
        for g in range(h - 3600, h - carry * 3600 - 1, -3600):
            if g in rec and rec[g][0] in ("S", "N", "M"):
                return rec[g][0] if rec[g][0] != "M" else None
        return None

    for h in sorted(rec):
        f0 = now_flow(h) if keep else None
        for k in range(1, C.KEEP_H + 1):
            t = h + k * 3600
            if t not in rec or t not in win or rec[t][0] not in ("S", "N") or (only and not only(t)):
                continue
            f = f0
            if look and f in ("S", "N"):
                r = next((g for g in range(h + 3600, t + 1, 3600) if C.local(g).hour == C.RESTART_HOUR), None)
                if r is not None:
                    f = next((x for x in (C.favours(m, *win[r + 3600 * i]) for i in range(look)
                                          if r + 3600 * i in win) if x), f)
            p = C.p_south(m, *win[t]) if f not in ("S", "N") else \
                {"N": 0.0, "S": 1.0}.get(C.favours(m, *win[t]), 1.0 if f == "S" else 0.0)
            yield k, f in ("S", "N"), p, rec[t][0] == "S"


def score():
    rec, win, m = setup()

    def run(label, carry, look, keep=True, only=None):
        tot = right = 0
        for k, kept, p, south in calls(rec, win, m, carry, look, keep, only):
            tot += 1
            right += (p >= 0.5) == south
        print(f"  {label:<48} {100 * right / tot:5.1f}% of {tot}")

    nights = len({C.local(h).date() for h in rec})
    print(f"{len(rec)} hours, {nights} days, {C.local(min(rec)):%Y-%m-%d} to {C.local(max(rec)):%Y-%m-%d}; "
          f"share of hours whose direction was right, 1-{C.KEEP_H} h ahead")
    for name, only in (("all hours", None), ("5-10 AM hours", lambda t: 5 <= C.local(t).hour <= 10)):
        print("-", name)
        run("wind only", 0, 0, keep=False, only=only)
        run("kept until the wind clearly turns", 0, 0, only=only)
        run("+ carried through quiet hours", C.QUIET_H, 0, only=only)
        run(f"+ {C.RESTART_HOUR} AM restart for the wind {C.LOOK_H} h ahead", C.QUIET_H, C.LOOK_H, only=only)


def confidence():
    """How sure the forecast can say it is (owner, 12-12: show "how strongly you feel the likelihood is"):
    the share right of the full rules' calls that came from the way Dulles was landing, by hours ahead
    (busy.html's KEEP_RIGHT), and of the wind's calls by wind bin (the model's p_south, for comparison)."""
    rec, win, m = setup()
    by_k = collections.defaultdict(lambda: [0, 0])
    by_p = collections.defaultdict(lambda: [0, 0])
    for k, kept, p, south in calls(rec, win, m, C.QUIET_H, C.LOOK_H):
        c = by_k[k] if kept else by_p[p]
        c[0] += 1
        c[1] += (p >= 0.5) == south
    print(f"{len(rec)} hours, {C.local(min(rec)):%Y-%m-%d} to {C.local(max(rec)):%Y-%m-%d}")
    print("kept calls, right by hours ahead:")
    for k in sorted(by_k):
        print(f"  {k:2d} h  {100 * by_k[k][1] / by_k[k][0]:5.1f}% of {by_k[k][0]}")
    print("KEEP_RIGHT =", json.dumps([round(by_k[k][1] / by_k[k][0], 3) for k in sorted(by_k)]))
    print("wind calls, right by chance of landing south:")
    for p in sorted(by_p):
        print(f"  p {p:4.2f}  {100 * by_p[p][1] / by_p[p][0]:5.1f}% of {by_p[p][0]}")


if __name__ == "__main__":
    if sys.argv[1:2] == ["add"]:
        add(sys.argv[2])
    elif sys.argv[1:2] == ["score"]:
        score()
    elif sys.argv[1:2] == ["confidence"]:
        confidence()
    else:
        print(__doc__)
