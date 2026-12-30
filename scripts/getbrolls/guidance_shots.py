"""What `guidance` says about the shots of a step: their names, the range and link of a command, and why one stops."""

import re
import urllib.parse

from .runtime import one_line

# What a link keeps when it goes into a command. The rest of what a URL may hold (`$ ' ( ) ; !`) and everything that
# it may not (quotes, a backtick, a space) can mean something to a terminal, inside double quotes too, and has a
# percent form that names the same page.
LINK_KEEPS = "-._~:/?#[]@&*+,=%"
# `%DATABASE_URL%` survives that, because `%DA` looks like one more percent form, and cmd would put the value of the
# variable in the address. With the next character in its percent form too, no name is left between the two `%`.
_LINK_VARIABLE = re.compile(r"(%[A-Fa-f][0-9A-Fa-f])([A-Za-z0-9_.-])(?=[^%]*%)")

# What `status_report._broken_clip` found: (why, the sentence for the person).
BROKEN_CLIP_TEXTS = {
    "missing": (
        "The collected clip `{name}` is missing from the project: `fetch` brings it back.",
        (
            "The clip `{name}` is no longer in the project. I will bring it back now. If you have the file somewhere "
            "else and prefer it, put it back in its place first."
        ),
    ),
    "changed": (
        (
            "The collected clip `{name}` changed after it was collected: `fetch` collects it again and keeps the "
            "changed file next to it, under another name."
        ),
        (
            "The clip `{name}` changed after I collected it: it may be your edit. Shall I bring the collected clip "
            "back? Your file stays next to it, under another name."
        ),
    ),
    "another": (
        (
            "The collected photo `{name}` is not the one that was approved: `fetch` collects the approved photo and "
            "keeps the other one next to it, under another name."
        ),
        (
            "The photo `{name}` is not the one that you approved: the source gave another file for it. I will collect "
            "the approved one now. The other one stays next to it, under another name."
        ),
    ),
}

# Why no command takes an approved shot further: (for the agent, for the person). `file` is the name of its file.
STOPPED_REASONS = {
    "rules": (
        "RULES.md blocks its source now, and `permit` and `fetch` refuse it",
        "your current rules (RULES.md) block its source",
    ),
    "view_only": (
        "its source is view only, and there is no file for `fetch` to collect",
        "its source only lets people watch, and has no file for me to collect",
    ),
    "original_changed": (
        "its file on this computer has another content now, which is on record as another shot",
        "its file changed on your computer after you approved it, and the new version is already another shot here",
    ),
    "original_edited": (
        "its file `{file}` on this computer has another content now, and `resolve --file` records it as another shot",
        "its file `{file}` changed on your computer after you approved it",
    ),
    "original_missing": (
        (
            "its file `{file}` is no longer where it was: if the person moved it, run `resolve --file` with the new "
            "path and the same options as the first time (if the file has a new name and had no --title, add --title "
            "with the old name)"
        ),
        "its file `{file}` is no longer where it was on your computer",
    ),
    "copy_changed": (
        (
            "its working copy `{file}` changed after it was downloaded, and `preview` and `fetch` refuse it: move that "
            "file out of `.getbrolls-sources/` and run `preview` again"
        ),
        "the file that I had downloaded for it, `{file}`, was changed",
    ),
    "draft_changed": (
        (
            "its file `{file}` has another version now, which is on record as another shot, and `preview` refuses "
            "the one of this shot"
        ),
        "its file `{file}` on your computer has another version now, which is already another shot here",
    ),
    "draft_edited": (
        (
            "its file `{file}` has another content now, and `preview` refuses it: `resolve --file` records the new "
            "version as another shot, and then `reject` takes this one out"
        ),
        "its file `{file}` changed on your computer after I recorded it",
    ),
}

# What `shot_source` says of the file of a shot that nobody has seen, when the words for an approved one do not fit.
DRAFT_REASONS = {"original_changed": "draft_changed", "original_edited": "draft_edited"}

