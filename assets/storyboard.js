(() => {
  const templates = [...document.querySelectorAll("template[data-shot]")];
  const select = document.getElementById("select"),
    viewer = document.getElementById("viewer"),
    // Held by reference: the review script moves these controls, and `replaceChildren` takes
    // whatever lives in the viewer out of the document until it is mounted again.
    prev = document.getElementById("prev"),
    next = document.getElementById("next");
  if (!templates.length) return;
  // Open on the first shot that has a real preview (issue #16, finding 3).
  const firstPreview = templates.findIndex((t) => t.dataset.preview === "1");
  let index = firstPreview >= 0 ? firstPreview : 0,
    mode = "side",
    sceneView = "scene";
  // The assembled scene is vertical; a landscape B-roll on its own needs a wider column.
  function fit() {
    const scene = viewer.querySelector(".scene"),
      image = viewer.querySelector(".presenter .image-box img");
    viewer.classList.toggle("broll-only", !!scene && sceneView === "broll");
    viewer.classList.toggle(
      "wide",
      !!image && image.naturalWidth > image.naturalHeight && (!scene || sceneView === "broll"),
    );
    viewer.querySelectorAll("[data-scene-view]").forEach((button) =>
      button.setAttribute("aria-pressed", String(button.dataset.sceneView === sceneView)),
    );
  }
  function stop() {}
  function wire() {
    viewer.querySelectorAll("[data-gif]").forEach((button) =>
      button.addEventListener("click", () => {
        const playing = button.getAttribute("aria-pressed") === "true";
        button.querySelector("img").src = playing
          ? button.dataset.poster
          : button.dataset.gif;
        button.setAttribute("aria-pressed", String(!playing));
        const label = button.querySelector("span");
        if (label) label.textContent = playing ? "▶ Play shot" : "■ Stop GIF";
      }),
    );
  }
  function render() {
    stop();
    const t = templates[index];
    viewer.replaceChildren(t.content.cloneNode(true));
    viewer.querySelector(".presenter").hidden = mode === "material";
    viewer.classList.toggle("single", mode === "material");
    const caption = viewer.querySelector(":scope > .caption-content");
    const captionBox = document.getElementById("caption");
    if (caption) {
      const material = viewer.querySelector(".material");
      if (document.body.classList.contains("film-board") || viewer.querySelector(".review-panel"))
        material.insertBefore(caption, viewer.querySelector(".review-panel"));
      else captionBox.replaceChildren(caption);
    } else captionBox.replaceChildren();
    viewer.querySelector(".presenter .image-box img")?.addEventListener("load", fit);
    viewer.querySelectorAll("[data-scene-view]").forEach(
      (button) =>
        (button.onclick = () => {
          sceneView = button.dataset.sceneView;
          fit();
        }),
    );
    fit();
    if (!matchMedia("(prefers-reduced-motion: reduce)").matches)
      viewer.querySelectorAll("[data-gif]").forEach((button) => {
        const img = button.querySelector("img");
        img.loading = "eager";
        img.src = button.dataset.gif;
        button.setAttribute("aria-pressed", "true");
        const label = button.querySelector("span");
        if (label) label.textContent = "■ Stop GIF";
      });
    select.value = String(index);
    prev.disabled = index === 0;
    next.disabled = index === templates.length - 1;
    document.getElementById("position").textContent =
      `${String(index + 1).padStart(2, "0")} / ${String(templates.length).padStart(2, "0")}`;
    document
      .querySelectorAll("[data-index]")
      .forEach((b) =>
        b.setAttribute(
          "aria-current",
          String(Number(b.dataset.index) === index),
        ),
      );
    wire();
  }
  // Says which shot opened. It is in the page from the start, empty: a status that arrives with text is often not read.
  const opened = document.createElement("p");
  opened.id = "opened-shot";
  opened.setAttribute("role", "status");
  opened.style.cssText =
    "position:absolute;width:1px;height:1px;margin:0;overflow:hidden;clip-path:inset(50%);white-space:nowrap";
  viewer.after(opened);
  // `quiet` is for a caller that already moves the focus to the shot it opens.
  function go(target, quiet = false) {
    const held = document.activeElement;
    index = Math.max(0, Math.min(templates.length - 1, target));
    render();
    opened.textContent = quiet ? "" : select.options[index].textContent;
    // The browser drops the focus of a control that left the page or was disabled. The microtask runs
    // after the review script has put the controls back.
    queueMicrotask(() => {
      if (held === select) select.focus({ preventScroll: true });
      else if (!held.isConnected || held.disabled) keepFocus(held);
    });
  }
  function keepFocus(held) {
    const heading = document.querySelector(".review-panel h2"),
      now = document.activeElement;
    // Whoever opened the shot may have moved the focus already, as Ask for changes does.
    if (!heading || (now !== held && now !== document.body)) return;
    heading.tabIndex = -1;
    heading.focus({ preventScroll: true });
  }
  window.getbrollsGo = go;
  select.addEventListener("change", () => go(Number(select.value)));
  prev.onclick = () => go(index - 1);
  next.onclick = () => go(index + 1);
  document.querySelectorAll("[data-index]").forEach(
    (b) =>
      (b.onclick = () => {
        go(Number(b.dataset.index));
        document.getElementById("viewer").scrollIntoView({ block: "start" });
        queueMicrotask(() => select.focus({ preventScroll: true }));
      }),
  );
  document.querySelectorAll("[data-mode]").forEach(
    (b) =>
      (b.onclick = () => {
        mode = b.dataset.mode;
        document
          .querySelectorAll("[data-mode]")
          .forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
        render();
      }),
  );
  document.addEventListener("keydown", (e) => {
    if (
      /INPUT|SELECT|TEXTAREA/.test(e.target.tagName) ||
      e.altKey ||
      e.ctrlKey ||
      e.metaKey
    )
      return;
    if (e.key === "ArrowRight") {
      e.preventDefault();
      go(index + 1);
    } else if (e.key === "ArrowLeft") {
      e.preventDefault();
      go(index - 1);
    }
  });
  window.addEventListener("pagehide", stop);
  render();
})();
