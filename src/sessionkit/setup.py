"""`sessionkit setup`: make this host's mail ready, write the operator, then
define the assistant (`run_agent`: the file `session start NAME` resolves, and
the box it hears, so a seat started that way hears mail to NAME). Last, it
asks `ears backends` whether the ears' model is there, and says so when it is
not (`ears_model_missing`): read only, never `ears install`, never the exit.

Mail first. sessionmail's mail setup verb (argv in `MAIL_SETUP_ARGV`) makes
the mail root and the first boxes, the operator's box among them, and the
operator below is written only for a box that exists. The kit calls the verb
by its argv and reads its exit: 0 every step done, 4 steps are left for you,
1 a step failed, 2 refused. A sessionmail without the verb (0.1.0) gets the
exact step printed instead, and the run goes on to the operator, which then
refuses unless `--mailbox` or `--address` names it: only the verb can say
which box is the operator's.

The operator lives in the `session` tool's settings cascade (sessiontools'
`session operator` reads it). This step writes ONE drop-in,
`~/.sessionkit/tools/settings/session.d/10-operator.json`:

    {"_about": "...", "operator": {"mailbox": "<box>"}}     or
    {"_about": "...", "operator": {"address": "<address>"}}

Rules:

- The operator is the human at this keyboard: the box or address they name
  with `--mailbox` / `--address`, else the box sessionmail names as the
  operator's (`operator_box`: the first `box:` row of `message setup
  --dry-run`). sessionmail owns that rule and reads the ACCOUNT's home, which
  `$HOME` need not be, so the kit never recomputes it. No name is
  ever a default here.
- A mailbox is written only if sessionmail says it EXISTS (`message box
  path NAME` exits 0). Otherwise nothing is written: refuse, exit 1, and say
  how to name yourself.
- `privileged` is never written. It defaults to the operator alone.
- An operator file left at the 0.1.0 place (`LEGACY_OPERATOR_FILE`), with
  none at the new place, stops the run: write nothing, print one line naming
  both files, exit 1. That file is only checked for existence: never opened,
  never copied, never a fallback.
- An operator already configured is never overwritten: `session operator`
  reporting one, or any host-layer settings file holding a top-level
  `operator` key, means write nothing. A host-layer file we cannot read
  means write nothing either.
- No environment variable decides what is written. `AGENT_OPERATOR_ADDR` is
  removed from `session operator`'s environment, and "configured" is read
  only from the fields settings alone fill (`mailbox`, `privileged`).
- The write is exclusive and atomic: a temp file whose name does NOT end in
  `.json` (the cascade reads every `*.json`, and one bad file there erases
  the operator for every reader), hard-linked into place, then removed.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from sessionkit import phoneowner

# Every settings path the kit reads or writes is built by `settings_folder`
# from these names, under $HOME: `~/.sessionkit/<package>/settings/`. No
# variable or config file moves them.
SETTINGS_HOME = ".sessionkit"
SETTINGS_DIR = "settings"
# The package whose settings folder holds the `session` command's files.
SETTINGS_PACKAGE = "tools"
# The settings cascade's host layer for the `session` command (sessiontools
# `settings.sources`: `<tool>.json`, then `<tool>.d/*.json` in name order).
SETTINGS_TOOL = "session"
DROP_IN_DIR = f"{SETTINGS_TOOL}.d"
DROP_IN_NAME = "10-operator.json"
OPERATOR_KEY = "operator"
# The documents the kit ships for the person being recorded (settled's
# consent page opens them): every `*.md` in this package's `docs/` folder.
# `run_docs` writes each to `~/.sessionkit/docs/` when it is missing or has
# changed, and never deletes one there. No variable moves the folder.
DOCS_PACKAGE_DIR = "docs"
DOCS_HOME = "docs"
MAILBOX_KEY = "mailbox"
ADDRESS_KEY = "address"
PRIVILEGED_KEY = "privileged"
# Stranded-file detection ONLY: where sessionkit 0.1.0 wrote the operator.
# `setup` checks that this file EXISTS (a stat) and refuses while the new one
# is absent. It never opens, copies, moves or writes it, and never falls back
# to it: no value is ever read from this path.
LEGACY_OPERATOR_FILE = "~/.settings/session/session.d/10-operator.json"
# INSTALL.md ships in neither the wheel nor the sdist, so a pointer to it names
# the repository it lives in: pyproject's Repository URL, which a wheel-installed
# user can open (tests/test_setup.py holds the two equal).
REPOSITORY = "https://github.com/sessionkit/sessionkit"
ABOUT = (
    "written by `sessionkit setup`: the operator. Edit it to change it. "
    f"See INSTALL.md, in {REPOSITORY}."
)

# Sets the ask address in `session operator`, never privilege (sessiontools). It
# is removed from the child's environment so it cannot read as "configured".
ASK_ADDRESS_ENV = "AGENT_OPERATOR_ADDR"
SUBPROCESS_TIMEOUT = 10.0

# Domains reserved for examples (RFC 2606) and the docs' own placeholder: an
# address there is a pasted example, not the human, so it is refused.
PLACEHOLDER_DOMAINS = ("example", "example.com", "example.net", "example.org")
PLACEHOLDER_HOSTS = ("your-host",)

EXIT_OK = 0
EXIT_REFUSED = 1
# Done what it could; steps are left for you (the mail step: the verb said 4,
# or this sessionmail has no verb). The operator's own outcome is 0 or 1.
EXIT_STEPS_LEFT = 4

HINT = (
    "Name yourself: sessionkit setup --address YOUR-ADDRESS, or "
    "sessionkit setup --mailbox NAME (a box `message box path NAME` finds)."
)


@dataclass
class Outcome:
    """What a run did: its exit code and the lines it prints."""

    code: int
    lines: list[str] = field(default_factory=list)


class ShapeError(ValueError):
    """A flag value that can never be an operator (a usage error)."""


# --- the shapes we accept -----------------------------------------------------


def check_mailbox_shape(name: str) -> str:
    """NAME is ONE plain box name: the shape sessiontools derives an address from
    (no separator, no `@`, not `.`/`..`), with no whitespace and no leading
    `-` (it would read as a flag to `message`)."""
    if (
        not name
        or name in (".", "..")
        or "/" in name
        or "\\" in name
        or "@" in name
        or name.startswith("-")
        or any(ch.isspace() or not ch.isprintable() for ch in name)
    ):
        raise ShapeError(
            f"{name!r} is not a mail box name: one plain name, "
            "no '/', no '@', no spaces"
        )
    return name


def check_agent_shape(name: str) -> str:
    """NAME names the agent's mail box, so it is a mail box name. It names
    its file too (`<agents folder>/NAME.md`), so it may not start with `.`:
    `session start --list-agents` hides a dot-file, and a picker never offers it."""
    try:
        check_mailbox_shape(name)
    except ShapeError:
        raise ShapeError(
            f"{name!r} is not an agent name: one plain name, no '/', no '@', no spaces"
        ) from None
    if name.startswith("."):
        raise ShapeError(f"{name!r} is not an agent name: it may not start with '.'")
    return name


def check_address_shape(address: str) -> str:
    """ADDRESS is `local@domain`: exactly one `@`, both sides non-empty, no
    whitespace, and not an example domain (a pasted placeholder)."""
    local, at, domain = address.partition("@")
    if (
        not at
        or not local
        or not domain
        or "@" in domain
        or any(ch.isspace() or not ch.isprintable() for ch in address)
    ):
        raise ShapeError(f"{address!r} is not an address: name@host, one '@'")
    host = domain.lower().rstrip(".")
    if (
        host in PLACEHOLDER_DOMAINS
        or host.endswith(".example")
        or host in PLACEHOLDER_HOSTS
    ):
        raise ShapeError(f"{address!r} is an example address; give your own address")
    return address


# --- the two reads: `session operator` and the host layer ----------------------


def _child_env(environ: Mapping[str, str]) -> dict[str, str]:
    """ENVIRON without the ask-address override (never a privilege source)."""
    return {k: v for k, v in environ.items() if k != ASK_ADDRESS_ENV}


def _find(program: str, environ: Mapping[str, str]) -> str | None:
    """PROGRAM's path on ENVIRON's PATH, or None."""
    return shutil.which(program, path=environ.get("PATH", os.defpath))


def _run(argv: Sequence[str], environ: Mapping[str, str], timeout: float | None = None):
    """Run ARGV, its program found on ENVIRON's PATH. None if the program is
    absent, times out, or cannot start; else the CompletedProcess. TIMEOUT
    defaults to SUBPROCESS_TIMEOUT, read at call time."""
    program = _find(argv[0], environ)
    if program is None:
        return None
    try:
        return subprocess.run(
            [program, *argv[1:]],
            env=_child_env(environ),
            capture_output=True,
            text=True,
            timeout=SUBPROCESS_TIMEOUT if timeout is None else timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def read_session_operator(environ: Mapping[str, str]) -> dict | None:
    """`session operator`'s one line of JSON, or None when it does not
    answer (absent, non-zero, a timeout, not a JSON object): the reader's
    fallback, "nothing configured"."""
    done = _run(["session", "operator"], environ)
    if done is None or done.returncode != 0:
        return None
    try:
        data = json.loads(done.stdout.strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError):
        return None
    return data if isinstance(data, dict) else None


def configured(answer: Mapping | None) -> bool:
    """An operator is configured: `mailbox` set, or `privileged` non-empty.
    Never `operator` alone: that field is the ask address, and the
    environment can fill it (sessiontools' operator rule 3)."""
    if not answer:
        return False
    mailbox = answer.get(MAILBOX_KEY)
    privileged = answer.get(PRIVILEGED_KEY)
    return (isinstance(mailbox, str) and bool(mailbox.strip())) or (
        isinstance(privileged, list) and bool(privileged)
    )


def host_layer_files(settings_dir: Path) -> list[Path]:
    """`session.json`, then `session.d/*.json` in name order: the files
    sessiontools reads for the host layer, the same selection."""
    out: list[Path] = []
    one = settings_dir / f"{SETTINGS_TOOL}.json"
    if one.is_file():
        out.append(one)
    drop_ins = settings_dir / DROP_IN_DIR
    if drop_ins.is_dir():
        out.extend(
            sorted(p for p in drop_ins.iterdir() if p.is_file() and p.suffix == ".json")
        )
    return out


def scan_host_layer(settings_dir: Path) -> Outcome | None:
    """None if no host-layer file holds `operator` and all read cleanly.
    Otherwise the Outcome that stops the run. This only asks "is there an
    `operator` key?"; it never decides who is privileged."""
    holders: list[Path] = []
    for path in host_layer_files(settings_dir):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError) as e:
            return _cannot_read(path, f"cannot read it ({e.__class__.__name__})")
        except json.JSONDecodeError as e:
            return _cannot_read(path, f"not JSON ({e.msg}, line {e.lineno})")
        if not isinstance(data, dict):
            return _cannot_read(path, "not a JSON object")
        if OPERATOR_KEY in data:
            holders.append(path)
    if holders:
        return Outcome(
            EXIT_OK,
            [f"An operator is already set in {holders[0]}; nothing written."],
        )
    return None