# The question when every shot of the list stopped for the same reason; `them` is `it` for a single shot.
STOPPED_ASKS = {
    "original_changed": (
        "Shall I take {them} out and keep the new version? If you prefer the old one, put that file back first."
    ),
    "original_edited": (
        "Shall I record the new version and show it to you before anything else? If you prefer the one that you "
        "approved, put that file back first."
    ),
    "original_missing": (
        "Where is the file now? You can also put it back in its place, or tell me to take {them} out and I will look "
        "for another source."
    ),
    "copy_changed": "Shall I put the changed file aside and download it again?",
    "draft_changed": (
        "Do you want to see the version of {them} that I recorded? Then put that file back. If not, tell me to take "
        "{them} out."
    ),
    "draft_edited": (
        "Shall I record the new version and show it to you? If you prefer the earlier one, put that file back first."
    ),
}


def shot_name(row):
    """The title of the shot, and its beat when it has one, in one line."""
    beat = f" (beat {one_line(row['shot'])})" if row.get("shot") else ""
    return f"“{one_line(row.get('title') or row['id'])}”{beat}"


def same_footage(row):
    """Is the answer to this request a new preview of the same footage? Not for a photo, nor for a blocked source."""
    another = row["state"] != "changes" and not row.get("same_video")
    return not another and not row.get("image") and not row.get("refused")


def request_how(row):
    """How the agent answers the request, and what takes it out of the list."""
    if same_footage(row):
        return (
            "generate its preview again with the range that the request asks for (the command has the current one), "
            "look at the contact sheet and show the shot again"
        )
    if answer := row.get("answer"):
        done = "show it" if answer["preview"] else "generate its preview, show it"
        return f"the other one is already on record as {answer['id']}: {done}, and then `reject` this one"
    why = (
        ""
        if row["state"] == "alternative"
        else "RULES.md blocks its source now: "
        if row.get("refused")
        else "a photo has no range to change: "
    )
    return f"{why}record the other one, generate its preview, show it, and then `reject` this one"


def change_request_text(row):
    """What the person asked for in the Storyboard about one shot, in their own words and on one line."""
    link = f", with the link {one_line(row['suggestion'])}" if row.get("suggestion") else ""
    return f"“{one_line(row['comment'])}”{link}"


def _request_line(row):
    kind = ", another video" if row["state"] == "alternative" else ""
    return f"{shot_name(row)}{kind}: {change_request_text(row)}"


def request_texts(ready, held, most):
    """`(why, for_human)` of the requests that can go on, with at most `most` of them named; `held` more cannot yet."""
    first, listed = ready[0], ready[:most]
    rest = len(ready) - len(listed)
    if len(ready) == 1:
        asked = f"You asked for a change in the shot {_request_line(first)}. I will do it and show you the result."
    else:
        asked = "\n".join(
            [
                f"You asked for changes in {len(ready)} shots:",
                *(f"- {_request_line(row)}" for row in listed),
                *([f"- (+{rest} more, in `change_requests` of `status`)"] if rest else []),
                "I will do them and show you the result.",
            ]
        )
    why = (
        f"The person asked for a change in {len(ready)} shot(s), and that comes before any new question to them. "
        f"For {first['id']}, {change_request_text(first)}: {request_how(first)}."
    )
    if not held:
        return why, asked
    why += f" In {held} more shot(s) the change waits for an answer of the person: the step after these says which."
    return (
        why,
        f"{asked} You asked for one in {held} more shot(s) too, and I will ask you something about it after that.",
    )


def stopped_request_texts(held, most):
    """`(why, for_human)` when `preview` would refuse the shot of every request (`stopped`, why)."""
    rows = [row["stopped"] for row in held]
    reasons = [f"{row['id']}: {_stopped_reason(row['stopped'], 0)}" for row in held[:most]]
    lines = [f"{_request_line(row)}. {_held_reason(row)}" for row in held[:most]]
    rest = len(held) - len(lines)
    why = (
        f"The person asked for a change in {len(held)} shot(s), and `preview` would refuse each one: "
        f"{'; '.join(reasons)}" + (f"; and {rest} more. " if rest else ". ") + _WITH_THE_ANSWER
    )
    if len(held) == 1:
        return why, f"You asked for a change that I cannot make yet, in the shot {lines[0]}. {_stopped_ask(rows)}"
    more = [f"- (+{rest} more, in `change_requests` of `status`)"] if rest else []
    opening = f"You asked for changes in {len(held)} shots, and I cannot make them yet:"
    return why, "\n".join([opening, *(f"- {line}" for line in lines), *more, _stopped_ask(rows)])


