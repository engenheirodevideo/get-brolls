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
  const save = window.GETBROLLS_SAVE;
  // The same project can be open in two places. Two tabs of one browser share its storage; another browser, or another
  // address of the server, shares only the decisions saved in the project. Each change gets a new `updatedAt`, which
  // names that version of the decision and puts the versions in order.
  let available = true;
  function stored() {
    try {
      const all = JSON.parse(localStorage.getItem(key) || "{}");
      return all && typeof all === "object" && !Array.isArray(all) ? all : {};
    } catch {
      return {};
    }
  }
  // A shot that changed (another range, a decision already imported) has another place, so that a page opened before
  // the change and one opened after it never write over each other.
  const placeOf = (item) =>
    [item.id, item.signature, item.reviewEpoch].map((part) => String(part).slice(0, 80)).join(" ");
  // The decision in `from`, or `null` when it is about another version of the shot. Besides what is exported:
  // `asking` is a change request that is written but not confirmed, `base` is the version of this shot in the last file
  // of the project, and `over` is the version from elsewhere that the person saw and put this one in the place of.
  function read(item, from) {
    if (!from || from.signature !== item.signature || from.reviewEpoch !== item.reviewEpoch) return null;
    const text = (field) => (typeof from[field] === "string" ? from[field] : "");
    // A time out of this range cannot be compared as text, nor can the next one be written.
    const time = (field) => {
      const ms = Date.parse(text(field));
      return ms > 0 && ms < 2.5e14 ? new Date(ms).toISOString() : "";
    };
    return {
      signature: item.signature,
      reviewEpoch: item.reviewEpoch,
      state: STATES.includes(from.state) ? from.state : "pending",
      comment: text("comment"),
      suggestion: text("suggestion"),
      updatedAt: time("updatedAt"),
      asking: pressed("changes", from.asking) ? from.asking : "",
      base: time("base"),
      over: time("over"),
    };
  }
  const decisions = {},
    held = {}, // the versions of each shot that this tab already had
    mine = new Set(), // the shots that the person decided in this tab
    untimed = new Set(), // the shots that 2.6.5 kept without a time: nothing says if somebody decided them
    rivals = new Map(); // the shots with two decisions, until the person chooses one
  const atLoad = stored();
  for (const item of data.items) {
    const { id, signature, reviewEpoch } = item;
    const record = read(item, { ...item.review, signature, reviewEpoch, updatedAt: "" });
    decisions[id] = record;
    // Up to 2.6.5 the storage had one place per shot.
    for (const kept of [read(item, atLoad[id]), read(item, atLoad[placeOf(item)])])
      if (kept && kept.updatedAt >= decisions[id].updatedAt) decisions[id] = kept;
    // It also forgot the time when the page was loaded again: without one, any other version would win.
    if (!decisions[id].updatedAt && !same(decisions[id], record)) decisions[id].updatedAt = new Date().toISOString();
    if (!decisions[id].updatedAt && decisions[id] !== record) untimed.add(id);
    held[id] = new Set(["", decisions[id].updatedAt]);
    const later = overtaken(item, record, decisions[id]);
    if (later) rivals.set(id, { item, theirs: later, overtaken: true });
  }
  // A choice made on this same shot before an import gave it a new place, and that the import did not have: it is newer
  // than the decision on record. `null` when there is none, or when the record already says the same.
  function overtaken(item, record, ours) {
    const { signature, reviewEpoch } = item,
      onRecord = read(item, { ...item.review, signature, reviewEpoch, updatedAt: item.review?.decided_at }).updatedAt;
    let newest = null;
    for (const from of Object.values(atLoad)) {
      if (from?.signature !== signature || from.reviewEpoch === reviewEpoch) continue;
      const kept = read(item, { ...from, reviewEpoch });
      if (kept.updatedAt > (newest?.updatedAt || "")) newest = kept;
    }
    if (!newest || record.state === "pending" || newest.updatedAt <= onRecord || newest.updatedAt <= ours.updatedAt)
      return null;
    return newest.state !== ours.state || loses(newest, ours) ? newest : null;
  }
  const select = document.querySelector("#select"),
    viewer = document.querySelector("#viewer"),
    tools = document.querySelector("#tools"),
    cards = [...document.querySelectorAll(".shot")];
  const current = () => data.items[Number(select.value)];
  // Two shots can have the same title: then the number that the selector shows tells them apart.
  function nameOf(item) {
    const twins = data.items.filter((one) => one.title === item.title).length > 1;
    return `“${item.title}”` + (twins ? ` (${data.items.indexOf(item) + 1} of ${data.items.length})` : "");
  }
  let refreshPanel = () => {};

  // Summary bar: progress, counters, last decision with undo, export, print, storage status.
  const summary = document.createElement("div");
  summary.className = "review-summary";
  summary.innerHTML =
    '<div class="review-progress" role="progressbar" aria-label="Shots decided" aria-valuemin="0"><span></span></div><p data-summary></p><p class="last-decision"><span role="status"></span><button type="button" id="undo-decision" aria-keyshortcuts="Z" hidden>Undo</button></p><div class="summary-actions"><button type="button" id="next-pending">Next pending →</button><button type="button" id="export-review" title="Saves a file with everything you decided. It is what goes back to your agent.">Save decisions</button><button type="button" id="print-review">Print / PDF</button></div><span data-storage-status role="status"></span><div class="two-decisions" hidden><p role="status"></p><button type="button" data-keep="here"></button><button type="button" data-keep="there"></button></div><p class="export-done" role="status" aria-live="polite"></p>';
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
  // The same link, also while the request for another video is not confirmed.
  function written(d) {
    return (d.asking || d.state) === "alternative" ? d.suggestion.trim() : "";
  }
  function same(a, b) {
    return a.state === b.state && a.comment === b.comment && a.asking === b.asking && written(a) === written(b);
  }
  // Would something that the person decided or wrote in `a` go missing if only `b` stayed?
  function loses(a, b) {
    return (
      (a.state !== "pending" && a.state !== b.state) ||
      !b.comment.includes(a.comment.trim()) ||
      (written(a) !== "" && written(a) !== written(b))
    );
  }
  // Takes in what another tab, or a file saved in the project, says about a shot. The newer decision counts, except
  // when it would drop one made here: then the page shows both and the person chooses. Returns whether the page changed.
  // `saving`: the file arrived in the middle of a save, so nobody would notice a decision that changes on the screen.
  function receive(item, theirs, project, saving = false) {
    const ours = decisions[item.id],
      known = held[item.id].has(theirs.updatedAt);
    if (known || (project && theirs.updatedAt === ours.base)) {
      if (project) ours.base = theirs.updatedAt;
      else if (theirs.base > ours.base) ours.base = theirs.base;
      return false;
    }
    held[item.id].add(theirs.updatedAt);
    const newer = theirs.updatedAt > ours.updatedAt,
      own = saving || mine.has(item.id) || (project && ours.updatedAt !== ours.base),
      equal = same(ours, theirs),
      dropped = newer ? loses(ours, theirs) : loses(theirs, ours);
    if (!equal && dropped && (own || (project && !newer)) && theirs.over !== ours.updatedAt) {
      rivals.set(item.id, { item, theirs, project });
      return true;
    }
    if (newer) {
      Object.assign(ours, theirs, { base: theirs.base > ours.base ? theirs.base : ours.base });
      if (!equal) mine.delete(item.id);
      if (!equal && last?.id === item.id) forget();
      if (item === current()) refreshPanel();
    }
    if (project) ours.base = theirs.updatedAt;
    const settled = (newer || equal) && rivals.delete(item.id);
    return settled || (newer && !equal);
  }
  // What the other tabs of this browser wrote since the last look.
  function pull() {
    const all = stored();
    let news = false;
    for (const item of data.items)
      for (const theirs of [read(item, all[item.id]), read(item, all[placeOf(item)])])
        if (theirs && receive(item, theirs, false)) news = true;
    return { all, news };
  }
  // Writes only the shots that somebody decided, on top of what the other tabs wrote.
  function write() {
    const { all } = pull();
    // Every import gives the shots new places: the ones that nobody has touched for 90 days go away.
    for (const place of Object.keys(all))
      if (Date.parse(all[place]?.updatedAt) < Date.now() - 90 * 24 * 3600 * 1000) delete all[place];
    for (const item of data.items) {
      const rival = rivals.get(item.id),
        ours = decisions[item.id],
        // A choice that an import overtook stays in its own place, until the person answers.
        other = rival && !rival.project && !rival.overtaken,
        kept = other && rival.theirs.updatedAt > ours.updatedAt ? rival.theirs : ours;
      if (kept.updatedAt) all[placeOf(item)] = kept;
    }
    try {
      localStorage.setItem(key, JSON.stringify(all));
      available = true;
    } catch {
      available = false;
    }
  }
  function sync() {
    const { all, news } = pull();
    // Two tabs that write at the same moment: the older version may have been the last to arrive.
    const behind = data.items.some(
      (item) =>
        !rivals.has(item.id) && (read(item, all[placeOf(item)])?.updatedAt || "") < decisions[item.id].updatedAt,
    );
    if (behind) write();
    if (news) refresh();
  }
  // A new version of a decision, made by the person in this tab. `settles`: it also answers which of two counts.
  // Taking a decision back is no answer: the other one is still there to be chosen.
  function touch(item, settles = decisions[item.id].state !== "pending") {
    const d = decisions[item.id],
      rival = rivals.get(item.id),
      previous = [d, rival?.theirs].map((version) => Date.parse(version?.updatedAt) || 0);
    d.updatedAt = new Date(Math.max(Date.now(), ...previous.map((time) => time + 1))).toISOString();
    held[item.id].add(d.updatedAt);
    mine.add(item.id);
    if (!rival || !settles) return;
    d.over = rival.theirs.updatedAt;
    if (rival.project) d.base = d.over;
    rivals.delete(item.id);
  }
  // The decisions of a file saved in the project. Returns `false` when it knows a newer version of some shot.
  let seen = "";
  function takeSaved(file, saving) {
    let current = true;
    for (const [id, row] of Object.entries(file.items || {})) {
      const item = data.items.find((one) => one.id === id),
        theirs = item && read(item, row);
      if (!theirs) current = false;
      else {
        // Without a time that can be read, it is the oldest version, and still one that somebody decided.
        theirs.updatedAt ||= new Date(1).toISOString();
        receive(item, theirs, true, saving);
      }
    }
    if (current) seen = file.name || "";
    return current;
  }
  // The question about a shot with two decisions, one shot at a time.
  const question = summary.querySelector(".two-decisions");
  function describe(d, other) {
    const comment = d.comment.trim() !== other.comment.trim() && d.comment.trim(),
      link = written(d) !== written(other) && written(d);
    return LABELS[d.state] + (comment ? ` · “${comment}”` : "") + (link ? ` · ${link}` : "");
  }
  function askWhich() {
    const [rival] = rivals.values(),
      text = question.querySelector("p");
    question.hidden = !rival;
    if (!rival) {
      text.textContent = "";
      return;
    }
    const { item, theirs, project, overtaken: later } = rival,
      ours = decisions[item.id],
      both = later
        ? "the one on record and a later one, which was not imported"
        : "one made here and one " + (project ? "already saved from another window" : "made in another tab"),
      asked =
        `${nameOf(item)} has two decisions: ${both}. ` +
        `Which one counts?${rivals.size > 1 ? ` (question 1 of ${rivals.size})` : ""}`;
    // The same text again would be read again.
    if (text.textContent !== asked) text.textContent = asked;
    for (const [side, label] of [
      ["here", (later ? "On record: " : "Here: ") + describe(ours, theirs)],
      ["there", (later ? "Later: " : project ? "Saved: " : "Other tab: ") + describe(theirs, ours)],
    ]) {
      const button = question.querySelector(`[data-keep="${side}"]`);
      button.textContent = label.length > 160 ? label.slice(0, 159) + "…" : label;
      button.title = label;
      button.onclick = () => choose(rival, side);
    }
  }
  function choose({ item, theirs }, side) {
    const { state, comment, suggestion, asking } = theirs;
    if (side === "there") Object.assign(decisions[item.id], { state, comment, suggestion, asking });
    touch(item, true);
    if (last?.id === item.id) forget();
    persist();
    if (item === current()) refreshPanel();
    // The button may have just been hidden, and the focus would go with it.
    (rivals.size ? question.querySelector("[data-keep]") : summary.querySelector("#export-review")).focus();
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
    write();
    refresh();
  }
  function refresh() {
    // A new decision makes the notice of the last save out of date.
    summary.querySelector(".export-done").textContent = "";
    if (!available) note("This tab cannot keep your choices. Click “Save decisions” as soon as you finish.", true);
    else if (counts().pending === 0) note("Everything is decided. Click “Save decisions” and go back to the chat.");
    else note("Your choices are kept in this browser, at this address. Click “Save decisions” when you finish.");
    repaint();
  }
  function repaint() {
    paintGallery();
    paintPlayer();
    askWhich();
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
    const item = data.items[index],
      d = decisions[item.id],
      previous = { ...d },
      active = pressed(state, d.state) && !d.asking;
    if (state === "changes") {
      open(index);
      dock.querySelector(active ? ".comment-toggle" : '[data-decision="changes"]')?.click();
      return;
    }
    d.state = active ? "pending" : state;
    d.asking = "";
    touch(item);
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
    decisions[id].state = previous.state;
    touch(data.items[index]);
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
    // Nothing was written: there is no request to go on with.
    for (const one of Object.values(decisions)) if (!one.comment.trim() && !one.suggestion.trim()) one.asking = "";
    // "Another source" became this checkbox: the same exported value, one less button.
    const wanted = () => (alternative.checked ? "alternative" : "changes");
    function reveal(open, asking = false) {
      fields.hidden = !open;
      wantOther.hidden = !asking;
      other.hidden = !(asking && alternative.checked);
      toggle.setAttribute("aria-expanded", String(open));
      toggle.textContent = open ? "Close comment" : comment.value ? "View comment" : "Comment";
    }
    // A request that is not confirmed yet stays open, with its button, also when the person comes back to the shot.
    function layout(open) {
      confirm.hidden = !d.asking;
      reveal(open || !!d.asking, !!d.asking || pressed("changes", d.state));
    }
    function fill() {
      if (comment.value !== d.comment) comment.value = d.comment;
      if (suggestion.value !== d.suggestion) suggestion.value = d.suggestion;
      alternative.checked = (d.asking || d.state) === "alternative";
    }
    function checkComment() {
      // Checked while the person types: what blocks the request shows where they write, not at the end,
      // even when they delete the comment of a change request that is already confirmed.
      if (!d.asking && !pressed("changes", d.state)) return;
      const empty = !comment.value.trim();
      confirm.disabled = empty;
      confirm.textContent =
        wanted() === "changes" ? "Confirm the change request" : "Confirm: find another video";
      if (empty) status.textContent = "Say in one line what you wanted.";
      else if (d.asking) status.textContent = "";
      else paint();
    }
    function paint() {
      panel.querySelectorAll("[data-decision]").forEach((b) =>
        b.setAttribute("aria-pressed", String(pressed(b.dataset.decision, d.state))),
      );
      status.textContent = d.state === "pending" ? "" : LABELS[d.state] + (d.updatedAt ? " · kept in this browser" : "");
    }
    toggle.onclick = () => {
      const open = fields.hidden,
        left = !!d.asking && !!(d.comment.trim() || d.suggestion.trim());
      d.asking = "";
      if (left) {
        touch(item, false);
        persist();
      }
      layout(open);
      paint();
      if (open) comment.focus();
      else if (left) status.textContent = "Kept as a comment: no change was asked for.";
    };
    alternative.onchange = () => {
      other.hidden = !alternative.checked;
      if (d.asking) d.asking = wanted();
      // The request is already confirmed: it follows the checkbox, and so does the link.
      else if (pressed("changes", d.state)) d.state = wanted();
      touch(item, !d.asking);
      persist();
      checkComment();
    };
    panel.querySelectorAll("[data-decision]").forEach((b) => {
      b.onclick = (event) => {
        // The second click of a double click would land on the next shot, already open.
        if (event.detail > 1) return;
        const state = b.dataset.decision,
          previous = { ...d };
        if (pressed(state, d.state) && !d.asking) {
          // Clicking the active decision undoes it. With a request open, it only drops the request.
          d.state = "pending";
          d.asking = "";
          touch(item);
          layout(false);
          paint();
          persist();
          forget();
          return;
        }
        if (state === "changes") {
          d.asking = wanted();
          layout(true);
          checkComment();
          comment.focus();
          return;
        }
        d.state = state;
        d.asking = "";
        touch(item);
        layout(false);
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
      d.asking = "";
      touch(item);
      layout(false);
      paint();
      persist();
      settled(previous);
    };
    comment.oninput = () => {
      d.comment = comment.value;
      touch(item, false);
      checkComment();
      persist();
    };
    suggestion.oninput = () => {
      d.suggestion = suggestion.value;
      touch(item, false);
      persist();
    };
    refreshPanel = () => {
      const open = !fields.hidden && (confirm.hidden || !!d.asking);
      fill();
      layout(open);
      paint();
      checkComment();
    };
    fill();
    layout(false);
    paint();
    if (d.asking) checkComment();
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
      exportButton.onclick = () => exportReview();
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
  if (save?.last) takeSaved(save.last, false);
  mount();
  persist();
  addEventListener("storage", (e) => {
    if (e.key === key) sync();
  });
  // A page that was put aside (another tab in front, the Back button) may have missed what the others wrote.
  addEventListener("pageshow", (e) => {
    if (e.persisted) sync();
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) sync();
  });

  // Text written in the comment of a shot without asking for a change: the save says it, so that nobody waits for it.
  function looseComments() {
    const titles = data.items
      .filter((item) => {
        const { state, comment } = decisions[item.id];
        return (
          ["pending", "approved"].includes(state) && comment.trim() && comment !== (item.review?.comment || "")
        );
      })
      .map(nameOf);
    if (!titles.length) return "";
    const more = titles.length > 3 ? ` and ${titles.length - 3} more` : "";
    return (
      ` What you wrote in ${titles.slice(0, 3).join(", ")}${more} went as a comment, not as a change request. ` +
      "To ask for a change, open the shot and click “Ask for changes”."
    );
  }
  function exportReview(tries = 0) {
    if (pull().news) repaint();
    const [rival] = rivals.values();
    if (rival) {
      note(`Choose which decision counts in the shot ${nameOf(rival.item)} and save again.`, true);
      return;
    }
    for (const item of data.items) {
      const d = decisions[item.id],
        link = linkOf(d);
      if (d.asking) {
        note(
          `The change request in the shot ${nameOf(item)} is not confirmed. Open it and confirm the request, ` +
            "or click “Close comment” to leave it out.",
          true,
        );
        return;
      }
      if (["changes", "alternative"].includes(d.state) && !d.comment.trim()) {
        note(`The shot ${nameOf(item)} still needs a note on what to change. Open it and write one line.`, true);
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
            `The link to another video in the shot ${nameOf(item)} must be a public https address, ` +
              "with no password or access code. Fix the link or delete it.",
            true,
          );
          return;
        }
      }
    }
    const sent = {};
    const result = {
      ...data,
      exportedAt: new Date().toISOString(),
      items: data.items.map((i) => {
        const { state, comment, updatedAt } = decisions[i.id];
        sent[i.id] = updatedAt;
        // `null` says that nobody touched the shot; with no `updatedAt` at all, the import cannot know it.
        const time = updatedAt ? { updatedAt } : untimed.has(i.id) ? {} : { updatedAt: null };
        return { ...i, state, comment, suggestion: linkOf(decisions[i.id]), ...time };
      }),
    };
    if (save && save.url && save.token) {
      // Served by `gb.py serve`: the decisions go straight into the project, without
      // the Downloads folder and without the person having to find the file.
      note("Saving to the project…");
      // `seen` is the last file that this page took in: the server gives back a newer one instead of covering it.
      fetch(`${save.url}?seen=${encodeURIComponent(seen)}`, {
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
              if (body.newer && tries < 5) return body;
              throw Object.assign(new Error(String(response.status)), { reason: body.error });
            });
        })
        .then((answer) => {
          if (answer.newer) {
            const current = takeSaved(answer.newer, true);
            persist();
            if (current) exportReview(tries + 1);
            else
              note(
                "The shots changed after you opened this page, and newer decisions are already saved in the project. " +
                  "Reload the page, look at the shots and save again.",
                true,
              );
            return;
          }
          for (const item of data.items) decisions[item.id].base = sent[item.id];
          seen = answer.name;
          write();
          repaint();
          note("");
          announce(
            "Decisions saved in the project (" +
              answer.name +
              "). Go back to the chat and say “saved”." +
              looseComments(),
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
  // The time goes in the name: with a fixed one, the browser called the second file “(1)” and the page did not know.
  let lastStamp = "",
    repeated = 0;
  function fileName() {
    const now = new Date(),
      two = (number) => String(number).padStart(2, "0"),
      day = `${now.getFullYear()}${two(now.getMonth() + 1)}${two(now.getDate())}`,
      stamp = `${day}-${two(now.getHours())}${two(now.getMinutes())}${two(now.getSeconds())}`;
    repeated = stamp === lastStamp ? repeated + 1 : 0;
    lastStamp = stamp;
    return `getbrolls-review-${stamp}${repeated ? `-${repeated}` : ""}.json`;
  }
  function download(result) {
    const name = fileName();
    const url = URL.createObjectURL(
      new Blob([JSON.stringify(result, null, 2)], { type: "application/json" }),
    );
    const a = document.createElement("a");
    a.href = url;
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    // The biggest gap in the journey was here: the page ended and nothing told the person to go back.
    announce(
      `Decisions saved to ${name} (in your Downloads folder). ` +
        "Now go back to the chat and say where you saved it." +
        looseComments(),
      name,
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