def _cannot_read(path: Path, why: str) -> Outcome:
    return Outcome(
        EXIT_REFUSED,
        [
            f"Cannot use {path}: {why}. Nothing written.",
            "Fix or remove that file, then run sessionkit setup again.",
        ],
    )


# --- the box ------------------------------------------------------------------


def box_exists(name: str, environ: Mapping[str, str]) -> tuple[bool, str]:
    """sessionmail's own answer: `message box path NAME` exits 0 when the
    box exists. Anything else (exit 2, absent, a timeout) is "cannot
    establish it", with the reason."""
    done = _run(["message", "box", "path", name], environ)
    if done is None:
        return (
            False,
            "could not ask sessionmail (`message` not found or did not answer)",
        )
    if done.returncode == 0:
        return True, ""
    return False, f"sessionmail has no box named {name!r}"


# --- the write ----------------------------------------------------------------


def drop_in_path(settings_dir: Path) -> Path:
    return settings_dir / DROP_IN_DIR / DROP_IN_NAME


def drop_in_text(block: Mapping[str, str]) -> str:
    return json.dumps({"_about": ABOUT, OPERATOR_KEY: dict(block)}, indent=2) + "\n"


def write_exclusive(target: Path, text: str) -> str | None:
    """Create TARGET holding TEXT, only if it does not exist. None on
    success, else why not. Never a partial target and never a stray
    `*.json`: the temp's name ends in `.tmp-<pid>`, and it is removed. A
    folder that cannot be made (a file in the way, no permission) is a
    reason too, never a traceback: the caller's other halves have run, and
    their lines must still print."""
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return f"could not make {target.parent} ({e.strerror or e.__class__.__name__})"
    temp = target.with_name(f".{target.name}.tmp-{os.getpid()}")
    try:
        # A temp by this pid's name is a dead run's leftover (no live process
        # shares the pid): clear it, so FileExistsError below means the TARGET.
        temp.unlink(missing_ok=True)
        with open(temp, "x", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.link(temp, target)
    except FileExistsError:
        return f"{target} appeared while this ran; left it alone"
    except OSError as e:
        return f"could not write {target} ({e.strerror or e.__class__.__name__})"
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass
    return None


# --- mail: sessionmail's setup verb, called by its argv -----------------------

# sessionmail's mail setup verb, `message setup` (listed on `message --help`).
# Every call and every printed step is built from this ONE constant.
MAIL_SETUP_ARGV: tuple[str, ...] = ("message", "setup")
# The verb rebuilds the maps on a postfix host; give it longer than a read.
MAIL_SETUP_TIMEOUT = 120.0

# The verb's exits (sessionmail docs/message-setup.md).
MAIL_DONE = 0
MAIL_FAILED = 1
MAIL_REFUSED = 2
MAIL_LEFT = 4

MAIL_DOC = f'INSTALL.md, "Mail between agents", in {REPOSITORY}'


def mail_setup_boxes(
    mailbox: str | None,
    address: str | None,
    agent: str | None,
    seat: str | None = None,
) -> tuple[str, ...]:
    """The boxes the installer asks the verb for, as `--box NAME` each.

    `--mailbox NAME` passes NAME, so a named box on a fresh install is made
    before the operator check looks for it. Then the agent's box (`--agent`,
    default `claude`): a seat started with `session start NAME` hears the
    box NAME, so the box must exist for mail to it to land. Then the default
    seat's box, SEAT (`default_seat`: the name `session agent default`
    prints), whatever `--agent` names: the seat a bare `session start`
    takes hears it, and `session start` only checks for that box, never
    makes it. SEAT is None when that verb did not answer; then no default
    seat's box is asked for. Each name is passed once. The verb's own floor
    (the operator's box, `operator.mailbox`, else the installing account's
    name) is made besides. A session's own box is made by its pager, never
    here. The verb is idempotent: a box that exists stays.
    """
    del address  # an address needs no box
    boxes = [name for name in (mailbox, agent, seat) if name is not None]
    return tuple(dict.fromkeys(boxes))


def mail_setup_argv(boxes: Sequence[str], dry_run: bool) -> list[str]:
    """The verb's argv: MAIL_SETUP_ARGV, `--dry-run`, then `--box NAME` each."""
    argv = list(MAIL_SETUP_ARGV)
    if dry_run:
        argv.append("--dry-run")
    for box in boxes:
        argv += ["--box", box]
    return argv


def _verb() -> str:
    return " ".join(MAIL_SETUP_ARGV)


def _no_verb(why: str, boxes: Sequence[str] = ()) -> Outcome:
    """This sessionmail cannot run the verb: print the exact step instead,
    with the `--box NAME` setup would have passed (the agent's among them),
    so running it later makes the same boxes a run of the verb would."""
    step = " ".join(mail_setup_argv(boxes, dry_run=False))
    return Outcome(
        EXIT_STEPS_LEFT,
        [
            f"Mail not set up: {why}.",
            (
                f"A newer sessionmail has it. Until you have that, set mail up by "
                f"hand ({MAIL_DOC}); once you do, run: {step}"
            ),
        ],
    )


# A step mail setup leaves, as its next-steps block names it: one numbered
# line, "  N. ID (STATE): DETAIL" (sessionmail's next_steps).
LEFT_STEP = re.compile(r"^  \d+\. (\S+) \(([A-Z]+)\): (.*)$")

RERUN_AFTER = "Mail setup left steps for you (above); re-run sessionkit setup after."
LEFT_ONLY = "Mail setup left steps for you (above)."


def rerun_can_help(lines: Sequence[str]) -> bool:
    """Whether a re-run of sessionkit setup can change what mail setup left.

    Yes when a step left is one setup applies itself: a TODO (a sudo line it
    could not run without a terminal), or a step that waits on another (it
    is applied once that one is fixed). A BLOCKED or MANUAL step that nothing
    waits on is the person's alone: its own line names it and what to do,
    and a re-run finds it the same. Lines that name no step (a verb that
    prints no next-steps block) keep the hint: nothing says it cannot help.
    """
    steps = [m.groups() for m in map(LEFT_STEP.match, lines) if m]
    if not steps:
        return True
    return any(state == "TODO" or "waits on " in detail for _id, state, detail in steps)


def _output_lines(done: subprocess.CompletedProcess) -> list[str]:
    return (done.stdout or "").splitlines() + (done.stderr or "").splitlines()


def run_mail_setup(
    *,
    boxes: Sequence[str] = (),
    dry_run: bool = False,
    environ: Mapping[str, str],
) -> Outcome:
    """Run sessionmail's mail setup verb and read its exit.

    First `<verb> --help`: a sessionmail without the verb (0.1.0 answers
    "No such command", exit 2) gets the exact step printed, never a guess.
    Then the verb itself, its output passed through as it is:

    - 0, every step done: EXIT_OK.
    - 4, steps left for you (the verb names them): EXIT_STEPS_LEFT. A dry
      run answers 4 while any step is still to do, and 0 only once every
      step is done.
    - 1, a step failed, or 2, refused before anything was applied, or any
      other answer: EXIT_REFUSED, with what to do.
    """
    program = MAIL_SETUP_ARGV[0]
    if _find(program, environ) is None:
        return _no_verb(f"`{program}` is not on the PATH", boxes)
    probe = _run([*MAIL_SETUP_ARGV, "--help"], environ)
    if probe is None:
        return _no_verb(f"`{_verb()} --help` did not answer", boxes)
    if probe.returncode != 0:
        return _no_verb(
            f"this sessionmail has no `{_verb()}` "
            f"(`{_verb()} --help` exited {probe.returncode})",
            boxes,
        )

    argv = mail_setup_argv(boxes, dry_run)
    done = _run(argv, environ, timeout=MAIL_SETUP_TIMEOUT)
    if done is None:
        return Outcome(
            EXIT_REFUSED,
            [
                (
                    f"Mail setup did not finish: `{' '.join(argv)}` did not answer "
                    f"within {MAIL_SETUP_TIMEOUT:g}s."
                ),
                f"Run it yourself to see where it stops: {' '.join(argv)}",
            ],
        )
    lines = _output_lines(done)
    code = done.returncode
    if code == MAIL_DONE:
        return Outcome(EXIT_OK, lines)
    if code == MAIL_LEFT:
        # A dry run applies nothing, so the verb answers 4 while any step is
        # still to do, a fresh host's included (measured); it leaves the
        # steps for the real run, not for you.
        if dry_run:
            after = (
                "Dry run: mail setup has steps still to do (above). Without "
                "--dry-run it does what it can and names the rest."
            )
        else:
            # The re-run hint only where a re-run can change the outcome.
            after = RERUN_AFTER if rerun_can_help(lines) else LEFT_ONLY
        return Outcome(EXIT_STEPS_LEFT, lines + [after])
    if code == MAIL_FAILED:
        why = "a mail setup step failed; what ran before it stays"
    elif code == MAIL_REFUSED:
        why = "mail setup refused; nothing was applied"
    else:
        why = f"mail setup exited {code}, which it never does"
    return Outcome(
        EXIT_REFUSED,
        lines
        + [
            f"{why[0].upper()}{why[1:]}. Fix what it names, then run sessionkit setup again."
        ],
    )


# --- the operator's box: sessionmail's answer, never the kit's own -----------

# The plan's step states (sessionmail docs/message-setup.md). A box row in one
# of these names a box the verb makes or has made.
BOX_USABLE = ("DONE", "TODO")
_BOX_ROW = re.compile(r"^\s+box:(\S+)\s+([A-Z]+)\b:?\s*(.*)$")


def operator_box_from_plan(text: str) -> tuple[str | None, str]:
    """The operator's box in the plan TEXT that `message setup --dry-run`
    (no `--box`) prints: its FIRST `box:<name>` row, which sessionmail
    always makes the operator's (docs/message-setup.md, "The first boxes").
    (NAME, "") when that row is DONE or TODO; else (None, why), WHY saying
    what sessionmail said: no box row at all, a MANUAL `box:operator` (no
    operator and no usable name), or a box it cannot make (BLOCKED)."""
    for line in text.splitlines():
        row = _BOX_ROW.match(line)
        if row is None:
            continue
        name, state, detail = row.groups()
        said = f"box:{name} {state}" + (f": {detail.strip()}" if detail.strip() else "")
        if state in BOX_USABLE:
            return name, ""
        if name == "operator" and state == "MANUAL":
            return None, f"sessionmail has no operator's box ({said})"
        return None, f"sessionmail cannot make the operator's box ({said})"
    return None, f"`{_verb()} --dry-run` named no box (no `box:` row)"


def operator_box(environ: Mapping[str, str]) -> tuple[str | None, str]:
    """The operator's box, as sessionmail names it: (NAME, "") or (None, why).

    sessionmail owns the rule (`operator.mailbox` in the session tool's
    settings under the ACCOUNT's home, else the account's name), and the
    kit never recomputes it: `$HOME` need not be the account's home, and a
    second copy of the rule would disagree there. So the kit asks the verb
    for its plan, read only, with no `--box`, and reads the first box row.
    Anything that is not a usable answer is refused, with what sessionmail
    said; there is no fallback name."""
    argv = [*MAIL_SETUP_ARGV, "--dry-run"]
    done = _run(argv, environ, timeout=MAIL_SETUP_TIMEOUT)
    if done is None:
        return None, "could not ask sessionmail (`message` not found or did not answer)"
    if done.returncode not in (MAIL_DONE, MAIL_LEFT):
        lines = [x.strip().rstrip(".") for x in _output_lines(done) if x.strip()]
        said = lines[-1] if lines else ""
        return None, f"`{' '.join(argv)}` exited {done.returncode}" + (
            f": {said}" if said else ""
        )
    return operator_box_from_plan(done.stdout or "")


# --- the agent: the file `session start NAME` resolves -------------------------

# The assistant setup defines when no `--agent` is given.
DEFAULT_AGENT = "claude"

# The default seat: the seat a bare `session start` takes on this host. Its
# name is read from sessiontools, never written here: `session agent
# default` prints the vendor's own word (one line, exit 0), the same word a
# bare `session start` gives its seat. Its box is asked for on every run,
# beside the `--agent` box (mail_setup_boxes), and with no `--agent` it is
# the seat "hey NAME" wakes (run_wake): one word, from one place.
DEFAULT_SEAT_ARGV: tuple[str, ...] = ("session", "agent", "default")
# The verb reads no host state and answers at once; a slow one is not waited on.
DEFAULT_SEAT_TIMEOUT = 5.0


def default_seat(environ: Mapping[str, str]) -> str | None:
    """The default seat's name: `session agent default`'s one line, or None.

    None when the verb does not answer (not on the PATH, a sessiontools
    without it, non-zero, a timeout) or prints anything but one name of an
    agent's shape. No name stands in for it: an unknown seat is said so
    (SEAT_UNKNOWN_LINE), never guessed."""
    done = _run(DEFAULT_SEAT_ARGV, environ, timeout=DEFAULT_SEAT_TIMEOUT)
    if done is None or done.returncode != 0:
        return None
    lines = (done.stdout or "").splitlines()
    if len(lines) != 1:
        return None
    try:
        return check_agent_shape(lines[0].strip())
    except ShapeError:
        return None


SEAT_UNKNOWN_LINE = (
    "The default seat has no name here: `{verb}` did not answer, so setup "
    "asked for no box and added no wake seat for it. Once a sessiontools "
    "that has the verb is installed, run sessionkit setup again."
)

# Where `session start NAME` looks for agents is sessiontools' to say, never
# the kit's to compute: no package computes another's root.
# The kit asks `session path agent --config --json`, with no NAME: exit 0 and
# one JSON object, `{"path", "source", "rung"}`, `path` the folder `session
# start` reads agent files from. Not `agent NAME --config`: that exits 2 for
# a NAME with no file yet, and setup's agent has none until it is written.
AGENTS_PATH_ARGV: tuple[str, ...] = ("session", "path", "agent", "--config", "--json")
# The verb only resolves a path and answers at once; a slow one is not waited on.
AGENTS_PATH_TIMEOUT = 5.0

AGENTS_UNKNOWN_LINE = (
    "No agent file written: `{verb}` did not answer, so setup does not know "
    "the folder `session start` reads agents from, and guesses none. Once a "
    "sessiontools that has the verb is installed, run sessionkit setup again."
)

# The reader: every agent `session start` would accept, one name a line.
LIST_AGENTS_ARGV: tuple[str, ...] = ("session", "start", "--list-agents")

# The one launch step, in sessionphone's final words: the same line its Delta
# bot prints. Spelled once: change it here only. A bare `session start` takes
# the default seat (sessiontools' `session agent default`), so the step is
# bare when setup's agent IS that seat. Any other agent, or no seat known (a
# sessiontools without the verb, where a bare start is plain), keeps the name.
LAUNCH_SENTENCE = "To hear Delta messages, start Claude with: session start {agent}"
LAUNCH_SENTENCE_SEAT = "To hear Delta messages, start Claude with: session start"

# The agent file. No `start:` keys: the seat is NOT keyed. No front matter at
# all: Claude Code (2.1.304, measured) names an agent by its file, so `name:`
# and `description:` are not needed. For any NAME but `claude` this text is
# the agent's prompt; for `claude`, Claude Code's own built-in agent of that
# name answers, and the file only has to exist for `session start` to find it.
AGENT_TEXT = """\
You are {agent}, a Claude Code assistant.

Written by `sessionkit setup`. `session start {agent}` starts Claude as
{agent}, so the session hears mail to the box {agent}. Edit this file as you
like: setup never writes over it.
"""


def agents_root(environ: Mapping[str, str]) -> Path | None:
    """The agents folder `session start` reads, as sessiontools names it.

    `session path agent --config --json`'s `path`, or None when the verb does
    not answer: not on the PATH, a sessiontools without it (argparse exits 2
    on `--config`), non-zero, a timeout, output that is not one JSON object,
    or a `path` that is not an absolute path. No folder stands in for it,
    ever: an unknown folder is said so (AGENTS_UNKNOWN_LINE), never guessed."""
    done = _run(AGENTS_PATH_ARGV, environ, timeout=AGENTS_PATH_TIMEOUT)
    if done is None or done.returncode != 0:
        return None
    try:
        data = json.loads(done.stdout or "")
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    path = data.get("path")
    if not isinstance(path, str) or not path.strip():
        return None
    root = Path(path)
    return root if root.is_absolute() else None


def agent_text(agent: str) -> str:
    return AGENT_TEXT.format(agent=agent)


def launch_sentence(agent: str, seat: str | None = None) -> str:
    """The launch step for AGENT: bare when AGENT is the default seat SEAT,
    else named. SEAT is None when `session agent default` did not answer."""
    if seat is not None and agent == seat:
        return LAUNCH_SENTENCE_SEAT
    return LAUNCH_SENTENCE.format(agent=agent)


def read_listed_agents(environ: Mapping[str, str]) -> list[str] | None:
    """`session start --list-agents`, one name a line, or None when it does
    not answer (absent, non-zero, a timeout): "not verified", never "absent"."""
    done = _run(LIST_AGENTS_ARGV, environ)
    if done is None or done.returncode != 0:
        return None
    return [line.strip() for line in done.stdout.splitlines() if line.strip()]


def run_agent(
    *,
    agent: str,
    dry_run: bool = False,
    environ: Mapping[str, str] | None = None,
) -> Outcome:
    """Write AGENT's file where `session start` looks, once; then verify.

    The folder is the one `session path agent --config` names (agents_root).
    When the verb does not answer, nothing is written and one line says so
    (AGENTS_UNKNOWN_LINE), a dry run too: no folder is guessed, and the code
    is EXIT_REFUSED, so no launch step that would fail is printed.

    Never clobbers: either layout `session start` reads (`<root>/NAME/NAME.md`,
    which wins, or `<root>/NAME.md`) already there means write nothing. A
    folder `<root>/NAME/` without its NAME.md, or a flat path that is not a
    file, is refused: `session start` could not start NAME from it, and
    writing beside it would not change that. AGENT is already shape-checked.
    No HOME is read: the folder is sessiontools' answer, not a path under one.
    """
    environ = os.environ if environ is None else environ
    root = agents_root(environ)
    if root is None:
        return Outcome(
            EXIT_REFUSED, [AGENTS_UNKNOWN_LINE.format(verb=" ".join(AGENTS_PATH_ARGV))]
        )
    folder = root / agent
    flat = root / f"{agent}.md"
    if folder.is_dir():
        inside = folder / f"{agent}.md"
        if inside.is_file():
            return Outcome(
                EXIT_OK, [f"Agent {agent!r} is already in {inside}; left as it is."]
            )
        return Outcome(
            EXIT_REFUSED,
            [
                (
                    f"No agent file written: {folder} exists without {agent}.md "
                    f"in it, so session start cannot start {agent!r}."
                ),
                f"Put {agent}.md in that folder, or remove it, then run sessionkit setup again.",
            ],
        )
    if flat.is_file():
        return Outcome(
            EXIT_OK, [f"Agent {agent!r} is already in {flat}; left as it is."]
        )
    if os.path.lexists(flat):
        return Outcome(
            EXIT_REFUSED,
            [
                f"No agent file written: {flat} exists and is not a file session start can read.",
                "Remove it, then run sessionkit setup again.",
            ],
        )
    text = agent_text(agent)
    if dry_run:
        return Outcome(EXIT_OK, [f"Would write {flat}:", text.rstrip("\n")])

    failed = write_exclusive(flat, text)
    if failed is not None:
        return Outcome(EXIT_REFUSED, [f"No agent file written: {failed}."])
    lines = [f"Wrote {flat}: the agent {agent!r}, not keyed."]

    listed = read_listed_agents(environ)
    verb = " ".join(LIST_AGENTS_ARGV)
    if listed is None:
        lines.append(f"Written; not verified: `{verb}` did not answer.")
        return Outcome(EXIT_OK, lines)
    if agent not in listed:
        lines.append(
            f"WARNING: `{verb}` does not list {agent!r}: the `session` on your "
            "PATH looks in another agents folder ($AGENTS_DIR, or another sessiontools)."
        )
        return Outcome(EXIT_REFUSED, lines)
    lines.append(f"{verb}: lists {agent!r}.")
    return Outcome(EXIT_OK, lines)


# --- the ears' model: read, never fetched -------------------------------------

# sessionvoice's read-only probe. Its last line is `silero    ok: PATH` or
# `silero    no model: ears install` (sessionvoice 0.2.1, `ears backends`).
EARS_BACKENDS_ARGV = ("ears", "backends")
# The probe answers in well under a second; a slow one is never waited on.
EARS_PROBE_TIMEOUT = 5.0
EARS_MODEL_LINE = (
    "The ears have no voice-activity model, so they cannot hear you: "
    "run `ears install` to fetch it."
)


def ears_model_missing(environ: Mapping[str, str]) -> bool:
    """True only when `ears backends` answers, exit 0, with a `silero` line
    saying `no model`. `ears` not on the PATH (no voice here), a timeout, a
    failure or output we do not know all read as False: say nothing. Setup
    never runs `ears install`; the user does."""
    done = _run(EARS_BACKENDS_ARGV, environ, timeout=EARS_PROBE_TIMEOUT)
    if done is None or done.returncode != 0:
        return False
    for line in (done.stdout or "").splitlines():
        name, _, state = line.strip().partition(" ")
        if name == "silero":
            return state.strip().startswith("no model")
    return False


# --- the wake seat: "hey NAME" wakes the seat ----------------------------------

# sessionvoice's wake verbs. `add` is idempotent (exit 0 with the seat
# already there), touches only that seat, and keeps a user's names for it;
# `list` is read only, exit 0 either way. A refusal is exit 1 with
# `ears wake: <reason>` on stderr. Setup never runs `ears services install`.
WAKE_ADD_ARGV: tuple[str, ...] = ("ears", "wake", "add")
WAKE_LIST_ARGV: tuple[str, ...] = ("ears", "wake", "list")
WAKE_TIMEOUT = 10.0

# A wake seat is only a name in the wake file. What wakes the seat is the
# turn mail the ears' `mail` service sends, from what the `keeper` heard
# (sessionvoice's docs/ears.md, "Wake seats"). So setup promises "hey NAME"
# only when sessionvoice's own read-only report says both run. Each of its
# service rows is `NAME   STATE`, the state one of `running, pid N`,
# `loaded, not running` or `not installed`; it exits 0 either way.
EARS_STATUS_ARGV: tuple[str, ...] = ("ears", "services", "status")
WAKE_SERVICES: tuple[str, ...] = ("keeper", "mail")
# The step that installs them, as the installer's end screen gives it
# (install.sh SPEECH_ARGV), with its cost as that screen states it.
EARS_SERVICES_STEP = "ears services install --agent {name}"
EARS_SERVICES_COST = "about 4.1 GB"


def wake_services_running(environ: Mapping[str, str]) -> bool:
    """True only when `ears services status` answers, exit 0, and its
    `keeper` row and its `mail` row each say `running, pid`. `ears` absent,
    a timeout, a failure, a row missing or output we do not know all read
    as False: the promise is never made on a guess. Read only; setup never
    runs `ears services install`."""
    done = _run(EARS_STATUS_ARGV, environ, timeout=EARS_PROBE_TIMEOUT)
    if done is None or done.returncode != 0:
        return False
    states: dict[str, str] = {}
    for line in (done.stdout or "").splitlines():
        name, _, state = line.strip().partition(" ")
        if name in WAKE_SERVICES and name not in states:
            states[name] = state.strip()
    return all(states.get(n, "").startswith("running, pid") for n in WAKE_SERVICES)


def wake_waiting_line(name: str) -> str:
    """The wake seat's line when it was added but nothing listens yet. The
    ears' services are launchd's, so on Linux it names no step to take."""
    if sys.platform.startswith("linux"):
        return (
            f'Wake seat {name!r} added: saying "hey {name}" in the room wakes it '
            "on a Mac only, for now. Here, write to it or call it."
        )
    step = EARS_SERVICES_STEP.format(name=name)
    return (
        f'Wake seat {name!r} added: "hey {name}" wakes it once the ears\' '
        f"services are installed and running ({EARS_SERVICES_COST}): {step}"
    )


def wake_step(name: str) -> str:
    """The one command that adds NAME's wake seat by hand."""
    return " ".join((*WAKE_ADD_ARGV, name))


def run_wake(*, name: str, dry_run: bool, environ: Mapping[str, str]) -> list[str]:
    """Add NAME as a wake seat with `ears wake add NAME`; one line either way.

    Only when `ears` is on the PATH. No ears, a refusal, a timeout: ONE line
    naming the step to run, and never the exit (as `ears_model_missing`). A
    dry run asks `ears wake list`, read only, and writes nothing. Once the
    seat is added, the line says "hey NAME" wakes it only when the ears'
    services are measured running (wake_services_running); else it says it
    will once they are, and names the step that installs them."""
    step = wake_step(name)
    if _find(WAKE_ADD_ARGV[0], environ) is None:
        return [
            (
                f"No wake seat added: `{WAKE_ADD_ARGV[0]}` is not on the PATH. "
                f"Once it is, run: {step}"
            )
        ]
    if dry_run:
        done = _run(WAKE_LIST_ARGV, environ, timeout=WAKE_TIMEOUT)
        listed = done is not None and done.returncode == 0
        if listed and any(
            line.split(":", 1)[0].strip() == name
            for line in (done.stdout or "").splitlines()
        ):
            return [
                f"Wake seat {name!r} is already there; a real run leaves its names as they are."
            ]
        return [f"Would add wake seat {name!r}: {step}"]
    done = _run((*WAKE_ADD_ARGV, name), environ, timeout=WAKE_TIMEOUT)
    if done is None:
        return [f"No wake seat added: `{step}` did not answer. Run it yourself: {step}"]
    if done.returncode != 0:
        why = next(
            (line.strip() for line in (done.stderr or "").splitlines() if line.strip()),
            f"it exited {done.returncode}",
        ).rstrip(".")
        return [f"No wake seat added ({why}). Fix that, then run: {step}"]
    if not wake_services_running(environ):
        return [wake_waiting_line(name)]
    return [f'Wake seat {name!r}: "hey {name}" wakes it.']


# --- the documents the kit ships ---------------------------------------------


def docs_folder(home: Path) -> Path:
    """Where the kit's documents land under HOME: `~/.sessionkit/docs/`."""
    return home / SETTINGS_HOME / DOCS_HOME


def shipped_docs() -> list[Path]:
    """The `*.md` files this package ships in its `docs/` folder, by name."""
    folder = Path(__file__).resolve().parent / DOCS_PACKAGE_DIR
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir() if p.is_file() and p.suffix == ".md")


