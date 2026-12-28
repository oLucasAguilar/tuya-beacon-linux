# tuya-beacon-linux

Python (standard library; only `login` installs packages, in its own venv) and a GNOME extension that control Bluetooth-only Tuya lamps by advertising. Installing for someone? Follow `llms-install.md` instead.

## Check a change

- Tests, with no lamp and no Bluetooth: `python3 -m unittest discover tests`
- Extension syntax: `node --input-type=module --check < gnome/tuya-beacon@tuya-beacon-linux/extension.js`
- `bin/lamp` and `sudo bin/tuya-beacon` move the real lamp. Ask before running them, and ask the person what the lamp did: nothing comes back from it.

## Where things are

- `tuyabeacon/p2.py`: frames. Pure bytes, never touches the radio.
- `tuyabeacon/lamp.py`: commands, state and keys, one folder per lamp.
- `tuyabeacon/radio.py`: raw Bluetooth, used by `bin/lampd` (the service) and `sudo bin/tuya-beacon` (setup, as root).
- The menu runs `lamp` for every command, and reads `state.json` to place its controls.

## Easy to get wrong

- The installed code is a root-owned copy in `/opt`. After changing `bin/`, `tuyabeacon/` or `gnome/`, the person runs `sudo ./install.sh` again (for the menu, also logs out and back in), or the old code keeps running.
- `sudo bin/tuya-beacon` runs as root on files the user controls: read and write config only with `read_json` and `write_json` from `lamp.py`, which drop to the user.
- `lampd` holds `CAP_NET_RAW` only. A change that asks for more privilege, or makes it read code the user can edit, needs its reason in the PR.
- Without the Flags element the lamp ignores a perfect frame: `docs/protocol.md`.
- Keys stay in the user's config folder. Never print them, and use made-up ones in tests.

## Before a PR

- A behavior change in `bin/` or `tuyabeacon/` comes with a test that fails without it. `install.sh` and the extension have no tests: say how you tried them.
- A command changed: update `--help`, `README.md` and `llms-install.md` together.
- Say what ran on a real lamp and what did not.
