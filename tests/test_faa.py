"""pi/faa.py: the FAA's airport delay status, saved when it changes (owner, 12-20: "use the FAA feed")."""
import json, os, shutil, sys, tempfile, time, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "pi"))
import faa

# the real feed as it read at 4:10 PM EST on 2026-12-20
SAMPLE = "<AIRPORT_STATUS_INFORMATION><Update_Time>Sun Dec 20 21:10:13 2026 GMT</Update_Time><Dtd_File>http://www.fly.faa.gov/AirportStatus.dtd</Dtd_File><Delay_type><Name>Ground Delay Programs</Name><Ground_Delay_List><Ground_Delay><ARPT>ASE</ARPT><Reason>airport volume</Reason><Avg>33 minutes</Avg><Max>1 hour and 50 minutes</Max></Ground_Delay></Ground_Delay_List></Delay_type><Delay_type><Name>General Arrival/Departure Delay Info</Name><Arrival_Departure_Delay_List><Delay><ARPT>SRQ</ARPT><Reason>VOL:Volume</Reason><Arrival_Departure Type=\"Departure\"><Min>16 minutes</Min><Max>30 minutes</Max><Trend>Increasing</Trend></Arrival_Departure></Delay></Arrival_Departure_Delay_List></Delay_type><Delay_type><Name>Airport Closures</Name><Airport_Closure_List><Airport><ARPT>LAX</ARPT><Reason>!LAX 05/277 LAX AD AP CLSD TO NON SKED TRANSIENT GA ACFT EXC 24HR PPR CTC ATLANTIC AVIATION 310-258-9884 OR SIGNATURE AVIATION 310-410-9605 2605271826-2705281600</Reason><Start>May 27 at 18:26 UTC.</Start><Reopen>May 28 at 16:00 UTC.</Reopen></Airport><Airport><ARPT>HNL</ARPT><Reason>!HNL 11/427 HNL AD AP CLSD TO V-22 VTOL 2611261248-2712291800</Reason><Start>Nov 26 at 12:48 UTC.</Start><Reopen>Dec 29 at 18:00 UTC.</Reopen></Airport><Airport><ARPT>SAN</ARPT><Reason>!SAN 10/004 SAN AD AP CLSD TO NON SKED TRANSIENT GA ACFT EXC PPR 619-298-7704 2610011633-2701010800</Reason><Start>Oct 01 at 16:33 UTC.</Start><Reopen>Jan 01 at 08:00 UTC.</Reopen></Airport><Airport><ARPT>LAS</ARPT><Reason>!LAS 10/160 LAS AD AP CLSD TO NON SKED TRANSIENT GA ACFT EXC 24HR PPR 702-261-7775 2610281926-2701272300</Reason><Start>Oct 28 at 19:26 UTC.</Start><Reopen>Jan 27 at 23:00 UTC.</Reopen></Airport><Airport><ARPT>HNL</ARPT><Reason>!HNL 11/428 HNL AD AP CLSD TO F-35 VTOL 2611261248-2712291800</Reason><Start>Nov 26 at 12:48 UTC.</Start><Reopen>Dec 29 at 18:00 UTC.</Reopen></Airport></Airport_Closure_List></Delay_type></AIRPORT_STATUS_INFORMATION>"
STOP = SAMPLE.replace("<Delay_type><Name>Airport Closures</Name>",
                      "<Delay_type><Name>Ground Stop Programs</Name><Ground_Stop_List><Program><ARPT>IAD</ARPT>"
                      "<Reason>thunderstorms</Reason><End_Time>5:30 pm EST</End_Time></Program></Ground_Stop_List>"
                      "</Delay_type><Delay_type><Name>Airport Closures</Name>")


