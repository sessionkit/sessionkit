"""install.sh on Linux, run against a fake Ubuntu.

The fake Mac of tests/_fakemac.py with another system under it: `uname` says
Linux, and the PATH holds nothing but its own stubs and the small tools the
script itself uses, so a tmux or a jq of the machine the tests run on is not
found. `apt-get install` puts what it is asked for on that PATH; `sudo` drops
the words of its environment, as the real one does, and has a password unless
the `sudo_free` flag is set.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest
from _fakemac import LOG, SOURCE, FakeMac, _exe
from _printed import WIDTH, display_width

PACKAGES = ["tmux", "ffmpeg", "notmuch", "jq", "git", "curl", "libportaudio2"]
# What install.sh, the stubs and a pty run call by name.
SMALL_TOOLS = [
    "awk",
    "basename",
    "bash",
    "cat",
    "chmod",
    "cp",
    "cut",
    "df",
    "dirname",
    "env",
    "fold",
    "grep",
    "head",
    "mkdir",
    "mv",
    "printf",
    "rm",
    "sed",
    "sh",
    "sort",
    "tail",
    "touch",
    "tr",
    "true",
]

LOCKED = (
    "E: Could not get lock /var/lib/apt/lists/lock. It is held by process 13 (apt-get)"
)
APT = (
    LOG
    + f"""echo "$DEBIAN_FRONTEND $NEEDRESTART_MODE" >> "$S/apt_env"
while [ "${{1#-}}" != "$1" ]; do [ "$1" = -o ] && shift; shift; done
verb=$1; shift
case "$verb" in
  update)
    n=$(cat "$S/lists_locked" 2>/dev/null || echo 0)
    if [ "$n" -gt 0 ]; then
      echo $((n - 1)) > "$S/lists_locked"; echo "{LOCKED}" >&2; exit 100
    fi
    [ -f "$S/source_broken" ] && {{ echo "E: The repository is not signed." >&2; exit 100; }}
    exit 0 ;;
  install)
    [ -f "$S/apt_fails" ] && {{ echo "E: Unable to locate package" >&2; exit 100; }}
    for n in "$@"; do
      case "$n" in
        -*) ;;
        libportaudio2) touch "$S/portaudio" ;;
        curl) mv "$STUB_TOOLS/curl" "$STUB_SYS/curl" ;;
        *) printf '#!/bin/sh\\n' > "$STUB_SYS/$n"; chmod +x "$STUB_SYS/$n" ;;
      esac
    done ;;
esac
exit 0
"""
)
SUDO = (
    LOG
    + """if [ "$1" = -n ]; then
  [ -f "$S/sudo_free" ] && exit 0
  echo "sudo: a password is required" >&2; exit 1
fi
if [ ! -f "$S/sudo_free" ]; then
  (exec < /dev/tty) 2>/dev/null || { echo "sudo: a terminal is required" >&2; exit 1; }
  [ -f "$S/wrong_password" ] && { echo "sudo: 3 incorrect password attempts" >&2; exit 1; }
fi
exec env -u DEBIAN_FRONTEND -u NEEDRESTART_MODE "$@"
"""
)
# ears.speech_linux's words: one service, and its state in a line.
EARS_STATUS = """  "services status")
    if [ -f "$S/port_foreign" ]; then echo 'speech not installed; :8890 is held by pid 9, nginx'
    elif [ -f "$S/speech" ]; then echo 'speech pid 14, answers on :8890'
    elif [ -f "$S/speech_starts" ]; then
      echo 'speech pid 14, does not answer on :8890: see /home/sam/ears-speech.log'
    else echo 'speech not installed'; fi
    echo 'models 6 of 6 in /home/sam/models'
    echo 'mouth, keeper, mail: for a Mac so far'
    exit 0 ;;
  "services install "*)
    if [ -f "$S/ears_old" ]; then echo 'ears services: macOS only (launchd)' >&2; exit 2; fi
    touch "$S/speech" ;;
"""
# Ubuntu has it, a small image has not: a test that wants it stubs it.
LSOF = """if [ -f "$S/port_holder" ]; then
  echo "COMMAND PID USER FD TYPE DEVICE SIZE/OFF NODE NAME"
  echo "$(cat "$S/port_holder") 77 sam 3u IPv4 41 0t0 TCP 127.0.0.1:8890 (LISTEN)"
