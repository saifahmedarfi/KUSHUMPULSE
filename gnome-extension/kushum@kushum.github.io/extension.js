// KushumPulse - GNOME Shell companion overlay.
//
// Responsibilities: the floating cat (companion.js), top-bar indicator,
// keyboard shortcuts and talking to the Python backend over D-Bus.
// Everything else (projects, reminders, storage) lives in the backend, so a
// GNOME update that breaks this extension never loses data; the backend
// then falls back to normal desktop notifications.

import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

import {Backend} from './backend.js';
import {Companion} from './companion.js';
import {typeName} from './typeid.js';
import {freshPath} from './spritecache.js';

const Indicator = GObject.registerClass({GTypeName: typeName('KushumIndicator')},
class KushumIndicator extends PanelMenu.Button {
    _init(companion, iconPath) {
        super._init(0.0, 'KushumPulse', false);
        this._companion = companion;
        const gicon = GLib.file_test(iconPath, GLib.FileTest.EXISTS)
            ? Gio.FileIcon.new(Gio.File.new_for_path(freshPath(iconPath)))
            : Gio.ThemedIcon.new('face-smile-big-symbolic');
        this.add_child(new St.Icon({gicon, style_class: 'system-status-icon kushum-indicator-icon'}));
        this.refresh();
    }

    refresh() {
        if (!this.menu.isOpen)
            this._companion.fillMenu(this.menu, {fromIndicator: true});
    }
});

const DEV_IFACE = `<node><interface name="io.github.kushum.CompanionDev">
  <method name="Screenshot"><arg type="s" direction="in" name="path"/></method>
  <method name="Do"><arg type="s" direction="in" name="json"/><arg type="s" direction="out" name="result"/></method>
</interface></node>`;

// Public control interface (session bus, name io.github.kushum.Companion).
// Only harmless UI actions: used by the dashboard and the `kushum show|hide` CLI.
const CONTROL_IFACE = `<node><interface name="io.github.kushum.Companion1">
  <method name="Show"/>
  <method name="Hide"/>
  <method name="ToggleHidden"/>
  <method name="TogglePanel"/>
  <method name="QuickCapture"/>
  <method name="Reload">
    <arg type="s" direction="out" name="token"/>
  </method>
  <method name="Status">
    <arg type="s" direction="out" name="json"/>
  </method>
  <property name="Hidden" type="b" access="read"/>
</interface></node>`;

// Swap the running extension for a freshly imported copy of the installed
// extension.js (same approach as the Looking Glass hot-swap used for the very
// first update; see tools/live-ui-update.sh). The installed extension.js is a
// single bundled file, so everything shell-side is reloaded. If the new copy
// fails to enable, the previous one is put back.
async function liveReload(uuid, token) {
    const manager = Main.extensionManager;
    const ext = manager.lookup(uuid);
    if (!ext?.stateObj)
        throw new Error('extension not loaded');
    const file = Gio.File.new_for_path(`${ext.path}/extension.js`);
    const module = await import(`${file.get_uri()}?reload=${token}`);
    const next = new module.default({...ext.metadata, dir: ext.dir, path: ext.path});
    const prev = ext.stateObj;
    const order = [...manager._extensionOrder];
    const active = ext.state;
    await manager._callExtensionDisable(uuid);
    const inactive = ext.state;
    ext.stateObj = next;
    // the manager catches enable() errors itself and marks the extension ERROR,
    // so check the state rather than rely on an exception
    let failure = null;
    try {
        await manager._callExtensionEnable(uuid);
    } catch (e) {
        failure = e.message;
    }
    if (failure || ext.state !== active) {
        failure ??= `${ext.error || 'enable failed'}`;
        ext.stateObj = prev;
        ext.state = inactive;
        ext.error = '';
        await manager._callExtensionEnable(uuid);
        throw new Error(`new version did not enable (${failure}); previous version restored`);
    }
    if (manager._extensionOrder.join() !== order.join())
        manager._extensionOrder.splice(0, manager._extensionOrder.length, ...order);
    console.log(`[kushum] live reload ${token} ok`);
}

export default class KushumExtension extends Extension {
    enable() {
        try {
            this._enable();
        } catch (e) {
            console.error(`[kushum] enable failed: ${e.message}\n${e.stack}`);
            this.disable();
            throw e;
        }
    }

