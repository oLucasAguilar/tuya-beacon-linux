# tuya-beacon-linux

**Control a Bluetooth-only Tuya lamp from your Linux PC. No phone, no gateway, no cloud.**

Many cheap Tuya / Smart Life bulbs have no Wi-Fi. They speak *Beacon Mesh*: one-way Bluetooth advertisements. Tuya says you need a gateway. Your laptop's Bluetooth can send the same advertisements.

<img alt="lamp on, lamp color purple, lamp bright 30, lamp white 80 in a terminal, each answered with ok" src="docs/demo.gif">

```
lamp on | off
lamp bright 30          # 1-100
lamp temp 80            # white, 0 warm .. 100 cold
lamp color purple       # red orange yellow green cyan blue purple pink, or a hue 0-359
lamp kitchen on         # a lamp by name; without a name the lamp is "lamp"
```

Or from the top bar, on GNOME:

<img alt="Top-bar menu with a lamp switch, brightness and white sliders, and eight colour buttons" src="docs/menu.png" width="420">

## Does it fit my lamp?

- It works in the Tuya or Smart Life app over Bluetooth only (paired without Wi-Fi).
- `capture` (first install step) hears its OFF and ON. If it hears nothing, see [docs/alternatives.md](docs/alternatives.md).
- **One or more lamps** per PC. Each lamp has a name: `capture kitchen` / `login kitchen` set up the lamp named `kitchen`, and `lamp kitchen on` controls it. Multiple lamps have not been tried with real hardware yet.
- Tested on one lamp, Ubuntu 24.04, GNOME 46: [docs/limits.md](docs/limits.md).

## Install

**What you need**

- The lamp paired in one of these phone apps:
    - **Tuya** (Google Play: *Tuya - Smart Life, Smart Living*, by Tuya Smart Inc.)
    - **Smart Life** (*Smart Life - Smart Living*)
    - Other brand apps built on Tuya: not tested.
- Your phone at hand, with the lamp nearby.
- A Linux PC in the same room, **Bluetooth turned on**, Python 3.8+ and systemd.

**Steps**

```bash
git clone https://github.com/oLucasAguilar/tuya-beacon-linux && cd tuya-beacon-linux
```

1. **Let the PC hear the lamp.**
    ```bash
    sudo bin/tuya-beacon capture
    ```
    While it listens, open the app on your phone and turn the lamp **off, then on**. The PC picks up both commands over Bluetooth.

2. **Get the lamp's key.**
    ```bash
    bin/tuya-beacon login
    ```
    Type your user code (app: Me > Settings > Account and Security), then scan the QR it shows with the same app.

    <details><summary>Why a QR code?</summary>

    - Commands are encrypted with your lamp's key, which never goes over the air.
    - `login` reads it once from your account in the app.
    - The app may ask you to confirm "Home Assistant". [Why](docs/limits.md#by-design).
    - After setup, nothing talks to the cloud.

    </details>

3. **Test it.**
    ```bash
    sudo bin/tuya-beacon off
    ```
    The lamp turns off. That's it, the PC can talk to it.

4. **Install.** Pick one:
    ```bash
    sudo ./install.sh --gnome     # `lamp` command + top-bar menu (GNOME)
    sudo ./install.sh             # `lamp` command only, any desktop
    ```
    From now on, `lamp on` works without `sudo`. The menu appears after you log out and back in. How it stays safe: [docs/limits.md](docs/limits.md#by-design).

QR login not working? Get the key on Tuya's developer website: [docs/local-key.md](docs/local-key.md).

### A second lamp

Every lamp has a name; without one it is `lamp`. Set up another lamp the same way, passing its name:

```bash
sudo bin/tuya-beacon capture kitchen    # turn only the kitchen lamp OFF, then ON
bin/tuya-beacon login kitchen
sudo bin/tuya-beacon kitchen on         # direct test; then: lamp kitchen on
```

Updating an older install? Run `sudo ./install.sh` again (`lampd` runs from its own copy), and log out and back in if you use the menu. With two or more lamps, the menu shows one row per lamp. Each lamp keeps its keys, capture and state in `lamps/<name>/`.

**Prefer Claude to do it?** Paste into Claude Code:

```
Install tuya-beacon-linux following https://github.com/oLucasAguilar/tuya-beacon-linux/blob/main/llms-install.md
```

It runs the steps and tells you when it is your turn (the phone, `sudo`).

## Uninstall

From the cloned folder (deleted it? clone again):

```bash
sudo ./install.sh --remove
```

The lamp's keys stay, so installing again needs no new setup. To erase them too, delete `~/.config/tuya-beacon-linux` and `~/.cache/tuya-beacon-linux`.

## Just the code

Building your own interface? Two small files do the work:

```python
from tuyabeacon import p2
from tuyabeacon.radio import Radio

frame = p2.build_frame(src=b"\x80\x01", dst=b"\x00\x02", seq=1000,
                       payload=p2.ON, local_key=local_key, beacon_key=beacon_key)
Radio("hci0").advertise([p2.advertisement(frame)])   # needs root or CAP_NET_RAW
```

- [`tuyabeacon/p2.py`](tuyabeacon/p2.py): frames, DP payloads, beaconKey recovery
- [`tuyabeacon/radio.py`](tuyabeacon/radio.py): raw HCI advertising and scanning
- [`tuyabeacon/lamp.py`](tuyabeacon/lamp.py): the DP map and state behind `lamp`
- Tests: `python3 -m unittest discover tests`

The detail that stops most attempts: the advertisement must start with the Flags element `02 01 06`, or the lamp ignores it. Details in [docs/protocol.md](docs/protocol.md).

## Credits

Built on other people's reverse engineering: [NOTICE.md](NOTICE.md). MIT License.
