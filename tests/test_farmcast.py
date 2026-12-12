"""The farm forecast on the Pi (pi/farmcast.py): its numbers from the made-up
log, the winds, one forecast kept each morning, and the record by days ahead."""
import datetime, json, os, shutil, tempfile, unittest

import fixture as F
import farmcast as C
import publish as P

TZ = C.LOCAL


def at(y, mo, d, h=0, mi=0):
    return int(datetime.datetime(y, mo, d, h, mi, tzinfo=TZ).timestamp())


def wx_for(hours, deg=180, kt=10):
    return [{"epoch": h + 1800, "drct": deg, "sknt": kt, "compass": "S"} for h in hours]


class Fetches:
    """Stands in for the network: Open-Meteo answers with `om`, its ensembles with `ens` (model name -> body),
    the archive with `iem`."""
    def __init__(self, om=None, iem=None, ens=None):
        self.om, self.iem, self.ens, self.calls = om, iem, ens or {}, []

    def __call__(self, url, timeout=30):
        self.calls.append(url)
        body = (self.ens.get(url.rsplit("=", 1)[1]) if "ensemble-api" in url else
                self.om if "open-meteo" in url else self.iem)
        if body is None:
            raise OSError("no network in the tests")
        return body


def ready_state(state_dir, start, days=15):
    """A state that has counted `days` days before `start`: south flow with wind from the south
    in the afternoons (8 of 10 landings over the farm), north otherwise (none)."""
    hours, wind = {}, {}
    for h in range(start - days * 86400, start, 3600):
        south = 12 <= C.local(h).hour < 18
        hours[str(h)] = ["S" if south else "N", 10, 8 if south else 0, 2]
        wind[str(h)] = [180 if south else 0, 10]
    os.makedirs(state_dir, exist_ok=True)
    with open(os.path.join(state_dir, "state.json"), "w") as f:
        json.dump({"version": C.VERSION, "hours": hours, "wind": wind, "forecasts": {}, "no_wind": []}, f)


def busy_json(path, first, days=28, per_quarter=1):
    """busy.json with `days` whole days from `first`, `per_quarter` landings every 15 minutes."""
    ds = [(first + datetime.timedelta(days=i)).isoformat() for i in range(days)]
    with open(path, "w") as f:
        json.dump({"complete_days": ds, "days": {d: {"a": [per_quarter] * 96, "d": [0] * 96} for d in ds}}, f)