class FAA(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.state = os.path.join(self.tmp, "faa")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def lines(self):
        out = []
        for n in sorted(os.listdir(self.state)):
            with open(os.path.join(self.state, n)) as f:
                out += [json.loads(l) for l in f if l.strip()]
        return out

    def test_parses_the_real_feed(self):
        p = faa.parse(SAMPLE)
        self.assertEqual(p["update"], "Sun Dec 20 21:10:13 2026 GMT")
        s = p["status"]
        self.assertEqual(s["Ground Delay Programs"], [{"arpt": "ASE", "avg": "33 minutes", "max": "1 hour and 50 minutes",
                                                       "reason": "airport volume"}])
        self.assertEqual(s["General Arrival/Departure Delay Info"], [{"arpt": "SRQ", "max": "30 minutes", "min": "16 minutes",
                                                                       "reason": "VOL:Volume", "trend": "Increasing",
                                                                       "type": "Departure"}])
        closed = s["Airport Closures"]
        self.assertIn("LAX", [c["arpt"] for c in closed])
        self.assertTrue(all(len(c["reason"]) <= faa.CLOSURE_REASON_CHARS for c in closed))
        self.assertEqual(faa.parse(STOP)["status"]["Ground Stop Programs"],
                         [{"arpt": "IAD", "end_time": "5:30 pm EST", "reason": "thunderstorms"}])

    def test_a_line_only_when_the_status_changes(self):
        t = 1797800000
        feed = {"body": SAMPLE}
        fetch = lambda url: feed["body"]
        faa.update(self.state, t, fetch)
        faa.update(self.state, t + 900, fetch)              # the same: nothing written
        self.assertEqual(len(self.lines()), 1)
        feed["body"] = STOP
        cur = faa.update(self.state, t + 1800, fetch)
        self.assertEqual(cur["status"]["Ground Stop Programs"][0]["arpt"], "IAD")
        self.assertEqual([l["t"] for l in self.lines()], [t, t + 1800])

    def test_a_failure_is_written_once_and_the_status_after_it(self):
        t = 1797800000
        def down(url):
            raise OSError("Temporary failure in name resolution")
        faa.update(self.state, t, lambda url: SAMPLE)
        self.assertIsNone(faa.update(self.state, t + 900, down))
        faa.update(self.state, t + 1800, down)
        faa.update(self.state, t + 2700, lambda url: SAMPLE)   # back, unchanged: written, so the gap ends
        ls = self.lines()
        self.assertEqual([("error" in l, l["t"]) for l in ls], [(False, t), (True, t + 900), (False, t + 2700)])

    def test_a_file_per_local_day_and_30_days_published(self):
        work = os.path.join(self.tmp, "publish")
        now = time.time()
        for d in (0, 1, 31, 40):                             # days ago
            os.makedirs(self.state, exist_ok=True)
            day = faa._day(now - d * 86400)
            with open(os.path.join(self.state, day + ".jsonl"), "w") as f:
                f.write('{"t":1}\n')
        os.makedirs(os.path.join(work, "faa"))
        with open(os.path.join(work, "faa", "2001-01-01.jsonl"), "w") as f:
            f.write("old")
        names = faa.publish(self.state, work, now)
        self.assertEqual(names, sorted([faa._day(now) + ".jsonl", faa._day(now - 86400) + ".jsonl"]))
        self.assertEqual(sorted(os.listdir(os.path.join(work, "faa"))), names)

    def test_the_publisher_saves_it_and_puts_the_status_in_live_json(self):
        import fixture as F
        import publish
        old = faa.get
        faa.get = lambda url, timeout=30: STOP
        try:
            index = {}
            publish.update_faa(index, time.time())
        finally:
            faa.get = old
        self.assertEqual(index["faa"]["status"]["Ground Stop Programs"][0]["arpt"], "IAD")
        self.assertTrue(os.listdir(os.path.join(F.WORK, "faa")), "published under faa/")
        # a failed fetch never stops the map
        faa.get = lambda url, timeout=30: (_ for _ in ()).throw(OSError("down"))
        try:
            index = {}
            publish.update_faa(index, time.time())
        finally:
            faa.get = old
        self.assertNotIn("faa", index)


if __name__ == "__main__":
    unittest.main()