fi
"""
# Debian's own pager is a door to less: whatever it is asked, it shows a file.
DEBIAN_PAGER = LOG + "echo 'settings: No such file or directory' >&2; exit 1\n"


class FakeLinux(FakeMac):
    def __init__(self, root: Path):
        super().__init__(root)
        small = root / "small"
        small.mkdir()
        for name in SMALL_TOOLS:
            real = shutil.which(name, path="/usr/bin:/bin:/usr/sbin:/sbin")
            if real:
                (small / name).symlink_to(real)
        self.system_path = str(small)
        for mac_only in ("sw_vers", "launchctl", "lsof", "ps", "nc"):
            (self.sys / mac_only).unlink()
        # curl is one of the packages here: apt brings the stub.
        shutil.move(self.sys / "curl", self.tools / "curl")
        self.stub("apt-get", APT)
        self.stub("sudo", SUDO)
        self.stub("sleep", LOG)
        self.stub("pager", DEBIAN_PAGER)
        self.stub("systemctl", LOG + '[ ! -f "$S/no_systemd" ]\n')
        self.lsof = LOG + LSOF
        ears = (self.tools / "ears").read_text(encoding="utf-8")
        ears, n = re.subn(
            r'  "services status"\).*?exit 0 ;;\n',
            lambda _: EARS_STATUS,
            ears,
            flags=re.DOTALL,
        )
        assert n == 1
        _exe(self.tools / "ears", ears)
        ldconfig = root / "sbin" / "ldconfig"
        _exe(
            ldconfig,
            '#!/bin/bash\nS=$STUB_STATE\necho "1 libs found in cache"\n[ -f "$S/portaudio" ] && '
            'printf "\\tlibportaudio.so.2 (libc6,AArch64) => /usr/lib/libportaudio.so.2\\n"\nexit 0\n',
        )
        release = root / "os-release"
        release.write_text(
            'PRETTY_NAME="Ubuntu 24.04.3 LTS"\nNAME="Ubuntu"\n', encoding="utf-8"
        )
        text = self.script.read_text(encoding="utf-8")
        for name, path in (("LDCONFIG", ldconfig), ("OS_RELEASE", release)):
            text, n = re.subn(
                rf"^{name}=/.*$", f"{name}={path}", text, flags=re.MULTILINE
            )
            assert n == 1, name
        self.script.write_text(text, encoding="utf-8")
        self.flag("os", "Linux")
        self.flag("arch", "aarch64")
        self.extra_env["STUB_SYS"] = str(self.sys)
        self.extra_env["OSTYPE"] = "linux-gnu"  # what bash itself says there

    def stub(self, name: str, text: str) -> None:
        _exe(self.sys / name, "#!/bin/bash\n" + text)

    def id(self, uid: str, groups: str) -> FakeLinux:
        self.stub(
            "id",
            LOG
            + f'case "$1" in -u) echo {uid} ;; -Gn) echo "{groups}" ;; esac\nexit 0\n',
        )
        return self

    def with_packages(self, *but: str) -> FakeLinux:
        for name in PACKAGES:
            if name in but:
                continue
            if name == "libportaudio2":
                self.flag("portaudio")
            elif name == "curl":
                shutil.move(self.tools / "curl", self.sys / "curl")
            else:
                self.stub(name, "exit 0\n")
        return self

    def everything(self) -> FakeLinux:
        self.with_packages()
        self.with_local(
            "uv", "claude", "sessionkit", "ears", "pager", "settled"
        ).with_hooks_on()
        here = ("kit", "setup", "plugin", "market", "ears_model")
        for f in (*here, "speech", "speech_serving"):
            self.flag(f)
        return self


@pytest.fixture
def linux(tmp_path: Path) -> FakeLinux:
    return FakeLinux(tmp_path)


APT_STEP = (
    "📥 tmux, ffmpeg, notmuch, jq, git, curl and libportaudio2, with apt\n"
    "         sudo apt-get update, then sudo apt-get install\n"
)
APT_CALL = "apt-get -o DPkg::Lock::Timeout=300"
APT_ENV = "env LC_ALL=C.UTF-8 DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l"
UPDATE = f"{APT_CALL} -qq update"
INSTALL = f"{APT_CALL} install -y --no-install-recommends"
THE_REST = [
    "curl -LsSf https://astral.sh/uv/install.sh",
    "installer uv",
    "curl -fsSL https://claude.ai/install.sh",
    "installer claude",
    "uv tool install --python 3.14 sessionkit",
    "claude plugin marketplace add sessionkit/sessionkit",
    "claude plugin install sessionkit@sessionkit",
    "ears install",
    "ears services install --only speech",
    "sessionkit setup",
    "pager settings hooks on",
]


def _installs(r) -> list[str]:
    return [re.sub(r"^installer uv .*", "installer uv", c) for c in r.installs]


# --- A fresh Ubuntu ---------------------------------------------------------------


def test_a_fresh_ubuntu_is_checked_and_listed_and_nothing_is_installed(linux):
    linux.flag("sudo_free")
    r = linux.run("--dry-run")
    assert r.rc == 0, r.out
    assert (
        "🔍 Checking this computer\n🐧 Linux: Ubuntu 24.04.3 LTS on aarch64\n" in r.out
    )
    for name in PACKAGES:
        assert f" {name}: missing\n" in r.out
    assert [i.split(":")[0].split(",")[0] for i in r.listed()] == [
        "📥 tmux",
        "🐍 uv",
        "🤖 Claude Code",
        "📦 Session Kit",
        "🧩 the plugins",
        "🎤 ears install",
        "👂 the speech server",
        "📝 sessionkit setup",
        "📬 turn on the mail hooks (so a seat hears mail while idle)",
    ]
    assert APT_STEP in r.out
    assert (
        "   Disk: about 4 GB, measured for the whole list on a fresh Ubuntu.\n" in r.out
    )
    assert r.installs == []


def test_nothing_of_a_mac_is_said_or_asked(linux):
    linux.flag("sudo_free")
    out = linux.run("--dry-run").out + linux.run("--check").out + linux.run("--yes").out
    out += linux.run("--help").out + linux.run().out
    for word in (
        "this Mac",
        "fresh Mac",
        "macOS",
        "Homebrew",
        "brew ",
        "Intel Mac",
        "mlx-audio",
        "microphone",
        "the ears",
        "--agent",
    ):
        assert word not in out, word
    assert not any(
        c.startswith(("brew", "sw_vers", "lsof", "nc ")) for c in linux._calls()
    )


def test_yes_brings_the_packages_first_and_then_the_same_steps(linux):
    linux.flag("sudo_free")
    r = linux.run("--yes")
    assert r.rc == 0, r.out
    assert _installs(r) == [
        "sudo true",
        f"sudo {APT_ENV} {UPDATE}",
        UPDATE,
        f"sudo {APT_ENV} {INSTALL} {' '.join(PACKAGES)}",
        f"{INSTALL} {' '.join(PACKAGES)}",
        *THE_REST,
    ]
    assert "📥 the system's packages: done" in r.out
    assert "✅ Session Kit is installed." in r.out


def test_apts_words_get_through_sudo(linux):
    linux.flag("sudo_free")
    linux.run("--yes")
    seen = (linux.state / "apt_env").read_text(encoding="utf-8").splitlines()
    assert seen == ["noninteractive l"] * 2


def test_a_second_run_finds_nothing_to_do(linux):
    linux.flag("sudo_free")
    assert linux.run("--yes").rc == 0
    linux.local_bin_on_path = True  # a new terminal
    r = linux.run()
    assert r.rc == 0, r.out
    assert "✅ Nothing to install: Session Kit is all here." in r.out
    assert r.installs == []
    assert "sudo -n true" not in r.calls


def test_only_what_is_missing_is_asked_of_apt(linux):
    linux.with_packages("jq", "libportaudio2").flag("sudo_free")
    r = linux.run("--yes")
    assert "📥 jq and libportaudio2, with apt\n" in r.out
    assert f"{INSTALL} jq libportaudio2" in r.installs


# --- Who may install --------------------------------------------------------------


@pytest.mark.needs_host
def test_the_password_is_said_first_and_asked_at_the_terminal(linux):
    linux.id("1000", "sam adm sudo")
    r = linux.run_tty(answers=("",))
    assert r.rc == 0, r.out
    assert "🔐 asks for your password: no other step uses sudo" in r.out
    assert "and no other password." in r.out
    assert r.installs[0] == "sudo true"


@pytest.mark.needs_host
def test_a_wrong_password_ends_the_step_there(linux):
    linux.id("1000", "sam adm sudo").flag("wrong_password")
    r = linux.run_tty(answers=("",))
    assert r.rc == 1, r.out
    assert "🛑 the system's packages failed (exit 1)." in r.out
    assert r.installs == ["sudo true"]


def test_yes_with_no_terminal_refuses_when_sudo_wants_a_password(linux):
    linux.id("1000", "sam adm sudo")
    r = linux.run("--yes")
    assert r.rc == 3, r.out
    assert "🛑 apt needs your password, and there is no terminal to ask at." in r.out
    assert f"\n    sudo apt-get install -y {' '.join(PACKAGES)}\n" in r.out
    assert r.installs == []


def test_who_may_not_use_sudo_gets_the_line_for_an_administrator(linux):
    linux.id("1000", "sam users")
    r = linux.run("--yes")
    assert r.rc == 3, r.out
    assert (
        "🛑 I can't tell that this account may use sudo, and apt needs root." in r.out
    )
    assert f"\n    apt-get install -y {' '.join(PACKAGES)}\n" in r.out
    assert r.installs == []


def test_who_may_not_use_sudo_needs_none_when_the_packages_are_here(linux):
    linux.id("1000", "sam users").with_packages()
    r = linux.run("--yes")
    assert r.rc == 0, r.out
    assert _installs(r) == THE_REST
    assert not any(c.startswith("sudo") for c in r.calls)


@pytest.mark.parametrize("args", [("--yes",), ("--check",)])
def test_root_is_told_how_to_make_an_account(linux, args):
    r = linux.id("0", "root").run(*args)
    assert r.rc == 3, r.out
    assert "🛑 Run this as yourself, not as root" in r.out
    assert "\n    adduser NAME && adduser NAME sudo\n" in r.out
    assert r.installs == []


def test_root_by_sudo_is_refused_and_one_sudo_made_a_user_is_not(linux):
    linux.extra_env["SUDO_USER"] = "sam"
    r = linux.run("--dry-run")
    assert r.rc == 0, r.out  # sudo -iu sam, from root's own terminal
    r = linux.id("0", "root").run("--dry-run")
    assert r.rc == 3, r.out
    assert "🛑 Run this as yourself, without sudo." in r.out
    assert "Homebrew" not in r.out


# --- Another Linux, another processor -----------------------------------------------


def test_no_apt_get_names_what_is_missing_and_installs_nothing(linux):
    linux.with_packages("notmuch", "libportaudio2")
    (linux.sys / "apt-get").unlink()
    r = linux.run("--yes")
    assert r.rc == 3, r.out
    assert (
        "🛑 This installer adds packages with apt-get, and there is none here." in r.out
    )
    assert "\n    notmuch libportaudio2\n" in r.out
    assert r.installs == []


def test_no_apt_get_goes_on_when_nothing_is_missing(linux):
    linux.with_packages()
    (linux.sys / "apt-get").unlink()
    r = linux.run("--yes")
    assert r.rc == 0, r.out
    assert _installs(r) == THE_REST


@pytest.mark.parametrize("args", [("--yes",), ("--check",)])
def test_a_processor_the_kit_has_no_build_for_is_refused_first(linux, args):
    linux.flag("arch", "armv7l")
    r = linux.run(*args)
    assert r.rc == 3, r.out
    assert "one says it is: armv7l\n" in r.out
    assert r.installs == []


# --- Another apt at work ------------------------------------------------------------


def test_the_lists_locked_by_another_apt_are_waited_for_and_said_once(linux):
    linux.flag("sudo_free")
    linux.flag("lists_locked", "2")
    r = linux.run("--yes")
    assert r.rc == 0, r.out
    assert r.out.count("another apt is at work: waiting for it") == 1
    assert r.calls.count(UPDATE) == 3
    assert LOCKED not in r.out


def test_a_lock_that_stays_ends_the_step_with_apts_own_words(linux):
    linux.flag("sudo_free")
    linux.flag("lists_locked", "9")
    text = linux.script.read_text(encoding="utf-8")
    linux.script.write_text(
        text.replace("\nAPT_WAIT_S=300\n", "\nAPT_WAIT_S=0\n"), encoding="utf-8"
    )
    r = linux.run("--yes")
    assert r.rc == 1, r.out
    assert LOCKED in r.out
    assert not any(" install -y " in c for c in r.installs)


def test_a_broken_source_of_his_own_does_not_stop_the_install(linux):
    linux.flag("sudo_free")
    linux.flag("source_broken")
    r = linux.run("--yes")
    assert r.rc == 0, r.out
    assert "E: The repository is not signed." in r.out


def test_an_install_that_fails_stops_there(linux):
    linux.flag("sudo_free")
    linux.flag("apt_fails")
    r = linux.run("--yes")
    assert r.rc == 1, r.out
    assert "🛑 the system's packages failed (exit 100)." in r.out
    assert not any("astral.sh" in c for c in r.calls)


# --- The pager, and speech -------------------------------------------------------


def test_debians_own_pager_is_never_taken_for_the_kits(linux):
    linux.everything()
    linux.local_bin_on_path = False  # his PATH has only Debian's
    r = linux.run()
    assert "📬 Mail hooks (so a seat hears mail while idle): on\n" in r.out
    assert "no hooks verb" not in r.out


LATER = "speech server (about 1 GB):\n    ears services install --only speech\n"


def test_the_speech_server_is_a_step_of_its_own(linux):
    linux.flag("sudo_free")
    r = linux.run("--yes")
    assert (
        "👂 the speech server: hearing and speaking, for phone calls\n"
        "         about 0.8 GB, plus its 0.2 GB venv\n"
        "         to skip it: --no-speech\n"
    ) in r.out
    assert "👂 the speech server: done" in r.out
    assert LATER not in r.out


def test_no_speech_leaves_it_out_and_says_how_to_add_it(linux):
    linux.flag("sudo_free")
    r = linux.run("--yes", "--no-speech")
    assert r.rc == 0, r.out
    assert "👂 Speech server: missing (left out: --no-speech)\n" in r.out
    assert not any("ears services install" in c for c in r.calls)
    plan, end = r.out.split("✅ Session Kit is installed.")
    assert "To take phone calls later, install the " + LATER in plan
    assert "- To take phone calls, install the " + LATER in end


def test_without_systemd_the_rest_is_installed(linux):
    """A container: nothing would keep the server up, and a step that fails would
    stop the ones after it."""
    linux.flag("sudo_free")
    linux.flag("no_systemd")
    r = linux.run("--yes")
    assert r.rc == 0, r.out
    assert "👂 Speech server: missing (left out: no systemd here)\n" in r.out
    rest = [i for i in THE_REST if "services" not in i]
    assert _installs(r)[-len(rest) :] == rest
    assert not any("ears services install" in c for c in r.calls)
    assert LATER in r.out.split("✅ Session Kit is installed.")[1]


@pytest.mark.parametrize("state", ["", "speech_starts", "port_foreign"])
def test_a_speech_server_that_does_not_answer_is_not_here(linux, state):
    linux.everything()
    (linux.state / "speech").unlink()
    if state:
        linux.flag(state)
    r = linux.run("--check")
    assert r.rc == 1, r.out
    assert (
        "👂 Speech server: missing\n    → ears services install --only speech\n"
        in r.out
    )


PORT = "🔌 Port 8890 (the speech server's): "


def test_another_program_on_the_port_is_named_at_the_start_and_the_end(linux):
    linux.stub("lsof", linux.lsof)
    linux.flag("sudo_free")
    linux.flag("port_holder", "nginx")
    linux.flag("port_foreign")
    r = linux.run("--yes")
    assert f"{PORT}held by nginx (pid 77)\n" in r.out
    assert "         used if it is the kit's own, else this step stops\n" in r.out
    assert "- Port 8890 was held by nginx (pid 77) before this ran.\n" in r.out


def test_the_kits_own_server_on_the_port_is_no_stranger(linux):
    """Here, and the kit's: the end names no holder, whatever else was installed."""
    linux.everything().stub("lsof", linux.lsof)
    linux.flag("port_holder", "python3")
    (linux.state / "setup").unlink()
    r = linux.run("--yes")
    assert f"{PORT}held by python3 (pid 77)\n" in r.out
    assert "✅ Session Kit is installed." in r.out
    assert "was held by" not in r.out


