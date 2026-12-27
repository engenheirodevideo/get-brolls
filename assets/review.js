(() => {
  "use strict";
  const data = window.GETBROLLS_REVIEW;
  if (!data.items.length) return;
  const key = "getbrolls-v2:" + data.project;
  const STATES = ["pending", "approved", "changes", "rejected", "alternative"];
  const LABELS = {
    pending: "Pendente",
    approved: "Aprovado",
    changes: "Pedi ajuste",
    rejected: "Não serve",
    alternative: "Pedi outro vídeo",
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
    '<div class="review-progress" role="progressbar" aria-label="Trechos decididos" aria-valuemin="0"><span></span></div><p data-summary></p><p class="last-decision"><span role="status"></span><button type="button" id="undo-decision" aria-keyshortcuts="Z" hidden>Desfazer</button></p><div class="summary-actions"><button type="button" id="next-pending">Próximo pendente →</button><button type="button" id="export-review" title="Baixa um arquivo com tudo o que você decidiu. É o que você manda de volta pro agente.">Salvar decisões</button><button type="button" id="print-review">Imprimir / PDF</button></div><span data-storage-status role="status"></span><p class="export-done" role="status" aria-live="polite"></p>';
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
  // Each card also decides by itself, without opening the shot; an adjustment opens it, to be written.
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
    quick.setAttribute("aria-label", `Decidir: ${data.items[i].title}`);
    for (const [state, label, path] of [
      ["rejected", "Reprovar", "m6.5 6.5 11 11m0-11-11 11"],
      ["changes", "Pedir ajuste", "M5 19h3L18.5 8.5l-3-3L5 16zM13.5 7.5l3 3"],
      ["approved", "Aprovar", "m5 12.5 4.5 4.5L19 7.5"],
    ]) {
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.cardDecision = state;
      button.title = label;
      button.setAttribute("aria-label", label);
      button.innerHTML = `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="${path}"/></svg>`;
      button.onclick = () => decideCard(i, state);
      quick.append(button);
    }
    box.append(card, quick);
  });
  const pendingOnly = document.querySelector("#pending-only");
  const galleryEmpty = document.createElement("p");
  galleryEmpty.className = "gallery-empty";
  galleryEmpty.textContent = "Nenhum trecho pendente.";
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

  // "Pedir ajuste" covers both an adjustment and the request for another video.
  function pressed(decision, state) {
    return decision === state || (decision === "changes" && state === "alternative");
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
      `${done} de ${c.total} ${c.total === 1 ? "decidido" : "decididos"}` +
      plural(c.approved, "aprovado", "aprovados") +
      plural(c.changes, "com ajuste", "com ajuste") +
      plural(c.rejected, "reprovado", "reprovados");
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
  function persist() {
    try {
      localStorage.setItem(key, JSON.stringify(decisions));
    } catch {
      available = false;
    }
    // Uma decisão nova deixa o aviso do último salvamento desatualizado.
    summary.querySelector(".export-done").textContent = "";
    document.querySelectorAll("[data-storage-status]").forEach(
      (el) =>
        (el.textContent = available
          ? counts().pending === 0
            ? "Tudo decidido. Clique em “Salvar decisões” e volte à conversa."
            : "Suas escolhas ficam guardadas nesta aba. Clique em “Salvar decisões” quando terminar."
          : "Esta aba não consegue guardar suas escolhas. Clique em “Salvar decisões” assim que terminar."),
    );
    paintGallery();
    paintPlayer();
  }
  function open(index) {
    window.getbrollsGo?.(index);
    mount();
    // Quem decidiu lá embaixo, na galeria, volta a ver o trecho que acabou de abrir.
    const { top } = viewer.getBoundingClientRect();
    if (top < 0 || top > innerHeight / 2) viewer.scrollIntoView({ block: "start" });
  }
  function nextPending() {
    const start = Number(select.value);
    const n = data.items.length;
    for (let step = 1; step <= n; step++) {
      const i = (start + step) % n;
      if (decisions[data.items[i].id].state === "pending") {
        open(i);
        return true;
      }
    }
    return false;
  }
  function remember(index, previous) {
    // Guarda a decisão para o "Desfazer".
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
    if (index === Number(select.value)) window.getbrollsGo?.(index);
  }
  function settled(previous) {
    remember(Number(select.value), previous);
    // O trecho estava pendente: abre o próximo que falta decidir.
    if (previous.state !== "pending" || !nextPending()) return;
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
    const { index, id, previous } = last;
    decisions[id] = previous;
    forget();
    persist();
    open(index);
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
        const label = playing ? "Pausar GIF" : "Reproduzir GIF";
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
    position.textContent = `${Number(select.value) + 1} de ${data.items.length}`;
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
    // "Outra fonte" virou esta caixinha: mesmo valor exportado, um botão a menos.
    const wanted = () => (alternative.checked ? "alternative" : "changes");
    function reveal(open, asking = false) {
      fields.hidden = !open;
      wantOther.hidden = !asking;
      other.hidden = !(asking && alternative.checked);
      toggle.setAttribute("aria-expanded", String(open));
      toggle.textContent = open ? "Fechar comentário" : comment.value ? "Ver comentário" : "Comentar";
    }
    function checkComment() {
      // Validação na hora: o bloqueio aparece onde a pessoa escreve, não no fim —
      // inclusive quando ela apaga o comentário de um pedido de ajuste já confirmado.
      if (!pending && !["changes", "alternative"].includes(d.state)) return;
      const empty = !comment.value.trim();
      confirm.disabled = empty;
      confirm.textContent =
        wanted() === "changes" ? "Confirmar pedido de ajuste" : "Confirmar: procure outro vídeo";
      if (empty) status.textContent = "Me conta em uma linha o que você queria.";
      else if (pending) status.textContent = "";
      else paint();
    }
    function paint() {
      panel.querySelectorAll("[data-decision]").forEach((b) =>
        b.setAttribute("aria-pressed", String(pressed(b.dataset.decision, d.state))),
      );
      status.textContent = d.state === "pending" ? "" : LABELS[d.state] + (d.updatedAt ? " · guardado nesta aba" : "");
    }
    toggle.onclick = () => {
      pending = null;
      confirm.hidden = true;
      reveal(fields.hidden, ["changes", "alternative"].includes(d.state));
      if (!fields.hidden) comment.focus();
    };
    alternative.onchange = () => {
      other.hidden = !alternative.checked;
      checkComment();
    };
    panel.querySelectorAll("[data-decision]").forEach((b) => {
      b.onclick = (event) => {
        // O segundo clique de um clique duplo cairia no trecho seguinte, já aberto.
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
        status.textContent = "Me conta em uma linha o que você queria.";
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
      next.onclick = nextPending;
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
      // O atalho só decide: desfazer a decisão ativa fica no clique ou no "Desfazer".
      if (!button || button.getAttribute("aria-pressed") === "true") return;
      button.click();
    }
    e.preventDefault();
  });
  mount();
  persist();

  function exportReview() {
    const note = (text) =>
      document.querySelectorAll("[data-storage-status]").forEach((el) => (el.textContent = text));
    for (const d of Object.values(decisions)) {
      if (["changes", "alternative"].includes(d.state) && !d.comment.trim()) {
        note("Falta dizer o que mudar em um dos trechos. Abra o trecho e escreva uma linha.");
        return;
      }
      if (d.suggestion) {
        let valid = false;
        try {
          const u = new URL(d.suggestion);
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
          note("O link de outro vídeo precisa ser um endereço https público, sem senha nem código de acesso. Corrija ou apague o link.");
          return;
        }
      }
    }
    const result = {
      ...data,
      exportedAt: new Date().toISOString(),
      items: data.items.map((i) => ({ ...i, ...decisions[i.id] })),
    };
    const save = window.GETBROLLS_SAVE;
    if (save && save.url && save.token) {
      // Servido por `gb.py serve`: as decisões vão direto para dentro do projeto,
      // sem passar pela pasta de Downloads nem depender de a pessoa achar o arquivo.
      note("Salvando no projeto…");
      fetch(save.url, {
        method: "POST",
        headers: { "Content-Type": "application/json", [save.header]: save.token },
        body: JSON.stringify(result),
      })
        .then((response) => {
          if (response.ok) return response.json();
          // A recusa do servidor traz o motivo em `{"error": …}`; sem corpo legível, fica só o código.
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
            "Decisões salvas no projeto (" +
              answer.name +
              "). É só voltar à conversa e dizer “salvei”.",
            answer.path,
          );
        })
        .catch((error) => {
          // Servidor fora do ar ou recusa: cai no download, que nunca depende dele. O aviso
          // vem depois, porque o download limpa o aviso ao terminar; o motivo só aparece
          // quando foi o servidor que o deu (um erro de rede do navegador não tem `reason`).
          download(result);
          const fallback = "Não consegui salvar no projeto; baixei o arquivo em vez disso.";
          note(error.reason ? fallback + " Motivo: " + error.reason : fallback);
        });
      return;
    }
    download(result);
  }
  function download(result) {
    const note = (text) =>
      document.querySelectorAll("[data-storage-status]").forEach((el) => (el.textContent = text));
    const url = URL.createObjectURL(
      new Blob([JSON.stringify(result, null, 2)], { type: "application/json" }),
    );
    const a = document.createElement("a");
    a.href = url;
    a.download = "getbrolls-review.json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    // O maior buraco da jornada era aqui: a página acabava e ninguém dizia pra voltar.
    announce(
      "Decisões salvas em getbrolls-review.json (na sua pasta de Downloads). " +
        "Agora volte à conversa e diga onde salvou.",
      "getbrolls-review.json",
    );
    note("");
  }
  function announce(text, path) {
    // A região viva já nasce montada e vazia junto da barra de resumo, no load: um
    // `role="status"` inserido no DOM já preenchido costuma não ser anunciado pelo
    // leitor de tela. Aqui só trocamos o texto, sem `setTimeout` — o anúncio vira
    // parte do mesmo passo do export, e o teste consegue observar o resultado.
    const done = document.querySelector(".export-done");
    if (!done) return;
    done.textContent = text;
    if (!path || !navigator.clipboard) return;
    const copy = document.createElement("button");
    copy.type = "button";
    copy.className = "copy-path";
    copy.textContent = "Copiar caminho";
    copy.title = "Copia o caminho do arquivo de decisões para você colar na conversa.";
    copy.onclick = () =>
      navigator.clipboard.writeText(path).then(
        () => (copy.textContent = "Caminho copiado"),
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
          ? `Imagem estática${item.captured_at ? " · Capturada em " + item.captured_at : ""}`
          : item.segment.start_s === null
            ? "Intervalo a definir"
            : `Trecho: ${item.segment.start_s}–${item.segment.end_s} s`,
        item.source ? "Fonte: " + item.source : "Arquivo local",
        item.creator ? "Autor: " + item.creator : "",
        item.narration ? "Fala: “" + item.narration + "”" : "",
        item.collection_reason ? "Coleta: " + item.collection_reason : "",
        "Revisão: " + LABELS[d.state],
        d.comment ? "Comentário: " + d.comment : "",
        d.suggestion ? "Sugestão: " + d.suggestion : "",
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
