(() => {
  "use strict";
  const data = window.GETBROLLS_REVIEW;
  if (!data.items.length) return;
  const key = "getbrolls-v2:" + data.project;
  const STATES = ["pending", "approved", "changes", "rejected", "alternative"];
  const LABELS = {
    pending: "Pending",
    approved: "Approved",
    changes: "Changes requested",
    rejected: "Rejected",
    alternative: "Another video requested",
  };
  let saved = {};
  let available = true;
  try {
    saved = JSON.parse(localStorage.getItem(key) || "{}");
    if (!saved || typeof saved !== "object") saved = {};
  } catch {
    available = false;
  }
  const decisions = {};
  for (const item of data.items) {
    const old = saved[item.id];
    const prior =
      old && old.signature === item.signature && old.reviewEpoch === item.reviewEpoch
        ? old
        : item.review;
    decisions[item.id] = {
      signature: item.signature,
      reviewEpoch: item.reviewEpoch,
      state: STATES.includes(prior?.state) ? prior.state : "pending",
      comment: typeof prior?.comment === "string" ? prior.comment : "",
      suggestion: typeof prior?.suggestion === "string" ? prior.suggestion : "",
    };
  }
  const select = document.querySelector("#select"),
    viewer = document.querySelector("#viewer"),
    tools = document.querySelector("#tools"),
    cards = [...document.querySelectorAll(".shot")];
  const current = () => data.items[Number(select.value)];

  // Summary bar: progress, counters, last decision with undo, export, print, storage status.
  const summary = document.createElement("div");
  summary.className = "review-summary";
  summary.innerHTML =
    '<div class="review-progress" role="progressbar" aria-label="Shots decided" aria-valuemin="0"><span></span></div><p data-summary></p><p class="last-decision"><span role="status"></span><button type="button" id="undo-decision" aria-keyshortcuts="Z" hidden>Undo</button></p><div class="summary-actions"><button type="button" id="next-pending">Next pending →</button><button type="button" id="export-review" title="Saves a file with everything you decided. It is what goes back to your agent.">Save decisions</button><button type="button" id="print-review">Print / PDF</button></div><span data-storage-status role="status"></span><p class="export-done" role="status" aria-live="polite"></p>';
  document.querySelector(".review-toolbar")?.remove();
  viewer.before(summary);
  const lastText = summary.querySelector(".last-decision [role=status]"),
    undoButton = summary.querySelector("#undo-decision");
  let last = null;
  // One bar at the bottom of the window: previous, the decision of the open shot, next.
  // The arrows never leave it, so they keep their place and the focus while the shots pass.
  const dock = document.createElement("div"),
    slot = document.createElement("div");
  dock.className = "decision-dock";
  slot.className = "decision-slot";
  dock.innerHTML = '<div class="decision-bar"></div>';
  dock.firstElementChild.append(
    ...[document.querySelector("#prev"), slot, document.querySelector("#next")].filter(Boolean),
  );
  viewer.after(dock);

  // Gallery: status tag per card, pending filter.
  // Each card also decides by itself, without opening the shot; asking for changes opens it, to write the comment.
  cards.forEach((card, i) => {
    const tag = document.createElement("span");
    tag.className = "status-tag";
    card.append(tag);
    const box = document.createElement("div");
    box.className = "card";
    card.replaceWith(box);
    const quick = document.createElement("div");
    quick.className = "card-actions";
    quick.setAttribute("role", "group");
    quick.setAttribute("aria-label", `Decide: ${data.items[i].title}`);
    for (const [state, label, path] of [
      ["rejected", "Reject", "m6.5 6.5 11 11m0-11-11 11"],
      ["changes", "Ask for changes", "M5 19h3L18.5 8.5l-3-3L5 16zM13.5 7.5l3 3"],
      ["approved", "Approve", "m5 12.5 4.5 4.5L19 7.5"],
    ]) {
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.cardDecision = state;
      button.title = label;
      button.setAttribute("aria-label", label);
      button.innerHTML = `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="${path}"/></svg>`;
      button.onclick = (event) => {
        // The second click of a double click would undo the first one.
        if (event.detail > 1) return;
        decideCard(i, state);
      };
      quick.append(button);
    }
    box.append(card, quick);
  });
  const pendingOnly = document.querySelector("#pending-only");
  const galleryEmpty = document.createElement("p");
  galleryEmpty.className = "gallery-empty";
  galleryEmpty.textContent = "No pending shots.";
  galleryEmpty.hidden = true;
  document.querySelector(".gallery")?.append(galleryEmpty);

  // Storyboard animation modes: static / hover / on.
  const thumbs = [...document.querySelectorAll("[data-animated-thumb]")];
  const visible = new Set();
  let storyboardMode = "static";
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
  function paintThumb(img) {
    const shot = img.closest(".shot");
    const playing =
      !reduced &&
      (storyboardMode === "on"
        ? visible.has(img)
        : storyboardMode === "hover" && (shot.matches(":hover") || shot === document.activeElement));
    const src = playing ? img.dataset.animatedThumb : img.dataset.still;
    if (img.getAttribute("src") !== src) img.setAttribute("src", src);
  }
  if ("IntersectionObserver" in window) {
    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach(({ target, isIntersecting }) => {
          if (isIntersecting) visible.add(target);
          else visible.delete(target);
          paintThumb(target);
        });
      },
      { threshold: 0.01 },
    );
    thumbs.forEach((img) => observer.observe(img));
  }
  thumbs.forEach((img) => {
    const shot = img.closest(".shot");
    ["pointerenter", "pointerleave", "focus", "blur"].forEach((event) =>
      shot.addEventListener(event, () => paintThumb(img)),
    );
    paintThumb(img);
  });
  document.querySelectorAll("[data-storyboard-mode]").forEach((button) => {
    button.onclick = () => {
      storyboardMode = button.dataset.storyboardMode;
      document
        .querySelectorAll("[data-storyboard-mode]")
        .forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
      thumbs.forEach(paintThumb);
    };
  });

  // "Ask for changes" covers both a change to this shot and the request for another video.
  function pressed(decision, state) {
    return decision === state || (decision === "changes" && state === "alternative");
  }
  // The link belongs to the request for another video: in any other state its field is hidden.
  function linkOf(d) {
    return d.state === "alternative" ? d.suggestion : "";
  }
  function counts() {
    const all = Object.values(decisions);
    const n = (s) => all.filter((d) => d.state === s).length;
    return {
      total: all.length,
      approved: n("approved"),
      pending: n("pending"),
      rejected: n("rejected"),
      changes: n("changes") + n("alternative"),
    };
  }
  function paintGallery() {
    cards.forEach((card, i) => {
      const d = decisions[data.items[i].id];
      const tag = card.querySelector(".status-tag");
      tag.textContent = LABELS[d.state];
      tag.dataset.state = d.state;
      card.dataset.state = d.state;
      const box = card.parentElement;
      box.hidden = !!pendingOnly?.checked && d.state !== "pending";
      box.querySelectorAll("[data-card-decision]").forEach((b) =>
        b.setAttribute("aria-pressed", String(pressed(b.dataset.cardDecision, d.state))),
      );
    });
    const c = counts(),
      done = c.total - c.pending;
    const plural = (n, one, many) => (n ? ` · ${n} ${n === 1 ? one : many}` : "");
    const text =
      `${done} of ${c.total} ${c.total === 1 ? "decided" : "decided"}` +
      plural(c.approved, "approved", "approved") +
      plural(c.changes, "with changes", "with changes") +
      plural(c.rejected, "rejected", "rejected");
    galleryEmpty.hidden = !pendingOnly?.checked || c.pending > 0;
    const bar = summary.querySelector(".review-progress");
    bar.setAttribute("aria-valuemax", String(c.total));
    bar.setAttribute("aria-valuenow", String(done));
    bar.firstElementChild.style.width = `${(100 * done) / c.total}%`;
    summary.classList.toggle("all-done", c.pending === 0);
    document.querySelectorAll("[data-summary]").forEach((el) => (el.textContent = text));
    const next = document.querySelector("#next-pending");
    if (next) next.disabled = c.pending === 0;
  }
  // An alert says why the decisions may not get to the project: a narrow window hides the routine hint, never this.
  function note(text, alert = false) {
    document.querySelectorAll("[data-storage-status]").forEach((el) => {
      el.textContent = text;
      el.toggleAttribute("data-alert", alert);
    });
  }
  function persist() {
    try {
      localStorage.setItem(key, JSON.stringify(decisions));
    } catch {
      available = false;
    }
    // A new decision makes the notice of the last save out of date.
    summary.querySelector(".export-done").textContent = "";
    if (!available) note("This tab cannot keep your choices. Click “Save decisions” as soon as you finish.", true);
    else if (counts().pending === 0) note("Everything is decided. Click “Save decisions” and go back to the chat.");
    else note("Your choices are kept in this tab. Click “Save decisions” when you finish.");
    paintGallery();
    paintPlayer();
  }
  function open(index, quiet = false) {
    window.getbrollsGo?.(index, quiet);
    mount();
    // Someone who decided down in the gallery is taken back up to the shot that has just opened.
    const { top } = viewer.getBoundingClientRect();
    if (top < 0 || top > innerHeight / 2) viewer.scrollIntoView({ block: "start" });
  }
  function nextPending(quiet = false) {
    const start = Number(select.value);
    const n = data.items.length;
    for (let step = 1; step <= n; step++) {
      const i = (start + step) % n;
      if (decisions[data.items[i].id].state === "pending") {
        open(i, quiet);
        return true;
      }
    }
    return false;
  }
  function remember(index, previous) {
    // Keeps the decision for "Undo".
    const item = data.items[index];
    last = { index, id: item.id, previous };
    lastText.textContent = `${LABELS[decisions[item.id].state]}: ${item.title}`;
    undoButton.hidden = false;
  }
  function decideCard(index, state) {
    const d = decisions[data.items[index].id],
      previous = { ...d },
      active = pressed(state, d.state);
    if (state === "changes") {
      open(index);
      dock.querySelector(active ? ".comment-toggle" : '[data-decision="changes"]')?.click();
      return;
    }
    d.state = active ? "pending" : state;
    d.updatedAt = new Date().toISOString();
    persist();
    if (active) forget();
    else remember(index, previous);
    if (index === Number(select.value)) window.getbrollsGo?.(index, true);
  }
  function settled(previous) {
    remember(Number(select.value), previous);
    // The shot was pending: open the next one that still needs a decision. The heading takes the focus and says it.
    if (previous.state === "pending" && nextPending(true)) focusHeading();
  }
  function focusHeading() {
    const heading = dock.querySelector("h2");
    if (heading) {
      heading.tabIndex = -1;
      heading.focus({ preventScroll: true });
    }
  }
  function forget() {
    last = null;
    lastText.textContent = "";
    undoButton.hidden = true;
  }
  function undo() {
    if (!last) return;
    const { index, id, previous } = last,
      held = document.activeElement === undoButton;
    // Only the decision goes back: the comment and the link may have been written after it.
    // Going back is a choice of now: without its time, an import made in between would pass over this shot.
    Object.assign(decisions[id], { state: previous.state, updatedAt: new Date().toISOString() });
    forget();
    persist();
    open(index);
    // The button has just been hidden, and the focus would go with it.
    if (held) focusHeading();
  }
  undoButton.onclick = undo;
  function paintPlayer() {
    const box = viewer.querySelector(".presenter .image-box");
    if (!box) return;
    let badge = box.querySelector(".player-status");
    if (!badge) {
      badge = document.createElement("span");
      badge.className = "player-status";
      box.append(badge);
    }
    const d = decisions[current().id];
    badge.textContent = LABELS[d.state];
    badge.dataset.state = d.state;
  }
  function mountPlayer() {
    const presenter = viewer.querySelector(".presenter");
    if (!presenter) return;
    if (tools && !presenter.contains(tools)) presenter.append(tools);
    const gif = presenter.querySelector("[data-gif]");
    if (gif && !presenter.querySelector(".gif-control")) {
      const control = document.createElement("button");
      control.type = "button";
      control.className = "gif-control";
      const sync = () => {
        const playing = gif.getAttribute("aria-pressed") === "true";
        control.innerHTML = playing
          ? '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 5h3v14H7zm7 0h3v14h-3z"/></svg>'
          : '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m8 5 11 7-11 7z"/></svg>';
        const label = playing ? "Pause GIF" : "Play GIF";
        control.title = label;
        control.setAttribute("aria-label", label);
      };
      control.onclick = () => {
        gif.click();
        sync();
      };
      gif.addEventListener("click", sync);
      presenter.querySelector(".image-box").append(control);
      sync();
    }
    paintPlayer();
  }
  function mountPanel() {
    const panel = viewer.querySelector(".review-panel");
    if (!panel) return;
    slot.replaceChildren(panel);
    const position = document.createElement("span");
    position.className = "position";
    position.textContent = `${Number(select.value) + 1} of ${data.items.length}`;
    panel.querySelector("h2").append(" ", position);
    const item = current(),
      d = decisions[item.id];
    const comment = panel.querySelector("[data-comment]"),
      suggestion = panel.querySelector("[data-suggestion]"),
      status = panel.querySelector("[data-review-status]"),
      fields = panel.querySelector(".review-fields"),
      toggle = panel.querySelector(".comment-toggle"),
      wantOther = panel.querySelector(".want-other"),
      alternative = panel.querySelector("[data-alternative]"),
      other = panel.querySelector(".other-url"),
      confirm = panel.querySelector(".confirm-review");
    let pending = null;
    comment.value = d.comment;
    suggestion.value = d.suggestion;
    alternative.checked = d.state === "alternative";
    // "Another source" became this checkbox: the same exported value, one less button.
    const wanted = () => (alternative.checked ? "alternative" : "changes");
    function reveal(open, asking = false) {
      fields.hidden = !open;
      wantOther.hidden = !asking;
      other.hidden = !(asking && alternative.checked);
      toggle.setAttribute("aria-expanded", String(open));
      toggle.textContent = open ? "Close comment" : comment.value ? "View comment" : "Comment";
    }
    function checkComment() {
      // Checked while the person types: what blocks the request shows where they write, not at the end,
      // even when they delete the comment of a change request that is already confirmed.
      if (!pending && !["changes", "alternative"].includes(d.state)) return;
      const empty = !comment.value.trim();
      confirm.disabled = empty;
      confirm.textContent =
        wanted() === "changes" ? "Confirm the change request" : "Confirm: find another video";
      if (empty) status.textContent = "Say in one line what you wanted.";
      else if (pending) status.textContent = "";
      else paint();
    }
    function paint() {
      panel.querySelectorAll("[data-decision]").forEach((b) =>
        b.setAttribute("aria-pressed", String(pressed(b.dataset.decision, d.state))),
      );
      status.textContent = d.state === "pending" ? "" : LABELS[d.state] + (d.updatedAt ? " · kept in this tab" : "");
    }
    toggle.onclick = () => {
      pending = null;
      confirm.hidden = true;
      reveal(fields.hidden, ["changes", "alternative"].includes(d.state));
      if (!fields.hidden) comment.focus();
    };
    alternative.onchange = () => {
      other.hidden = !alternative.checked;
      if (!pending && pressed("changes", d.state)) {
        // The request is already confirmed: it follows the checkbox, and so does the link.
        d.state = wanted();
        d.updatedAt = new Date().toISOString();
        persist();
      }
      checkComment();
    };
    panel.querySelectorAll("[data-decision]").forEach((b) => {
      b.onclick = (event) => {
        // The second click of a double click would land on the next shot, already open.
        if (event.detail > 1) return;
        const state = b.dataset.decision,
          previous = { ...d };
        if (pressed(state, d.state)) {
          // Clicking the active decision undoes it.
          d.state = "pending";
          d.updatedAt = new Date().toISOString();
          pending = null;
          confirm.hidden = true;
          reveal(false);
          paint();
          persist();
          forget();
          return;
        }
        if (state === "changes") {
          pending = state;
          reveal(true, true);
          confirm.hidden = false;
          checkComment();
          comment.focus();
          return;
        }
        pending = null;
        confirm.hidden = true;
        reveal(false);
        d.state = state;
        d.updatedAt = new Date().toISOString();
        paint();
        persist();
        settled(previous);
      };
    });
    confirm.onclick = () => {
      if (!comment.value.trim()) {
        status.textContent = "Say in one line what you wanted.";
        comment.focus();
        return;
      }
      const previous = { ...d };
      d.state = wanted();
      d.updatedAt = new Date().toISOString();
      pending = null;
      confirm.hidden = true;
      reveal(false);
      paint();
      persist();
      settled(previous);
    };
    comment.oninput = () => {
      d.comment = comment.value;
      checkComment();
      persist();
    };
    suggestion.oninput = () => {
      d.suggestion = suggestion.value;
      persist();
    };
    reveal(false, ["changes", "alternative"].includes(d.state));
    paint();
    wireSummary();
  }
  function wireSummary() {
    const next = document.querySelector("#next-pending");
    if (next && !next.dataset.wired) {
      next.dataset.wired = "1";
      next.onclick = () => nextPending();
    }
    const exportButton = document.querySelector("#export-review");
    if (exportButton && !exportButton.dataset.wired) {
      exportButton.dataset.wired = "1";
      exportButton.onclick = exportReview;
    }
    const printButton = document.querySelector("#print-review");
    if (printButton && !printButton.dataset.wired) {
      printButton.dataset.wired = "1";
      printButton.onclick = () => {
        buildPrintNotes();
        window.print();
      };
    }
  }
  function mount() {
    mountPlayer();
    mountPanel();
  }
  new MutationObserver(mount).observe(viewer, { childList: true });
  if (pendingOnly) pendingOnly.onchange = paintGallery;
  document.addEventListener("keydown", (e) => {
    if (e.repeat || e.altKey || e.ctrlKey || e.metaKey || /INPUT|SELECT|TEXTAREA/.test(e.target.tagName))
      return;
    const letter = e.key.toLowerCase();
    if (letter === "n") nextPending();
    else if (letter === "z") undo();
    else {
      const button = dock.querySelector(`[data-key="${CSS.escape(letter.toUpperCase())}"]`);
      // The shortcut only decides: to undo the active decision, use the click or "Undo".
      if (!button || button.getAttribute("aria-pressed") === "true") return;
      button.click();
    }
    e.preventDefault();
  });
  mount();
  persist();

  function exportReview() {
    for (const item of data.items) {
      const d = decisions[item.id],
        link = linkOf(d);
      if (["changes", "alternative"].includes(d.state) && !d.comment.trim()) {
        note(`The shot “${item.title}” still needs a note on what to change. Open it and write one line.`, true);
        return;
      }
      if (link) {
        let valid = false;
        try {
          const u = new URL(link);
          valid =
            u.protocol === "https:" &&
            !u.username &&
            !u.password &&
            ![...u.searchParams.keys()].some((k) =>
              /^(key|api_key|apikey|token|access_token|authorization|signature|sig)$|^x-amz-|^x-goog-/i.test(k),
            ) &&
            u.hostname.includes(".") &&
            u.hostname !== "localhost" &&
            !u.hostname.endsWith(".local") &&
            !/^\d+\.\d+\.\d+\.\d+$/.test(u.hostname);
        } catch {}
        if (!valid) {
          note(
            `The link to another video in the shot “${item.title}” must be a public https address, ` +
              "with no password or access code. Fix the link or delete it.",
            true,
          );
          return;
        }
      }
    }
    const result = {
      ...data,
      exportedAt: new Date().toISOString(),
      items: data.items.map((i) => ({
        ...i,
        ...decisions[i.id],
        suggestion: linkOf(decisions[i.id]),
      })),
    };
    const save = window.GETBROLLS_SAVE;
    if (save && save.url && save.token) {
      // Served by `gb.py serve`: the decisions go straight into the project, without
      // the Downloads folder and without the person having to find the file.
      note("Saving to the project…");
      fetch(save.url, {
        method: "POST",
        headers: { "Content-Type": "application/json", [save.header]: save.token },
        body: JSON.stringify(result),
      })
        .then((response) => {
          if (response.ok) return response.json();
          // When the server refuses, the reason is in `{"error": …}`; without a readable body, only the code is left.
          return response
            .json()
            .catch(() => ({}))
            .then((body) => {
              throw Object.assign(new Error(String(response.status)), { reason: body.error });
            });
        })
        .then((answer) => {
          note("");
          announce(
            "Decisions saved in the project (" +
              answer.name +
              "). Go back to the chat and say “saved”.",
            answer.path,
          );
        })
        .catch((error) => {
          // Server down or a refusal: fall back to the download, which never depends on it. The
          // notice comes after, because the download clears it when it ends; the reason shows only
          // when the server gave it (a network error from the browser has no `reason`).
          download(result);
          const fallback = "Could not save to the project, so the file was downloaded instead.";
          note(error.reason ? fallback + " Reason: " + error.reason : fallback, true);
        });
      return;
    }
    download(result);
  }
  function download(result) {
    const url = URL.createObjectURL(
      new Blob([JSON.stringify(result, null, 2)], { type: "application/json" }),
    );
    const a = document.createElement("a");
    a.href = url;
    a.download = "getbrolls-review.json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    // The biggest gap in the journey was here: the page ended and nothing told the person to go back.
    announce(
      "Decisions saved to getbrolls-review.json (in your Downloads folder). " +
        "Now go back to the chat and say where you saved it.",
      "getbrolls-review.json",
    );
    note("");
  }
  function announce(text, path) {
    // The live region is mounted empty together with the summary bar, at load: a `role="status"`
    // that enters the DOM already filled in is often not announced by the screen reader.
    // Here only the text changes, without `setTimeout`: the announcement becomes part of
    // the same step as the export, and the test can observe the result.
    const done = document.querySelector(".export-done");
    if (!done) return;
    done.textContent = text;
    if (!path || !navigator.clipboard) return;
    const copy = document.createElement("button");
    copy.type = "button";
    copy.className = "copy-path";
    copy.textContent = "Copy path";
    copy.title = "Copies the path of the decisions file so you can paste it in the chat.";
    copy.onclick = () =>
      navigator.clipboard.writeText(path).then(
        () => (copy.textContent = "Path copied"),
        () => (copy.textContent = path),
      );
    done.append(" ", copy);
  }
  function buildPrintNotes() {
    document.querySelector(".print-notes")?.remove();
    const section = document.createElement("section");
    section.className = "print-notes";
    data.items.forEach((item) => {
      const article = document.createElement("article"),
        h = document.createElement("h2");
      h.textContent = item.title;
      article.append(h);
      for (const source of [item.poster, item.context_poster].filter(Boolean)) {
        const poster = document.createElement("img");
        poster.src = source;
        poster.alt = item.title;
        poster.loading = "eager";
        article.append(poster);
      }
      const d = decisions[item.id];
      for (const text of [
        item.asset_type && item.asset_type !== "video"
          ? `Still image${item.captured_at ? " · Captured on " + item.captured_at : ""}`
          : item.segment.start_s === null
            ? "Range not set yet"
            : `Range: ${item.segment.start_s}–${item.segment.end_s} s`,
        item.source ? "Source: " + item.source : "Local file",
        item.creator ? "Creator: " + item.creator : "",
        item.narration ? "Script line: “" + item.narration + "”" : "",
        item.collection_reason ? "Why this one: " + item.collection_reason : "",
        "Review: " + LABELS[d.state],
        d.comment ? "Comment: " + d.comment : "",
        linkOf(d) ? "Suggestion: " + linkOf(d) : "",
      ].filter(Boolean)) {
        const p = document.createElement("p");
        p.textContent = text;
        article.append(p);
      }
      section.append(article);
    });
    document.querySelector("main").append(section);
  }
  window.addEventListener("beforeprint", buildPrintNotes);
})();