def _held_reason(row):
    """Why the request waits, as a sentence; it names the shot when it is about the other video, and not about this."""
    stopped = row["stopped"]
    reason = _stopped_reason(stopped, 1)
    return f"{reason[0].upper()}{reason[1:]}" if stopped["id"] == row["id"] else f"{shot_name(stopped)}: {reason}"


# An id shorter than this could be in the address of another page by chance.
_TELLING_ID = 6


def _page(link):
    parts = urllib.parse.urlsplit(link)
    return (parts.hostname or "").removeprefix("www."), urllib.parse.unquote(parts.path).rstrip("/")


def same_video(c, link):
    """Is this candidate the video of `link`? By the id of the source, or by the address of its page; nothing is asked
    to the source, so a short link that leads to the page of the video is not recognized."""
    ident = str(c.get("source_id") or "")
    try:
        if len(ident) >= _TELLING_ID and re.search(
            rf"(?<![\w-]){re.escape(ident)}(?![\w-])", urllib.parse.unquote(link)
        ):
            return True
        return bool(_page(link)[1]) and _page(c.get("source_url") or "") == _page(link)
    except ValueError:
        return False


def link_for_command(link):
    """The address of a link that somebody typed on the page, with nothing that a terminal could read as a command.

    Quoting is not enough: a suggested command has double quotes on Windows, where PowerShell and Git Bash still run
    `$(...)`. None when the address has no such form (a host name that does not exist as a DNS name).
    """
    try:
        host = urllib.parse.urlsplit(link).netloc
        if not host.isascii():
            link = link.replace(host, host.encode("idna").decode("ascii"), 1)
        link = urllib.parse.quote(re.sub(r"%(?![0-9A-Fa-f]{2})", "%25", link), safe=LINK_KEEPS)
        return _LINK_VARIABLE.sub(lambda found: f"{found[1]}%{ord(found[2]):02X}", link)
    except ValueError:
        return None


def _stopped_reason(row, reader):
    """Why this shot stopped, for the agent (`reader` 0) or for the person (1)."""
    return STOPPED_REASONS[row["reason"]][reader].format(file=one_line(row.get("file") or ""))


def _over_the_limit(shot):
    """What the agent does when the range of the shot is over the preview limit of this computer."""
    return (
        f" Its range is over the preview limit: run it with GB_PREVIEW_MAX_SECONDS={shot['limit_s']}."
        if shot.get("limit_s")
        else ""
    )


def newer_texts(newer):
    """`(why, for_human)` of `preview` for the new version of an approved file, which nobody has seen (`newer`)."""
    return (
        f"The file of an approved shot changed, and its new version, {newer['id']}, has no preview yet: the person "
        "chooses between the two after seeing it." + _over_the_limit(newer),
        (
            f"The new version of {shot_name(newer)} is on record. I will generate its preview and show it to you, and "
            "then you choose which of the two stays."
        ),
    )


def copy_texts(lost):
    """`(why, for_human)` of `preview` for an approved shot whose downloaded file is gone (`lost`)."""
    return (
        (
            f"The file downloaded for the approved shot {lost['id']} is no longer in `.getbrolls-sources/` (the "
            "project was moved, or that folder was cleaned): `preview` brings it again, and then `fetch` collects "
            "the shot." + _over_the_limit(lost)
        ),
        (
            f"The file that I had downloaded for {shot_name(lost)} is no longer there: the project folder may have "
            "been moved. I will download it again and then collect the shot that you approved. If the source gives "
            "another file now, I will show it to you again first."
        ),
    )


_WITH_THE_ANSWER = (
    "With the answer of the person: `resolve --file` records their own file, and `reject` takes the shot out."
)


