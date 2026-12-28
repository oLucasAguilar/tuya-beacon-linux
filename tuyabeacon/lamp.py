"""Lamp commands on top of P2 frames: DP map, remembered state, sequence numbers.

The DP map below is the one tested on a Tuya "dj" light (product heflj0rj).
Other models may use other DP numbers: run `tuya-beacon sniff` while using the
phone app to see what it sends, and change DP_* here.

Several lamps are supported, each by a name (default "lamp"). Everything that
belongs to a lamp (keys, capture, state) lives in lamps/<name>/. The sequence
counter is shared: the lamp only checks that it grows per source.
"""
import contextlib
import json
import os
import pwd
import re
from pathlib import Path

from . import p2
from .radio import Radio

DP_POWER = 1      # bool
DP_MODE = 2       # enum: 0 white, 1 colour
DP_BRIGHT = 3     # value 10..1000 (white mode)
DP_TEMP = 4       # value 0 (warm) .. 1000 (cold)
DP_COLOUR = 11    # raw: H (2 bytes, 0..359), S, V (0..100)

SRC = bytes.fromhex("8001")   # our own source address, separate from the phone app
COLOURS = {"red": 0, "orange": 30, "yellow": 60, "green": 120,
           "cyan": 180, "blue": 240, "purple": 270, "pink": 330}
COMMANDS = ("on", "off", "bright", "temp", "white", "color")
USAGE = "[name] on | off | bright 1-100 | temp 0-100 | white [1-100] | color <name|hue 0-359>"
DEFAULT_LAMP = "lamp"
# A lamp name becomes a directory name, so keep it to one safe word and avoid
# words that already mean a command on the command line.
RESERVED_NAMES = frozenset(COMMANDS + ("capture", "login", "derive", "sniff", "help"))
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")


def validate_name(name):
    """Reject names that are not a short safe word or that clash with commands."""
    if (not isinstance(name, str) or not NAME_RE.fullmatch(name) or name.isdigit()
            or name.lower() in RESERVED_NAMES):
        raise ValueError(f"invalid lamp name {name!r}: use 1-32 letters, digits, '-' or '_', "
                         "not a command word, not all digits")
    return name


def lamp_file(kind, name=DEFAULT_LAMP):
    """Config path of one lamp's file: keys, capture, localkey or state."""
    validate_name(name)
    return f"lamps/{name}/{kind}.json"


def name_suffix(name):
    """The name as the commands we print need it; empty for the default lamp."""
    return "" if name == DEFAULT_LAMP else f" {name}"


def lamp_at_node(node, besides):
    """The name of another configured lamp with this node address (hex), or None."""
    folder = config_dir() / "lamps"
    with as_real_user():
        names = sorted(path.parent.name for path in folder.glob("*/keys.json"))
    for name in names:
        if name != besides and lamp_exists(name) and (read_json(lamp_file("keys", name)) or {}).get("dst") == node:
            return name
    return None


def lamp_exists(name):
    """True if this lamp already has a folder in the config (e.g. a capture)."""
    try:
        validate_name(name)
    except ValueError:
        return False
    return (config_dir() / "lamps" / name).is_dir()


def config_dir() -> Path:
    if os.environ.get("TUYA_BEACON_HOME"):
        return Path(os.environ["TUYA_BEACON_HOME"])
    home = Path.home()
    if os.geteuid() == 0 and os.environ.get("SUDO_USER"):
        home = Path(pwd.getpwnam(os.environ["SUDO_USER"]).pw_dir)
    return home / ".config" / "tuya-beacon-linux"


@contextlib.contextmanager
def as_real_user():
    """Under sudo, touch the user's config as the user, never as root.

    The config lives in the user's home, so anything there may be a symlink the
    user (or malware running as the user) planted. As the user, a symlink can only
    reach what the user could already write.
    """
    if os.geteuid() != 0 or not os.environ.get("SUDO_UID"):
        yield
        return
    uid, gid = int(os.environ["SUDO_UID"]), int(os.environ["SUDO_GID"])
    groups = os.getgroups()
    os.setgroups(os.getgrouplist(os.environ["SUDO_USER"], gid))
    os.setegid(gid)
    os.seteuid(uid)
    try:
        yield
    finally:
        os.seteuid(0)
        os.setegid(0)
        os.setgroups(groups)


def read_json(name, default=None):
    path = config_dir() / name   # resolved as root: as the user, HOME would be /root's
    try:
        with as_real_user():
            data = json.loads(path.read_text())
        return data if isinstance(data, dict) else default
    except (OSError, ValueError):
        return default


def write_json(name, data, private=False):
    """Write a config file atomically, with its final mode from the start."""
    path = config_dir() / name
    temporary = path.with_name(path.name + ".tmp")
    with as_real_user():
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW,
                     0o600 if private else 0o644)
        with os.fdopen(fd, "w") as file:
            if private:
                os.fchmod(file.fileno(), 0o600)
            file.write(json.dumps(data, indent=1))
        os.replace(temporary, path)   # replaces a symlink itself, never its target