def run_docs(*, dry_run: bool, home: Path) -> list[str]:
    """Write each shipped document to `docs_folder(home)` when it is missing
    or differs from the shipped text; one line per file, and never the exit.

    A write is a temp file beside the target and one rename, so a reader (the
    consent page serving `GET /docs/NAME.md`) never sees a half file. Nothing
    is deleted there: a document the kit stops shipping stays until the person
    removes it. A dry run names what it would do and makes nothing, not even
    the folder."""
    lines: list[str] = []
    folder = docs_folder(home)
    for source in shipped_docs():
        target = folder / source.name
        text = source.read_text(encoding="utf-8")
        try:
            same = target.is_file() and target.read_text(encoding="utf-8") == text
        except OSError as e:
            why = e.strerror or e.__class__.__name__
            lines.append(f"Document {target}: could not read it ({why}); left alone.")
            continue
        if same:
            lines.append(f"Document {target}: unchanged.")
            continue
        past = "replaced" if target.exists() else "written"
        if dry_run:
            verb = "replace" if target.exists() else "write"
            lines.append(f"Would {verb} {target} ({source.name}, {len(text)} chars).")
            continue
        try:
            folder.mkdir(parents=True, exist_ok=True)
            temp = target.with_name(f".{target.name}.tmp-{os.getpid()}")
            temp.write_text(text, encoding="utf-8")
            os.replace(temp, target)
        except OSError as e:
            why = e.strerror or e.__class__.__name__
            lines.append(f"Document {target}: not {past} ({why}). Copy it by hand from {source}.")
            continue
        lines.append(f"Document {target}: {past}.")
    return lines