def _stopped_ask(stopped):
    """The question about these shots: the one of their reason, when it is the same for all of them."""
    each, them = ("each of them", "them") if len(stopped) > 1 else ("this shot", "it")
    ask = f"Send me your own file for {each}, or tell me to take {them} out and I will look for another source."
    if len({row["reason"] for row in stopped}) == 1:
        ask = STOPPED_ASKS.get(stopped[0]["reason"], ask).format(them=them)
    if any(row["reason"] == "rules" for row in stopped):
        ask += " If the rule is what should change, tell me and we will change RULES.md."
    return ask


def stopped_texts(stopped, most, drafts=False):
    """`(why, for_human)` of the shots that cannot go on as they are, with at most `most` of them named: approved
    ones, or `drafts`, which nobody has seen yet."""
    listed = stopped[:most]
    rest = len(stopped) - len(listed)
    reasons = [f"{row['id']}: {_stopped_reason(row, 0)}" for row in listed]
    shots = [f"{shot_name(row)}: {_stopped_reason(row, 1)}" for row in listed]
    what = "shot(s) with no preview cannot be shown" if drafts else "approved shot(s) cannot be collected"
    why = f"{len(stopped)} {what}: {'; '.join(reasons)}" + (f"; and {rest} more. " if rest else ". ") + _WITH_THE_ANSWER
    ask = _stopped_ask(stopped)
    if len(stopped) == 1:
        opening = "I cannot show you a shot yet" if drafts else "I cannot collect a shot that you approved"
        return why, f"{opening}. {shots[0]}. {ask}"
    opening = f"show you {len(stopped)} shots yet" if drafts else f"collect {len(stopped)} shots that you approved"
    lines = [f"I cannot {opening}:", *(f"- {shot}" for shot in shots)]
    return why, "\n".join([*lines, *([f"- (+{rest} more)"] if rest else []), ask])


def deliver_texts(missing, outdated, stopped=None):
    """`(why, for_human)` of `deliver`: `missing` checked clips are not in `entrega/`, `outdated` ones have to leave.

    With none of them, a clip is still at an earlier place, or left files there. `stopped`: why it would fail now."""
    if stopped:
        return stopped, f"The delivery cannot be finished yet. {stopped}"
    if not missing and not outdated:
        return "entrega/ still has files where the plan had them before: `deliver` puts each one in its place now.", (
            "The folder `entrega/` still has files from an earlier organization. I will organize it again, so that it "
            "holds only what you approved, each clip in its place. The clips stay in the project."
        )
    if not missing:
        them = "a clip that you" if outdated == 1 else f"{outdated} clips that you"
        why = (
            f"entrega/ still holds {outdated} clip(s) of shots that were rejected or that left the script: `deliver` "
            "takes them out."
        )
        return why, (
            f"The folder `entrega/` still has {them} did not keep. I will organize it again so that it holds only what "
            "you approved. The clips stay in the project."
        )
    # `brolls/` stores by hash; whoever opens the folder needs names made for people.
    return "A checked file is not yet in entrega/, the folder that the person opens.", (
        "I will organize the checked clips in `entrega/`, one folder per beat, with the contact sheet and the origin "
        "of each clip next to it: use it to check and to send. In the editor, import the collected clips themselves "
        "(`broll/` in a project made with `init`), because their names never change."
    )


def nothing_left_texts(rejected, blocked):
    """`(why, for_human)` when candidates exist and none of them can still be decided."""
    parts = [f"{rejected} rejected"] if rejected else []
    parts += [f"{blocked} that RULES.md blocks now, or whose source has nothing to show"] if blocked else []
    reason = ": every one was rejected" if not blocked else ": the others were rejected" if rejected else ""
    why = (
        f"No candidate is left to decide ({' and '.join(parts)}): the project needs other footage, from another "
        "search (`search`) or from a link or file that the person gives (`resolve`)."
    )
    return why, (
        f"No shot found so far can be used{reason}. I will search for other ones and show you the options. If you know "
        "what was missing in them, or have a link or a file, tell me before I start."
    )