def load_keys(name=DEFAULT_LAMP):
    keys = read_json(lamp_file("keys", name))
    if not keys:
        suffix = name_suffix(name)
        raise SystemExit("no keys yet: run `tuya-beacon capture"
                         f"{suffix}` and `tuya-beacon derive{suffix}` first")
    return (p2.key_from_string(keys["localkey"]), bytes.fromhex(keys["beaconkey"]),
            bytes.fromhex(keys["dst"]))


SEQ_MAX = 0xFFFF   # the frame carries the sequence in 2 bytes


def next_seq(count):
    seq = read_json("seq.json", {}).get("seq", 1000)
    if seq + count > SEQ_MAX:
        raise RuntimeError("sequence counter used up (65535 commands): see docs/limits.md")
    write_json("seq.json", {"seq": seq + count})
    return seq


def _bright(pct):
    """1..100 % -> 10..1000, the app's own range."""
    return round(10 + (max(1, min(100, int(pct))) - 1) / 99 * 990)


def _colour(hue, value):
    return (DP_COLOUR, p2.DP_RAW, int(hue).to_bytes(2, "big") + bytes([100, value]))


def payloads(cmd, arg, state):
    """DP payloads for one command, updating `state` (brightness survives colour changes)."""
    if cmd in ("on", "off"):
        state["on"] = cmd == "on"
        return [p2.ON if state["on"] else p2.OFF]
    if cmd in ("bright", "temp") and arg is None:
        raise ValueError(f"{cmd} needs a number")
    if cmd == "bright":
        state["bright"] = max(1, min(100, int(arg)))
        if state.get("mode") == "color":
            return [p2.dp_payload([(DP_MODE, p2.DP_ENUM, b"\x01"), _colour(state.get("hue", 0), state["bright"])])]
        return [p2.dp_payload([(DP_MODE, p2.DP_ENUM, b"\x00"),
                               (DP_BRIGHT, p2.DP_VALUE, _bright(state["bright"]).to_bytes(4, "big"))])]
    if cmd == "temp":
        state["mode"], state["temp"] = "white", max(0, min(100, int(arg)))
        return [p2.dp_payload([(DP_MODE, p2.DP_ENUM, b"\x00"),
                               (DP_TEMP, p2.DP_VALUE, (state["temp"] * 10).to_bytes(4, "big"))])]
    if cmd == "white":
        state["mode"] = "white"
        if arg is not None:
            state["bright"] = max(1, min(100, int(arg)))
        return [p2.dp_payload([(DP_MODE, p2.DP_ENUM, b"\x00"),
                               (DP_BRIGHT, p2.DP_VALUE, _bright(state.get("bright", 100)).to_bytes(4, "big"))])]
    if cmd == "color":
        if arg is None:
            raise ValueError("color needs a name or a hue: " + ", ".join(COLOURS))
        hue = COLOURS[arg] if arg in COLOURS else int(arg) % 360
        state["mode"], state["hue"] = "color", hue
        return [p2.dp_payload([(DP_MODE, p2.DP_ENUM, b"\x01"), _colour(hue, state.get("bright", 100))])]
    raise ValueError(f"unknown command {cmd!r}. Use: {USAGE}")


def parse_command(args):
    """Split ``[name] <command> [arg]`` into ``(name, command, arg)``."""
    if not args:
        raise ValueError(f"empty command. Use: {USAGE}")
    if args[0] in COMMANDS:
        name, rest = DEFAULT_LAMP, args
    else:
        name, rest = args[0], args[1:]
        if not rest or rest[0] not in COMMANDS:
            raise ValueError(f"no known command in {' '.join(args)!r}. Use: {USAGE}")
        validate_name(name)
    cmd = rest[0]
    if len(rest) > 2:
        raise ValueError(f"too many arguments. Use: {USAGE}")
    if cmd in ("on", "off") and len(rest) > 1:
        raise ValueError(f"{cmd} takes no argument. Use: {USAGE}")
    return name, cmd, rest[1] if len(rest) > 1 else None


def run(cmd, arg=None, radio=None, name=DEFAULT_LAMP):
    local_key, beacon_key, dst = load_keys(name)
    state = read_json(lamp_file("state", name), {"on": True, "mode": "white", "bright": 100, "hue": 0, "temp": 50})
    batch = payloads(cmd, arg, state)
    seq = next_seq(len(batch))
    ads = [p2.advertisement(p2.build_frame(SRC, dst, seq + i, p, local_key, beacon_key))
           for i, p in enumerate(batch)]
    (radio or Radio()).advertise(ads)
    write_json(lamp_file("state", name), state)
    return state


def run_args(args, radio=None):
    """Run a command line such as ["kitchen", "bright", "40"]."""
    name, cmd, arg = parse_command(args)
    return run(cmd, arg, radio=radio, name=name)
