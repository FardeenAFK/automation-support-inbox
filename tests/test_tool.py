"""End-to-end checks. Run:  python3 -m unittest discover tests"""
import json, os, shutil, subprocess, sys, tempfile, threading, unittest, urllib.error, urllib.request
from http.server import ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
EXPECT = ["queue.html", "routing.csv", "drafts/3-marcus-bell.eml", "drafts/12-priya-nair.eml"]
BOM = b"\xef\xbb\xbf"


class ToolTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.inp, self.out = os.path.join(self.tmp, "in"), os.path.join(self.tmp, "out")
        shutil.copytree(os.path.join(ROOT, "sample"), self.inp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_tool(self, *args):
        return subprocess.run([sys.executable, os.path.join(ROOT, "run.py"), *args], capture_output=True, text=True,
                              env=dict(os.environ, AFK_INPUT=self.inp, AFK_OUT=self.out))

    def edit(self, name, change):
        p = os.path.join(self.inp, name)
        text = change(open(p, encoding="utf-8").read())
        open(p, "w", encoding="utf-8").write(text)

    def outside(self):
        """Files written anywhere in the temp folder other than the input and output folders."""
        return [n for n in os.listdir(self.tmp) if n not in ("in", "out")]

    def test_makes_every_output(self):
        r = self.run_tool()
        self.assertEqual(r.returncode, 0, r.stderr)
        for f in EXPECT:
            p = os.path.join(self.out, f)
            self.assertTrue(os.path.isfile(p), f + " was not made")
            self.assertGreater(os.path.getsize(p), 20, f + " is empty")

    def test_second_run_is_safe(self):
        self.assertEqual(self.run_tool().returncode, 0)
        r = self.run_tool()
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_excel_export_with_hidden_marker(self):
        for d, _, names in os.walk(self.inp):
            for n in names:
                p = os.path.join(d, n)
                data = open(p, "rb").read()
                open(p, "wb").write(BOM + data.replace(b"\n", b"\r\n"))
        r = self.run_tool()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for f in EXPECT:
            self.assertTrue(os.path.isfile(os.path.join(self.out, f)), f + " was not made from an Excel-style file")

    def test_never_shows_a_wall_of_code(self):
        for d, _, names in os.walk(self.inp):                    # cut every input file in half
            for n in names:
                p = os.path.join(d, n)
                data = open(p, "rb").read()
                open(p, "wb").write(data[:len(data) // 2])
        r = self.run_tool()
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertEqual(self.outside(), [])

    def test_nothing_is_sent_without_a_mail_account(self):
        self.run_tool()
        env = {k: v for k, v in os.environ.items() if not k.startswith("SMTP_")}
        r = subprocess.run([sys.executable, os.path.join(ROOT, "send.py")], capture_output=True, text=True, env=dict(env, AFK_OUT=self.out))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("emails sent", r.stdout)

    def test_screen_runs_the_tool(self):
        import ui
        ui.reset()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), ui.make_handler({"title": "t", "tagline": "g", "steps": []}))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = "http://127.0.0.1:%d" % srv.server_address[1]
        try:
            self.assertIn(b"Run the automation", urllib.request.urlopen(base + "/").read())
            self.assertTrue(json.load(urllib.request.urlopen(base + "/api/state"))["inputs"])
            res = json.load(urllib.request.urlopen(urllib.request.Request(base + "/api/run", data=b"{}", method="POST")))
            self.assertTrue(res["ok"], res["log"])
            made = [x["path"] for x in res["files"]]
            for f in EXPECT:
                self.assertIn(f, made)
            with self.assertRaises(urllib.error.HTTPError):                 # the screen only serves its own results
                urllib.request.urlopen(base + "/out/%2e%2e/%2e%2e/run.py")
            with self.assertRaises(urllib.error.HTTPError):                 # another website may not press Run
                urllib.request.urlopen(urllib.request.Request(base + "/api/run", data=b"{}", method="POST", headers={"Origin": "https://evil.example"}))
        finally:
            srv.shutdown()
            srv.server_close()
            shutil.rmtree(os.path.join(ROOT, "work"), ignore_errors=True)

    # ---- what this tool must get right ----
    WANT = {"01-bill-higher.txt": ("Billing", "draft for approval"), "02-no-power.txt": ("Power cut", "needs a person"),
            "03-moving-home.txt": ("Moving home", "draft for approval"), "04-cancel.txt": ("Cancelling", "draft for approval"),
            "05-direct-debit.txt": ("Direct debit", "draft for approval"), "06-complaint.txt": ("Complaint", "needs a person"),
            "07-struggling.txt": ("Paying your bill", "needs a person"), "08-refund-first.txt": ("Refund", "draft for approval"),
            "09-refund-again.txt": ("Refund", "draft for approval"), "10-offer.txt": ("Spam", "spam"),
            "11-meter.txt": ("Meter reading", "draft for approval"), "12-standing-charge.txt": ("Billing", "draft for approval"),
            "13-solar.txt": ("Other", "needs a person"), "14-spread-cost.txt": ("Paying your bill", "draft for approval")}

    def rows(self):
        import csv
        r = self.run_tool()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with open(os.path.join(self.out, "routing.csv"), encoding="utf-8", newline="") as f:
            return {row["file"]: row for row in csv.DictReader(f)}

    def drafts(self):
        from email import message_from_bytes
        folder = os.path.join(self.out, "drafts")
        found = {}
        for n in sorted(os.listdir(folder)):
            with open(os.path.join(folder, n), "rb") as f:
                found[n] = message_from_bytes(f.read())
        return found

    def draft_to(self, address):
        found = [m for m in self.drafts().values() if m["To"] == address]
        return found[0].get_payload(decode=True).decode("utf-8") if found else None

    def test_every_sample_email_gets_its_topic_and_route(self):
        rows = self.rows()
        self.assertEqual(set(rows), set(self.WANT))
        for name, (topic, route) in self.WANT.items():
            self.assertEqual((rows[name]["topic"], rows[name]["route"]), (topic, route), name)

    def test_headline_numbers_add_up(self):
        r = self.run_tool()
        self.assertEqual(r.stdout.strip().splitlines()[-1],
                         "Read 14 emails: 8 replies drafted for approval (64% of emails), 4 need a person, 1 set aside as spam; nothing was sent.")
        page = open(os.path.join(self.out, "queue.html"), encoding="utf-8").read()
        for card in ("<b>14</b><span>Emails read</span>", "<b>8</b><span>Replies drafted for approval</span>",
                     "<b>4</b><span>Need a person</span>", "<b>64%</b><span>Share drafted</span>"):
            self.assertIn(card, page)
        self.assertNotIn("<script", page.lower())
        self.assertFalse(os.path.exists(os.path.join(self.out, "problems.txt")))

    def test_regulator_and_vulnerable_go_to_a_person_even_with_a_strong_match(self):
        rows = self.rows()
        for name, word in (("06-complaint.txt", "regulator"), ("07-struggling.txt", "vulnerable")):
            self.assertGreaterEqual(float(rows[name]["confidence"]), 0.5, name)       # an article matches well ...
            self.assertEqual(rows[name]["route"], "needs a person")                   # ... and it still goes to a person
            self.assertIn(word, rows[name]["reason"])
            self.assertEqual(rows[name]["draft_file"], "")
        self.assertIsNone(self.draft_to("graham.pellow@example.com"))
        self.assertIsNone(self.draft_to("edith.marlowe@example.com"))

    def test_a_routine_email_that_names_a_lawyer_or_the_press_goes_to_a_person(self):
        self.edit("inbox/05-direct-debit.txt", lambda t: t + "\nIf not I will speak to my solicitor and the local paper.\n")
        row = self.rows()["05-direct-debit.txt"]
        self.assertEqual(row["route"], "needs a person")
        self.assertIn("a lawyer", row["reason"])
        self.assertIn("the press", row["reason"])
        self.assertIsNone(self.draft_to("lucia.ferrand@example.com"))

    def test_the_power_cut_is_the_most_urgent(self):
        rows = self.rows()
        cut = rows["02-no-power.txt"]
        self.assertEqual((cut["queue_position"], cut["urgency"]), ("1", "Urgent"))
        self.assertIn("safety", cut["reason"])
        others = [int(r["urgency_score"]) for n, r in rows.items() if n != "02-no-power.txt"]
        self.assertGreater(int(cut["urgency_score"]), max(others))
        page = open(os.path.join(self.out, "queue.html"), encoding="utf-8").read()
        self.assertLess(page.index("no power since 6am"), page.index("Formal complaint"))

    def test_two_emails_from_one_person_are_grouped_and_raise_urgency(self):
        rows = self.rows()
        a, b = rows["08-refund-first.txt"], rows["09-refund-again.txt"]
        self.assertEqual(a["queue_position"], b["queue_position"])
        self.assertEqual((a["emails_from_sender"], b["emails_from_sender"]), ("2", "2"))
        self.assertEqual(len([m for m in self.drafts().values() if m["To"] == "marcus.bell@example.com"]), 1)
        self.assertIn("more than once", self.draft_to("marcus.bell@example.com"))
        together = int(a["urgency_score"])
        os.remove(os.path.join(self.inp, "inbox", "09-refund-again.txt"))
        alone = self.rows()["08-refund-first.txt"]
        self.assertEqual(alone["emails_from_sender"], "1")
        self.assertGreater(together, int(alone["urgency_score"]))
        self.assertNotIn("more than once", self.draft_to("marcus.bell@example.com"))

    def test_spam_gets_no_draft(self):
        rows = self.rows()
        self.assertEqual((rows["10-offer.txt"]["route"], rows["10-offer.txt"]["draft_file"]), ("spam", ""))
        self.assertIsNone(self.draft_to("winners-desk@example.com"))
        self.assertEqual(len(self.drafts()), 8)
        for name, row in rows.items():                                      # a draft file exists exactly for the drafted routes
            if row["route"] == "draft for approval":
                self.assertTrue(os.path.isfile(os.path.join(self.out, row["draft_file"])), name)
            else:
                self.assertEqual(row["draft_file"], "", name)

    def test_a_customer_not_in_the_list_gets_a_neutral_greeting(self):
        self.run_tool()
        self.assertTrue(self.draft_to("anh.nguyen@example.com").startswith("Hello,\n"))
        self.assertTrue(self.draft_to("priya.nair@example.com").startswith("Hello Priya,\n"))
        self.edit("customers.csv", lambda t: "\n".join(l for l in t.split("\n") if "priya" not in l))
        self.run_tool()
        self.assertTrue(self.draft_to("priya.nair@example.com").startswith("Hello,\n"))

    def test_an_email_with_no_headers_is_listed_in_problems(self):
        open(os.path.join(self.inp, "inbox", "15-note.txt"), "w", encoding="utf-8").write("my bill is wrong, please call me\n")
        open(os.path.join(self.inp, "inbox", "16-bad-from.txt"), "w", encoding="utf-8").write("From: someone at home\nSubject: bill\n\nHello\n")
        r = self.run_tool()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        problems = open(os.path.join(self.out, "problems.txt"), encoding="utf-8").read()
        self.assertIn("15-note.txt: it has no From: line", problems)
        self.assertIn("16-bad-from.txt", problems)
        self.assertIn("2 skipped", r.stdout)
        self.assertIn("Read 14 emails", r.stdout)                            # the other emails are still handled
        self.assertEqual(len(self.drafts()), 8)

    def test_word_statistics_pick_the_right_article(self):
        import run
        from common import Problems
        library = run.Library(run.read_articles(os.path.join(self.inp, "help-articles.md"), Problems()))
        for name, title in (("05-direct-debit.txt", "Change your direct debit amount or payment date"),
                            ("11-meter.txt", "Send us a meter reading"),
                            ("04-cancel.txt", "Cancel your account or switch to another supplier")):
            m = run.read_email(os.path.join(self.inp, "inbox", name))
            ranked = library.rank(m["subject"] + " " + m["body"])
            self.assertEqual(ranked[0][1]["title"], title, name)
            self.assertGreater(ranked[0][0], ranked[1][0] + 0.1, name)       # a clear winner, not a coin toss
            self.assertEqual([s for s, _ in ranked], sorted((s for s, _ in ranked), reverse=True))
        self.assertEqual(library.rank("xylophone zebra")[0][0], 0)           # nothing in common means no confidence
        same = library.rank(" ".join(library.articles[3]["steps"]))
        self.assertEqual(same[0][1]["title"], library.articles[3]["title"])
        self.assertGreater(same[0][0], 0.8)

    def test_a_weak_match_is_never_drafted(self):
        rows = self.rows()
        solar = rows["13-solar.txt"]
        self.assertLess(float(solar["confidence"]), 0.30)
        self.assertIn("no help article matches well enough", solar["reason"])
        # a routine topic whose article has been removed has nothing to draft from, so it goes to a person
        self.edit("help-articles.md", lambda t: t[:t.index("## Moving home")] + t[t.index("## Cancel your account"):])
        moved = self.rows()["03-moving-home.txt"]
        self.assertEqual((moved["topic"], moved["route"]), ("Moving home", "needs a person"))
        self.assertIsNone(self.draft_to("hannah.whitlock@example.com"))

    def test_a_draft_only_says_what_the_article_says(self):
        import run
        from common import Problems
        articles = {a["title"]: a["steps"] for a in run.read_articles(os.path.join(self.inp, "help-articles.md"), Problems())}
        rows = self.rows()
        for name, row in rows.items():
            if row["route"] != "draft for approval":
                continue
            body = self.draft_to(row["from"])
            steps = [l.split(". ", 1)[1] for l in body.split("\n") if l[:1].isdigit()]
            self.assertEqual(steps, articles[row["article"]], name)
            rest = [l for l in body.split("\n") if l and not l[:1].isdigit()]
            self.assertEqual(len(rest), 7, name)                             # greeting, thanks, lead-in, closing line, sign-off
            for word in ("guarantee", "promise", "we will", "compensat"):
                self.assertNotIn(word, " ".join(rest).lower(), name)

    def test_text_in_an_email_can_never_run_as_code(self):
        self.edit("inbox/01-bill-higher.txt", lambda t: t.replace("Why is my bill so much higher this month?", "Bill <script>alert(1)</script> question")
                  .replace("Thanks,", "<img src=x onerror=alert(2)>"))
        self.edit("customers.csv", lambda t: t.replace("Priya Nair", "Priya <b>Nair</b>"))
        r = self.run_tool()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        page = open(os.path.join(self.out, "queue.html"), encoding="utf-8").read()
        self.assertNotIn("<script", page.lower())
        self.assertNotIn("<img", page.lower())
        self.assertNotIn("<b>Nair", page)
        self.assertIn("Bill &lt;script&gt;alert(1)&lt;/script&gt; question", page)
        for n, m in self.drafts().items():
            self.assertRegex(n, r"^\d+-[a-z0-9-]+\.eml$")
            self.assertNotIn("\n", m["Subject"])

    def test_same_input_gives_the_same_files(self):
        self.run_tool()
        first = {n: open(os.path.join(self.out, n), "rb").read() for n in ("queue.html", "routing.csv")}
        self.run_tool()
        for n, data in first.items():
            self.assertEqual(open(os.path.join(self.out, n), "rb").read(), data, n)

if __name__ == "__main__":
    unittest.main()