# --- the run ------------------------------------------------------------------


def settings_folder(home: Path, package: str) -> Path:
    """The settings folder of PACKAGE under HOME. The one place the layout
    of the settings tree is written down."""
    return home / SETTINGS_HOME / package / SETTINGS_DIR


def settings_dir_for(home: Path) -> Path:
    return settings_folder(home, SETTINGS_PACKAGE)


def operator_drop_in(home: Path) -> Path:
    """The drop-in `setup` writes, under HOME."""
    return drop_in_path(settings_dir_for(home))


def legacy_operator_file(home: Path) -> Path:
    """LEGACY_OPERATOR_FILE under HOME. For the stranded check only."""
    return home / LEGACY_OPERATOR_FILE.removeprefix("~/")


def stranded(home: Path, settings_dir: Path) -> Outcome | None:
    """The refusal when an operator file is left at the 0.1.0 place and the new
    side has none; else None. The old file is only stat'ed, never read.

    The new side "has one" when the drop-in exists, or the host layer holds an
    `operator` key. A host-layer file that cannot be read also yields None:
    the run then stops on it in step 2, naming that file."""
    old = legacy_operator_file(home)
    if not os.path.lexists(old):  # a stat, never an open
        return None
    new = drop_in_path(settings_dir)
    if new.exists() or new.is_symlink():
        return None
    if scan_host_layer(settings_dir) is not None:
        return None
    line = (
        f"No operator written: found {old}, where an earlier sessionkit "
        f"wrote it, and none at {new}. Move that file to {new}, or remove "
        "it, then run sessionkit setup again."
    )
    return Outcome(EXIT_REFUSED, [line])


