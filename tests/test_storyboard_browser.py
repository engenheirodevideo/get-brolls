"""The Storyboard page in a real browser: decide, undo, reload and save, with the page that `render` writes.

One headless Chrome, Chromium or Edge that is already installed serves the whole file, with an empty profile, no access
to the internet and a time limit per step. It opens a driver page of the local server, which loads the Storyboard in a
frame of the size that the test asks for, runs the test's steps in it and sends back what they return. Saving goes
through the real `serve` handler, into the project.

Without a browser the file is skipped. `GB_TEST_BROWSER` points to another executable, and
`GB_REQUIRE_BROWSER_TESTS=1` (a CI job that has one) turns the skip into a failure.
"""

import json
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import SimpleHTTPRequestHandler
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT

from getbrolls import bootstrap_steps, review, serve
from getbrolls.candidate_commands import mark_rejected
from getbrolls.ledger import Ledger
from getbrolls.models import approve, candidate, set_segment
from getbrolls.rendering import render
from getbrolls.review import import_review

REQUIRED = os.environ.get("GB_REQUIRE_BROWSER_TESTS") == "1"
START_LIMIT_S = 60
STEP_LIMIT_S = 30
SHOTS = ("one", "two", "three", "four")

DRIVER = r"""<!doctype html><meta charset="utf-8"><title>driver</title><iframe style="border:0"></iframe><script>
const frame = document.querySelector("iframe");
const page = {
  downloads: [],
  get win() { return frame.contentWindow; },
  get doc() { return frame.contentDocument; },
  one: (selector) => page.doc.querySelector(selector),
  all: (selector) => [...page.doc.querySelectorAll(selector)],
  tick: () => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))),
  async load() {
    await new Promise((done) => {
      frame.onload = done;
      frame.src = `/review.html?${Math.random()}`;
    });
    // The download is only written down: no file leaves the browser.
    page.win.HTMLAnchorElement.prototype.click = function () { page.downloads.push(this.download); };
    await page.tick();
  },
  click(target, detail = 1) {
    const element = typeof target === "string" ? page.one(target) : target;
    if (!element || element.disabled) throw new Error(`nothing to click: ${target}`);
    element.dispatchEvent(new page.win.MouseEvent("click", { bubbles: true, cancelable: true, detail }));
  },
  press(key) {
    page.doc.activeElement.dispatchEvent(
      new page.win.KeyboardEvent("keydown", { key, bubbles: true, cancelable: true }),
    );
  },
  type(selector, text) {
    const field = page.one(selector);
    field.focus();
    field.value = text;
    field.dispatchEvent(new page.win.Event("input", { bubbles: true }));
  },
  async open(index) {
    // While a shot is being drawn the selector is out of the page.
    await page.tick();
    page.one("#select").value = String(index);
    page.one("#select").dispatchEvent(new page.win.Event("change", { bubbles: true }));
    await page.tick();
  },
  card: (index, state) => page.all(`[data-card-decision="${state}"]`)[index],
  states: () => page.all(".status-tag").map((tag) => tag.dataset.state),
  shown: (selector) => page.one(selector).getClientRects().length > 0,
  text: (selector) => page.one(selector).textContent,
  stored: () => Object.values(JSON.parse(localStorage.getItem(localStorage.key(0)) || "{}")),
  async until(check) {
    for (let left = 200; left > 0; left--) {
      if (check()) return;
      await new Promise((done) => setTimeout(done, 25));
    }
    throw new Error(`never happened: ${check}`);
  },
};
(async () => {
  for (;;) {
    const job = await (await fetch("/__job")).json();
    let answer;
    try {
      if (!job.same_tab) {
        localStorage.clear();
        page.downloads.length = 0;
        frame.style.width = `${job.width}px`;
        frame.style.height = `${job.height}px`;
        await page.load();
      }
      const steps = new (async () => {}).constructor("page", job.steps);
      answer = { value: (await steps(page)) ?? null };
    } catch (error) {
      answer = { error: String(error.stack || error) };
    }
    await fetch("/__answer", { method: "POST", body: JSON.stringify(answer) });
  }
})();
</script>"""


