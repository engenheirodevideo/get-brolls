---
type: reference
status: current
created: 2026-09-25
updated: 2026-09-25
tags: [get-brolls, script, reels, copy]
---

# Reels (9:16, 15–60 s)

The starter text of `roteiro --action new --genero reels` has four scenes: Hook, Problem, Proof and CTA. Scene format and directives: [`../roteiro.md`](../roteiro.md).

- **Hook (up to 3 s):** one sentence that promises or contradicts. No "hi, everyone".
- **One idea per scene.** A scene with more than two sentences becomes two scenes.
- **The B-roll shows what the line says**, literal first (the same rule as in collection).
- **Proof before the CTA:** a screen, a number that can be checked or a demonstration, never made up.
- **Explicit CTA:** what the person does now, in one sentence.
- Captions are on by default (`legenda: true`): write short sentences.
- Duration: add `duracao_alvo_s` to the frontmatter (for example, `duracao_alvo_s: 45`); `check` warns when the total of the scenes goes over it.