def run_setup(
    *,
    mailbox: str | None = None,
    address: str | None = None,
    agent: str | None = None,
    dry_run: bool = False,
    home: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> Outcome:
    """The stranded check, then mail, the operator and the agent; all print.

    An operator file stranded at the 0.1.0 place, with none at the new one,
    stops the whole run before mail: nothing is made or written, one line.
    The verb would otherwise make the operator's box from settings that
    cannot see that file. Past it, all three always run. Mail goes first
    because the operator is written only for a box that exists, and the
    mail setup verb is what makes the operator's box, the agent's and the
    default seat's (its name read once, from `default_seat`). The exit is
    the worst of the three: 1 if any refused or failed, else 4 if mail left
    steps for you, else 0. Then the wake seat (run_wake): `ears wake add
    NAME`, NAME the `--agent` given, else the default seat; one line, never
    the exit, promising "hey NAME" only when `ears services status` says the
    keeper and the mail service run. Then `ears backends` is asked, read only: when the ears'
    model is missing, one line (EARS_MODEL_LINE) names `ears install`; it
    never changes the exit. With the agent defined, the run ends on the one
    launch step (LAUNCH_SENTENCE: bare when the agent is the default seat,
    else named). AGENT is None when `--agent` was not
    given: the agent file is then DEFAULT_AGENT's. MAILBOX / ADDRESS /
    AGENT are already shape-checked by the caller.
    """
    environ = os.environ if environ is None else environ
    resolved = Path.home() if home is None else home
    stop = stranded(resolved, settings_dir_for(resolved))
    if stop is not None:
        return stop
    named = agent
    agent = DEFAULT_AGENT if named is None else named
    seat = default_seat(environ)
    # No mail setting is written, here or by the verb: the file drop is
    # sessionmail's default carrier, and postfix is the user's opt-in.
    # `--write-maps` is never passed: writing postfix maps is opt-in too.
    mail = run_mail_setup(
        boxes=mail_setup_boxes(mailbox, address, agent, seat),
        dry_run=dry_run,
        environ=environ,
    )
    operator = run_operator(
        mailbox=mailbox, address=address, dry_run=dry_run, home=home, environ=environ
    )
    defined = run_agent(agent=agent, dry_run=dry_run, environ=environ)
    codes = (mail.code, operator.code, defined.code)
    if EXIT_REFUSED in codes:
        code = EXIT_REFUSED
    elif EXIT_STEPS_LEFT in codes:
        code = EXIT_STEPS_LEFT
    else:
        code = EXIT_OK
    lines = mail.lines + operator.lines + defined.lines
    if dry_run:
        lines.append(
            f"Would ask `{_verb()}` for the agent's box {agent!r} (--box {agent})."
        )
        if seat is not None and seat != agent:
            lines.append(
                f"Would ask `{_verb()}` for the default seat's box "
                f"{seat!r} (--box {seat}) too."
            )
    # Neither the seat line nor the wake seat is ever part of the exit.
    if seat is None:
        lines.append(SEAT_UNKNOWN_LINE.format(verb=" ".join(DEFAULT_SEAT_ARGV)))
    wake = named if named is not None else seat
    if wake is not None:
        lines += run_wake(name=wake, dry_run=dry_run, environ=environ)
    # The documents the kit ships, for the person being recorded: one line per
    # file, never the exit.
    lines += run_docs(dry_run=dry_run, home=resolved)
    # Read only, and never part of the exit: 4 means mail steps are left.
    if ears_model_missing(environ):
        lines.append(EARS_MODEL_LINE)
    # The phone owner's key pin, read from sessionphone: lines only
    # when the owner is, or may be, locked out; never part of the exit.
    lines += phoneowner.setup_lines(environ)
    if defined.code == EXIT_OK:
        lines.append(launch_sentence(agent, seat))
    return Outcome(code, lines)


def run_operator(
    *,
    mailbox: str | None = None,
    address: str | None = None,
    dry_run: bool = False,
    home: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> Outcome:
    """In order: stranded? already configured? host layer? the box? write;
    verify. MAILBOX / ADDRESS are already shape-checked by the caller."""
    environ = os.environ if environ is None else environ
    home = Path.home() if home is None else home
    settings_dir = settings_dir_for(home)

    # 0. An operator file stranded at the 0.1.0 place, none at the new one:
    # first, so no reader of the old place can answer "configured" for it.
    stop = stranded(home, settings_dir)
    if stop is not None:
        return stop

    # 1. `session operator`: an operator configured in settings.
    answer = read_session_operator(environ)
    if configured(answer):
        who = answer.get(MAILBOX_KEY) or answer.get(OPERATOR_KEY) or "privileged set"
        return Outcome(
            EXIT_OK,
            [f"An operator is already configured ({who}); nothing written."],
        )

    # 2. The host layer: any `operator` key, or a file we cannot read.
    stop = scan_host_layer(settings_dir)
    if stop is not None:
        return stop

    # 3. Establish who: an address as given, or a box sessionmail confirms.
    if address is not None:
        block = {ADDRESS_KEY: address}
    else:
        box = mailbox
        if box is None:
            # sessionmail names the operator's box; the kit never computes one.
            box, why = operator_box(environ)
            if box is None:
                return Outcome(EXIT_REFUSED, [f"No operator written: {why}.", HINT])
        try:
            check_mailbox_shape(box)
        except ShapeError as e:
            return Outcome(EXIT_REFUSED, [f"No operator written: {e}.", HINT])
        ok, why = box_exists(box, environ)
        if not ok:
            return Outcome(EXIT_REFUSED, [f"No operator written: {why}.", HINT])
        block = {MAILBOX_KEY: box}

    target = drop_in_path(settings_dir)
    if target.exists() or target.is_symlink():
        # Ours, emptied of its `operator` by hand (step 2 found no key): never
        # write past it, and refuse here so a dry run exits as a real run does.
        return Outcome(
            EXIT_REFUSED,
            [
                f"No operator written: {target} exists and holds no operator.",
                "Add the operator to it by hand, or remove it and rerun setup.",
            ],
        )
    text = drop_in_text(block)
    if dry_run:
        return Outcome(EXIT_OK, [f"Would write {target}:", text.rstrip("\n")])

    # 4. Write it, exclusively.
    failed = write_exclusive(target, text)
    if failed is not None:
        return Outcome(EXIT_REFUSED, [f"No operator written: {failed}."])
    lines = [f"Wrote {target}: the operator is {_describe(block)}."]

    # 5. Verify through the reader.
    after = read_session_operator(environ)
    if after is None:
        lines.append(
            "Written; not verified: `session operator` needs a newer sessiontools."
        )
        return Outcome(EXIT_OK, lines)
    lines.append(f"session operator: {json.dumps(after)}")
    if not holds(after, block):
        lines.append(
            "WARNING: `session operator` does not read what was written: another "
            "settings layer, a `_locked` key or a bad settings file overrides it."
        )
        return Outcome(EXIT_REFUSED, lines)
    return Outcome(EXIT_OK, lines)


def holds(answer: Mapping, block: Mapping[str, str]) -> bool:
    """ANSWER (from `session operator`) holds what BLOCK wrote."""
    privileged = answer.get(PRIVILEGED_KEY)
    privileged = privileged if isinstance(privileged, list) else []
    if MAILBOX_KEY in block:
        name = block[MAILBOX_KEY]
        return answer.get(MAILBOX_KEY) == name and name in privileged
    name = block[ADDRESS_KEY]
    return answer.get(OPERATOR_KEY) == name and name in privileged


def _describe(block: Mapping[str, str]) -> str:
    if MAILBOX_KEY in block:
        return f"mail box {block[MAILBOX_KEY]!r}"
    return f"address {block[ADDRESS_KEY]!r}"
