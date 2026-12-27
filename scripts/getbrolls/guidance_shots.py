"""What `guidance` says about the shots of a step: their names, the range of a command, and why one cannot go on."""

from .runtime import one_line

# Why no command takes an approved shot further: (for the agent, for the person).
STOPPED_REASONS = {
    "rules": (
        "RULES.md blocks its source now, and `permit` and `fetch` refuse it",
        "your current rules (RULES.md) block its source",
    ),
    "view_only": (
        "its source is view only, and there is no file for `fetch` to collect",
        "its source only lets people watch, and has no file for me to collect",
    ),
}


def shot_name(row):
    """The title of the shot, and its beat when it has one, in one line."""
    beat = f" (beat {one_line(row['shot'])})" if row.get("shot") else ""
    return f"“{one_line(row.get('title') or row['id'])}”{beat}"


def with_range(command, start, end):
    """The ready `preview` command with a range that this video has, in place of the one of the template."""
    return command.replace("--start 0 --end 5", f"--start {start} --end {end}")


def stopped_texts(stopped, most):
    """`(why, for_human)` of the approved shots that cannot go on as they are, with at most `most` of them named."""
    listed = stopped[:most]
    rest = len(stopped) - len(listed)
    reasons = [f"{row['id']}: {STOPPED_REASONS[row['reason']][0]}" for row in listed]
    shots = [f"{shot_name(row)}: {STOPPED_REASONS[row['reason']][1]}" for row in listed]
    why = (
        f"{len(stopped)} approved shot(s) cannot be collected: {'; '.join(reasons)}"
        + (f"; and {rest} more. " if rest else ". ")
        + "With the answer of the person: `resolve --file` records their own file, and `reject` takes the shot out."
    )
    each, them = ("each of them", "them") if len(stopped) > 1 else ("this shot", "it")
    ask = f"Send me your own file for {each}, or tell me to take {them} out and I will look for another source."
    if any(row["reason"] == "rules" for row in stopped):
        ask += " If the rule is what should change, tell me and we will change RULES.md."
    if len(stopped) == 1:
        return why, f"I cannot collect a shot that you approved. {shots[0]}. {ask}"
    lines = [f"I cannot collect {len(stopped)} shots that you approved:", *(f"- {shot}" for shot in shots)]
    return why, "\n".join([*lines, *([f"- (+{rest} more)"] if rest else []), ask])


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