class FarmForecast(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, files, cls.final = P.build(F.NOW)
        P.write_files(files)

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="iadmap-farmcast-")
        self.work = os.path.join(self.tmp, "work")
        os.makedirs(self.work)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_hours_counted_from_the_made_up_log(self):
        hours = [F.T0 + 3600 * i for i in range(F.HOURS)]
        net = Fetches()
        self.assertTrue(C.update(F.WORK, F.NOW + 3 * 3600, os.path.join(self.tmp, "fc"), self.final, wx_for(hours), net))
        with open(os.path.join(self.tmp, "fc", "state.json")) as f:
            st = json.load(f)
        # each hour: landing south (the arrivals come down the lane past the farm), 3 landings,
        # 4 aircraft within 2 miles below 6,000 ft (those 3 and the Cessna at 1,100 ft), none above;
        # the second hour also has UAL1574 passing east at 2,000 ft (the near-the-farm search's case)
        self.assertEqual(st["hours"], {str(h): ["S", 3, 5 if i == 1 else 4, 0] for i, h in enumerate(hours)})
        self.assertEqual(st["wind"], {str(h): [180, 10] for h in hours})
        with open(os.path.join(F.WORK, "farm-model.json")) as f:
            m = json.load(f)
        self.assertEqual(m["share"]["S"], round(13 / 9, 3))
        self.assertFalse(m["ready"])
        self.assertEqual(net.calls, [], "winds were in the reports; not ready, so no forecast fetched")
        # nothing new: nothing written
        self.assertFalse(C.update(F.WORK, F.NOW + 3 * 3600, os.path.join(self.tmp, "fc"), self.final, wx_for(hours), net))

    def test_winds_from_the_archive_once(self):
        hours = [F.T0 + 3600 * i for i in range(F.HOURS)]
        row = lambda h, d: datetime.datetime.fromtimestamp(h + 1800, datetime.timezone.utc).strftime(f"IAD,%Y-%m-%d %H:%M,{d},7.00")
        net = Fetches(iem="station,valid,drct,sknt\n" + "\n".join([row(hours[0], "170.00"), row(hours[1], "M")]) + "\n")
        state = os.path.join(self.tmp, "fc")
        C.update(F.WORK, F.NOW + 9 * 3600, state, self.final, [], net)
        C.update(F.WORK, F.NOW + 10 * 3600, state, self.final, [], net)
        with open(os.path.join(state, "state.json")) as f:
            st = json.load(f)
        self.assertEqual(st["wind"], {str(hours[0]): [170.0, 7.0], str(hours[1]): [None, 7.0]})
        self.assertEqual(st["no_wind"], [hours[2]], "the archive had nothing for it")
        self.assertEqual(len(net.calls), 1, "each hour looked up once")

    def test_winds(self):
        h = at(2026, 10, 20, 14)
        reports = [(h + 1800 + 1500, 200, 8), (h + 1800 - 600, 190, 6), (h + 3600 + 1800 + 2400, 10, 5)]
        self.assertEqual(C.winds_for([h, h + 3600], reports), {h: [190, 6]}, "nearest within 30 minutes")
        self.assertEqual(C.reports_from_wx([{"epoch": h, "drct": 0, "sknt": 4, "compass": "VRB"}]), [(h, None, 4)])
        self.assertEqual(C.along(None, 6), 0.0, "variable counts as calm")
        self.assertAlmostEqual(C.along(C.AXIS_DEG, 7), 7.0)
        self.assertLess(C.along(0, 7), 0)
        iem = "station,valid,drct,sknt\nIAD,2026-10-20 18:52,170.00,9.00\nIAD,2026-10-20 19:52,M,4.00\nIAD,2026-10-20 20:52,M,M\n"
        self.assertEqual(C.reports_from_iem(iem), [(at(2026, 10, 20, 14, 52), 170.0, 9.0), (at(2026, 10, 20, 15, 52), None, 4.0)])

    def test_the_way_it_is_landing_now(self):
        # 11-12: Dulles turned to landing south at 10 AM in a crosswind the wind rule read as 29% south.
        # The forecast now keeps the way it is landing for KEEP_H hours, until the wind clearly favours the other.
        load = lambda h: P.read_track_body(P.tracks.hour_name("t", h))
        now = C.flow_now(load, F.T0 + 2 * 3600 + 1800)
        self.assertEqual((now["flow"], now["south"], now["north"]), ("S", 3, 0), "three arrivals an hour down the west lane")
        self.assertIsNone(C.flow_now(load, F.T0 - 7200)["flow"], "nothing heard: no direction")
        m = {"axis_deg": C.AXIS_DEG, "share": {"S": 0.75, "N": 0.02},
             "p_south": [{"from_kt": None, "to_kt": 0, "p": 0.04}, {"from_kt": 0, "to_kt": 2, "p": 0.29},
                         {"from_kt": 2, "to_kt": 4, "p": 0.73}, {"from_kt": 4, "to_kt": None, "p": 0.95}],
             "keep": {"hours": C.KEEP_H, "to_south_kt": C.TO_SOUTH_KT, "fresh_s": C.FRESH_S}}
        t0 = at(2026, 11, 12, 11)
        south = dict(m, now={"flow": "S", "at": t0 + 600})
        north = dict(m, now={"flow": "N", "at": t0 + 600})
        self.assertEqual(C.p_south_at(south, t0, 270, 5, t0 + 600), 1.0, "a crosswind keeps it landing south")
        self.assertEqual(C.p_south_at(south, t0 + 3600, 350, 5, t0 + 600), 0.0, "any wind from the north ends it")
        self.assertEqual(C.p_south_at(south, t0 + 13 * 3600, 270, 5, t0 + 600), 0.29, "beyond 12 hours, the wind rule")
        self.assertEqual(C.p_south_at(north, t0, 200, 3, t0 + 600), 0.0, "3 kt from the south doesn't turn it")
        self.assertEqual(C.p_south_at(north, t0, 180, 5, t0 + 600), 1.0, "5 kt from the south does")
        self.assertEqual(C.p_south_at(south, t0 + 7200, 270, 5, t0 + 600 + C.FRESH_S + 1), 0.29, "a stale 'now' is not used")
        self.assertEqual(C.p_south_at(dict(m, now={"flow": "M", "at": t0}), t0, 270, 5, t0), 0.29, "changing over: the wind")
        self.assertEqual(C.p_south_at(m, t0, 270, 5, t0), 0.29, "no 'now' (the repository's copy): the wind")
        # published in farm-model.json with the rule's numbers, for the page
        hours = [F.T0 + 3600 * i for i in range(F.HOURS)]
        C.update(F.WORK, F.NOW + 3 * 3600, os.path.join(self.tmp, "fc"), self.final, wx_for(hours), Fetches(),
                 now_flow=now)
        with open(os.path.join(F.WORK, "farm-model.json")) as f:
            pub = json.load(f)
        self.assertEqual(pub["now"], now)
        self.assertEqual(pub["keep"], {"hours": 12, "to_south_kt": 4, "fresh_s": 7200,
                                       "quiet_h": 8, "restart_hour": 5, "look_h": 4})

    def test_overnight_and_the_morning_restart(self):
        # owner, 11-12: does Dulles turn as it ramps up at 5-6 AM for a wind change coming later?
        # The last clear direction is carried through quiet hours; at 5 AM the wind ahead may set it.
        st = {}
        night = at(2026, 11, 12, 23)
        self.assertEqual(C.carried({"flow": "S", "at": night}, st)["flow"], "S")
        quiet = C.carried({"flow": None, "at": night + 3 * 3600}, st)
        self.assertEqual((quiet["flow"], quiet["quiet"], quiet["seen"]), ("S", True, night))
        self.assertIsNone(C.carried({"flow": None, "at": night + 9 * 3600}, st)["flow"], "beyond 8 hours: not carried")
        self.assertEqual(C.carried({"flow": "M", "at": night + 3600}, st)["flow"], "M")
        self.assertIsNone(C.carried({"flow": None, "at": night + 7200}, st)["flow"], "a changeover clears it")
        m = {"axis_deg": C.AXIS_DEG, "share": {"S": 0.75, "N": 0.02},
             "p_south": [{"from_kt": None, "to_kt": 0, "p": 0.04}, {"from_kt": 0, "to_kt": 2, "p": 0.29},
                         {"from_kt": 2, "to_kt": 4, "p": 0.73}, {"from_kt": 4, "to_kt": None, "p": 0.95}],
             "keep": {"hours": 12, "to_south_kt": 4, "fresh_s": 7200, "quiet_h": 8, "restart_hour": 5, "look_h": 4},
             "now": {"flow": "S", "at": night + 1800}}
        five = at(2026, 11, 13, 5)
        west = lambda h: (270, 4)
        north_at_8 = lambda h: (0, 5) if h >= five + 3 * 3600 else (270, 4)       # 11-11's case
        north_at_10 = lambda h: (0, 5) if h >= five + 5 * 3600 else (270, 4)
        now = night + 1800
        self.assertEqual(C.kept(m, five - 3600, now, north_at_8), "S", "before 5 AM: the evening direction")
        self.assertEqual(C.kept(m, five, now, north_at_8), "N", "from 5 AM: the way the wind will favour by 8")
        self.assertEqual(C.p_south_at(m, five + 3600, 270, 4, now, north_at_8), 0.0)
        self.assertEqual(C.kept(m, five, now, north_at_10), "S", "a change 5 hours out is beyond the 4 looked at")
        self.assertEqual(C.kept(m, five, now, west), "S", "nothing clear ahead: the evening direction")
        self.assertEqual(C.kept(m, five, now), "S", "no forecast winds given: no restart")
        day = dict(m, now={"flow": "S", "at": at(2026, 11, 13, 14)})
        self.assertEqual(C.kept(day, at(2026, 11, 13, 20), at(2026, 11, 13, 14), north_at_8), "S", "no 5 AM in the window")

    def test_numbers(self):
        records = {at(2026, 10, 20, i): ["S" if i < 10 else "N", 10, 8 if i < 10 else 0, 3] for i in range(20)}
        winds = {h: [180 if r[0] == "S" else 0, 10] for h, r in records.items()}
        m = C.model(records, winds, "test")
        self.assertEqual(m["share"], {"S": 0.8, "N": 0.0})
        self.assertEqual(m["above_per_hour"], {"S": 3.0, "N": 3.0})
        self.assertEqual([b["p"] for b in m["p_south"]], [0.0, None, None, 1.0])
        self.assertEqual(m["hours"]["south"], 10)

    def test_one_forecast_kept_each_morning(self):
        start = at(2026, 10, 20)
        state = os.path.join(self.tmp, "fc")
        ready_state(state, start)
        busy_json(os.path.join(self.work, "busy.json"), datetime.date(2026, 9, 20))   # 4 landings an hour
        times = [start + 3600 * i for i in range(7 * 24)]
        net = Fetches(om=json.dumps({"hourly": {"time": times, "wind_speed_10m": [10] * len(times),
                                                 "wind_direction_10m": [180] * len(times)}}))
        C.update(self.work, at(2026, 10, 20, 5, 50), state, [], [], net)
        self.assertFalse([u for u in net.calls if "//api.open-meteo.com" in u], "not before 6 AM")
        C.update(self.work, at(2026, 10, 20, 6, 10), state, [], [], net)
        C.update(self.work, at(2026, 10, 20, 9, 10), state, [], [], net)
        self.assertEqual(len([u for u in net.calls if "//api.open-meteo.com" in u]), 1, "once a day")
        with open(os.path.join(state, "state.json")) as f:
            kept = json.load(f)["forecasts"]["2026-10-20"]
        hours = {int(h): v for h, v in kept["hours"].items()}
        self.assertEqual(min(hours), at(2026, 10, 20, 6), "from the hour under way")
        self.assertEqual(len(hours), 7 * 24 - 6)
        with open(os.path.join(self.work, "farm-model.json")) as f:
            m = json.load(f)
        self.assertTrue(m["ready"])
        self.assertAlmostEqual(hours[at(2026, 10, 21, 15)][2], 4 * m["share"]["S"], places=3)   # south wind: p = 1
        self.assertEqual(hours[at(2026, 10, 21, 15)][3], 1.0, "the chance of landing south is kept too")
        self.assertEqual(m["score"]["forecasts"], 1)

    def test_ensemble_chance(self):
        # owner, 12-12: "the % chance of a planes flying direction should be much more based on expected wind
        # direction rather than historical counts". Each run's wind goes through the wind rule's link, averaged.
        start = at(2026, 12, 14)
        state = os.path.join(self.tmp, "fc")
        ready_state(state, start)
        busy_json(os.path.join(self.work, "busy.json"), datetime.date(2026, 11, 14))
        times = [start + 3600 * i for i in range(7 * 24)]
        om = json.dumps({"hourly": {"time": times, "wind_speed_10m": [10] * len(times), "wind_direction_10m": [180] * len(times)}})
        def ens(n_south, n, gap=None):
            # n runs: the first n_south blow from the south at 10 kt, the rest from the north; run 2 misses hour `gap`
            hr = {"time": times}
            for i in range(n):
                tail = "" if i == 0 else f"_member{i:02d}"
                hr["wind_speed_10m" + tail] = [None if (i == 2 and t == gap) else 10 for t in times]
                hr["wind_direction_10m" + tail] = [180 if i < n_south else 0] * len(times)
            return json.dumps({"hourly": hr})
        net = Fetches(om=om, ens={"ecmwf_ifs025": ens(40, 51, gap=times[30]), "ncep_gefs_seamless": ens(1, 31)})
        C.update(self.work, at(2026, 12, 14, 6, 10), state, [], [], net)
        with open(os.path.join(self.work, "farm-model.json")) as f:
            m = json.load(f)
        # the made-up record: wind from the south always landed south (p 1), from the north never (p 0)
        e = m["ens"]
        self.assertEqual(e["models"], ["ecmwf_ifs025", "ncep_gefs_seamless"])
        self.assertEqual(e["hours"][str(times[40])], [round(41 / 82, 3), 82])
        self.assertEqual(e["hours"][str(times[30])], [round(40 / 81, 3), 81], "a run missing an hour is left out of it")
        self.assertNotIn(str(times[0]), e["hours"], "hours already over are not published")
        with open(os.path.join(state, "state.json")) as f:
            kept = json.load(f)["forecasts"]["2026-12-14"]["hours"]
        self.assertEqual(kept[str(times[40])][4], round(41 / 82, 3), "kept with the morning's forecast")
        n = len([u for u in net.calls if "ensemble-api" in u])
        self.assertEqual(n, 2, "both ensembles, each on its own")
        C.update(self.work, at(2026, 12, 14, 9), state, [], [], net)
        self.assertEqual(len([u for u in net.calls if "ensemble-api" in u]), 2, "not again within 6 hours")
        net.ens = {"ncep_gefs_seamless": ens(31, 31)}                    # ECMWF fails: GEFS alone
        C.update(self.work, at(2026, 12, 14, 12, 20), state, [], [], net)
        with open(os.path.join(self.work, "farm-model.json")) as f:
            e = json.load(f)["ens"]
        self.assertEqual(e["models"], ["ncep_gefs_seamless"])
        self.assertEqual(e["hours"][str(times[40])], [1.0, 31])
        net.ens = {}                                                         # neither: the last one stays up
        C.update(self.work, at(2026, 12, 14, 18, 30), state, [], [], net)
        with open(os.path.join(self.work, "farm-model.json")) as f:
            self.assertEqual(json.load(f)["ens"]["models"], ["ncep_gefs_seamless"])
        C.update(self.work, at(2026, 12, 14, 19), state, [], [], net)
        self.assertEqual(len([u for u in net.calls if "ensemble-api" in u]), 6, "a failed fetch waits an hour")

    def test_ensemble_scored_beside_the_wind_rule(self):
        issued = datetime.date(2026, 12, 14)
        h0 = at(2026, 12, 14, 6)
        # [deg, kt, planes, the wind rule's chance, the ensemble's]
        kept = {h0: [0, 3, 1.0, 0.3, 0.9], h0 + 3600: [0, 3, 1.0, 0.3, 0.8], h0 + 7200: [0, 3, 1.0, 0.3, 0.2],
                h0 + 6 * 86400: [0, 3, 1.0, 0.4, 0.95], h0 + 6 * 86400 + 3600: [0, 3, 1.0, 0.4, None]}
        forecasts = {issued.isoformat(): {"issued": h0 + 300, "hours": {str(h): v for h, v in kept.items()}}}
        records = {h0: ["S", 9, 7, 0], h0 + 3600: ["S", 9, 7, 0], h0 + 7200: ["N", 9, 0, 0],
                   h0 + 6 * 86400: ["S", 9, 7, 0], h0 + 6 * 86400 + 3600: ["S", 9, 7, 0]}
        s = C.score(forecasts, records, at(2026, 12, 21))
        e = {x["lead"]: x for x in s["ensemble"]}
        self.assertEqual(e[0], {"lead": 0, "hours": 3, "right": 1.0, "right_wind": 0.333, "sure": 0.833,
                                "said_south": 0.633, "was_south": 0.667})
        self.assertEqual(e[6]["hours"], 1, "an hour kept without the ensemble is left out of its record")
        self.assertEqual({x["from"]: (x["hours"], x["was_south"]) for x in s["ens_calibration"]},
                         {0.2: (1, 0.0), 0.8: (1, 1.0), 0.9: (2, 1.0)})
        self.assertEqual({x["lead"]: x["hours"] for x in s["direction"]}, {0: 3, 6: 2}, "the wind rule's own record as before")

    def test_record_by_days_ahead(self):
        issued = datetime.date(2026, 10, 20)
        hours = range(at(2026, 10, 20, 6), at(2026, 10, 23), 3600)
        forecasts = {issued.isoformat(): {"issued": at(2026, 10, 20, 6, 5), "hours": {str(h): [180, 10, 2.0] for h in hours}}}
        records = {h: ["S", 3, 3, 0] for h in hours if h != at(2026, 10, 22, 20)}    # one hour not counted
        s = C.score(forecasts, records, at(2026, 10, 23, 9))
        by = {x["lead"]: x for x in s["by_lead"]}
        self.assertEqual({k: v["blocks"] for k, v in by.items()}, {0: 3, 1: 4, 2: 3})
        self.assertEqual(by[1]["median_err"], 6.0)               # 12 forecast, 18 came
        self.assertEqual((by[1]["median_forecast"], by[1]["median_actual"]), (12.0, 18))
        self.assertEqual(C.score(forecasts, records, at(2026, 12, 1))["forecasts"], 0, "only the last 28 days")

    def test_direction_by_days_ahead(self):
        # owner, 11-20: "are you keeping track of what was expected and what actually happened?"
        issued = datetime.date(2026, 11, 20)
        h0 = at(2026, 11, 20, 6)
        said = {h0: 0.9, h0 + 3600: 0.2, h0 + 7200: 0.5, h0 + 10800: 0.7, h0 + 86400: 0.1}
        forecasts = {issued.isoformat(): {"issued": h0 + 300, "hours": {str(h): [180, 10, 2.0, p] for h, p in said.items()}},
                     "2026-11-19": {"issued": h0 - 86400, "hours": {str(h0): [180, 10, 2.0]}}}   # kept before 11-20: no chance
        records = {h0: ["S", 9, 7, 0], h0 + 3600: ["N", 9, 0, 0], h0 + 7200: ["S", 9, 7, 0],
                   h0 + 10800: ["M", 9, 3, 0], h0 + 86400: ["S", 9, 7, 0]}
        d = {x["lead"]: x for x in C.score(forecasts, records, at(2026, 11, 22))["direction"]}
        # same day: right, right, half (0.5), and the changeover hour left out
        self.assertEqual(d[0], {"lead": 0, "hours": 3, "right": 0.833, "said_south": 0.533, "was_south": 0.667})
        self.assertEqual(d[1], {"lead": 1, "hours": 1, "right": 0.0, "said_south": 0.1, "was_south": 1.0})
        self.assertEqual(set(d), {0, 1})

    def test_blocks_on_clock_change_days(self):
        self.assertEqual(len(C.block_hours(datetime.date(2026, 10, 20), 0)), 6)
        self.assertEqual(len(C.block_hours(datetime.date(2026, 11, 1), 0)), 7)
        self.assertEqual(len(C.block_hours(datetime.date(2027, 3, 14), 0)), 5)
        self.assertEqual(len(C.block_hours(datetime.date(2026, 10, 20), 3)), 6)

    def test_usual_landings_like_the_page(self):
        path = os.path.join(self.tmp, "busy.json")
        busy_json(path, datetime.date(2026, 10, 5), days=3, per_quarter=2)       # Mon-Wed only
        with open(path) as f:
            u = C.usual_landings(json.load(f))
        self.assertEqual(u[0][0], 8.0)
        self.assertEqual(u[5][0], 8.0, "a weekday with no whole day takes every day's average")
        self.assertIsNone(C.usual_landings({"complete_days": [], "days": {}}))


if __name__ == "__main__":
    unittest.main()