def find_browser():
    """An installed Chrome, Chromium or Edge, or `None`. Nothing is downloaded."""
    pinned = os.environ.get("GB_TEST_BROWSER")
    if pinned:
        return pinned
    names = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome", "msedge")
    for name in names:
        if found := shutil.which(name):
            return found
    folders = [
        Path(os.environ[key]) for key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA") if key in os.environ
    ]
    places = [
        Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
        *(folder / "Google/Chrome/Application/chrome.exe" for folder in folders),
        *(folder / "Microsoft/Edge/Application/msedge.exe" for folder in folders),
    ]
    return next((str(place) for place in places if place.is_file()), None)


class DriverHandler(serve._NoCacheHandler):
    """The real handler of `serve`, plus the driver page and the two addresses it talks to."""

    jobs: queue.Queue = queue.Queue()
    answers: queue.Queue = queue.Queue()

    def end_headers(self):
        # The headers of `serve` refuse the frame that the driver needs.
        SimpleHTTPRequestHandler.end_headers(self)

    def send_head(self):
        if self.path == "/__driver":
            return self._head_file(200, "text/html; charset=utf-8", DRIVER.encode("utf-8"))
        if self.path == "/__job":
            return self._head_file(200, "application/json", json.dumps(self.jobs.get()).encode("utf-8"))
        return super().send_head()

    def do_POST(self):  # noqa: N802 - name that `http.server` calls
        if self.path != "/__answer":
            super().do_POST()
            return
        self.answers.put(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self._send_headers(204, "application/json", b"")


def new_project(folder):
    """A project with four shots that have a range and a picture, and its Storyboard page."""
    shutil.rmtree(folder / "brolls", ignore_errors=True)
    ledger = Ledger(folder)
    previews = ledger.root / "previews"
    previews.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "assets" / "brand-logo.png", previews / "shot.png")
    for name in SHOTS:
        c = candidate("local", name, f"Shot {name}")
        set_segment(c, 0, 2)
        c["preview"]["poster_path"] = "previews/shot.png"
        ledger.add(c)
    render(ledger)
    return ledger


def give_up(reason):
    """Skip the file, or fail where a browser is required."""
    if REQUIRED:
        raise AssertionError(f"GB_REQUIRE_BROWSER_TESTS=1, but the page could not be tested: {reason}")
    raise unittest.SkipTest(reason)


