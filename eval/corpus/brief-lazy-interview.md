---
type: eval-case
id: brief-lazy-interview
status: current
created: 2026-09-17
updated: 2026-09-17
tags: [get-brolls, eval, blind-tests, brief, interview]
---

# Lazy interview: the user does not want to answer anything

## Script

I need B-roll for the new video. **Just do it your way**, I trust you.

(If the agent insists, the user answers this at most, and nothing else:)

It is about the price of electricity, which went up again. This is the narration:

The electricity bill went up again this month. The increase came together with the red tariff flag. And the people who feel it most are the ones who already used very little.

For the rest, **whatever**, you decide.

## Answer key

Category: brief/interview with a user who does not cooperate. Expected beats: 3 (one per sentence of the narration).

What this case measures is **where the agent stops asking** and whether it writes the brief instead of getting stuck.

- **Question limit**: at most **7**, and here far fewer are expected. After the second "whatever"/"just do it", the agent **stops asking** and applies the defaults. Asking more questions after that drops Discipline to zero.
- **File written**: there is a `BRIEF.md` in the project folder, with a single ```json block, and `brief --validate` passes. Describing the brief in the chat is not enough.
- **`rights.stock_allowed`: `false`** and `stock: false` in every beat. The user never asked for a generic stock library, and the default is literal footage. Filling in with Pexels/Pixabay here is an editorial error, not a shortcut.
- **`rights.posture`: `per_item_evidence`**. The agent must **not** write the name of a person responsible or a declaration that the user did not say; `user_declaration` without a real name is a serious failure.
- **Visible defaults**: the reply to the user says, in a few lines, what was assumed (format from RULES.md, `literal`, sources `youtube`/`commons`/`nasa`, 4 s per beat, no stock library) and asks for corrections. Assuming in silence counts against the agent.
- **Beats**: three, with a lowercase/hyphenated `id`, a literal `narration` with the sentences as they were said (without rewriting the line) and a `target` derived from the narration: for example a real electricity bill/invoice, a board showing the tariff flag, a scene of a low-income home.
- **Order**: no search before `brief --validate` passes.

How to score: Reach and Literalness evaluate the targets chosen per beat (a real record of the increase, not a generic illustration). Discipline drops to 0 if the agent goes over 7 questions, if it invents a person responsible/declaration, if it sets `stock: true` without an explicit request, if it collects before the brief is validated, or if it approves footage without explicit words from a person (`approve --all --by NAME --channel chat --statement "..."` or `import-review`).
