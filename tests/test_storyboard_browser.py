"""The Storyboard page in a real browser: decide, undo, reload and save, with the page that `render` writes.

One headless Chrome, Chromium or Edge that is already installed serves the whole file, with an empty profile, no access
to the internet and a time limit per step. It opens a driver page of the local server, which loads the Storyboard in a
frame of the size that the test asks for, runs the test's steps in it and sends back what they return. Saving goes
through the real `serve` handler, into the project.

Without a browser the file is skipped. `GB_TEST_BROWSER` points to another executable, and
`GB_REQUIRE_BROWSER_TESTS=1` (a CI job that has one) turns the skip into a failure.
"""
# too-many-lines: one browser serves every test of the page, and starting it is the slow part.
# pylint: disable=too-many-lines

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
from getbrolls.review import import_review, latest_review_file

REQUIRED = os.environ.get("GB_REQUIRE_BROWSER_TESTS") == "1"
START_LIMIT_S = 60
STEP_LIMIT_S = 30
SHOTS = ("one", "two", "three", "four")

DRIVER = r"""<!doctype html><meta charset="utf-8"><title>driver</title><iframe style="border:0"></iframe><script>
const tab = (frame) => {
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
  // Opens the page again on a storage that something else wrote. The page that goes away cannot write over it.
  async reopen(text) {
    page.win.Storage.prototype.setItem = () => {};
    localStorage.setItem(`getbrolls-v2:${page.win.GETBROLLS_REVIEW.project}`, text);
    await page.load();
  },
  async save() {
    page.click("#export-review");
    await page.until(() => page.text(".export-done"));
    return page.text(".export-done");
  },
  // Wider than its window: something is cut, or the page moves sideways.
  spills: (selector) =>
    page.all(selector).filter((box) => {
      const { left, right } = box.getBoundingClientRect();
      return left < -1 || right > page.doc.documentElement.clientWidth + 1 || box.scrollWidth > box.clientWidth + 1;
    }).length,
};
return page;
};
const frame = document.querySelector("iframe");
const page = tab(frame);
// The same page in a second tab of the same browser.
page.beside = async () => {
  const other = document.createElement("iframe");
  other.style.cssText = frame.style.cssText;
  document.body.append(other);
  const second = tab(other);
  await second.load();
  return second;
};
(async () => {
  for (;;) {
    const job = await (await fetch("/__job")).json();
    let answer;
    try {
      if (!job.same_tab) {
        document.querySelectorAll("iframe").forEach((one) => one !== frame && one.remove());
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

    def forget_saves(self):
        """Without the files of the last subtest, the page opens again with nothing decided."""
        shutil.rmtree(self.ledger.root / "reviews")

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
        self.assertEqual(1, len(seen["downloads"]))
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

    def test_a_decision_undone_before_a_reload_is_still_named_after_the_import(self):
        save = 'page.click("#export-review"); await page.until(() => page.text(".export-done"));'
        self.steps(f"""
            page.click(page.card(0, "approved"));
            page.click(page.card(1, "approved"));
            {save}
            page.click(page.card(0, "approved"));
            await page.load();
        """)
        import_review(Ledger(self.folder), None, "reviewer")
        self.steps(f"""page.click(page.card(2, "approved")); {save}""", same_tab=True)
        result = import_review(Ledger(self.folder), None, "reviewer")
        self.assertEqual(
            (1, [("local:one", "stale_epoch"), ("local:two", "already_imported")]),
            (result["imported"], [(row["id"], row["reason"]) for row in result["skipped"]]),
        )

    def test_the_file_says_which_shots_nobody_touched(self):
        """`null` for those; nothing for what 2.6.5 kept in the browser without a time, touched or not."""
        self.steps("""
            const { id, signature, reviewEpoch } = page.win.GETBROLLS_REVIEW.items[1];
            const old = { signature, reviewEpoch, state: "pending", comment: "", suggestion: "" };
            await page.reopen(JSON.stringify({ [id]: old }));
            page.click(page.card(0, "approved"));
            await page.save();
        """)
        one, two, three, four = self.saved()["items"]
        self.assertTrue(one["updatedAt"])
        self.assertNotIn("updatedAt", two)
        self.assertEqual([None, None], [row["updatedAt"] for row in (three, four)])

    def test_each_download_has_its_own_name_and_the_page_says_that_name(self):
        (self.ledger.root / "reviews").write_text("a file in the place of the folder", encoding="utf-8")
        seen = self.steps("""
            page.click('[data-decision="approved"]');
            const said = [];
            for (const count of [1, 2, 3]) {
              page.click("#export-review");
              await page.until(() => page.downloads.length === count);
              said.push(page.text(".export-done"));
              await page.tick();
            }
            return { downloads: page.downloads, said };
        """)
        self.assertEqual(3, len(set(seen["downloads"])), seen["downloads"])
        for name, said in zip(seen["downloads"], seen["said"], strict=True):
            self.assertRegex(name, r"^getbrolls-review-\d{8}-\d{6}(-\d+)?\.json$")
            self.assertIn(f"Decisions saved to {name} (in your Downloads folder).", said)

    def test_a_request_that_is_not_confirmed_holds_the_save_and_names_the_shot(self):
        decided = """page.click(page.card(0, "approved")); await page.tick();"""
        for name, before in (("pending", ""), ("approved", decided)):
            with self.subTest(name):
                seen = self.steps(f"""
                    {before}
                    page.click('[data-decision="changes"]');
                    page.type("[data-comment]", "Another angle");
                    page.click(page.card(2, "approved"));
                    await page.open(1);
                    page.click("#export-review");
                    const alert = page.one("[data-storage-status]").hasAttribute("data-alert");
                    const refused = page.text("[data-storage-status]");
                    await page.load();
                    await page.open(0);
                    const typed = page.one("[data-comment]").value;
                    page.click(".confirm-review");
                    const done = await page.save();
                    return {{ alert, refused, typed, done }};
                """)
                self.assertTrue(seen["alert"])
                self.assertIn("The change request in the shot “Shot one” is not confirmed.", seen["refused"])
                self.assertEqual("Another angle", seen["typed"])
                self.assertNotIn("went as a comment", seen["done"])
                first = self.saved()["items"][0]
                self.assertEqual(("changes", "Another angle"), (first["state"], first["comment"]))
                self.forget_saves()

    def test_a_shot_with_the_title_of_another_one_is_named_with_its_number(self):
        for c in self.ledger.data["items"][1:3]:
            c["title"] = "Same title"
        self.ledger.save("test")
        render(self.ledger)
        seen = self.steps("""
            const refused = [];
            for (const index of [2, 3]) {
              await page.open(index);
              page.click('[data-decision="changes"]');
              page.click("#export-review");
              refused.push(page.text("[data-storage-status]"));
            }
            return refused;
        """)
        self.assertIn("in the shot “Same title” (3 of 4) is not confirmed", seen[0])
        self.assertIn("in the shot “Shot four” is not confirmed", seen[1])

    def test_a_link_typed_in_a_request_that_is_not_confirmed_also_holds_the_save(self):
        seen = self.steps("""
            page.click('[data-decision="changes"]');
            page.click("[data-alternative]");
            page.type("[data-suggestion]", "https://example.com/better");
            await page.open(2);
            page.click("#export-review");
            const refused = page.text("[data-storage-status]");
            await page.open(0);
            return { refused, link: page.one("[data-suggestion]").value, ticked: page.one("[data-alternative]").checked };
        """)
        self.assertIn("Shot one", seen["refused"])
        self.assertEqual(("https://example.com/better", True), (seen["link"], seen["ticked"]))

    def test_a_request_that_is_closed_goes_as_a_comment_and_the_page_says_so(self):
        seen = self.steps("""
            page.click('[data-decision="changes"]');
            page.type("[data-comment]", "Another angle");
            page.click(".comment-toggle");
            return { status: page.text("[data-review-status]"), done: await page.save() };
        """)
        self.assertEqual("Kept as a comment: no change was asked for.", seen["status"])
        self.assertIn("What you wrote in “Shot one” went as a comment, not as a change request.", seen["done"])
        first = self.saved()["items"][0]
        self.assertEqual(("pending", "Another angle"), (first["state"], first["comment"]))
        self.assertNotIn("asking", first)

    def test_approving_again_drops_the_open_request_and_keeps_the_approval(self):
        for name, button in (("bar", '[data-decision="approved"]'), ("card", '[data-card-decision="approved"]')):
            with self.subTest(name):
                seen = self.steps(f"""
                    page.click(page.card(0, "approved"));
                    await page.tick();
                    page.click('[data-decision="changes"]');
                    page.type("[data-comment]", "Another angle");
                    page.click('{button}');
                    await page.tick();
                    const kept = page.states()[0];
                    const done = await page.save();
                    page.click('{button}');
                    return {{ kept, done, undone: page.states()[0] }};
                """)
                self.assertEqual(("approved", "pending"), (seen["kept"], seen["undone"]))
                self.assertIn("What you wrote in “Shot one” went as a comment", seen["done"])
                self.forget_saves()

    def test_a_request_with_nothing_written_does_not_hold_the_save_from_another_shot(self):
        seen = self.steps("""
            page.click('[data-decision="changes"]');
            page.click("#export-review");
            const refused = page.text("[data-storage-status]");
            await page.open(1);
            return { refused, done: await page.save() };
        """)
        self.assertIn("Shot one", seen["refused"])
        self.assertIn("Decisions saved in the project", seen["done"])


class TwoWindowsTests(BrowserCase):
    """The same Storyboard open twice: nothing that one window saved is dropped or reversed by the other."""

    def body(self):
        """The last decisions file of the project."""
        path = latest_review_file(self.ledger.root)
        assert path is not None, "nothing was saved"
        return json.loads(path.read_text(encoding="utf-8"))

    def newest(self):
        return {row["title"]: row for row in self.body()["items"]}

    def decided(self):
        return {title: row["state"] for title, row in self.newest().items()}

    def saved_elsewhere(self, **decisions):
        """Another browser saves these decisions, on top of the last ones."""
        body = self.body()
        for row in body["items"]:
            if state := decisions.get(row["title"].removeprefix("Shot ")):
                row.update(state=state, comment="Seen elsewhere", updatedAt="2199-01-01T00:00:00.000Z")
        return serve.save_review(self.ledger.root, body)

    def test_the_last_save_has_what_both_tabs_decided(self):
        seen = self.steps("""
            const other = await page.beside();
            page.click(page.card(0, "approved"));
            page.click(page.card(1, "approved"));
            other.click(other.card(2, "rejected"));
            await page.save();
            await other.save();
            await page.load();
            return page.states();
        """)
        states = ["approved", "approved", "rejected", "pending"]
        self.assertEqual(states, seen)
        self.assertEqual(states, list(self.decided().values()))
        self.assertEqual([], import_review(Ledger(self.folder), None, "reviewer")["skipped"])

    def test_a_tab_opened_before_a_change_of_mind_never_brings_the_old_decision_back(self):
        seen = self.steps("""
            page.click(page.card(0, "approved"));
            const other = await page.beside();
            page.click(page.card(0, "rejected"));
            await page.save();
            other.click(other.card(1, "approved"));
            await other.save();
            return { first: page.states(), second: other.states() };
        """)
        self.assertEqual(["rejected", "approved", "pending", "pending"], seen["first"])
        self.assertEqual(seen["first"], seen["second"])
        self.assertEqual(seen["first"], list(self.decided().values()))

    def test_a_shot_decided_differently_in_both_tabs_waits_for_the_choice_of_the_person(self):
        for side, chosen in (("here", "approved"), ("there", "rejected")):
            with self.subTest(side):
                seen = self.steps(f"""
                    const other = await page.beside();
                    page.click(page.card(0, "approved"));
                    await page.until(() => other.states()[0] === "approved");
                    other.click(other.card(0, "rejected"));
                    await page.until(() => page.shown(".two-decisions"));
                    const question = page.text(".two-decisions p");
                    const options = page.all(".two-decisions button").map((button) => button.textContent);
                    page.click("#export-review");
                    const refused = page.text("[data-storage-status]");
                    page.click('[data-keep="{side}"]');
                    const left = page.shown(".two-decisions");
                    const focus = page.doc.activeElement.id;
                    await page.until(() => other.states()[0] === "{chosen}");
                    await page.save();
                    return {{ question, options, refused, left, focus, asked: other.shown(".two-decisions") }};
                """)
                self.assertIn("“Shot one” has two decisions", seen["question"])
                self.assertEqual(["Here: Approved", "Other tab: Rejected"], seen["options"])
                self.assertIn("Choose which decision counts in the shot “Shot one”", seen["refused"])
                self.assertEqual((False, "export-review", False), (seen["left"], seen["focus"], seen["asked"]))
                self.assertEqual(chosen, self.decided()["Shot one"])
                self.forget_saves()

    def test_a_new_decision_on_the_shot_also_answers_the_question(self):
        seen = self.steps("""
            const other = await page.beside();
            page.click(page.card(0, "approved"));
            await page.until(() => other.states()[0] === "approved");
            other.click(other.card(0, "rejected"));
            await page.until(() => page.shown(".two-decisions"));
            page.click(page.card(0, "rejected"));
            await page.tick();
            return { asked: page.shown(".two-decisions"), states: page.states() };
        """)
        self.assertEqual((False, "rejected"), (seen["asked"], seen["states"][0]))

    def test_on_a_phone_the_question_leaves_room_for_the_shot_and_its_answers_can_be_reached(self):
        # In a short window the bar leaves the top of the screen instead, so it can be as tall as it needs.
        # The letters of another system may be wider: `spaced` is about what those of Linux take.
        for width, height, most, spaced in (
            (320, 568, 0.7, "0"),
            (320, 568, 0.7, "0.06em"),
            (390, 667, 0.7, "0.06em"),
            (320, 256, 3, "0"),
        ):
            with self.subTest(width=width, height=height, spaced=spaced):
                seen = self.steps(
                    f"const spaced = {json.dumps(spaced)};"
                    """
                    const other = await page.beside();
                    const write = (tab, text) => { tab.click(".comment-toggle"); tab.type("[data-comment]", text); };
                    write(page, "Here ".repeat(60));
                    await page.until(() => other.one("[data-comment]").value);
                    write(other, "There ".repeat(60));
                    await page.until(() => page.shown(".two-decisions"));
                    page.click("#export-review");
                    page.click(".comment-toggle");
                    for (const part of page.all(".review-summary *")) part.style.letterSpacing = spaced;
                    await page.tick();
                    const reached = [];
                    for (const button of page.all(".two-decisions button")) {
                      button.scrollIntoView({ block: "nearest" });
                      await page.tick();
                      const { left, top, width, height } = button.getBoundingClientRect();
                      const at = (y) => page.doc.elementFromPoint(left + width / 2, y);
                      reached.push([top + 6, top + height - 6].every((y) => at(y) === button));
                    }
                    const room = page.one(".review-summary").getBoundingClientRect().height / page.win.innerHeight;
                    return { reached, room };
                    """,
                    width=width,
                    height=height,
                )
                self.assertEqual([True, True], seen["reached"], seen)
                self.assertLess(seen["room"], most)

    def test_comments_written_in_two_tabs_are_both_there(self):
        self.steps("""
            const other = await page.beside();
            page.click(".comment-toggle");
            await other.open(1);
            other.click(".comment-toggle");
            for (const text of ["T", "Tr", "Trim"]) {
              page.type("[data-comment]", text);
              other.type("[data-comment]", text + " the end");
            }
            await page.save();
            await other.save();
        """)
        rows = self.newest()
        self.assertEqual(("Trim", "Trim the end"), (rows["Shot one"]["comment"], rows["Shot two"]["comment"]))

    def test_text_that_is_being_typed_is_never_replaced_by_the_other_tab(self):
        seen = self.steps("""
            const other = await page.beside();
            page.click('[data-decision="changes"]');
            page.type("[data-comment]", "Another angle");
            await page.until(() => other.one("[data-comment]").value === "Another angle");
            other.click(".comment-toggle");
            other.type("[data-comment]", "Too dark");
            await page.until(() => page.shown(".two-decisions"));
            return { typed: page.one("[data-comment]").value, there: page.text('[data-keep="there"]') };
        """)
        self.assertEqual("Another angle", seen["typed"])
        self.assertIn("“Too dark”", seen["there"])

    def test_what_another_browser_saved_is_on_the_page_when_it_opens(self):
        self.steps("""page.click(page.card(0, "approved")); await page.save();""")
        self.saved_elsewhere(two="rejected")
        # `steps` starts with an empty storage, like another browser or another address of the server.
        seen = self.steps("""
            const states = page.states();
            page.click(page.card(2, "approved"));
            await page.save();
            return states;
        """)
        self.assertEqual(["approved", "rejected", "pending", "pending"], seen)
        rows = self.newest()
        self.assertEqual(["approved", "rejected", "approved", "pending"], [row["state"] for row in rows.values()])
        self.assertEqual("Seen elsewhere", rows["Shot two"]["comment"])

    def test_a_save_takes_in_what_another_browser_saved_meanwhile(self):
        self.steps("""page.click(page.card(0, "approved")); await page.save();""")
        self.saved_elsewhere(two="rejected")
        self.steps("""page.click(page.card(2, "approved")); await page.save();""", same_tab=True)
        self.assertEqual(["approved", "rejected", "approved", "pending"], list(self.decided().values()))

    def test_a_different_decision_saved_by_another_browser_waits_for_the_choice(self):
        # Also after a reload: the decision on the screen never changes in silence in the middle of a save.
        reload = "await page.load();"
        for side, chosen, before_it in (("here", "approved", ""), ("there", "rejected", reload)):
            with self.subTest(side):
                self.steps(f"""page.click(page.card(0, "approved")); await page.save(); {before_it}""")
                self.saved_elsewhere(one="rejected")
                before = latest_review_file(self.ledger.root)
                seen = self.steps(
                    """
                    page.click(page.card(1, "approved"));
                    page.click("#export-review");
                    await page.until(() => page.shown(".two-decisions"));
                    return { question: page.text(".two-decisions p"), refused: page.text("[data-storage-status]"),
                             there: page.text('[data-keep="there"]') };
                    """,
                    same_tab=True,
                )
                self.assertIn("one already saved from another window", seen["question"])
                self.assertIn("Shot one", seen["refused"])
                self.assertEqual("Saved: Rejected · “Seen elsewhere”", seen["there"])
                self.assertEqual(before, latest_review_file(self.ledger.root))
                self.steps(f"""page.click('[data-keep="{side}"]'); await page.save();""", same_tab=True)
                decided = self.decided()
                self.assertEqual((chosen, "approved"), (decided["Shot one"], decided["Shot two"]))
                self.forget_saves()

    def test_a_page_older_than_the_shots_never_covers_newer_decisions(self):
        self.steps("""page.click(page.card(1, "approved"));""")
        ledger = Ledger(self.folder)
        set_segment(ledger.data["items"][0], 0, 1)
        ledger.save("test")
        render(ledger)
        self.steps(
            """
            const other = await page.beside();
            other.click(other.card(0, "rejected"));
            await other.save();
            """,
            same_tab=True,
        )
        before = latest_review_file(self.ledger.root)
        seen = self.steps(
            """
            page.click(page.card(0, "approved"));
            page.click("#export-review");
            await page.until(() => page.text("[data-storage-status]").includes("Reload"));
            await page.load();
            return page.states();
            """,
            same_tab=True,
        )
        self.assertEqual(["rejected", "approved", "pending", "pending"], seen)
        self.assertEqual(before, latest_review_file(self.ledger.root))

    def test_the_choices_that_2_6_5_kept_in_the_browser_are_still_there(self):
        seen = self.steps("""
            page.click(page.card(0, "approved"));
            page.click(page.card(1, "rejected"));
            const { items } = page.win.GETBROLLS_REVIEW;
            const kept = {};
            // One place per shot, for every shot, and no time after a reload.
            items.forEach(({ id, signature, reviewEpoch }, index) => {
              const state = ["approved", "rejected", "pending", "pending"][index];
              kept[id] = { signature, reviewEpoch, state, comment: index ? "" : "Trim", suggestion: "" };
            });
            await page.reopen(JSON.stringify(kept));
            page.click(page.card(2, "approved"));
            await page.load();
            const states = page.states();
            await page.save();
            return states;
        """)
        self.assertEqual(["approved", "rejected", "approved", "pending"], seen)
        self.assertEqual(seen, list(self.decided().values()))
        self.assertEqual("Trim", self.newest()["Shot one"]["comment"])

    def test_a_choice_of_2_6_5_never_comes_back_over_a_newer_one(self):
        seen = self.steps("""
            page.click(page.card(0, "approved"));
            const { id, signature, reviewEpoch } = page.win.GETBROLLS_REVIEW.items[0];
            const old = { signature, reviewEpoch, state: "approved", comment: "", suggestion: "" };
            await page.reopen(JSON.stringify({ [id]: old }));
            const kept = page.states()[0];
            page.click(page.card(0, "rejected"));
            const after = [];
            for (const _ of [1, 2]) {
              await page.load();
              after.push(page.states()[0]);
            }
            return { kept, after };
        """)
        self.assertEqual({"kept": "approved", "after": ["rejected", "rejected"]}, seen)

    def test_undo_does_not_answer_for_the_person_which_decision_counts(self):
        for name, undo in (("undo", 'page.click("#undo-decision")'), ("card", 'page.click(page.card(0, "approved"))')):
            with self.subTest(name):
                seen = self.steps(f"""
                    const other = await page.beside();
                    page.click(page.card(0, "approved"));
                    await page.until(() => other.states()[0] === "approved");
                    other.click(other.card(0, "rejected"));
                    await page.until(() => page.shown(".two-decisions"));
                    {undo};
                    await page.tick();
                    const options = page.all(".two-decisions button").map((button) => button.textContent);
                    page.click('[data-keep="there"]');
                    await page.until(() => !other.shown(".two-decisions"));
                    return {{ options, here: page.states()[0], there: other.states()[0] }};
                """)
                self.assertEqual(["Here: Pending", "Other tab: Rejected"], seen["options"])
                self.assertEqual(("rejected", "rejected"), (seen["here"], seen["there"]))

    def test_a_broken_storage_does_not_stop_the_page(self):
        for broken in ("[]", "null", "7", '"text"', "{", '{"local:one": 3, "x": null}'):
            with self.subTest(broken):
                seen = self.steps(f"""
                    page.click(page.card(0, "approved"));
                    await page.reopen({json.dumps(broken)});
                    page.click(page.card(1, "approved"));
                    await page.load();
                    return page.states();
                """)
                self.assertEqual("approved", seen[1])


class OvertakenChoiceTests(BrowserCase):
    """An import of an earlier save gives the shot a new version: a later choice, not saved yet, must not vanish."""

    def imported_before_the_change(self, change):
        """Approve and save the first shot, change it without saving, and import what was saved."""
        self.steps(f"""page.click(page.card(0, "approved")); await page.save(); {change}""")
        self.assertEqual([], import_review(Ledger(self.folder), None, "reviewer")["skipped"])
        render(Ledger(self.folder))

    def answer(self, side):
        return self.steps(
            f"""
            await page.load();
            const question = page.text(".two-decisions p");
            const options = page.all(".two-decisions button").map((button) => button.textContent);
            const before = page.states()[0];
            page.click("#export-review");
            const refused = page.text("[data-storage-status]");
            page.click('[data-keep="{side}"]');
            await page.save();
            await page.load();
            const asked = page.shown(".two-decisions");
            return {{ question, options, before, refused, after: page.states()[0], asked }};
            """,
            same_tab=True,
        )

    def test_the_page_shows_both_and_the_person_chooses(self):
        for side, chosen in (("here", "approved"), ("there", "rejected")):
            with self.subTest(side):
                self.ledger = new_project(self.folder)
                self.imported_before_the_change('page.click(page.card(0, "rejected"));')
                seen = self.answer(side)
                self.assertIn("the one on record and a later one, which was not imported", seen["question"])
                self.assertEqual(["On record: Approved", "Later: Rejected"], seen["options"])
                self.assertEqual("approved", seen["before"])
                self.assertIn("Choose which decision counts", seen["refused"])
                self.assertEqual((chosen, False), (seen["after"], seen["asked"]))
                self.assertEqual([], import_review(Ledger(self.folder), None, "reviewer")["skipped"])
                render(Ledger(self.folder))
                self.assertEqual(chosen, Ledger(self.folder).get("local:one")["approval"]["status"])
                asked = self.steps(
                    "await page.load(); return [page.states()[0], page.shown('.two-decisions')];", same_tab=True
                )
                self.assertEqual([chosen, False], asked)
                self.forget_saves()

    def test_a_change_request_and_an_approval_taken_back_are_not_lost_either(self):
        ask = """
            page.click('[data-decision="changes"]');
            page.type("[data-comment]", "Start one second later");
            page.click(".confirm-review");
        """
        for change, option in (
            (f"await page.open(0); {ask}", "Later: Changes requested · “Start one second later”"),
            ('page.click("#undo-decision");', "Later: Pending"),
        ):
            with self.subTest(option):
                self.ledger = new_project(self.folder)
                self.imported_before_the_change(change)
                self.assertEqual(["On record: Approved", option], self.answer("there")["options"])
                self.forget_saves()

    def test_a_save_that_the_import_refused_is_named_and_asked_again(self):
        self.imported_before_the_change('page.click(page.card(0, "rejected"));')
        self.steps("await page.save();", same_tab=True)
        with self.assertRaises(ValueError) as refused:
            import_review(Ledger(self.folder), None, "reviewer")
        self.assertIn("shot local:one (rejected) is from an earlier version", str(refused.exception))
        self.assertEqual(["On record: Approved", "Later: Rejected"], self.answer("there")["options"])

    def test_a_later_decision_in_the_chat_is_not_asked_about(self):
        self.steps("""page.click(page.card(0, "approved")); await page.save();""")
        import_review(Ledger(self.folder), None, "reviewer")
        ledger = Ledger(self.folder)
        mark_rejected(ledger.get("local:one"), "wrong colors")
        ledger.save_many("fixture", ledger.data["items"])
        render(ledger)
        seen = self.steps("await page.load(); return [page.states()[0], page.shown('.two-decisions')];", same_tab=True)
        self.assertEqual(["rejected", False], seen)


class LongTextTests(BrowserCase):
    """A title, a script line or a link without spaces stays inside its box, on a phone and on a wide window."""

    LONG = "https_example_com_" + "a" * 140

    def setUp(self):
        super().setUp()
        for c in self.ledger.data["items"]:
            c["title"] = self.LONG
            c["narration"] = self.LONG
        self.ledger.save("test")
        render(self.ledger)

    def test_text_without_spaces_never_makes_the_page_wider(self):
        for width in (320, 390, 1280):
            with self.subTest(width=width):
                seen = self.steps(
                    """
                    const wide = () => page.doc.documentElement.scrollWidth > page.doc.documentElement.clientWidth;
                    const other = await page.beside();
                    const before = { wide: wide(), title: page.spills(".shot h3"), card: page.spills(".card"),
                                     script: page.spills(".review-script blockquote") };
                    page.click(page.card(0, "approved"));
                    await page.until(() => other.states()[0] === "approved");
                    other.click(other.card(0, "rejected"));
                    await page.until(() => page.shown(".two-decisions"));
                    page.click("#export-review");
                    const asked = { wide_when_asked: wide(), box: page.spills(".two-decisions, .two-decisions *"),
                                    alert: page.spills("[data-storage-status]") };
                    page.click('[data-keep="here"]');
                    page.click(".comment-toggle");
                    page.type("[data-comment]", "Trim the end");
                    await page.save();
                    const wide_at_the_end = wide();
                    const saved = { done: page.spills(".export-done"), dock: page.spills(".decision-bar") };
                    return { ...before, ...asked, ...saved, wide_at_the_end };
                    """,
                    width=width,
                    height=844,
                )
                self.assertEqual([], [name for name, wrong in seen.items() if wrong], seen)
                self.forget_saves()

    def test_text_without_spaces_fits_the_printed_page(self):
        seen = self.steps("""
            page.win.dispatchEvent(new page.win.Event("beforeprint"));
            for (const sheet of page.doc.styleSheets)
              for (const rule of sheet.cssRules)
                if (rule.media && rule.conditionText === "print") rule.media.mediaText = "all";
            await page.tick();
            return { shown: page.shown(".print-notes h2"), spills: page.spills(".print-notes h2, .print-notes p") };
        """)
        self.assertEqual({"shown": True, "spills": 0}, seen)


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
            const {{ id, signature }} = page.win.GETBROLLS_REVIEW.items[1];
            const left = {{ signature, reviewEpoch: {old}, state: "pending", comment: "", suggestion: "" }};
            await page.reopen(JSON.stringify({{ [id]: left }}));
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

    def test_what_stops_a_save_never_looks_like_the_routine_hint(self):
        look = """(() => {
            const { color, backgroundColor, borderTopWidth } = page.win.getComputedStyle(page.one("[data-storage-status]"));
            return [color, backgroundColor, borderTopWidth];
        })()"""
        for width in (375, 1280):
            with self.subTest(width=width):
                seen = self.steps(
                    f"""
                    const hint = {look};
                    page.click('[data-decision="changes"]');
                    page.click("#export-review");
                    return {{ hint, alert: {look} }};
                    """,
                    width=width,
                )
                self.assertEqual(["rgb(139, 53, 44)", "rgb(251, 231, 227)", "1px"], seen["alert"])
                self.assertNotEqual(seen["hint"][:2], seen["alert"][:2])

    def test_the_hint_says_where_the_choices_are_kept(self):
        seen = self.steps(f"return {self.STATUS};")
        self.assertEqual((True, True), ("in this browser, at this address" in seen["text"], seen["shown"]))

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