    _enable() {
        this._settings = this.getSettings();
        this._backend = new Backend();
        this._companion = new Companion(this, this._settings, this._backend);
        this._ids = [
            this._backend.connect('state', (b, s) => this._companion.update(s)),
            this._backend.connect('event', (b, e) => this._companion.onEvent(e)),
            this._backend.connect('connected', () => this._companion.setConnected(true)),
            this._backend.connect('disconnected', () => {
                this._companion.setConnected(false);
                // crashed? give systemd a moment to restart it, then poke D-Bus activation
                this._restartId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 4, () => {
                    this._restartId = 0;
                    if (!this._backend.connected && !this._backend.quit)
                        this._backend.start();
                    return GLib.SOURCE_REMOVE;
                });
            }),
            this._backend.connect('quitting', () => this._companion.setConnected(false)),
            this._backend.connect('connected', () => this._indicator?.refresh()),
            this._backend.connect('disconnected', () => this._indicator?.refresh()),
        ];
        this._settingsHiddenId = this._settings.connect('changed::hidden', () => this._indicator?.refresh());
        if (this._backend.connected)
            this._companion.setConnected(true);

        this._syncIndicator();
        this._indicatorIds = [this._backend.connect('state', (b, s) => this._syncIndicator(s))];

        const modes = Shell.ActionMode.NORMAL | Shell.ActionMode.OVERVIEW;
        const flags = Meta.KeyBindingFlags.IGNORE_AUTOREPEAT;
        Main.wm.addKeybinding('toggle-companion', this._settings, flags, modes, () => {
            this._companion.setHidden(false);
            this._companion.togglePanel();
        });
        Main.wm.addKeybinding('quick-capture', this._settings, flags, modes, () => this._companion.quickCapture());
        Main.wm.addKeybinding('toggle-visibility', this._settings, flags, modes, () => this._companion.toggleHidden());
        this._keysAdded = true;