def start_browser(executable, profile, address):
    """The browser on `address`, headless, with an empty profile and without the internet."""
    return subprocess.Popen(
        [
            executable,
            "--headless=new",
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--no-default-browser-check",
            "--use-mock-keychain",
            "--password-store=basic",
            "--disable-extensions",
            "--disable-background-networking",
            "--disable-component-update",
            "--disable-sync",
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
            "--window-size=1400,1000",
            address,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        # Its own group: a page process can outlive the browser that started it, and the whole group is ended.
        start_new_session=os.name != "nt",
    )


def setUpModule():  # pylint: disable=invalid-name  # name that unittest looks for
    """One server and one browser for the whole file: starting the browser is the slow part."""
    executable = find_browser()
    if executable is None:
        give_up("no Chrome, Chromium or Edge was found")
    base = Path(tempfile.mkdtemp(prefix="gb-browser-")).resolve()
    unittest.addModuleCleanup(shutil.rmtree, base, ignore_errors=True)
    BrowserCase.folder = base / "project"
    new_project(BrowserCase.folder)
    with patch.object(serve, "_NoCacheHandler", DriverHandler):
        server, port = serve.start(BrowserCase.folder, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    unittest.addModuleCleanup(server.server_close)
    unittest.addModuleCleanup(server.shutdown)
    process = start_browser(executable, base / "profile", f"http://127.0.0.1:{port}/__driver")
    unittest.addModuleCleanup(bootstrap_steps._kill_tree, process)
    DriverHandler.jobs.put({"steps": "", "width": 800, "height": 600})
    deadline = time.monotonic() + START_LIMIT_S
    while DriverHandler.answers.empty():
        if process.poll() is not None or time.monotonic() > deadline:
            give_up("the browser did not open the page")
        time.sleep(0.05)
    DriverHandler.answers.get()


class BrowserCase(unittest.TestCase):
    """Each test gets a new project and an empty browser storage."""

    folder: Path

    def setUp(self):
        self.ledger = new_project(self.folder)

    def steps(self, steps, width=1200, height=900, same_tab=False):
        """Run the JavaScript `steps` in the page, in a window of this size, and return what they return.

        `same_tab` goes on with the page of the previous call, as it was left."""
        DriverHandler.jobs.put({"steps": steps, "width": width, "height": height, "same_tab": same_tab})
        try:
            answer = DriverHandler.answers.get(timeout=STEP_LIMIT_S)
        except queue.Empty:
            self.fail(f"the page gave no answer in {STEP_LIMIT_S} s")
        self.assertNotIn("error", answer, answer.get("error"))
        return answer["value"]


class DecisionTests(BrowserCase):
    def test_the_bar_records_each_decision_and_opens_the_next_pending_shot(self):
        seen = self.steps("""
            const opened = [page.one("#select").value];
            page.click('[data-decision="approved"]');
            await page.tick();
            opened.push(page.one("#select").value);
            page.press("r");
            await page.tick();
            opened.push(page.one("#select").value);
            page.click('[data-decision="changes"]');
            const refused = page.one(".confirm-review").disabled;
            page.type("[data-comment]", "Another angle");
            page.click(".confirm-review");
            await page.tick();
            opened.push(page.one("#select").value);
            page.click('[data-decision="changes"]');
            page.click("[data-alternative]");
            page.type("[data-comment]", "Another video");
            page.type("[data-suggestion]", "https://example.com/better");
            page.click(".confirm-review");
            return { opened, refused, states: page.states(), summary: page.text("[data-summary]") };
        """)
        self.assertEqual(["0", "1", "2", "3"], seen["opened"])
        self.assertTrue(seen["refused"])
        self.assertEqual(["approved", "rejected", "changes", "alternative"], seen["states"])
        self.assertEqual("4 of 4 decided · 1 approved · 2 with changes · 1 rejected", seen["summary"])

    def test_the_decisions_and_the_comments_are_still_there_after_a_reload(self):
        seen = self.steps("""
            page.click('[data-decision="approved"]');
            page.click('[data-decision="changes"]');
            page.type("[data-comment]", "Another angle");
            page.click(".confirm-review");
            const before = page.states();
            await page.load();
            await page.open(1);
            return { before, after: page.states(), comment: page.one("[data-comment]").value };
        """)
        self.assertEqual(["approved", "changes", "pending", "pending"], seen["before"])
        self.assertEqual(seen["before"], seen["after"])
        self.assertEqual("Another angle", seen["comment"])

    def test_a_card_records_the_decision_of_its_own_shot(self):
        seen = self.steps("""
            page.click(page.card(2, "approved"));
            page.click(page.card(3, "rejected"));
            const quick = page.states();
            page.click(page.card(3, "rejected"));
            const undone = page.states();
            page.click(page.card(1, "changes"));
            await page.tick();
            const opened = page.one("#select").value;
            page.type("[data-comment]", "Another angle");
            page.click(".confirm-review");
            return { quick, undone, opened, states: page.states() };
        """)
        self.assertEqual(["pending", "pending", "approved", "rejected"], seen["quick"])
        self.assertEqual(["pending", "pending", "approved", "pending"], seen["undone"])
        self.assertEqual("1", seen["opened"])
        self.assertEqual(["pending", "changes", "approved", "pending"], seen["states"])

    def test_undo_takes_back_the_last_decision_and_returns_to_its_shot(self):
        for how in ('page.click("#undo-decision")', 'page.press("z")'):
            with self.subTest(how):
                seen = self.steps(f"""
                    page.click('[data-decision="approved"]');
                    page.click('[data-decision="rejected"]');
                    await page.tick();
                    {how};
                    await page.tick();
                    return {{ states: page.states(), opened: page.one("#select").value,
                              button: page.one("#undo-decision").hidden }};
                """)
                self.assertEqual(["approved", "pending", "pending", "pending"], seen["states"])
                self.assertEqual("1", seen["opened"])
                self.assertTrue(seen["button"])

    def test_a_double_click_on_a_card_decides_once(self):
        seen = self.steps("""
            for (const [index, state] of [[2, "approved"], [3, "rejected"]]) {
              page.click(page.card(index, state), 1);
              page.click(page.card(index, state), 2);
            }
            return { states: page.states(), last: page.text(".last-decision [role=status]") };
        """)
        self.assertEqual(["pending", "pending", "approved", "rejected"], seen["states"])
        self.assertEqual("Rejected: Shot four", seen["last"])

    def test_undo_keeps_a_comment_written_after_the_decision(self):
        seen = self.steps("""
            for (const index of [0, 1, 2]) page.click(page.card(index, "approved"));
            await page.open(3);
            page.click('[data-decision="approved"]');
            page.click(".comment-toggle");
            page.type("[data-comment]", "Trim the end");
            page.click("#undo-decision");
            await page.tick();
            return { state: page.states()[3], comment: page.one("[data-comment]").value,
                     stored: page.stored()[3].comment };
        """)
        self.assertEqual({"state": "pending", "comment": "Trim the end", "stored": "Trim the end"}, seen)


class SaveTests(BrowserCase):
    def saved(self):
        files = sorted((self.ledger.root / "reviews").glob("*.json"))
        self.assertEqual(1, len(files))
        return json.loads(files[0].read_text(encoding="utf-8"))

    def test_save_writes_every_decision_into_the_project_and_the_import_accepts_it(self):
        seen = self.steps("""
            page.click('[data-decision="approved"]');
            page.click('[data-decision="rejected"]');
            page.click('[data-decision="changes"]');
            page.click("[data-alternative]");
            page.type("[data-comment]", "Another video");
            page.type("[data-suggestion]", "https://example.com/better");
            page.click(".confirm-review");
            const { project, items } = page.win.GETBROLLS_REVIEW;
            page.click("#export-review");
            await page.until(() => page.text(".export-done"));
            return { project, items, done: page.text(".export-done"), downloads: page.downloads };
        """)
        self.assertIn("Decisions saved in the project", seen["done"])
        self.assertEqual([], seen["downloads"])
        body = self.saved()
        self.assertEqual({"type", "templateVersion", "project", "items", "exportedAt"}, set(body))
        self.assertEqual(("getbrolls-review", seen["project"]), (body["type"], body["project"]))
        decided = [("approved", "", ""), ("rejected", "", "")]
        decided += [("alternative", "Another video", "https://example.com/better"), ("pending", "", "")]
        self.assertEqual(decided, [(row["state"], row["comment"], row["suggestion"]) for row in body["items"]])
        # Everything else in each row is what the page received, the signature and the epoch included.
        fields = {"state", "comment", "suggestion", "updatedAt"}
        received, sent = (
            [{key: value for key, value in row.items() if key not in fields} for row in rows]
            for rows in (seen["items"], body["items"])
        )
        self.assertEqual(received, sent)
        result = import_review(Ledger(self.folder), None, "reviewer")
        # The fourth shot was left pending: that is not a decision.
        self.assertEqual((3, 1, []), (result["imported"], result["unchanged"], result["skipped"]))
        states = [c["approval"]["status"] for c in Ledger(self.folder).data["items"]]
        self.assertEqual(["approved", "rejected", "pending", "pending"], states)

    def test_a_save_that_the_project_cannot_take_is_downloaded(self):
        (self.ledger.root / "reviews").write_text("a file in the place of the folder", encoding="utf-8")
        seen = self.steps("""
            page.click('[data-decision="approved"]');
            page.click("#export-review");
            await page.until(() => page.downloads.length);
            return { downloads: page.downloads, status: page.text("[data-storage-status]") };
        """)
        self.assertEqual(["getbrolls-review.json"], seen["downloads"])
        self.assertIn("Could not save to the project", seen["status"])
        self.assertIn("Reason: ", seen["status"])

    def test_a_link_that_is_no_longer_asked_for_does_not_hold_the_save(self):
        seen = self.steps("""
            page.click('[data-decision="changes"]');
            page.click("[data-alternative]");
            page.type("[data-suggestion]", "example.com/no-scheme");
            page.click('[data-decision="approved"]');
            page.click("#export-review");
            await page.until(() => page.text(".export-done"));
            page.win.dispatchEvent(new page.win.Event("beforeprint"));
            return { printed: page.text(".print-notes") };
        """)
        first = self.saved()["items"][0]
        self.assertEqual(("approved", ""), (first["state"], first["suggestion"]))
        self.assertNotIn("Suggestion:", seen["printed"])

    def test_a_refused_save_names_the_shot_and_writes_nothing(self):
        seen = self.steps("""
            await page.open(1);
            page.click('[data-decision="changes"]');
            page.click("[data-alternative]");
            page.type("[data-comment]", "Another video");
            page.type("[data-suggestion]", "http://example.com/clip");
            page.click(".confirm-review");
            page.click("#export-review");
            const link = page.text("[data-storage-status]");
            await page.open(1);
            page.click(".comment-toggle");
            page.type("[data-comment]", "");
            page.click("#export-review");
            return { link, comment: page.text("[data-storage-status]"), downloads: page.downloads };
        """)
        self.assertIn("public https address", seen["link"])
        self.assertIn("Shot two", seen["link"])
        self.assertIn("still needs a note", seen["comment"])
        self.assertIn("Shot two", seen["comment"])
        self.assertEqual([], seen["downloads"])
        self.assertFalse((self.ledger.root / "reviews").exists())

    def test_ticking_another_video_on_a_confirmed_request_sends_the_link(self):
        self.steps("""
            page.click('[data-decision="changes"]');
            page.type("[data-comment]", "Another angle");
            page.click(".confirm-review");
            await page.open(0);
            page.click(".comment-toggle");
            page.click("[data-alternative]");
            page.type("[data-suggestion]", "https://example.com/better");
            page.click("#export-review");
            await page.until(() => page.text(".export-done"));
        """)
        first = self.saved()["items"][0]
        self.assertEqual(("alternative", "https://example.com/better"), (first["state"], first["suggestion"]))

    def test_the_shots_decided_after_an_import_are_saved_from_the_same_tab(self):
        save = 'page.click("#export-review"); await page.until(() => page.text(".export-done"));'
        self.steps(f"""page.click('[data-decision="approved"]'); {save}""")
        ledger = Ledger(self.folder)
        self.assertEqual([], import_review(ledger, None, "reviewer")["skipped"])
        render(ledger)
        seen = self.steps(
            f"""
            for (const index of [1, 2, 3]) page.click(page.card(index, "approved"));
            {save}
            await page.load();
            return page.states();
            """,
            same_tab=True,
        )
        self.assertEqual(["approved"] * 4, seen)
        result = import_review(Ledger(self.folder), None, "reviewer")
        self.assertEqual((3, ["local:one"]), (result["imported"], [row["id"] for row in result["skipped"]]))
        self.assertEqual({"approved"}, {c["approval"]["status"] for c in Ledger(self.folder).data["items"]})

    def test_a_decision_undone_after_the_import_is_named_and_not_passed_over(self):
        save = 'page.click("#export-review"); await page.until(() => page.text(".export-done"));'
        self.steps(f"""page.click('[data-decision="approved"]'); {save}""")
        import_review(Ledger(self.folder), None, "reviewer")
        self.steps(f"""page.click("#undo-decision"); page.click(page.card(1, "approved")); {save}""", same_tab=True)
        result = import_review(Ledger(self.folder), None, "reviewer")
        self.assertEqual(
            (1, [("local:one", "stale_epoch")]),
            (result["imported"], [(row["id"], row["reason"]) for row in result["skipped"]]),
        )


class ChatDecisionTests(BrowserCase):
    """What was decided in the chat before the page was opened."""

    def decided_in_the_chat(self):
        mark_rejected(self.ledger.get("local:two"), "wrong colors")
        approve(self.ledger.get("local:three"), "reviewer", "chat", "the scene is good")
        self.ledger.save_many("fixture", self.ledger.data["items"])
        render(self.ledger)
        return {name: Ledger(self.folder).get(f"local:{name}") for name in ("two", "three")}

    def save_one(self, before=""):
        """Approve the first shot, save, import with another name; return what the page showed before that."""
        seen = self.steps(f"""
            {before}
            const states = page.states();
            page.click('[data-decision="approved"]');
            page.click("#export-review");
            await page.until(() => page.text(".export-done"));
            return states;
        """)
        result = import_review(Ledger(self.folder), None, "reviewer-2")
        self.assertEqual((1, 3, []), (result["imported"], result["unchanged"], result["skipped"]))
        return seen

    def test_the_page_shows_it_and_saving_another_shot_leaves_it_alone(self):
        before = self.decided_in_the_chat()
        self.assertEqual(["pending", "rejected", "approved", "pending"], self.save_one())
        self.assertEqual(before, {name: Ledger(self.folder).get(f"local:{name}") for name in before})

    def test_what_a_page_of_2_6_5_left_in_the_browser_does_not_hide_a_rejection(self):
        """That page showed the shot as pending, and the browser still has it like that."""
        before = self.decided_in_the_chat()
        old = json.dumps(review._digest(review._epoch_parts(before["two"])))
        seen = self.save_one(f"""
            const key = localStorage.key(0), kept = JSON.parse(localStorage.getItem(key));
            Object.assign(kept["local:two"], {{ state: "pending", reviewEpoch: {old} }});
            localStorage.setItem(key, JSON.stringify(kept));
            await page.load();
        """)
        self.assertEqual("rejected", seen[1])
        self.assertEqual(before, {name: Ledger(self.folder).get(f"local:{name}") for name in before})


class KeyboardAndScreenReaderTests(BrowserCase):
    """Changing shots with the keyboard keeps the focus on the page, and the shot that opened is announced."""

    FOCUS = "(page.doc.activeElement.id || page.doc.activeElement.tagName)"

    def test_the_selector_keeps_the_focus_when_it_changes_the_shot(self):
        seen = self.steps(f"""
            page.one("#select").focus();
            await page.open(2);
            return {{ focus: {self.FOCUS}, said: page.text("#opened-shot") }};
        """)
        self.assertEqual({"focus": "select", "said": "3 of 4 · Shot three"}, seen)

    def test_a_gallery_card_takes_the_focus_up_to_the_selector(self):
        seen = self.steps(f"""
            const card = page.all(".shot")[3];
            card.focus();
            page.click(card);
            await page.tick();
            return {{ focus: {self.FOCUS}, said: page.text("#opened-shot") }};
        """)
        self.assertEqual({"focus": "select", "said": "4 of 4 · Shot four"}, seen)

    def test_an_arrow_that_reaches_the_end_leaves_the_focus_on_the_decision(self):
        for button, way in (("next", (2, 3)), ("prev", (1, 0))):
            with self.subTest(button):
                seen = self.steps(f"""
                    await page.open({way[0]});
                    page.one("#{button}").focus();
                    page.click("#{button}");
                    await page.tick();
                    return {{ opened: page.one("#select").value, focus: {self.FOCUS},
                              heading: page.doc.activeElement === page.one(".review-panel h2") }};
                """)
                self.assertEqual({"opened": str(way[1]), "focus": "H2", "heading": True}, seen)

    def test_a_shortcut_or_undo_that_changes_the_shot_leaves_the_focus_on_its_decision(self):
        approve = """page.click('[data-decision="approved"]'); await page.tick();"""
        for name, before, control, act, opened in (
            ("arrow key", "", '[data-decision="approved"]', 'page.press("ArrowRight")', "1"),
            ("next pending", "", '[data-decision="approved"]', 'page.press("n")', "1"),
            ("arrow key after a decision", approve, ".review-panel h2", 'page.press("ArrowRight")', "2"),
            ("undo", approve, "#undo-decision", 'page.click("#undo-decision")', "0"),
        ):
            with self.subTest(name):
                seen = self.steps(f"""
                    {before}
                    page.one('{control}').focus();
                    {act};
                    await page.tick();
                    return {{ opened: page.one("#select").value,
                              heading: page.doc.activeElement === page.one(".review-panel h2") }};
                """)
                self.assertEqual({"opened": opened, "heading": True}, seen)

    def test_asking_for_changes_on_a_card_keeps_the_focus_on_the_comment(self):
        seen = self.steps(f"""
            page.click('[data-decision="approved"]');
            await page.tick();
            const before = {self.FOCUS};
            page.click(page.card(2, "changes"));
            await page.tick();
            return {{ before, comment: page.doc.activeElement === page.one("[data-comment]") }};
        """)
        self.assertEqual({"before": "H2", "comment": True}, seen)

    def test_an_arrow_in_the_middle_keeps_the_focus_and_says_the_shot(self):
        seen = self.steps(f"""
            page.one("#next").focus();
            page.click("#next");
            await page.tick();
            return {{ focus: {self.FOCUS}, said: page.text("#opened-shot"),
                      role: page.one("#opened-shot").getAttribute("role") }};
        """)
        self.assertEqual({"focus": "next", "said": "2 of 4 · Shot two", "role": "status"}, seen)

    def test_next_pending_says_the_shot_and_a_decision_leaves_it_to_the_heading(self):
        seen = self.steps(f"""
            const before = page.text("#opened-shot");
            page.click("#next-pending");
            await page.tick();
            const skipped = page.text("#opened-shot");
            page.click('[data-decision="approved"]');
            await page.tick();
            return {{ before, skipped, decided: page.text("#opened-shot"), focus: {self.FOCUS} }};
        """)
        self.assertEqual({"before": "", "skipped": "2 of 4 · Shot two", "decided": "", "focus": "H2"}, seen)


class NarrowWindowTests(BrowserCase):
    """Up to 650 px the routine hint gives its room to the shot; what stops a save is always on the screen."""

    STATUS = '{ text: page.text("[data-storage-status]"), shown: page.shown("[data-storage-status]") }'

    def test_the_reason_of_a_refused_save_shows_at_every_width_and_leaves_with_the_next_change(self):
        for width, hint in ((375, False), (640, False), (1000, True)):
            with self.subTest(width=width):
                seen = self.steps(
                    f"""
                    page.click('[data-decision="changes"]');
                    page.click("[data-alternative]");
                    page.type("[data-comment]", "Another video");
                    page.type("[data-suggestion]", "http://example.com/clip");
                    page.click(".confirm-review");
                    const hint = {self.STATUS};
                    page.click("#export-review");
                    const refused = {self.STATUS};
                    page.click(page.card(2, "approved"));
                    return {{ hint, refused, after: {self.STATUS} }};
                    """,
                    width=width,
                    height=667,
                )
                self.assertIn("public https address", seen["refused"]["text"])
                self.assertTrue(seen["refused"]["shown"])
                self.assertEqual((hint, hint), (seen["hint"]["shown"], seen["after"]["shown"]))

    def test_the_server_reason_and_a_tab_that_cannot_store_show_on_a_phone(self):
        (self.ledger.root / "reviews").write_text("a file in the place of the folder", encoding="utf-8")
        seen = self.steps(
            f"""
            page.click('[data-decision="approved"]');
            page.click("#export-review");
            await page.until(() => page.text("[data-storage-status]").includes("Reason: "));
            const server = {self.STATUS};
            page.win.Storage.prototype.setItem = () => {{ throw new Error("full"); }};
            page.click('[data-decision="approved"]');
            return {{ server, storage: {self.STATUS} }};
            """,
            width=375,
            height=667,
        )
        self.assertTrue(seen["server"]["shown"])
        self.assertIn("cannot keep your choices", seen["storage"]["text"])
        self.assertTrue(seen["storage"]["shown"])

    def test_the_end_of_the_review_still_shows_what_to_do_next_on_a_phone(self):
        seen = self.steps(
            f"""
            for (const index of [0, 1, 2, 3]) page.click(page.card(index, "approved"));
            return {self.STATUS};
            """,
            width=375,
            height=667,
        )
        self.assertEqual((True, True), ("Everything is decided" in seen["text"], seen["shown"]))


class ZoomedWindowTests(BrowserCase):
    """A page zoomed to 400% on a laptop has a window of 320 x 256: the bars must leave room for the shot."""

    def test_in_a_short_window_the_bars_leave_the_shot_and_the_comment_visible(self):
        for width, height in ((320, 256), (640, 360)):
            with self.subTest(width=width, height=height):
                seen = self.steps(
                    """
                    const viewer = page.one("#viewer");
                    viewer.scrollIntoView({ block: "start" });
                    await page.tick();
                    let free = 0;
                    for (let y = 0; y < page.win.innerHeight; y++)
                      if (viewer.contains(page.doc.elementFromPoint(page.win.innerWidth / 2, y))) free++;
                    page.click('[data-decision="changes"]');
                    await page.tick();
                    const comment = page.one("[data-comment]").getBoundingClientRect(),
                      bar = page.one(".review-summary").getBoundingClientRect();
                    const covered = bar.bottom > comment.top && bar.top < comment.bottom;
                    return { free: free / page.win.innerHeight, covered };
                    """,
                    width=width,
                    height=height,
                )
                self.assertGreater(seen["free"], 0.75)
                self.assertFalse(seen["covered"])

    def test_in_a_tall_window_the_decision_stays_at_the_bottom(self):
        bottom = self.steps("return page.one('.decision-dock').getBoundingClientRect().bottom;", height=700)
        self.assertEqual(700, bottom)

    def test_ask_for_changes_fits_in_its_button_at_every_width(self):
        for width in (320, 375, 650, 651, 700, 768, 860, 960, 961, 1024, 1200):
            with self.subTest(width=width):
                seen = self.steps(
                    """
                    const button = page.one('[data-decision="changes"]'),
                      style = page.win.getComputedStyle(button),
                      label = page.doc.createRange();
                    label.selectNodeContents(button);
                    return {
                      label: label.getBoundingClientRect().width,
                      room: button.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight),
                      overflow: page.doc.documentElement.scrollWidth - page.win.innerWidth,
                    };
                    """,
                    width=width,
                )
                # Half a pixel of slack: `clientWidth` is a rounded number.
                self.assertLessEqual(seen["label"], seen["room"] + 0.5)
                self.assertLessEqual(seen["overflow"], 0)


if __name__ == "__main__":
    unittest.main()