def test_with_neither_lsof_nor_nc_the_port_is_not_checked(linux):
    assert f"{PORT}not checked (no lsof, no nc)\n" in linux.run("--dry-run").out


def test_the_upgrade_names_the_servers_step_where_it_is_here(linux):
    upgrade = "To upgrade the kit:\n    uv tool upgrade sessionkit\n"
    r = linux.everything().run()
    assert upgrade + "    ears services install --only speech\n" in r.out
    (linux.state / "speech").unlink()
    r = linux.run("--no-speech")
    assert upgrade in r.out
    assert upgrade + "    ears" not in r.out


def test_a_kit_from_before_is_told_to_upgrade_first(linux):
    linux.flag("sudo_free")
    linux.flag("ears_old")
    r = linux.run("--yes")
    assert r.rc == 1, r.out
    assert "🛑 the speech server failed (exit 2)." in r.out
    assert "from before it had this. First:\n    uv tool upgrade sessionkit\n" in r.out


# --- --check ----------------------------------------------------------------------


def test_check_with_everything_exits_0(linux):
    r = linux.everything().run("--check")
    assert r.rc == 0, r.out
    assert "🩺 Checking this computer (read-only): nothing is installed" in r.out
    assert "✅ Nothing is missing: Session Kit is all here." in r.out
    assert r.installs == []