        this._exportControl();
        if (GLib.getenv('KUSHUM_DEV') === '1')
            this._exportDev();
    }

    _exportControl() {
        const c = () => this._companion;
        this._control = Gio.DBusExportedObject.wrapJSObject(CONTROL_IFACE, {
            Show: () => c()?.setHidden(false),
            Hide: () => c()?.setHidden(true),
            ToggleHidden: () => c()?.toggleHidden(),
            TogglePanel: () => {
                c()?.setHidden(false);
                c()?.togglePanel();
            },
            QuickCapture: () => c()?.quickCapture(),
            // Live update without logging out: re-import the installed extension.js
            // under a fresh URL (so the ES module cache is bypassed) and swap the
            // running instance for the new one. tools/live-ui-update.sh calls this.
            Reload: () => {
                const token = `${Date.now().toString(36)}${Math.floor(Math.random() * 1e4)}`;
                GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
                    liveReload(this.uuid, token).catch(e =>
                        console.error(`[kushum] live reload ${token} failed: ${e.message}\n${e.stack}`));
                    return GLib.SOURCE_REMOVE;
                });
                return token;
            },
            // read-only self-check used by tools/live-ui-update.sh: can Kushum animate here?
            Status: () => {
                const probe = new St.Widget();
                probe.save_easing_state();
                probe.set_easing_duration(500, {animationRequired: true});
                const easingMs = probe.get_easing_duration();
                probe.restore_easing_state();
                probe.destroy();
                const comp = c();
                const anim = comp?._animator;
                const av = anim?._avatar;
                return JSON.stringify({
                    gnomeAnimations: St.Settings.get().enable_animations,
                    easingMs,
                    level: anim?._level ?? null,
                    mood: anim?._base ?? null,
                    mapped: !!av?.mapped,
                    fireIcons: av?.fireIcons?.length ?? 0,
                    sprinkles: anim?._sprinkleCount ?? 0,
                    flamesNow: (av?.sparks?.get_n_children() ?? 0) + (av?.sparksBack?.get_n_children() ?? 0),
                });
            },
            get Hidden() {
                return !!c()?.isHiddenByUser();
            },
        });
        this._control.export(Gio.DBus.session, '/io/github/kushum/Companion');
    }

    _syncIndicator(state) {
        const want = state?.appearance?.show_indicator ?? true;
        this._indicator?.refresh();
        if (want && !this._indicator) {
            const custom = state?.sprites_dir ? `${state.sprites_dir}/icon.png` : null;
            const icon = custom && GLib.file_test(custom, GLib.FileTest.EXISTS) ? custom : `${this.path}/sprites/icon.png`;
            this._indicator = new Indicator(this._companion, icon);
            Main.panel.addToStatusArea(this.uuid, this._indicator);
        } else if (!want && this._indicator) {
            this._indicator.destroy();
            this._indicator = null;
        }
    }

    disable() {
        if (this._keysAdded) {
            Main.wm.removeKeybinding('toggle-companion');
            Main.wm.removeKeybinding('quick-capture');
            Main.wm.removeKeybinding('toggle-visibility');
            this._keysAdded = false;
        }
        if (this._restartId) {
            GLib.source_remove(this._restartId);
            this._restartId = 0;
        }
        for (const id of [...(this._ids ?? []), ...(this._indicatorIds ?? [])])
            this._backend?.disconnect(id);
        this._ids = this._indicatorIds = null;
        if (this._settingsHiddenId)
            this._settings?.disconnect(this._settingsHiddenId);
        this._settingsHiddenId = 0;
        this._dev?.unexport();
        this._dev = null;
        this._control?.unexport();
        this._control = null;
        this._indicator?.destroy();
        this._indicator = null;
        this._companion?.destroy();
        this._companion = null;
        this._backend?.destroy();
        this._backend = null;
        this._settings = null;
    }

    // ------------------------------------------------------------------
    // Development / automated-test hooks. Only exported when the shell was
    // started with KUSHUM_DEV=1 (never in a normal session).
    // ------------------------------------------------------------------
    _exportDev() {
        const c = () => this._companion;
        const impl = {
            Screenshot: path => {
                const shooter = new Shell.Screenshot();
                const file = Gio.File.new_for_path(path);
                const stream = file.replace(null, false, Gio.FileCreateFlags.NONE, null);
                shooter.screenshot(false, stream, (o, res) => {
                    try {
                        o.screenshot_finish(res);
                    } catch (e) {
                        console.error(`[kushum] screenshot failed: ${e.message}`);
                    }
                    stream.close(null);
                });
            },
            Do: json => {
                const a = JSON.parse(json);
                const comp = c();
                let out = {ok: true};
                switch (a.op) {
                case 'mood': comp.debugMood(a.mood); break;
                case 'click': comp._onClick(); break;
                case 'expand': comp.expand(); break;
                case 'collapse': comp.collapse(false); break;
                case 'capture': comp.quickCapture(); break;
                case 'closeCapture': comp._closeCapture(); break;
                case 'drag': {
                    const [x0, y0] = comp.position;
                    comp._startPress(x0 + 20, y0 + 20);
                    for (let i = 1; i <= 10; i++)
                        comp._movePress(x0 + 20 + ((a.x - x0) * i) / 10, y0 + 20 + ((a.y - y0) * i) / 10);
                    comp._press.dragging = true;
                    comp._endPress(false);
                    break;
                }
                case 'move': comp.moveTo(a.x, a.y, true); break;
                case 'hide': comp.setHidden(!!a.hidden); break;
                case 'info': {
                    const [x, y] = comp.position;
                    out = {ok: true, x, y, width: comp.pillActor.width, height: comp.pillActor.height,
                        visible: comp.pillActor.visible, mapped: comp.pillActor.mapped, expanded: comp.expanded,
                        connected: this._backend.connected, title: comp._titleText, subtitle: comp._subtitleText,
                        attention: comp._attentionEvent?.message ?? null, now: comp._nowEvent?.message ?? null,
                        alert: comp._avatar.alertShown, badge: comp._avatar.badgeCount, unread: comp._unread, mood: comp._animator.mood,
                        frame: comp._avatar.frame, faceSize: comp._avatar.size, overflow: comp._overflow(),
                        blur: !!comp._panelCard.glass, nowTitle: comp._nowTitle.text, nowText: comp._nowText.text,
                        settingsX: this._settings.get_int('position-x'), settingsY: this._settings.get_int('position-y')};
                    break;
                }
                case 'fire': comp._animator.sprinkleFire(a.n ?? 18); break;
                case 'menu': comp.toggleMenu(); break;
                case 'indicator': this._indicator?.menu.toggle(); break;
                case 'event': comp.onEvent(a.event); break;
                default: out = {ok: false, error: 'unknown op'};
                }
                return JSON.stringify(out);
            },
        };
        this._dev = Gio.DBusExportedObject.wrapJSObject(DEV_IFACE, impl);
        this._dev.export(Gio.DBus.session, '/io/github/kushum/CompanionDev');
        console.log('[kushum] dev hooks exported');
    }
}
