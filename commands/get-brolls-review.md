---
name: get-brolls-review
description: Builds the local Storyboard, hands over the URL for the person to decide and imports the saved decisions.
---

# Send the previews for review

Use this when the candidates already have previews and someone needs to approve them. It is most useful when the reviewer **is not** the person in the chat.

1. Generate the Storyboard with the previews that already exist:

```sh
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" review --project PROJECT
```

2. Start the page in the background, so that it does not block the conversation:

```sh
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" serve --background --project PROJECT
```

3. Give the person the URL that the command returned (by default `http://127.0.0.1:8767/review.html`) and say, in one line, what they do there: look at each shot, click **Approve**, **Ask for changes** or **Reject**, and click **Save decisions** at the end. Warn them that opening the file straight from disk, without this URL, may turn saving off. Then **stop and wait** for the person to say that they saved ("salvei" or "saved").

4. When they tell you, import:

```sh
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" import-review --by "NAME OF THE PERSON" --project PROJECT
```

Without `--file`, it picks the most recent file in `brolls/reviews/` on its own. If the page says that it downloaded the decisions (`getbrolls-review-<date>-<time>.json`), ask for the path of that file and add `--file "PATH"`. `--by` is the real name of whoever decided: never yours, never "user".

5. `summary.line` and `applied[]` say what was recorded: the shot, its `state`, the `comment` and the `suggestion` (a link). `unchanged` counts the shots that the person left alone: they keep the decision that they had, and a shot left pending is not a decision. Then **do what they asked for before you ask for any other decision**: for `changes`, generate the preview again with the range that the comment asks for; for `alternative`, record the other video (`resolve --url` with their link, or a new `search`), preview it and `reject` the old one. `status` lists the same requests in `change_requests` until each one is answered.

   `skipped[]` has the reason for each skipped item (`signature_mismatch` = the range or the source changed after the decision; `stale_epoch` = the decision on record, or what the shot shows, changed after that page was generated; `already_imported` = an earlier import already recorded this same decision, nothing to do; `invalid_item` = the shot cannot take that decision yet, for example an approval with no preview, and `detail` says what to do). Tell the person which ones were skipped and generate the preview again for those that need it.

6. Stop the server when you finish:

```sh
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" serve --stop --project PROJECT
```

If the person who decides is in the chat itself, you do not need the board: describe the contact sheets, ask "approve all, or which ones?" and record the IDs you showed with `approve --candidate ID1 --candidate ID2 --by NAME --channel chat --statement "exact words"` (`--all` only when you showed all of them). Silence is never approval.
