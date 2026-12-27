// D-Bus client for the KushumPulse backend (io.github.kushum.Pulse).
//
// Event driven: the backend pushes StateChanged / Event signals, we never
// poll. If the backend restarts (crash + systemd restart) the proxy follows
// the new name owner automatically and we refetch state.

import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import {EventEmitter} from 'resource:///org/gnome/shell/misc/signals.js';

const BUS_NAME = 'io.github.kushum.Pulse';
const OBJECT_PATH = '/io/github/kushum/Pulse';
const COMPANION_NAME = 'io.github.kushum.Companion';

const IFACE_NAME = 'io.github.kushum.Pulse1';

function quitFlagPath() {
    return `${GLib.get_user_runtime_dir()}/kushum-quit`;
}

export class Backend extends EventEmitter {
    constructor() {
        super();
        this.connected = false;
        this.quit = GLib.file_test(quitFlagPath(), GLib.FileTest.EXISTS);
        this._signalIds = [];
        this._ownId = Gio.bus_own_name(Gio.BusType.SESSION, COMPANION_NAME, Gio.BusNameOwnerFlags.NONE,
            null, null, null);
        this._watchId = Gio.bus_watch_name(Gio.BusType.SESSION, BUS_NAME, Gio.BusNameWatcherFlags.NONE,
            () => this._onAppeared(), () => this._onVanished());
        // Direct signal subscriptions on the well-known name (no proxy, so no
        // race with name-owner tracking when the backend restarts).
        const sub = (signal, fn) => this._signalIds.push(Gio.DBus.session.signal_subscribe(BUS_NAME, IFACE_NAME,
            signal, OBJECT_PATH, null, Gio.DBusSignalFlags.NONE, (c, sender, path, iface, sig, params) => fn(params)));
        sub('StateChanged', p => this._emitJson('state', p.deepUnpack()[0]));
        sub('Event', p => this._emitJson('event', p.deepUnpack()[0]));
        sub('Quitting', () => {
            this.quit = true;
            this.emit('quitting');
        });
    }

    destroy() {
        for (const id of this._signalIds)
            Gio.DBus.session.signal_unsubscribe(id);
        this._signalIds = [];
        if (this._watchId)
            Gio.bus_unwatch_name(this._watchId);
        if (this._ownId)
            Gio.bus_unown_name(this._ownId);
        this._watchId = this._ownId = 0;
    }

    _emitJson(kind, json) {
        try {
            this.emit(kind, JSON.parse(json));
        } catch (e) {
            console.error(`[kushum] bad ${kind} payload: ${e.message}`);
        }
    }

    _onAppeared() {
        this._initialized = true;
        this.connected = true;
        this.quit = false;
        this.emit('connected');
        this.action('hello').then(r => {
            if (r?.state)
                this.emit('state', r.state);
        });
    }

    _onVanished() {
        if (!this._initialized) {
            // initial state: backend not running yet -> D-Bus activate it
            this._initialized = true;
            const noAutostart = GLib.file_test(
                `${GLib.get_user_config_dir()}/kushum/autostart-disabled`, GLib.FileTest.EXISTS);
            if (noAutostart) {
                // user turned autostart off: stay hidden until KushumPulse is opened
                this.quit = true;
                this.emit('quitting');
            } else {
                this.start();
            }
            return;
        }
        const was = this.connected;
        this.connected = false;
        this.quit = GLib.file_test(quitFlagPath(), GLib.FileTest.EXISTS);
        if (was)
            this.emit('disconnected');
    }

    // Start the backend through D-Bus activation (-> systemd user unit),
    // unless the user explicitly quit it for this session.
    start(force = false) {
        if (this.quit && !force)
            return;
        if (force) {
            try {
                Gio.File.new_for_path(quitFlagPath()).delete(null);
            } catch {
                // no quit flag
            }
        }
        this.quit = false;
        Gio.DBus.session.call('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus',
            'StartServiceByName', new GLib.Variant('(su)', [BUS_NAME, 0]), null, Gio.DBusCallFlags.NONE, 10000,
            null, (conn, res) => {
                try {
                    conn.call_finish(res);
                } catch (e) {
                    console.warn(`[kushum] could not start backend: ${e.message}`);
                    this.emit('start-failed', e.message);
                }
            });
    }

    _call(method, params = null) {
        return new Promise((resolve, reject) => {
            Gio.DBus.session.call(BUS_NAME, OBJECT_PATH, IFACE_NAME, method, params, new GLib.VariantType('(s)'),
                Gio.DBusCallFlags.NO_AUTO_START, 15000, null, (conn, res) => {
                    try {
                        resolve(JSON.parse(conn.call_finish(res).deepUnpack()[0]));
                    } catch (e) {
                        reject(e);
                    }
                });
        });
    }

    getState() {
        return this._call('GetState');
    }

    getPanel() {
        return this._call('GetPanel');
    }

    async action(name, args = {}) {
        if (!this.connected)
            return {ok: false, error: 'KushumPulse backend is not running'};
        try {
            const r = await this._call('Action', new GLib.Variant('(ss)', [name, JSON.stringify(args)]));
            if (!r.ok)
                console.warn(`[kushum] action ${name} failed: ${r.error}`);
            return r;
        } catch (e) {
            console.warn(`[kushum] action ${name} error: ${e.message}`);
            return {ok: false, error: e.message};
        }
    }
}
