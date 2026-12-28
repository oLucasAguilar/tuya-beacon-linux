import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import St from 'gi://St';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import {Slider} from 'resource:///org/gnome/shell/ui/slider.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const LAMP = GLib.find_program_in_path('lamp') ?? GLib.build_filenamev([GLib.get_home_dir(), '.local', 'bin', 'lamp']);
const LAMPS_DIR = GLib.build_filenamev([GLib.get_user_config_dir(), 'tuya-beacon-linux', 'lamps']);
const DEFAULT_LAMP = 'lamp';
const LAMP_NAME = /^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$/;   // the shape tuyabeacon/lamp.py accepts
const DEBOUNCE_MS = 300;

const PRESETS = [
    ['red', '#ff3b30'], ['orange', '#ff9500'], ['yellow', '#ffcc00'],
    ['green', '#34c759'], ['cyan', '#32ade6'], ['blue', '#1a6dff'],
    ['purple', '#9b4dff'], ['pink', '#ff4fa3'],
];

function configuredLamps() {
    const names = [];
    try {
        const dir = Gio.File.new_for_path(LAMPS_DIR);
        const list = dir.enumerate_children('standard::name,standard::type',
            Gio.FileQueryInfoFlags.NONE, null);
        let info;
        while ((info = list.next_file(null)) !== null) {
            if (info.get_file_type() !== Gio.FileType.DIRECTORY)
                continue;
            const name = info.get_name();
            if (!LAMP_NAME.test(name))
                continue;
            const keys = GLib.build_filenamev([LAMPS_DIR, name, 'keys.json']);
            if (Gio.File.new_for_path(keys).query_exists(null))
                names.push(name);
        }
        list.close(null);
    } catch (e) {
        // no lamps configured yet
    }
    names.sort();
    return names.length ? names : [DEFAULT_LAMP];
}

function lamp(name, ...args) {
    try {
        // No name means the default "lamp", so single-lamp setups send the same as before.
        const argv = name === DEFAULT_LAMP ? args : [name, ...args];
        Gio.Subprocess.new([LAMP, ...argv],
            Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_SILENCE);
    } catch (e) {
        logError(e, 'tuya-beacon');
    }
}

function readState(name) {
    try {
        const path = GLib.build_filenamev([LAMPS_DIR, name, 'state.json']);
        const [ok, bytes] = Gio.File.new_for_path(path).load_contents(null);
        if (ok)
            return JSON.parse(new TextDecoder().decode(bytes));
    } catch (e) {
        // no state yet
    }
    return null;
}

const LampIndicator = GObject.registerClass(
class LampIndicator extends PanelMenu.Button {
    _init() {
        super._init(0.5, 'Tuya Beacon lamp');
        this._syncing = false;
        this._lamps = [];
        this.add_child(new St.Icon({
            icon_name: 'display-brightness-symbolic',
            style_class: 'system-status-icon',
        }));

        this._buildMenu();

        // on open, pick up lamps added since, and move the controls to the last state lampd saved
        this.menu.connect('open-state-changed', (_m, open) => {
            if (!open)
                return;
            this._buildMenu();
            this._syncFromState();
        });
    }

    _buildMenu() {
        const names = configuredLamps();
        if (names.join() === this._names?.join())
            return;
        this._names = names;
        this._lamps = [];
        this.menu.removeAll();
        for (const name of names) {
            if (names.length === 1) {
                this._addLamp(name, this.menu, 'Lamp');
            } else {
                // One submenu per lamp, each with its own controls.
                const sub = new PopupMenu.PopupSubMenuMenuItem(name);
                this.menu.addMenuItem(sub);
                this._addLamp(name, sub.menu, 'On');
            }
        }
    }

    _addLamp(name, menu, switchLabel) {
        const entry = {name, mode: 'white'};
        entry.sw = new PopupMenu.PopupSwitchMenuItem(switchLabel, true);
        entry.sw.connect('toggled', (_i, state) => lamp(name, state ? 'on' : 'off'));
        menu.addMenuItem(entry.sw);
        menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());

        entry.bright = this._makeSlider(menu, 'Brightness', 1.0,
            pct => lamp(name, 'bright', String(pct)));
        entry.temp = this._makeSlider(menu, 'White', 0.5, pct => {
            this._setMode(entry, 'white');
            lamp(name, 'temp', String(pct));
        });
        menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());

        const row = new PopupMenu.PopupBaseMenuItem({reactive: false, can_focus: false});
        const box = new St.BoxLayout({x_expand: true, style: 'spacing: 10px; padding: 4px 6px;'});
        for (const [cmd, hex] of PRESETS) {
            const b = new St.Button({style_class: 'lamp-swatch', style: `background-color: ${hex};`, can_focus: true});
            b.connect('clicked', () => {
                this._setMode(entry, 'color');
                lamp(name, 'color', cmd);
                return false;
            });
            box.add_child(b);
        }
        row.add_child(box);
        menu.addMenuItem(row);

        this._lamps.push(entry);
        this._setMode(entry, 'white');
    }

    _syncFromState() {
        this._syncing = true;
        try {
            for (const entry of this._lamps) {
                const s = readState(entry.name);
                if (!s)
                    continue;
                if (typeof s.bright === 'number')
                    entry.bright.slider.value = Math.max(0, Math.min(1, s.bright / 100));
                if (typeof s.temp === 'number')
                    entry.temp.slider.value = Math.max(0, Math.min(1, s.temp / 100));
                if (typeof s.on === 'boolean')
                    entry.sw.setToggleState(s.on);
                this._setMode(entry, s.mode === 'color' ? 'color' : 'white');
            }
        } finally {
            this._syncing = false;
        }
    }

    _setMode(entry, mode) {
        if (!this._lamps.includes(entry))
            return;                           // the menu was rebuilt while a slider was waiting
        entry.mode = mode;
        if (entry.temp)
            entry.temp.item.opacity = (mode === 'color') ? 80 : 255;
    }

    _makeSlider(menu, label, initial, onChange) {
        const item = new PopupMenu.PopupBaseMenuItem({activate: false});
        item.add_child(new St.Label({text: label, style: 'min-width: 80px;'}));
        const slider = new Slider(initial);
        slider.x_expand = true;
        const val = new St.Label({text: `${Math.round(initial * 100)}%`,
            style: 'min-width: 42px; text-align: right;'});
        let tid = 0;
        slider.connect('notify::value', () => {
            val.text = `${Math.round(slider.value * 100)}%`;
            if (this._syncing)
                return;                       // syncing: update the label only, do not send
            if (tid)
                GLib.source_remove(tid);
            const pct = Math.max(1, Math.round(slider.value * 100));   // now: reopening the menu moves the slider
            tid = GLib.timeout_add(GLib.PRIORITY_DEFAULT, DEBOUNCE_MS, () => {
                tid = 0;
                onChange(pct);
                return GLib.SOURCE_REMOVE;
            });
        });
        item.add_child(slider);
        item.add_child(val);
        menu.addMenuItem(item);
        return {item, slider, val};
    }
});

export default class TuyaBeaconExtension extends Extension {
    enable() {
        this._indicator = new LampIndicator();
        Main.panel.addToStatusArea('tuya-beacon', this._indicator);
    }

    disable() {
        this._indicator?.destroy();
        this._indicator = null;
    }
}