def test_check_gives_each_missing_package_its_apt_line(linux):
    linux.everything()
    (linux.sys / "jq").unlink()
    (linux.state / "portaudio").unlink()
    r = linux.run("--check")
    assert r.rc == 1, r.out
    line = "    → sudo apt-get install -y --no-install-recommends"
    assert f"🧾 jq: missing\n{line} jq\n" in r.out
    assert f"🔊 libportaudio2: missing\n{line} libportaudio2\n" in r.out
    assert "🩺 2 rows above are missing:" in r.out
    assert not any(c.startswith(("sudo", "apt-get")) for c in r.calls)


def test_check_with_no_apt_get_names_no_other_package_manager(linux):
    linux.everything()
    (linux.sys / "jq").unlink()
    (linux.sys / "apt-get").unlink()
    r = linux.run("--check")
    assert "🧾 jq: missing\n    → install it with this system's own package" in r.out


def test_check_writes_nothing(linux):
    before = linux.tree()
    r = linux.run("--check")
    assert r.rc == 1, r.out
    assert linux.tree() == before


# --- Width --------------------------------------------------------------------------

RUNS = {
    "fresh, dry": lambda m: m.run("--dry-run"),
    "fresh, check": lambda m: m.run("--check"),
    "help": lambda m: m.run("--help"),
    "no systemd": lambda m: (
        m.flag("sudo_free"),
        m.flag("no_systemd"),
        m.run("--yes"),
    )[2],
    "no systemd, check": lambda m: (m.flag("no_systemd"), m.run("--check"))[1],
    "no speech": lambda m: (m.flag("sudo_free"), m.run("--yes", "--no-speech"))[1],
    "installed": lambda m: (m.flag("sudo_free"), m.run("--yes"))[1],
    "password, no terminal": lambda m: m.id("1000", "sudo").run("--yes"),
    "no right": lambda m: m.id("1000", "users").run("--yes"),
    "no apt-get": lambda m: ((m.sys / "apt-get").unlink(), m.run("--yes"))[1],
    "root": lambda m: m.id("0", "root").run(),
    "nothing to do": lambda m: m.everything().run(),
    "a processor of no build": lambda m: (m.flag("arch", "riscv64"), m.run())[1],
    "a kit from before": lambda m: (
        m.flag("sudo_free"),
        m.flag("ears_old"),
        m.run("--yes"),
    )[2],
    "a lock": lambda m: (
        m.flag("sudo_free"),
        m.flag("lists_locked", "1"),
        m.run("--yes"),
    )[2],
}


@pytest.mark.parametrize("name", RUNS)
def test_every_line_a_run_prints_fits_in_76_columns(linux, name):
    out = RUNS[name](linux).out.replace(str(linux.home), "/home/sam")
    wide = [x for x in out.splitlines() if display_width(x) > WIDTH]
    assert wide == [], "\n".join(wide)


def test_the_set_apt_brings_is_this_one():
    assert (
        re.search(r"^APT_SET=\((.+)\)$", SOURCE, re.MULTILINE).group(1).split()
        == PACKAGES
    )
