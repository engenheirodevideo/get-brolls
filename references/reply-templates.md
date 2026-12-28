---
type: reference
status: current
created: 2026-09-17
updated: 2026-12-27
tags: [get-brolls, copy, templates]
---

# Response templates

Ready-made text for the agent to talk to the person. The agent sends it in the language of the
person, with the button names as they appear on the page. Adapt the data between `<>`; do not
change the tone or invent URLs, files or conditions of use that you do not have. The terms used
here follow the [glossary](glossary.md).

---

## 1. Storyboard delivery

> **Your review page is ready:** <URL>
>
> Click the link (or paste it in the browser). You will see <N> shots; for each one, choose
> **✕ reject**, **Ask for changes** or **✓ approve**. Inside "Ask for changes" there is a
> checkbox for "Not this video: find another one".
>
> When you finish, there are two ways to send me your decisions. Choose one:
> • **On the page:** click **"Save decisions"** in the bar at the top. It saves in the project;
>   come back here and say "saved".
> • **Here in the chat:** if you approved everything, just tell me **"approved all"** and I
>   will record it here, with no file at all.
>
> While you are on the page, I stop and wait. Tell me when you are done and I will continue.

Only when the page cannot save in the project (the server is off, or the page was opened from disk) does the
button download a file: then ask the person where it is and import it with `import-review --file`.

Offer the chat route only when the person is really going to approve: approval is never inferred
from silence. If they say "approved all", record exactly the IDs that you showed:
`approve --candidate ID1 --candidate ID2 --by "NAME" --channel chat --statement "THEIR EXACT WORDS"`.
Use `--all` only when every candidate with a preview was shown: "approved all"
means "all the ones you showed me", not "every preview file that was left on the disk".

---

## 2. Conditions of use (the `permit` moment)

> Before I download, I need one thing from you. I know **where** each shot came from, but I
> **do not know whether you can publish it**. That changes by channel, by country and by type of
> video, and whoever publishes it is responsible for it.
>
> Open the link to the original (it is on the card) and look at the license or the description.
> Then tell me, in your own words, what you found. Examples of what works:
> • "NASA's official channel, public domain"
> • "Creative Commons BY license on the video itself"
> • "I talked to the creator by direct message and they authorized it"
> • "It is a short news quotation and I will give credit"
>
> I keep this next to the file, in a credits file. If you are not sure about one of
> them, tell me "I will skip this one" and I will not download it.

Never fill in the evidence on your own, and do not summarize what the person said: record their
exact words.

---

## 3. "Where are my files?"

> 🎬 **Ready: <N> files.**
>
> `<path of the folder>/entrega/`
>
> | File | What it is | Duration |
> |---|---|---|
> | `<file>.mp4` | <short description> | <N> s |
>
> In your editor, import the clips from `broll/`, where the names never change; `entrega/` has the same clips by part of the
> video, to check and to send. The files are already cut to the range you approved.
>
> Open **`entrega/README.md`**: it is the table of everything: which shot belongs to which
> part of the video, the file, the state and the rights. Each folder has an **`ORIGEM.md`** (the
> origin record) that says where that shot came from, who the creator is and what you told me
> about being able to use it. Keep it with the project: it is your proof if anyone asks.
>
> This folder is an organized copy; the original clips stay in `<broll/ or brolls/clips/>`, and I
> can rebuild `entrega/` at any time.
>
> Want more shots? Call me again and say "open the folder <name>", and I will continue from where
> we stopped.

---

## 4. Source unavailable

> <Source> did not let me get this shot now: <reason in everyday language: the site asked for
> a pause / the video is no longer online / this video can only be watched, not downloaded>.
>
> It is not your fault, and it does not spoil anything that is already done. Two options:
> • I look for another video that shows the same thing (tell me and I will do it), or
> • you send me a link that you already have.
>
> The <N> shots I already got are still here, and you can review them in the meantime.

When it is a pause the site requires, give the concrete time and say what to do in the meantime.
Never insist on the same source during the pause.

---

## 5. Status in 5 lines

Pass on what `status` returns, without paraphrasing the next step:

> **Folder:** <name of the project folder>
> **Shots:** <N> found · <N> with a preview ready · <N> approved · <N> downloaded
> **Now:** <summary.do.for_human>
> **Waiting for you:** <what only you can do, or "nothing, leave it to me">
> **If it gets stuck:** tell me "status" and I will read everything again and get back to you.
