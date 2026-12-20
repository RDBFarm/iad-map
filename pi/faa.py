#!/usr/bin/env python3
"""The FAA's airport delay status, saved every publish run, for the farm forecast.

Owner (2026-12-20), after declining a paid schedule feed: improving the forecast
"would necessitate getting updates on flight delays elsewhere, or flight delays
here", "when I mean flight delays it means weather related", then "use the FAA
feed".

The FAA's national airspace status (nasstatus.faa.gov/api/airport-status-
information: free, no key, one XML for every US airport) lists what is in force
now: ground delay programs, ground stops, arrival and departure delays (a range
of minutes and a trend), airport closures, each with its reason (weather,
thunderstorms, low ceilings, volume ...). It keeps no history, so this saves it:
a line is appended to state/<local date>.jsonl only when the status changes (a
status holds from its line's time until the next line), and a failed fetch is
written once per run of failures. The last KEEP_DAYS days are copied to faa/ on
the live-data branch, where the forecast reviews can measure them; live.json
`faa` carries the status now. It gives no percentage of flights delayed: no
free feed does (12-20, looked into).
"""
import datetime, json, os, urllib.request
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

URL = "https://nasstatus.faa.gov/api/airport-status-information"
LOCAL = ZoneInfo("America/New_York")
KEEP_DAYS = 30
CLOSURE_REASON_CHARS = 160      # closures are mostly NOTAMs for private aircraft: kept short


def get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": "rdbf-iad-map faa"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode()


def _flat(el):
    """One listed item as a flat dict: child tags to text; a nested element with a
    Type attribute (Arrival_Departure Type="Departure") becomes type + its fields."""
    out = {}
    for c in el:
        if len(c):
            if c.get("Type"):
                out["type"] = c.get("Type")
            for g in c:
                if len(g) == 0 and (g.text or "").strip():
                    out[g.tag.lower()] = g.text.strip()
        elif (c.text or "").strip():
            out[c.tag.lower()] = c.text.strip()
    for k, v in el.attrib.items():
        out.setdefault(k.lower(), v)
    return out


def parse(xml):
    """{"update": the FAA's own time, "status": {delay type name: [items]}};
    every item has "arpt". Unknown delay types are kept as they come."""
    root = ET.fromstring(xml)
    status = {}
    for d in root.findall("Delay_type"):
        name = (d.findtext("Name") or "?").strip()
        items = []
        for el in d.iter():
            if el is d or el.find("ARPT") is None:
                continue
            it = _flat(el)
            if "closure" in name.lower() and "reason" in it:
                it["reason"] = it["reason"][:CLOSURE_REASON_CHARS]
            items.append(it)
        items.sort(key=lambda x: json.dumps(x, sort_keys=True))
        if items:
            status[name] = items
    return {"update": (root.findtext("Update_Time") or "").strip(), "status": status}


def _day(t):
    return datetime.datetime.fromtimestamp(t, LOCAL).date().isoformat()


def _last(state_dir):
    """The newest line written, or None."""
    names = sorted(n for n in os.listdir(state_dir) if n.endswith(".jsonl")) if os.path.isdir(state_dir) else []
    for n in reversed(names):
        with open(os.path.join(state_dir, n)) as f:
            lines = [l for l in f.read().splitlines() if l.strip()]
        if lines:
            return json.loads(lines[-1])
    return None


def update(state_dir, now, fetch=None):
    """Fetch, and append a line if the status changed (or the first failure of a run
    of them). Returns the status now (or None when the fetch failed)."""
    fetch = fetch or get
    os.makedirs(state_dir, exist_ok=True)
    last = _last(state_dir)
    try:
        cur = parse(fetch(URL))
        line = {"t": int(now), "update": cur["update"], "status": cur["status"]}
        changed = last is None or "error" in last or last.get("status") != cur["status"]
    except Exception as e:
        cur, line = None, {"t": int(now), "error": str(e)[:200]}
        changed = last is None or "error" not in last
    if changed:
        with open(os.path.join(state_dir, _day(now) + ".jsonl"), "a") as f:
            f.write(json.dumps(line, separators=(",", ":"), sort_keys=True) + "\n")
    return cur


def publish(state_dir, work_dir, now):
    """The last KEEP_DAYS local days of lines, as faa/<date>.jsonl in the published tree;
    older ones removed. Returns the names written."""
    out = os.path.join(work_dir, "faa")
    os.makedirs(out, exist_ok=True)
    oldest = (datetime.datetime.fromtimestamp(now, LOCAL).date() - datetime.timedelta(days=KEEP_DAYS)).isoformat()
    keep = set()
    for n in sorted(os.listdir(state_dir)) if os.path.isdir(state_dir) else []:
        if n.endswith(".jsonl") and n[:10] >= oldest:
            keep.add(n)
            with open(os.path.join(state_dir, n), "rb") as f:
                body = f.read()
            dst = os.path.join(out, n)
            try:
                with open(dst, "rb") as f:
                    if f.read() == body:
                        continue
            except OSError:
                pass
            with open(dst + ".tmp", "wb") as f:
                f.write(body)
            os.replace(dst + ".tmp", dst)
    for n in os.listdir(out):
        if n not in keep:
            os.remove(os.path.join(out, n))
    return sorted(keep)


if __name__ == "__main__":
    import sys, time
    print(json.dumps(parse(get(URL)), indent=1) if "--now" in sys.argv else __doc__)
