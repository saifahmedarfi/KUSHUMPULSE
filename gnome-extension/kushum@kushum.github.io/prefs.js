import Adw from 'gi://Adw';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Gtk from 'gi://Gtk';

import {ExtensionPreferences} from 'resource:///org/gnome/Shell/Extensions/js/extensions/prefs.js';

export default class KushumPrefs extends ExtensionPreferences {
    fillPreferencesWindow(window) {
        const settings = this.getSettings();
        const page = new Adw.PreferencesPage({title: 'KushumPulse', icon_name: 'face-smile-big-symbolic'});
        window.add(page);

        const main = new Adw.PreferencesGroup({
            title: 'KushumPulse',
            description: 'Projects, reminders, personality and appearance are configured in the KushumPulse dashboard.',
        });
        page.add(main);
        const open = new Adw.ActionRow({title: 'Open KushumPulse settings', activatable: true});
        open.add_suffix(new Gtk.Image({icon_name: 'go-next-symbolic'}));
        open.connect('activated', () => {
            const exe = GLib.find_program_in_path('kushum-dashboard') ?? `${GLib.get_home_dir()}/.local/bin/kushum-dashboard`;
            try {
                Gio.Subprocess.new([exe, '--page', 'settings'], Gio.SubprocessFlags.NONE);
            } catch (e) {
                console.error(e);
            }
        });
        main.add(open);

        const companion = new Adw.PreferencesGroup({title: 'Companion'});
        page.add(companion);
        const hidden = new Adw.SwitchRow({title: 'Hide the floating companion'});
        settings.bind('hidden', hidden, 'active', Gio.SettingsBindFlags.DEFAULT);
        companion.add(hidden);
        const reset = new Adw.ActionRow({title: 'Reset position', subtitle: 'Move the cat back to the bottom-right corner',
            activatable: true});
        reset.connect('activated', () => {
            settings.set_int('position-x', -1);
            settings.set_int('position-y', -1);
        });
        companion.add(reset);

        const keys = new Adw.PreferencesGroup({title: 'Keyboard shortcuts',
            description: 'Change with: gsettings --schemadir ~/.local/share/gnome-shell/extensions/kushum@kushum.github.io/schemas set org.gnome.shell.extensions.kushum <key> "[\'<Super><Shift>k\']"'});
        page.add(keys);
        for (const [key, label] of [['toggle-companion', 'Open / close companion'], ['quick-capture', 'Quick idea capture'],
            ['toggle-visibility', 'Show / hide companion']]) {
            const row = new Adw.ActionRow({title: label, subtitle: key});
            const accel = settings.get_strv(key)[0] ?? '';
            const [ok, keyval, mods] = Gtk.accelerator_parse(accel);
            row.add_suffix(new Gtk.ShortcutLabel({accelerator: ok ? Gtk.accelerator_name(keyval, mods) : accel,
                valign: Gtk.Align.CENTER}));
            keys.add(row);
        }
    }
}
